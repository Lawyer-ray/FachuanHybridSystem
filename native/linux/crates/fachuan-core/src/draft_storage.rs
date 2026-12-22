//! Device-private, encrypted persistence for the composer draft book.
//!
//! Parity with Apple's `ProtectedDraftStorage.swift`:
//! - Account identifiers are derived with SHA-256 over
//!   `origin + path + "\n" + user_id + "\n" + tenant`.
//! - Files live under `$XDG_DATA_HOME/top.xlaw.fachuan/drafts/<account-id>.bin`
//!   (directory mode `0700`, file mode `0600`, written atomically via temp file +
//!   rename).
//! - [`EncryptedDraftStorage`] seals the archive with `AES-256-GCM` (`ring`)
//!   bound to the account identifier as AAD, using a per-account 256-bit key
//!   stored in the OS keyring. Corrupted or tampered archives return `Err` so
//!   the caller preserves in-memory state instead of silently overwriting disk.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use ring::aead::{Aad, LessSafeKey, Nonce, UnboundKey, AES_256_GCM, NONCE_LEN};
use ring::rand::{SecureRandom, SystemRandom};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use url::Url;

const MAGIC_V1: &[u8; 4] = b"FCD1";
const KEY_LEN: usize = 32;
const KEYRING_SERVICE: &str = "top.xlaw.fachuan.drafts";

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
        let path = format!("{}/", url.path().trim_end_matches('/'));
        let identity = format!(
            "{origin}{path}\n{user_id}\n{}",
            tenant_id.unwrap_or_default()
        );
        Self {
            identifier: sha256_hex_32(&identity),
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

/// First 16 bytes (32 lowercase hex chars) of SHA-256 — matches filesystem-safe
/// fixed-length identifier expectations while using a cryptographic digest.
fn sha256_hex_32(identity: &str) -> String {
    let digest = Sha256::digest(identity.as_bytes());
    let mut out = String::with_capacity(32);
    for byte in &digest[..16] {
        use std::fmt::Write as _;
        let _ = write!(&mut out, "{byte:02x}");
    }
    out
}

/// 草稿存档/密钥读写失败的类型化原因。
///
/// 判断「能否降级到 0600 明文存档」只看变体，调用方不得再对 `Display` 文案做子串匹配。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DraftStorageError {
    /// 密钥环不存在或无法初始化（无默认 store、平台不支持）——允许降级到 0600 明文。
    KeyringUnavailable(String),
    /// 密钥环被锁或无访问权限（例如用户取消解锁）、平台后端操作失败——只允许读 legacy 明文，
    /// 不得静默写明文。
    KeyringLocked(String),
    /// 已有加密存档但密钥条目不存在（`NoEntry`）。
    KeyringMissingKey,
    /// 存档或密钥数据损坏、解密/校验失败、格式非法——绝不降级。
    Corrupt(String),
    /// 临时账号不写盘。
    TemporaryAccount,
    /// 其它本地 I/O 或加密计算失败。
    Io(String),
}

impl std::fmt::Display for DraftStorageError {
    /// 文案延续原中文串，避免 UI 提示回归。
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::KeyringUnavailable(message) | Self::KeyringLocked(message) => {
                f.write_str(message)
            }
            // 文案不与「系统密钥环不可用」（`KeyringUnavailable` 专名）相撞：本变体属不降级档。
            Self::KeyringMissingKey => f.write_str("缺少草稿解密密钥（密钥环中无此账号密钥或已更换）"),
            Self::Corrupt(message) | Self::Io(message) => f.write_str(message),
            Self::TemporaryAccount => f.write_str("临时账号不写入磁盘"),
        }
    }
}

impl std::error::Error for DraftStorageError {}

/// 把 `keyring` 错误归类为类型化错误：
/// 被锁（`NoStorageAccess`）与平台操作失败（`PlatformFailure`）绝不允许降级；
/// 密钥数据类 → `Corrupt`；
/// 确认本机无可用密钥环（`NoDefaultStore` / `NotSupportedByStore`）→ `KeyringUnavailable`；
/// 未知变体（`NoEntry` 已在读取路径单独处理）→ 归不降级档 `KeyringLocked`。
/// `unavailable_prefix` 保留原有中文文案前缀（如「读取草稿密钥失败」）。
fn map_keyring_error(error: keyring::Error, unavailable_prefix: &str) -> DraftStorageError {
    match error {
        keyring::Error::NoStorageAccess(inner) => {
            DraftStorageError::KeyringLocked(format!("系统密钥环已锁定或未授权：{inner}"))
        }
        // `PlatformFailure` 可能是瞬时 D-Bus 超时，并不代表「本机没有密钥环」；
        // 归入不降级档，避免在已有加密存档上静默覆盖写 0600 明文。
        keyring::Error::PlatformFailure(inner) => {
            DraftStorageError::KeyringLocked(format!("系统密钥环操作失败：{inner}"))
        }
        keyring::Error::BadEncoding(_)
        | keyring::Error::BadDataFormat(..)
        | keyring::Error::BadStoreFormat(_)
        | keyring::Error::TooLong(..)
        | keyring::Error::Invalid(..)
        | keyring::Error::Ambiguous(_) => {
            // 中性前缀：这些是 store / 属性级异常，说「格式损坏」会把排障指向错误方向。
            DraftStorageError::Corrupt(format!("草稿密钥读取异常：{error}"))
        }
        // 只有「根本没有默认 store / 后端不支持」才是「本机没有可用密钥环」，
        // 允许降级到 0600 明文；未来新增变体一律归不降级档，
        // 避免在已有加密存档上莫名静默覆盖写明文（UX-108c）。
        keyring::Error::NoDefaultStore | keyring::Error::NotSupportedByStore(_) => {
            DraftStorageError::KeyringUnavailable(format!("{unavailable_prefix}：{error}"))
        }
        other => DraftStorageError::KeyringLocked(format!("系统密钥环异常：{other}")),
    }
}

/// 系统密钥环探测结果（设置页「凭据存储状态」行的三态，UX-205）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KeyringStatus {
    /// 密钥环可用：登录令牌与草稿加密密钥都由系统密钥环保护。
    Available,
    /// 密钥环已锁定或未授权（D-Bus 可达，但读取被拒绝）。
    ///
    /// 这是 **best-effort**：探测只看到 D-Bus 调用级错误，collection 锁定往往表现为
    /// 搜索返回 locked 列表而非错误，所以真正的锁定以读写路径的错误为准（UX-205b）。
    Locked,
    /// 本机没有可用的密钥环（无默认 store / 后端不支持 / 其它异常）。
    Unavailable,
}

/// 探测专用条目名：只读不写，正常情况下永远不存在（`NoEntry`）。
const KEYRING_PROBE_ACCOUNT: &str = "fachuan-keyring-status-probe";

/// 把探测得到的 keyring 错误归成三态：`NoEntry` 说明密钥环在（可用），
/// `NoStorageAccess` 即已锁定，其余（含 store 数据异常、无默认 store、平台失败）一律
/// 算「不可用」——这里只做状态展示，不需要 `map_keyring_error` 那样的降级分档。
///
/// 探测读的是一个不存在的条目，只能反映 D-Bus 调用级错误；collection 锁定通常表现为
/// 搜索返回 locked 列表而非错误，因此 `Locked` 态属 best-effort，真正锁定以读写路径错误为准（UX-205b）。
fn classify_probe_error(error: keyring::Error) -> KeyringStatus {
    match error {
        keyring::Error::NoEntry => KeyringStatus::Available,
        keyring::Error::NoStorageAccess(_) => KeyringStatus::Locked,
        _ => KeyringStatus::Unavailable,
    }
}

/// 仅取 keyring 错误类别名（不含 inner 文本/条目名），供日志脱敏使用（UX-205c）。
fn probe_error_kind(error: &keyring::Error) -> &'static str {
    match error {
        keyring::Error::PlatformFailure(_) => "PlatformFailure",
        keyring::Error::NoStorageAccess(_) => "NoStorageAccess",
        keyring::Error::NoEntry => "NoEntry",
        keyring::Error::BadEncoding(_) => "BadEncoding",
        keyring::Error::BadDataFormat(_, _) => "BadDataFormat",
        keyring::Error::BadStoreFormat(_) => "BadStoreFormat",
        keyring::Error::TooLong(_, _) => "TooLong",
        keyring::Error::Invalid(_, _) => "Invalid",
        keyring::Error::Ambiguous(_) => "Ambiguous",
        keyring::Error::NoDefaultStore => "NoDefaultStore",
        keyring::Error::NotSupportedByStore(_) => "NotSupportedByStore",
        _ => "Other",
    }
}

/// 状态 → 简短中文说明（不含路径、条目名与任何密钥内容）。
fn keyring_status_hint(status: KeyringStatus) -> &'static str {
    match status {
        KeyringStatus::Available => "系统密钥环可用",
        KeyringStatus::Locked => "系统密钥环已锁定或未授权",
        KeyringStatus::Unavailable => "未检测到可用的系统密钥环",
    }
}

/// 轻量探测 Secret Service 状态（只读，不写任何东西）：返回 `(status, 简短中文说明)`。
///
/// 先看 credential store 是否初始化成功，再对不存在的探测条目做一次 `get_password()`：
/// 一次 D-Bus 往返（首次另含 credential store 一次性初始化）；可能等待 store 级互斥锁。
///
/// **同步阻塞**：底层 store 带互斥锁，后台 token 刷新卡在解锁提示时这里会等锁（也可能直接
/// 等到解锁返回），所以 UI 调用前需评估；`fachuan-shell` 设置页的「重新检测」已换到后台线程（UX-205b）。
pub fn probe_keyring_status() -> (KeyringStatus, String) {
    let status = if let Err(error) = keyring::Entry::store_status() {
        // credential store 初始化失败（未安装 / 未启动 / D-Bus 异常）：同样只记类别名。
        tracing::warn!(error = %probe_error_kind(error), "系统密钥环探测失败");
        KeyringStatus::Unavailable
    } else {
        match keyring::Entry::new(KEYRING_SERVICE, KEYRING_PROBE_ACCOUNT) {
            Err(error) => {
                // 只记录错误类别名，不落 inner 文本与条目名（UX-205c）。
                tracing::warn!(error = %probe_error_kind(&error), "系统密钥环探测失败");
                classify_probe_error(error)
            }
            Ok(entry) => match entry.get_password() {
                // 探测条目本不该有值：真有值同样说明密钥环可读，按可用处理。
                Ok(_) => KeyringStatus::Available,
                // `NoEntry` 是探测不存在的条目的**正常**返回（= 密钥环可用），不是失败，不打 warn（UX-219）。
                Err(error) if matches!(error, keyring::Error::NoEntry) => {
                    classify_probe_error(error)
                }
                Err(error) => {
                    // 只记录错误类别名，不落 inner 文本与条目名（UX-205c）。
                    tracing::warn!(error = %probe_error_kind(&error), "系统密钥环探测失败");
                    classify_probe_error(error)
                }
            },
        }
    };
    (status, keyring_status_hint(status).to_string())
}

/// Synchronous read/write of the per-account draft archive.
///
/// A read error and "no archive yet" are different outcomes: `Ok(None)` means
/// the account has never written a draft, `Err` means the archive exists but
/// could not be read (locked keychain, corrupt file, permission change). The
/// caller must keep the in-memory archive and never overwrite the file after an
/// `Err`.
pub trait DraftStorage: Send + Sync {
    fn read(&self, account: &AccountNamespace) -> Result<Option<Vec<u8>>, DraftStorageError>;
    fn write(&self, data: &[u8], account: &AccountNamespace) -> Result<(), DraftStorageError>;
}

/// File-backed storage: one file per account, `0700` dir / `0600` file, atomic rename.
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
    fn read(&self, account: &AccountNamespace) -> Result<Option<Vec<u8>>, DraftStorageError> {
        if !account.is_persistent() {
            return Ok(None);
        }
        match std::fs::read(self.path_for(account)) {
            Ok(bytes) => Ok(Some(bytes)),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(DraftStorageError::Io(format!("读取草稿存档失败：{error}"))),
        }
    }

    fn write(&self, data: &[u8], account: &AccountNamespace) -> Result<(), DraftStorageError> {
        if !account.is_persistent() {
            return Err(DraftStorageError::TemporaryAccount);
        }
        std::fs::create_dir_all(&self.root)
            .map_err(|error| DraftStorageError::Io(format!("创建草稿目录失败：{error}")))?;
        restrict_dir_permissions(&self.root);
        let target = self.path_for(account);
        let temp = self.root.join(format!(
            "{}.tmp-{}",
            account.identifier(),
            uuid::Uuid::new_v4()
        ));
        write_private_file(&temp, data)
            .map_err(|error| DraftStorageError::Io(format!("写入草稿存档失败：{error}")))?;
        if let Err(error) = std::fs::rename(&temp, &target) {
            let _ = std::fs::remove_file(&temp);
            return Err(DraftStorageError::Io(format!("替换草稿存档失败：{error}")));
        }
        // rename 只保证原子替换，目录项本身仍需 fsync 才落盘（UX-204）。
        sync_dir(&self.root);
        Ok(())
    }
}

/// Provides a 32-byte per-account symmetric key for [`EncryptedDraftStorage`].
pub trait DraftKeyProvider: Send + Sync {
    /// Load existing key if present (`Ok(None)` if not yet generated).
    fn load_key(
        &self,
        account: &AccountNamespace,
    ) -> Result<Option<[u8; KEY_LEN]>, DraftStorageError>;
    /// Persist a newly generated key.
    fn save_key(
        &self,
        account: &AccountNamespace,
        key: &[u8; KEY_LEN],
    ) -> Result<(), DraftStorageError>;
}

/// OS keyring backed key provider (with per-process cache to avoid repeated
/// Secret Service round-trips).
pub struct KeyringDraftKeyProvider {
    cache: Mutex<std::collections::HashMap<String, [u8; KEY_LEN]>>,
}

impl KeyringDraftKeyProvider {
    pub fn new() -> Self {
        Self {
            cache: Mutex::new(std::collections::HashMap::new()),
        }
    }
}

impl Default for KeyringDraftKeyProvider {
    fn default() -> Self {
        Self::new()
    }
}

impl DraftKeyProvider for KeyringDraftKeyProvider {
    fn load_key(
        &self,
        account: &AccountNamespace,
    ) -> Result<Option<[u8; KEY_LEN]>, DraftStorageError> {
        if let Ok(guard) = self.cache.lock() {
            if let Some(key) = guard.get(account.identifier()) {
                return Ok(Some(*key));
            }
        }
        let entry = keyring::Entry::new(KEYRING_SERVICE, account.identifier())
            .map_err(|e| map_keyring_error(e, "初始化系统密钥环失败"))?;
        match entry.get_password() {
            Ok(hex) => {
                // 密钥不是 64 位十六进制：数据被破坏，不允许降级。
                let key = decode_hex_key(&hex)
                    .ok_or_else(|| DraftStorageError::Corrupt("草稿密钥格式损坏".to_string()))?;
                if let Ok(mut guard) = self.cache.lock() {
                    guard.insert(account.identifier().to_string(), key);
                }
                Ok(Some(key))
            }
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(e) => Err(map_keyring_error(e, "读取草稿密钥失败")),
        }
    }

    fn save_key(
        &self,
        account: &AccountNamespace,
        key: &[u8; KEY_LEN],
    ) -> Result<(), DraftStorageError> {
        let entry = keyring::Entry::new(KEYRING_SERVICE, account.identifier())
            .map_err(|e| map_keyring_error(e, "初始化系统密钥环失败"))?;
        let hex = encode_hex_key(key);
        entry
            .set_password(&hex)
            .map_err(|e| map_keyring_error(e, "保存草稿密钥失败"))?;
        if let Ok(mut guard) = self.cache.lock() {
            guard.insert(account.identifier().to_string(), *key);
        }
        Ok(())
    }
}

/// AES-256-GCM encrypted wrapper around any [`DraftStorage`].
///
/// Format: `FCD1` (4B) || `nonce` (12B) || `ciphertext + tag` (N + 16B),
/// authenticated with `account.identifier()` as AAD.
/// Legacy plaintext JSON files (starting with `{`) are still readable so
/// existing drafts migrate transparently on the next save.
pub struct EncryptedDraftStorage<S: DraftStorage> {
    inner: S,
    keys: Arc<dyn DraftKeyProvider>,
    rng: SystemRandom,
}

impl<S: DraftStorage> EncryptedDraftStorage<S> {
    pub fn new(inner: S, keys: Arc<dyn DraftKeyProvider>) -> Self {
        Self {
            inner,
            keys,
            rng: SystemRandom::new(),
        }
    }

    fn ensure_key(&self, account: &AccountNamespace) -> Result<[u8; KEY_LEN], DraftStorageError> {
        if let Some(existing) = self.keys.load_key(account)? {
            return Ok(existing);
        }
        let mut key = [0u8; KEY_LEN];
        self.rng
            .fill(&mut key)
            .map_err(|_| DraftStorageError::Io("生成随机草稿密钥失败".to_string()))?;
        self.keys.save_key(account, &key)?;
        Ok(key)
    }
}

impl EncryptedDraftStorage<FileDraftStorage> {
    /// Standard Linux storage: `$XDG_DATA_HOME/top.xlaw.fachuan/drafts` encrypted
    /// with per-account keys stored in the OS keyring.
    pub fn system_default() -> Self {
        Self::new(
            FileDraftStorage::new(),
            Arc::new(KeyringDraftKeyProvider::new()),
        )
    }
}

impl<S: DraftStorage> DraftStorage for EncryptedDraftStorage<S> {
    fn read(&self, account: &AccountNamespace) -> Result<Option<Vec<u8>>, DraftStorageError> {
        let Some(raw) = self.inner.read(account)? else {
            return Ok(None);
        };
        if raw.starts_with(MAGIC_V1) {
            let min_len = MAGIC_V1.len() + NONCE_LEN + AES_256_GCM.tag_len();
            if raw.len() < min_len {
                return Err(DraftStorageError::Corrupt("加密草稿存档长度无效".to_string()));
            }
            // 密钥缺失：已有加密存档但密钥条目不在（沿用可读 legacy 明文的行为）。
            let key_bytes = self
                .keys
                .load_key(account)?
                .ok_or(DraftStorageError::KeyringMissingKey)?;
            let unbound = UnboundKey::new(&AES_256_GCM, &key_bytes)
                .map_err(|_| DraftStorageError::Corrupt("初始化解密密钥失败".to_string()))?;
            let key = LessSafeKey::new(unbound);
            let nonce = Nonce::try_assume_unique_for_key(
                &raw[MAGIC_V1.len()..MAGIC_V1.len() + NONCE_LEN],
            )
            .map_err(|_| DraftStorageError::Corrupt("草稿随机数无效".to_string()))?;
            let mut in_out = raw[MAGIC_V1.len() + NONCE_LEN..].to_vec();
            let plain = key
                .open_in_place(nonce, Aad::from(account.identifier().as_bytes()), &mut in_out)
                .map_err(|_| DraftStorageError::Corrupt("草稿存档解密或校验失败".to_string()))?;
            Ok(Some(plain.to_vec()))
        } else if raw.first().copied() == Some(b'{') {
            // Legacy unencrypted JSON draft: accept on read, next write seals it.
            Ok(Some(raw))
        } else {
            Err(DraftStorageError::Corrupt("无法识别的草稿存档格式".to_string()))
        }
    }

    fn write(&self, data: &[u8], account: &AccountNamespace) -> Result<(), DraftStorageError> {
        if !account.is_persistent() {
            return Err(DraftStorageError::TemporaryAccount);
        }
        let key_bytes = self.ensure_key(account)?;
        let unbound = UnboundKey::new(&AES_256_GCM, &key_bytes)
            .map_err(|_| DraftStorageError::Io("初始化加密密钥失败".to_string()))?;
        let key = LessSafeKey::new(unbound);
        let mut nonce_bytes = [0u8; NONCE_LEN];
        self.rng
            .fill(&mut nonce_bytes)
            .map_err(|_| DraftStorageError::Io("生成随机 nonce 失败".to_string()))?;
        let nonce = Nonce::assume_unique_for_key(nonce_bytes);
        let mut in_out = data.to_vec();
        key.seal_in_place_append_tag(
            nonce,
            Aad::from(account.identifier().as_bytes()),
            &mut in_out,
        )
        .map_err(|_| DraftStorageError::Io("加密草稿存档失败".to_string()))?;

        let mut payload = Vec::with_capacity(MAGIC_V1.len() + NONCE_LEN + in_out.len());
        payload.extend_from_slice(MAGIC_V1);
        payload.extend_from_slice(&nonce_bytes);
        payload.extend_from_slice(&in_out);
        self.inner.write(&payload, account)
    }
}

fn encode_hex_key(key: &[u8; KEY_LEN]) -> String {
    let mut out = String::with_capacity(KEY_LEN * 2);
    for byte in key {
        use std::fmt::Write as _;
        let _ = write!(&mut out, "{byte:02x}");
    }
    out
}

fn decode_hex_key(hex: &str) -> Option<[u8; KEY_LEN]> {
    let trimmed = hex.trim();
    if trimmed.len() != KEY_LEN * 2 {
        return None;
    }
    let mut out = [0u8; KEY_LEN];
    for (i, slot) in out.iter_mut().enumerate() {
        *slot = u8::from_str_radix(&trimmed[i * 2..i * 2 + 2], 16).ok()?;
    }
    Some(out)
}

/// 把目录项刷到盘：`rename` 后不 fsync 目录，掉电可能回退到旧文件名；
/// 这里只做持久性加固，失败不影响本次写入的成功语义，只记告警。
#[cfg(unix)]
fn sync_dir(path: &Path) {
    match std::fs::File::open(path) {
        Ok(dir) => {
            if let Err(error) = dir.sync_all() {
                tracing::warn!(%error, "草稿目录 fsync 失败");
            }
        }
        Err(error) => tracing::warn!(%error, "打开草稿目录以 fsync 失败"),
    }
}

#[cfg(not(unix))]
fn sync_dir(_path: &Path) {}

#[cfg(unix)]
fn restrict_dir_permissions(path: &Path) {
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700));
}

#[cfg(not(unix))]
fn restrict_dir_permissions(_path: &Path) {}

#[cfg(unix)]
fn write_private_file(path: &Path, data: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    file.write_all(data)?;
    file.sync_all()?;
    Ok(())
}

#[cfg(not(unix))]
fn write_private_file(path: &Path, data: &[u8]) -> std::io::Result<()> {
    std::fs::write(path, data)
}

fn default_data_root() -> PathBuf {
    let base = std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| {
            std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local").join("share"))
        })
        .unwrap_or_else(std::env::temp_dir);
    base.join("top.xlaw.fachuan").join("drafts")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn temp_root(tag: &str) -> PathBuf {
        std::env::temp_dir().join(format!("fachuan-draft-test-{tag}-{}", uuid::Uuid::new_v4()))
    }

    struct MemoryKeys {
        map: Mutex<HashMap<String, [u8; KEY_LEN]>>,
    }

    impl MemoryKeys {
        fn new() -> Arc<Self> {
            Arc::new(Self {
                map: Mutex::new(HashMap::new()),
            })
        }
    }

    impl DraftKeyProvider for MemoryKeys {
        fn load_key(
            &self,
            account: &AccountNamespace,
        ) -> Result<Option<[u8; KEY_LEN]>, DraftStorageError> {
            Ok(self.map.lock().unwrap().get(account.identifier()).copied())
        }
        fn save_key(
            &self,
            account: &AccountNamespace,
            key: &[u8; KEY_LEN],
        ) -> Result<(), DraftStorageError> {
            self.map
                .lock()
                .unwrap()
                .insert(account.identifier().to_string(), *key);
            Ok(())
        }
    }

    /// 总是返回指定类型错误的密钥 provider，用于验证错误分类不被退化成字符串。
    struct FailingKeys {
        error: DraftStorageError,
    }

    impl FailingKeys {
        fn new(error: DraftStorageError) -> Arc<Self> {
            Arc::new(Self { error })
        }
    }

    impl DraftKeyProvider for FailingKeys {
        fn load_key(
            &self,
            _account: &AccountNamespace,
        ) -> Result<Option<[u8; KEY_LEN]>, DraftStorageError> {
            Err(self.error.clone())
        }
        fn save_key(
            &self,
            _account: &AccountNamespace,
            _key: &[u8; KEY_LEN],
        ) -> Result<(), DraftStorageError> {
            Err(self.error.clone())
        }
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

        let other_tenant =
            AccountNamespace::new("https://demo.example.test/api/v1", Some(7), Some("t-1"));
        assert_ne!(a.identifier(), other_tenant.identifier());

        let other_host = AccountNamespace::new("https://other.example.test/api/v1", Some(7), None);
        assert_ne!(a.identifier(), other_host.identifier());

        let other_prefix =
            AccountNamespace::new("https://demo.example.test/other/v1", Some(7), None);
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
    fn file_storage_round_trips_and_sets_private_permissions() {
        let root = temp_root("roundtrip");
        let storage = FileDraftStorage::with_root(root.clone());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(3), None);

        assert_eq!(
            storage.read(&account).expect("missing is not an error"),
            None
        );
        storage
            .write(br#"{"drafts":[]}"#, &account)
            .expect("write");
        assert_eq!(
            storage.read(&account).expect("read"),
            Some(br#"{"drafts":[]}"#.to_vec())
        );

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(storage.path_for(&account))
                .expect("metadata")
                .permissions()
                .mode()
                & 0o777;
            assert_eq!(mode, 0o600);
        }

        let leftovers: Vec<_> = std::fs::read_dir(&root)
            .expect("read dir")
            .filter_map(|entry| entry.ok())
            .filter(|entry| entry.file_name().to_string_lossy().contains(".tmp-"))
            .collect();
        assert!(leftovers.is_empty());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn encrypted_storage_seals_detects_tampering_and_migrates_legacy_json() {
        let root = temp_root("encrypted");
        let inner = FileDraftStorage::with_root(root.clone());
        let keys = MemoryKeys::new();
        let storage = EncryptedDraftStorage::new(inner.clone(), keys);
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(11), None);

        // Legacy plaintext JSON is readable.
        inner.write(br#"{"legacy":true}"#, &account).expect("legacy write");
        assert_eq!(
            storage.read(&account).expect("legacy read"),
            Some(br#"{"legacy":true}"#.to_vec())
        );

        // Next write encrypts with FCD1 header and never stores plaintext on disk.
        let secret = br#"{"text":"confidential-legal-draft"}"#;
        storage.write(secret, &account).expect("encrypted write");
        let on_disk = std::fs::read(inner.path_for(&account)).expect("read raw");
        assert!(on_disk.starts_with(MAGIC_V1));
        assert!(!String::from_utf8_lossy(&on_disk).contains("confidential-legal-draft"));
        assert_eq!(
            storage.read(&account).expect("decrypt"),
            Some(secret.to_vec())
        );

        // Tampering fails authentication and is classed as corruption (never downgrade).
        let mut tampered = on_disk;
        let last = tampered.len() - 1;
        tampered[last] ^= 0xff;
        inner.write(&tampered, &account).expect("write tampered");
        let tampered_error = storage.read(&account).expect_err("tampered archive must fail");
        assert!(matches!(tampered_error, DraftStorageError::Corrupt(_)));
        assert_eq!(tampered_error.to_string(), "草稿存档解密或校验失败");

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn encrypted_storage_reports_missing_key_when_archive_exists() {
        let root = temp_root("missing-key");
        let inner = FileDraftStorage::with_root(root.clone());
        let storage = EncryptedDraftStorage::new(inner.clone(), MemoryKeys::new());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(12), None);

        storage.write(br#"{"drafts":[]}"#, &account).expect("encrypted write");
        // 换一个空的内存密钥源：磁盘上已有加密存档但拿不到密钥。
        let keyless = EncryptedDraftStorage::new(inner.clone(), MemoryKeys::new());
        let error = keyless.read(&account).expect_err("missing key must fail");
        assert_eq!(error, DraftStorageError::KeyringMissingKey);
        assert_eq!(
            error.to_string(),
            "缺少草稿解密密钥（密钥环中无此账号密钥或已更换）"
        );

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn encrypted_storage_forwards_keyring_error_kind_on_read() {
        let root = temp_root("keyring-unavailable");
        let inner = FileDraftStorage::with_root(root.clone());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(13), None);
        // 先写一份加密存档，保证 read 会走到 load_key。
        EncryptedDraftStorage::new(inner.clone(), MemoryKeys::new())
            .write(br#"{"drafts":[]}"#, &account)
            .expect("encrypted write");

        let unavailable = EncryptedDraftStorage::new(
            inner.clone(),
            FailingKeys::new(DraftStorageError::KeyringUnavailable(
                "初始化系统密钥环失败：无默认密钥环".to_string(),
            )),
        );
        let error = unavailable.read(&account).expect_err("read must fail");
        assert!(matches!(error, DraftStorageError::KeyringUnavailable(_)));

        let locked = EncryptedDraftStorage::new(
            inner.clone(),
            FailingKeys::new(DraftStorageError::KeyringLocked(
                "系统密钥环已锁定或未授权：锁屏".to_string(),
            )),
        );
        let error = locked.read(&account).expect_err("read must fail");
        assert!(matches!(error, DraftStorageError::KeyringLocked(_)));

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn encrypted_storage_forwards_keyring_error_kind_on_write() {
        let root = temp_root("keyring-write");
        let inner = FileDraftStorage::with_root(root.clone());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(14), None);

        let unavailable = EncryptedDraftStorage::new(
            inner.clone(),
            FailingKeys::new(DraftStorageError::KeyringUnavailable(
                "保存草稿密钥失败：平台失败".to_string(),
            )),
        );
        let error = unavailable.write(b"{}", &account).expect_err("write must fail");
        assert!(matches!(error, DraftStorageError::KeyringUnavailable(_)));
        assert!(
            !inner.path_for(&account).exists(),
            "no plaintext archive may be written by this layer"
        );

        let locked = EncryptedDraftStorage::new(
            inner.clone(),
            FailingKeys::new(DraftStorageError::KeyringLocked(
                "系统密钥环已锁定或未授权：用户取消解锁".to_string(),
            )),
        );
        let error = locked.write(b"{}", &account).expect_err("write must fail");
        assert!(matches!(error, DraftStorageError::KeyringLocked(_)));
        assert!(!inner.path_for(&account).exists());

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn keyring_error_mapping_keeps_lock_and_corruption_apart_from_unavailable() {
        let locked = map_keyring_error(
            keyring::Error::NoStorageAccess("locked".into()),
            "读取草稿密钥失败",
        );
        assert!(matches!(locked, DraftStorageError::KeyringLocked(_)));

        // 瞬时平台失败同样落在不降级档，避免覆盖写明文。
        let platform = map_keyring_error(
            keyring::Error::PlatformFailure("dbus timeout".into()),
            "读取草稿密钥失败",
        );
        assert!(matches!(platform, DraftStorageError::KeyringLocked(_)));

        let corrupt = map_keyring_error(
            keyring::Error::BadStoreFormat("garbage".to_string()),
            "读取草稿密钥失败",
        );
        assert!(matches!(corrupt, DraftStorageError::Corrupt(_)));
        assert!(
            corrupt.to_string().starts_with("草稿密钥读取异常："),
            "unexpected message: {corrupt}"
        );

        let unavailable = map_keyring_error(
            keyring::Error::NoDefaultStore,
            "读取草稿密钥失败",
        );
        assert!(matches!(unavailable, DraftStorageError::KeyringUnavailable(_)));
        assert!(
            unavailable.to_string().starts_with("读取草稿密钥失败："),
            "unexpected message: {unavailable}"
        );

        // 后端不支持同样属于「本机没有可用密钥环」，允许降级（UX-108c）。
        let unsupported = map_keyring_error(
            keyring::Error::NotSupportedByStore("no secret service".to_string()),
            "读取草稿密钥失败",
        );
        assert!(matches!(
            unsupported,
            DraftStorageError::KeyringUnavailable(_)
        ));

        // 未显式列举的变体一律归不降级档，不得默认成「可降级写明文」（UX-108c）。
        let unknown = map_keyring_error(keyring::Error::NoEntry, "读取草稿密钥失败");
        assert!(matches!(unknown, DraftStorageError::KeyringLocked(_)));
        assert!(
            unknown.to_string().starts_with("系统密钥环异常："),
            "unexpected message: {unknown}"
        );
    }

    /// 探测三态归类：`NoEntry` 可用、`NoStorageAccess` 已锁定、其余不可用（UX-205）。
    /// `NoEntry` 不是失败（探测的条目本就不存在），因而不应打 WARN（UX-219）。
    /// 只验证纯归类逻辑，不调用 `probe_keyring_status`，避免单测依赖真实 D-Bus。
    #[test]
    fn keyring_status_probe_classifies_errors_without_touching_dbus() {
        assert_eq!(
            classify_probe_error(keyring::Error::NoEntry),
            KeyringStatus::Available
        );
        assert_eq!(
            classify_probe_error(keyring::Error::NoStorageAccess("locked".into())),
            KeyringStatus::Locked
        );
        assert_eq!(
            classify_probe_error(keyring::Error::NoDefaultStore),
            KeyringStatus::Unavailable
        );
        assert_eq!(
            classify_probe_error(keyring::Error::PlatformFailure("dbus timeout".into())),
            KeyringStatus::Unavailable
        );
        assert_eq!(
            classify_probe_error(keyring::Error::BadStoreFormat("garbage".to_string())),
            KeyringStatus::Unavailable
        );
        // 说明文案只给人话状态，不带条目名/路径/密钥。
        assert_eq!(
            keyring_status_hint(KeyringStatus::Locked),
            "系统密钥环已锁定或未授权"
        );
    }

    /// 日志脱敏只暴露错误类别名，不把 inner 文本拼进日志（UX-205c）。
    #[test]
    fn probe_error_kind_maps_variants() {
        assert_eq!(probe_error_kind(&keyring::Error::NoDefaultStore), "NoDefaultStore");
        assert_eq!(
            probe_error_kind(&keyring::Error::PlatformFailure("dbus timeout".into())),
            "PlatformFailure"
        );
        assert_eq!(
            probe_error_kind(&keyring::Error::NoStorageAccess("locked".into())),
            "NoStorageAccess"
        );
    }

    #[test]
    fn temporary_account_never_touches_disk() {
        let root = temp_root("temporary");
        let storage = FileDraftStorage::with_root(root.clone());
        let account = AccountNamespace::temporary();
        assert_eq!(storage.read(&account).expect("read"), None);
        let error = storage.write(b"{}", &account).expect_err("temporary write");
        assert_eq!(error, DraftStorageError::TemporaryAccount);
        assert_eq!(error.to_string(), "临时账号不写入磁盘");
        assert!(!root.exists());
    }
}
