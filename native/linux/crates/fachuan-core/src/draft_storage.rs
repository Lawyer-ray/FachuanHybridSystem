//! Device-private persistence for the composer draft book.
//!
//! Apple's `DraftStorage` keeps the draft archive behind an app-provided,
//! device-private store. On Linux the archive is a JSON file under
//! `$XDG_DATA_HOME/top.xlaw.fachuan/drafts/<account-id>.json` (falling back to
//! `~/.local/share/...`), written atomically (temp file + rename) so a crash
//! cannot leave a half-written archive that would later be read back as emptier
//! than it was.
//!
//! **Deviation from Apple:** Apple encrypts the archive with AES-GCM
//! (`CryptoKit`) before writing it. `fachuan-core` has no crypto dependency, so
//! this module stores **plain JSON**. Two properties are preserved regardless:
//!
//! * the namespace is isolated per account ([`AccountNamespace`]) and per user
//!   data directory, and
//! * nothing here (and nothing in the archive itself) ever contains tokens or
//!   credentials, and no draft text is ever written to a log.
//!
//! The account identifier is derived with a small built-in FNV-1a hash of
//! `origin + path + "\n" + user_id + "\n" + tenant` instead of Apple's SHA-256.
//! It is stable across runs but **not** cryptographic; it only has to keep two
//! accounts' archives from colliding, never to authenticate anything.

use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use url::Url;

/// Namespace of a persisted draft archive: one identity + one API deployment.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct AccountNamespace {
    identifier: String,
    is_persistent: bool,
}

impl AccountNamespace {
    /// Derive the namespace of `api_url` + `user_id` (+ optional `tenant_id`).
    ///
    /// Anything that cannot be identified unambiguously (missing/zero user id,
    /// credentials or query in the URL) degrades to a per-run temporary
    /// namespace, which never touches disk.
    pub fn new(api_url: &str, user_id: Option<i64>, tenant_id: Option<&str>) -> Self {
        let Some(user_id) = user_id.filter(|id| *id > 0) else {
            return Self::temporary();
        };
        let Ok(url) = Url::parse(api_url) else {
            return Self::temporary();
        };
        if !url.username().is_empty()
            || url.password().is_some()
            || url.query().is_some()
            || url.fragment().is_some()
        {
            return Self::temporary();
        }
        let Some(host) = url.host_str() else {
            return Self::temporary();
        };
        let scheme = url.scheme();
        if scheme != "http" && scheme != "https" {
            return Self::temporary();
        }
        let origin = match url.port() {
            Some(port) => format!("{scheme}://{host}:{port}"),
            None => format!("{scheme}://{host}"),
        };
        // Matches the path the network layer actually concatenates: the base
        // path with a single trailing slash, no prefix collapsing.
        let path = format!("{}/", url.path().trim_end_matches('/'));
        let identity = format!(
            "{origin}{path}\n{user_id}\n{}",
            tenant_id.unwrap_or_default()
        );
        Self {
            identifier: fnv1a_x2_hex(&identity),
            is_persistent: true,
        }
    }

    /// Namespace that lives only in memory for the lifetime of this process.
    pub fn temporary() -> Self {
        Self {
            identifier: uuid::Uuid::new_v4().to_string(),
            is_persistent: false,
        }
    }

    pub fn identifier(&self) -> &str {
        &self.identifier
    }

    pub fn is_persistent(&self) -> bool {
        self.is_persistent
    }
}

/// Two seeded FNV-1a 64-bit passes rendered as 32 hex characters. Stable,
/// dependency-free, deliberately non-cryptographic (see module docs).
fn fnv1a_x2_hex(identity: &str) -> String {
    const OFFSET_PRIMARY: u64 = 0xcbf2_9ce4_8422_2325;
    const OFFSET_SECONDARY: u64 = 0xcbf2_9ce4_8422_2325 ^ 0x9e37_79b9_7f4a_7c15;
    const PRIME: u64 = 0x0000_0100_0000_01b3;
    let pass = |offset: u64| -> u64 {
        let mut hash = offset;
        for byte in identity.as_bytes() {
            hash ^= u64::from(*byte);
            hash = hash.wrapping_mul(PRIME);
        }
        hash
    };
    format!("{:016x}{:016x}", pass(OFFSET_PRIMARY), pass(OFFSET_SECONDARY))
}

/// Synchronous read/write of the per-account draft archive.
///
/// A read error and "no archive yet" are different outcomes: `Ok(None)` means
/// the account has never written a draft, `Err` means the archive exists but
/// could not be read (locked keychain, corrupt file, permission change). The
/// caller must keep the in-memory archive and never overwrite the file after an
/// `Err`.
pub trait DraftStorage: Send + Sync {
    fn read(&self, account: &AccountNamespace) -> Result<Option<Vec<u8>>, String>;
    fn write(&self, data: &[u8], account: &AccountNamespace) -> Result<(), String>;
}

/// File-backed storage: one JSON file per account, atomic writes.
#[derive(Debug, Clone)]
pub struct FileDraftStorage {
    root: PathBuf,
}

impl FileDraftStorage {
    /// `$XDG_DATA_HOME/top.xlaw.fachuan/drafts`.
    pub fn new() -> Self {
        Self::with_root(default_data_root())
    }

    pub fn with_root(root: PathBuf) -> Self {
        Self { root }
    }

    pub fn root(&self) -> &Path {
        &self.root
    }

    /// Absolute path of one account's archive file.
    pub fn path_for(&self, account: &AccountNamespace) -> PathBuf {
        self.root.join(format!("{}.json", account.identifier()))
    }
}

impl Default for FileDraftStorage {
    fn default() -> Self {
        Self::new()
    }
}

impl DraftStorage for FileDraftStorage {
    fn read(&self, account: &AccountNamespace) -> Result<Option<Vec<u8>>, String> {
        if !account.is_persistent() {
            return Ok(None);
        }
        match std::fs::read(self.path_for(account)) {
            Ok(bytes) => Ok(Some(bytes)),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(format!("读取草稿存档失败：{error}")),
        }
    }

    fn write(&self, data: &[u8], account: &AccountNamespace) -> Result<(), String> {
        if !account.is_persistent() {
            return Err("临时账号不写入磁盘".to_string());
        }
        std::fs::create_dir_all(&self.root).map_err(|error| format!("创建草稿目录失败：{error}"))?;
        let target = self.path_for(account);
        let temp = self.root.join(format!(
            "{}.tmp-{}",
            account.identifier(),
            uuid::Uuid::new_v4()
        ));
        std::fs::write(&temp, data).map_err(|error| format!("写入草稿存档失败：{error}"))?;
        if let Err(error) = std::fs::rename(&temp, &target) {
            let _ = std::fs::remove_file(&temp);
            return Err(format!("替换草稿存档失败：{error}"));
        }
        Ok(())
    }
}

fn default_data_root() -> PathBuf {
    let base = std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local").join("share")))
        .unwrap_or_else(std::env::temp_dir);
    base.join("top.xlaw.fachuan").join("drafts")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_root(tag: &str) -> PathBuf {
        std::env::temp_dir().join(format!("fachuan-draft-test-{tag}-{}", uuid::Uuid::new_v4()))
    }

    #[test]
    fn account_namespace_is_stable_and_isolated_per_identity() {
        let a = AccountNamespace::new("https://demo.example.test/api/v1", Some(7), None);
        let b = AccountNamespace::new("https://demo.example.test/api/v1/", Some(7), None);
        assert!(a.is_persistent());
        assert_eq!(a.identifier(), b.identifier(), "trailing slash is normalized");
        assert_eq!(a.identifier().len(), 32);

        let other_user = AccountNamespace::new("https://demo.example.test/api/v1", Some(8), None);
        assert_ne!(a.identifier(), other_user.identifier());

        let other_tenant = AccountNamespace::new("https://demo.example.test/api/v1", Some(7), Some("t-1"));
        assert_ne!(a.identifier(), other_tenant.identifier());

        let other_host = AccountNamespace::new("https://other.example.test/api/v1", Some(7), None);
        assert_ne!(a.identifier(), other_host.identifier());

        let other_prefix = AccountNamespace::new("https://demo.example.test/other/v1", Some(7), None);
        assert_ne!(a.identifier(), other_prefix.identifier());
    }

    #[test]
    fn account_namespace_degrades_to_temporary_without_identity() {
        for url in [
            "https://demo.example.test/api/v1",
            "https://user:pass@demo.example.test/api/v1", // pragma: allowlist secret
            "https://demo.example.test/api/v1?x=1",
            "https://demo.example.test/api/v1#frag",
            "not a url",
        ] {
            let namespace = AccountNamespace::new(url, Some(0), None);
            assert!(!namespace.is_persistent(), "{url} must not persist");
        }
        let missing_user = AccountNamespace::new("https://demo.example.test/api/v1", None, None);
        assert!(!missing_user.is_persistent());
    }

    #[test]
    fn file_storage_round_trips_and_reports_missing_archive() {
        let root = temp_root("roundtrip");
        let storage = FileDraftStorage::with_root(root.clone());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(3), None);

        assert_eq!(storage.read(&account).expect("missing is not an error"), None);
        storage.write(br#"{"drafts":[]}"#, &account).expect("write");
        assert_eq!(
            storage.read(&account).expect("read"),
            Some(br#"{"drafts":[]}"#.to_vec())
        );
        // The atomic temp file must be gone after the rename.
        let leftovers: Vec<_> = std::fs::read_dir(&root)
            .expect("read dir")
            .filter_map(|entry| entry.ok())
            .filter(|entry| entry.file_name().to_string_lossy().contains(".tmp-"))
            .collect();
        assert!(leftovers.is_empty());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn temporary_account_never_touches_disk() {
        let root = temp_root("temporary");
        let storage = FileDraftStorage::with_root(root.clone());
        let account = AccountNamespace::temporary();
        assert_eq!(storage.read(&account).expect("read"), None);
        assert!(storage.write(b"{}", &account).is_err());
        assert!(!root.exists());
    }
}
