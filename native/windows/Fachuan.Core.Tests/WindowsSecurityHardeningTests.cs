using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// C-09 / C-10: draft archive encryption (incl. corrupt backups), legacy plaintext migration,
/// disposable WebView2 profile policy, and Debug-only developer gates.
/// </summary>
public sealed class DraftStorageEncryptionTests : IDisposable
{
    private readonly string _dir = Path.Combine(Path.GetTempPath(), "fc-draft-enc-" + Guid.NewGuid().ToString("N"));

    public DraftStorageEncryptionTests() => Directory.CreateDirectory(_dir);

    public void Dispose()
    {
        try { Directory.Delete(_dir, recursive: true); } catch (Exception) { }
    }

    /// <summary>Authenticated fake protector for cross-platform tests: magic + random IV + AES-CBC.
    /// Models DPAPI semantics: bytes not produced by Protect() raise CryptographicException, and
    /// protecting twice never cancels out (so backups of ciphertext stay ciphertext).</summary>
    private sealed class FakeProtector : IDraftProtector
    {
        private static readonly byte[] Magic = { 0xD0, 0x50, 0x41, 0x50, 0x49, 0x01 };
        private static readonly byte[] Key = { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16 };
        private static readonly byte[] Iv = { 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1 };
        public int ProtectCalls { get; private set; }
        public int UnprotectCalls { get; private set; }

        public byte[] Protect(byte[] plaintext)
        {
            ProtectCalls++;
            using var aes = System.Security.Cryptography.Aes.Create();
            aes.Key = Key;
            aes.IV = Iv;
            var cipher = aes.CreateEncryptor().TransformFinalBlock(plaintext, 0, plaintext.Length);
            var outBytes = new byte[Magic.Length + cipher.Length];
            Array.Copy(Magic, outBytes, Magic.Length);
            Array.Copy(cipher, 0, outBytes, Magic.Length, cipher.Length);
            return outBytes;
        }

        public byte[] Unprotect(byte[] payload)
        {
            UnprotectCalls++;
            if (payload.Length < Magic.Length + 4 || !payload.AsSpan(0, Magic.Length).SequenceEqual(Magic))
            {
                throw new System.Security.Cryptography.CryptographicException("protected blob expected");
            }
            try
            {
                using var aes = System.Security.Cryptography.Aes.Create();
                aes.Key = Key;
                aes.IV = Iv;
                var len = payload.Length - Magic.Length;
                return aes.CreateDecryptor().TransformFinalBlock(payload, Magic.Length, len);
            }
            catch (Exception ex) when (ex is ArgumentException or System.Security.Cryptography.CryptographicException)
            {
                throw new System.Security.Cryptography.CryptographicException("bad padded/corrupt ciphertext", ex);
            }
        }
    }

    private static string RawUtf8(string path) => Encoding.UTF8.GetString(File.ReadAllBytes(path));

    [Fact]
    public void Drafts_OnDiskCiphertext_ContainsNoPlaintext_AndRoundTrips()
    {
        var path = Path.Combine(_dir, "drafts.json");
        var protector = new FakeProtector();
        var storage = new DraftStorage(path, protector);
        const string secret = "虚构机密草稿：甲方应付尾款 123 万元";
        storage.Set("s-1", secret);
        storage.Set(null, "新会话草稿");

        var raw = RawUtf8(path);
        Assert.DoesNotContain(secret, raw);
        Assert.DoesNotContain("s-1", raw);
        Assert.DoesNotContain("{\"", raw);
        Assert.False(raw.StartsWith('{'));

        var reopened = new DraftStorage(path, protector);
        Assert.Equal(secret, reopened.Get("s-1"));
        Assert.Equal("新会话草稿", reopened.Get(null));
        Assert.True(protector.UnprotectCalls > 0);
    }

    [Fact]
    public void DefaultProtector_IsDpapiOnWindows_PassthroughElsewhere()
    {
        var protector = DraftStorage.DefaultProtectorForTests();
        if (OperatingSystem.IsWindows())
        {
            Assert.IsType<DpapiDraftProtector>(protector);
            var payload = protector.Protect(Encoding.UTF8.GetBytes("虚构草稿"));
            Assert.NotEqual("虚构草稿", Encoding.UTF8.GetString(payload));
            Assert.Equal("虚构草稿", Encoding.UTF8.GetString(protector.Unprotect(payload)));
            // CurrentUser scope + default entropy: tampering with ciphertext must fail to decrypt.
            payload[^1] ^= 0xFF;
            Assert.ThrowsAny<System.Security.Cryptography.CryptographicException>(() => protector.Unprotect(payload));
        }
        else
        {
            Assert.IsType<PassthroughDraftProtector>(protector);
            Assert.Throws<PlatformNotSupportedException>(() => new DpapiDraftProtector().Protect(new byte[] { 1 }));
        }
    }

    [Fact]
    public void CorruptArchiveBackup_IsAlsoEncrypted_NotPlaintext()
    {
        var path = Path.Combine(_dir, "drafts.json");
        var protector = new FakeProtector();
        // Valid ciphertext whose decrypted JSON is corrupt -> corrupt-backup path.
        var corruptJson = Encoding.UTF8.GetBytes("{not valid json \"secret-token-xyz\"");
        File.WriteAllBytes(path, protector.Protect(corruptJson));
        var storage = new DraftStorage(path, protector);
        Assert.Equal("", storage.Get("s-1"));

        var backup = Assert.Single(Directory.GetFiles(_dir, "drafts.json.corrupt-*"));
        var rawBackup = RawUtf8(backup);
        Assert.DoesNotContain("secret-token-xyz", rawBackup);
        Assert.DoesNotContain("{not valid json", rawBackup);
        // Already-sealed archive is copied verbatim (still ciphertext): one unprotect returns the
        // corrupt JSON. The backup never downgrades to plaintext.
        var sealedBackup = File.ReadAllBytes(backup);
        Assert.Equal(corruptJson, protector.Unprotect(sealedBackup));
    }

    [Fact]
    public void LegacyPlaintextArchive_IsMigratedToCiphertextInPlace_AndReadable()
    {
        var path = Path.Combine(_dir, "drafts.json");
        const string legacy = "{\"s-1\":\"旧版明文草稿\",\"__new__\":\"未发草稿\"}";
        File.WriteAllText(path, legacy);

        var protector = new FakeProtector();
        var storage = new DraftStorage(path, protector);
        Assert.Equal("旧版明文草稿", storage.Get("s-1"));
        Assert.Equal("未发草稿", storage.Get(null));

        // After load the legacy plaintext must be gone from disk (rewritten encrypted).
        var raw = RawUtf8(path);
        Assert.DoesNotContain("旧版明文草稿", raw);
        Assert.DoesNotContain("__new__", raw);
        Assert.False(raw.StartsWith('{'));
        // And a fresh instance decrypts it normally.
        var reopened = new DraftStorage(path, protector);
        Assert.Equal("旧版明文草稿", reopened.Get("s-1"));
        Assert.Equal("未发草稿", reopened.Get(null));
    }

    [Fact]
    public void UnrecognisedUndecryptableArchive_IsBackedUpEncrypted_ThenReplaced()
    {
        var path = Path.Combine(_dir, "drafts.json");
        // Opaque bytes that neither decrypt (CryptographicException) nor parse as legacy JSON.
        File.WriteAllBytes(path, new byte[] { 0x00, 0xFF, 0x10, 0x20, 0x30 });

        var protector = new FakeProtector();
        var storage = new DraftStorage(path, protector);
        Assert.Equal("", storage.Get("anything"));

        var backup = Assert.Single(Directory.GetFiles(_dir, "drafts.json.corrupt-*"));
        var original = new byte[] { 0x00, 0xFF, 0x10, 0x20, 0x30 };
        Assert.NotEqual(original, File.ReadAllBytes(backup));
        Assert.Equal(original, protector.Unprotect(File.ReadAllBytes(backup)));

        storage.Set("s-2", "新草稿");
        Assert.Equal("新草稿", new DraftStorage(path, protector).Get("s-2"));
    }
}

public sealed class WebViewProfilePolicyTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "fc-wvpolicy-" + Guid.NewGuid().ToString("N"));

    public WebViewProfilePolicyTests() => Directory.CreateDirectory(_root);

    public void Dispose()
    {
        try { Directory.Delete(_root, recursive: true); } catch (Exception) { }
    }

    [Fact]
    public void EphemeralRoot_IsNamespacedByDataDirectoryHash()
    {
        var a = WebViewProfilePolicy.EphemeralRoot(_root, Path.Combine(_root, "data-a"));
        var b = WebViewProfilePolicy.EphemeralRoot(_root, Path.Combine(_root, "data-b"));
        Assert.NotEqual(a, b);
        Assert.StartsWith(Path.Combine(_root, WebViewProfilePolicy.EphemeralFolderName), a);
        Assert.Equal(a, WebViewProfilePolicy.EphemeralRoot(_root, Path.Combine(_root, "data-a")));
    }

    [Fact]
    public void NewRunDirectory_HasRunPrefix_AndIsNotUnderAppData()
    {
        var root = WebViewProfilePolicy.EphemeralRoot(_root, Path.Combine(_root, "data"));
        var run = WebViewProfilePolicy.NewRunDirectory(root);
        Assert.True(WebViewProfilePolicy.IsRunDirectoryName(Path.GetFileName(run)));
        Assert.StartsWith(root, run);
        Assert.NotEqual(WebViewProfilePolicy.LegacyUserDataDirectory(Path.Combine(_root, "data")), run);
        Assert.False(WebViewProfilePolicy.IsRunDirectoryName("shared"));
    }

    [Fact]
    public void CleanupStaleRuns_RemovesOldRuns_KeepsCurrent_AndUnrelatedDirs()
    {
        var root = WebViewProfilePolicy.EphemeralRoot(_root, Path.Combine(_root, "data"));
        var keep = WebViewProfilePolicy.NewRunDirectory(root);
        var stale = WebViewProfilePolicy.NewRunDirectory(root);
        Directory.CreateDirectory(keep);
        Directory.CreateDirectory(stale);
        var other = Path.Combine(root, "other");
        Directory.CreateDirectory(other);
        File.WriteAllText(Path.Combine(stale, "Cookies"), "x");

        WebViewProfilePolicy.CleanupStaleRuns(root, keep);

        Assert.True(Directory.Exists(keep));
        Assert.False(Directory.Exists(stale));
        Assert.True(Directory.Exists(other));
    }

    [Fact]
    public void PurgeLegacyUserData_DeletesOldPersistentProfile()
    {
        var legacy = WebViewProfilePolicy.LegacyUserDataDirectory(Path.Combine(_root, "data"));
        Directory.CreateDirectory(Path.Combine(legacy, "Default"));
        File.WriteAllText(Path.Combine(legacy, "Default", "Cookies"), "token-bearing cookie jar");
        Assert.True(Directory.Exists(legacy));

        WebViewProfilePolicy.PurgeLegacyUserData(legacy);
        Assert.False(Directory.Exists(legacy));
    }
}

public sealed class DebugBuildGateTests
{
    [Fact]
    public void DevLogin_OnlyHonoredInDebugBuilds()
    {
        Assert.Equal("u:p", DebugBuildGate.DevLogin("u:p", isDebugBuild: true));
        Assert.Null(DebugBuildGate.DevLogin("u:p", isDebugBuild: false));
        Assert.Null(DebugBuildGate.DevLogin(null, isDebugBuild: true));
        Assert.Null(DebugBuildGate.DevLogin("", isDebugBuild: true));
    }

    [Fact]
    public void TryParseDevLogin_RequiresDebugAndValidUserColonPassword()
    {
        Assert.True(DebugBuildGate.TryParseDevLogin("u:pw", isDebugBuild: true, out var u, out var p));
        Assert.Equal("u", u);
        Assert.Equal("pw", p);
        Assert.True(DebugBuildGate.TryParseDevLogin("u:pa:ss", isDebugBuild: true, out var u2, out var p2));
        Assert.Equal("u", u2);
        Assert.Equal("pa:ss", p2);
        Assert.False(DebugBuildGate.TryParseDevLogin("u:pw", isDebugBuild: false, out _, out _));
        Assert.False(DebugBuildGate.TryParseDevLogin(":pw", isDebugBuild: true, out _, out _));
        Assert.False(DebugBuildGate.TryParseDevLogin("nocolon", isDebugBuild: true, out _, out _));
        Assert.False(DebugBuildGate.TryParseDevLogin(null, isDebugBuild: true, out _, out _));
    }

    [Fact]
    public void DiagnosticsAndDevTools_AreOffInRelease()
    {
        Assert.True(DebugBuildGate.DiagnosticsEnabled("1", isDebugBuild: true));
        Assert.False(DebugBuildGate.DiagnosticsEnabled("1", isDebugBuild: false));
        Assert.False(DebugBuildGate.DiagnosticsEnabled("0", isDebugBuild: true));
        Assert.False(DebugBuildGate.DiagnosticsEnabled(null, isDebugBuild: true));

        Assert.True(DebugBuildGate.DevToolsEnabled(isDebugBuild: true, debuggerAttached: true));
        Assert.False(DebugBuildGate.DevToolsEnabled(isDebugBuild: true, debuggerAttached: false));
        Assert.False(DebugBuildGate.DevToolsEnabled(isDebugBuild: false, debuggerAttached: true));
        Assert.False(DebugBuildGate.DevToolsEnabled(isDebugBuild: false, debuggerAttached: false));
    }
}
