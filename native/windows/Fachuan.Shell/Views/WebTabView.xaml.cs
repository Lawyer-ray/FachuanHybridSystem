using System.Text.Json;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.Web.WebView2.Core;
using Windows.System;

namespace Fachuan.Shell.Views;

/// <summary>
/// Isolated WebView2 host for the Web tab.
/// - Subscribes to <see cref="AuthManager.TokenChanged"/> to push rotated tokens to cookies.
/// - Clears cookies and localStorage completely on logout / account switch.
/// - Sanitizes refresh callback IDs to prevent script injection.
/// </summary>
public sealed partial class WebTabView : UserControl
{
    private readonly SemaphoreSlim _initGate = new(1, 1);
    private readonly SemaphoreSlim _messageGate = new(1, 1);
    private AuthManager? _auth;
    private string _apiBaseUrl = "";
    private string _webUrl = "";
    private bool _ready;
    private bool _eventsAttached;
    private bool _needsNavigate;
    private bool _autoReloadedAfterCrash;
    private string? _bootstrapScriptId;
    private string? _pendingUrl;
    private CoreWebView2Environment? _environment;
    private CancellationTokenSource? _webRefreshCts;
    private bool _needsClearCookiesOnInit;
    private bool _isActive;

    public event Action? LogoutFromWebRequested;

    public WebTabView()
    {
        InitializeComponent();
    }

    public void Configure(AuthManager auth, string apiBaseUrl, string webUrl)
    {
        if (_auth != null) _auth.TokenChanged -= OnNativeTokenChanged;
        _auth = auth;
        _auth.TokenChanged += OnNativeTokenChanged;
        var apiChanged = _apiBaseUrl != apiBaseUrl;
        _apiBaseUrl = apiBaseUrl;
        _webUrl = webUrl;

        if (_ready && apiChanged)
        {
            AppLogger.RunSafe(ReinstallBootstrapAndNavigateAsync, "web");
        }
    }

    public void Activate()
    {
        SetActive(true);
        AppLogger.RunSafe(EnsureInitializedAsync, "web");
    }

    /// <summary>
    /// Lowers the WebView2 memory target while the Web tab is hidden and restores it on return.
    /// Never combined with TrySuspendAsync (the two are mutually exclusive).
    /// </summary>
    public void SetActive(bool active)
    {
        _isActive = active;
        if (!_ready || WebView.CoreWebView2 is not { } core) return;
        try
        {
            core.MemoryUsageTargetLevel = active
                ? CoreWebView2MemoryUsageTargetLevel.Normal
                : CoreWebView2MemoryUsageTargetLevel.Low;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"MemoryUsageTargetLevel failed: {ex.GetType().Name}");
        }
    }

    public void Reload()
    {
        if (_ready && WebView.CoreWebView2 != null)
        {
            var source = WebView.CoreWebView2.Source;
            if (_needsNavigate || string.IsNullOrEmpty(source) || source == "about:blank")
            {
                _needsNavigate = true;
                AppLogger.RunSafe(NavigateHomeIfNeededAsync, "web");
                return;
            }
            WebView.CoreWebView2.Reload();
        }
        else
        {
            AppLogger.RunSafe(EnsureInitializedAsync, "web");
        }
    }

    /// <summary>Clear cookies and localStorage so switching accounts never leaks the prior lawyer's session.</summary>
    public async Task ClearSessionAsync()
    {
        // Cancel any in-flight bridge refresh so it cannot resolve after logout / land stale tokens.
        try { _webRefreshCts?.Cancel(); } catch (ObjectDisposedException) { }
        // Mark first: even if the script/cookie calls throw, the next login must navigate home.
        _needsNavigate = true;
        try
        {
            if (WebView.CoreWebView2 == null)
            {
                // Core is gone after a browser-process crash; clear stored cookies before the next init.
                _needsClearCookiesOnInit = true;
                return;
            }
            WebView.CoreWebView2.CookieManager.DeleteAllCookies();
            await WebView.CoreWebView2.ExecuteScriptAsync(
                "try { localStorage.removeItem('access_token'); localStorage.removeItem('refresh_token'); } catch (e) {}");
            WebView.CoreWebView2.Navigate("about:blank");
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"ClearSession failed: {ex.GetType().Name}");
        }
    }

    /// <summary>Release the WebView2 controller when the owning window is closing.</summary>
    public void Close()
    {
        try { _webRefreshCts?.Cancel(); } catch (ObjectDisposedException) { }
        try { WebView.Close(); } catch (Exception) { }
    }

    public void DetachAuth()
    {
        if (_auth != null)
        {
            _auth.TokenChanged -= OnNativeTokenChanged;
            _auth = null;
        }
    }

    private void OnNativeTokenChanged(TokenPair? pair)
    {
        DispatcherQueue?.TryEnqueue(() =>
        {
            if (pair == null)
            {
                AppLogger.RunSafe(ClearSessionAsync, "web");
            }
            else if (_ready)
            {
                AppLogger.RunSafe(PushTokensAsync, "web");
            }
        });
    }

    private async Task EnsureInitializedAsync()
    {
        if (_ready)
        {
            await PushTokensAsync();
            await NavigateHomeIfNeededAsync();
            return;
        }
        await _initGate.WaitAsync();
        try
        {
            if (_ready)
            {
                await PushTokensAsync();
                await NavigateHomeIfNeededAsync();
                return;
            }
            WebErrorPanel.Visibility = Visibility.Collapsed;
            string runtimeVersion;
            try
            {
                runtimeVersion = CoreWebView2Environment.GetAvailableBrowserVersionString();
            }
            catch (Exception ex)
            {
                // The WinRT projection has no WebView2RuntimeNotFoundException type; missing runtime
                // surfaces as an HRESULT (ERROR_FILE_NOT_FOUND / REGDB_E_CLASSNOTREG).
                if (ex.HResult == unchecked((int)0x80070002) || ex.HResult == unchecked((int)0x80040154))
                {
                    ShowError("未检测到 WebView2 Runtime，请安装 Microsoft Edge WebView2 Runtime 后重试。");
                    return;
                }
                runtimeVersion = "";
            }

            var userDataDir = Path.Combine(AppLogger.AppDataDirectory, "webview2");
            Directory.CreateDirectory(userDataDir);
            // Reuse one Environment across retries: EnsureCoreWebView2Async rejects a different
            // Environment instance once the control is initialized, and WebView2.Close() would make
            // the control permanently unusable (RO_E_CLOSED). After BrowserProcessExited the control
            // nulls CoreWebView2 itself and re-creates with the same Environment.
            if (_environment == null)
            {
                _environment = await CoreWebView2Environment.CreateWithOptionsAsync(null, userDataDir, null);
                // Running WebView2 keeps its loaded runtime; just note that a restart would pick it up.
                _environment.NewBrowserVersionAvailable += (_, _) =>
                    AppLogger.Info("web", "WebView2 runtime updated; restart app to apply");
            }
            if (WebView.CoreWebView2 == null)
            {
                await WebView.EnsureCoreWebView2Async(_environment);
            }

            var core = WebView.CoreWebView2;
            if (core == null)
            {
                ShowError("WebView2 初始化失败：请确认 WebView2 Runtime 可用后重试。");
                return;
            }
            if (_needsClearCookiesOnInit)
            {
                // The previous core died (browser process exit) after logout requested a cookie wipe.
                try
                {
                    core.CookieManager.DeleteAllCookies();
                    await core.ExecuteScriptAsync(
                        "try { localStorage.removeItem('access_token'); localStorage.removeItem('refresh_token'); } catch (e) {}");
                    _needsClearCookiesOnInit = false;
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("web", $"Deferred cookie clear failed: {ex.GetType().Name}");
                }
            }
            core.Settings.IsStatusBarEnabled = false;
            if (!_eventsAttached)
            {
                core.WebMessageReceived += OnWebMessageReceived;
                core.NewWindowRequested += OnNewWindowRequested;
                core.NavigationStarting += OnNavigationStarting;
                core.NavigationCompleted += OnNavigationCompleted;
                core.ProcessFailed += OnProcessFailed;
                _eventsAttached = true;
            }

            // Re-registering after a partial failure would leave two copies of the bootstrap script.
            if (!string.IsNullOrEmpty(_bootstrapScriptId))
            {
                try { core.RemoveScriptToExecuteOnDocumentCreated(_bootstrapScriptId); }
                catch (Exception) { }
                _bootstrapScriptId = null;
            }
            _bootstrapScriptId = await core.AddScriptToExecuteOnDocumentCreatedAsync(WebBridge.BootstrapScript(_apiBaseUrl));
            await PushTokensAsync();
            _ready = true;
            string actualRuntime;
            string sdkBuild;
            try
            {
                actualRuntime = core.Environment.BrowserVersionString;
                sdkBuild = new CoreWebView2EnvironmentOptions().TargetCompatibleBrowserVersion;
            }
            catch (Exception)
            {
                actualRuntime = runtimeVersion;
                sdkBuild = "";
            }
            AppLogger.Info("web", $"WebView2 ready (runtime {actualRuntime}; probe {runtimeVersion}; sdk {sdkBuild})");
            AppLogger.Checkpoint("webview_ready", Fachuan.Shell.Program.ElapsedMs, $"runtime={actualRuntime}");
            SetActive(_isActive);
            var initialUrl = _pendingUrl ?? _webUrl;
            _pendingUrl = null;
            _needsNavigate = false;
            await NavigateAsync(initialUrl);
        }
        catch (Exception ex)
        {
            _ready = false;
            // Do NOT clear _eventsAttached: events subscribed on an existing CoreWebView2 stay
            // valid, and clearing the flag would double-subscribe on the next retry.
            AppLogger.Error("web", $"WebView2 init failed (0x{ex.HResult:X8})", ex);
            ShowError($"WebView2 初始化失败：{ex.Message}");
        }
        finally
        {
            _initGate.Release();
        }
    }

    /// <summary>
    /// After logout / token loss the page sits on about:blank; once tokens exist again
    /// (re-login or same-session refresh) navigate back to the configured web origin.
    /// </summary>
    private async Task NavigateHomeIfNeededAsync()
    {
        if (!_needsNavigate || _auth == null || !_ready || WebView.CoreWebView2 == null) return;
        var tokens = await _auth.CurrentTokensAsync();
        if (tokens == null) return;
        _needsNavigate = false;
        await NavigateAsync(_webUrl);
    }

    private async Task ReloadAfterCrashAsync()
    {
        if (_ready && WebView.CoreWebView2 != null)
        {
            var source = WebView.CoreWebView2.Source;
            if (!_needsNavigate && !string.IsNullOrEmpty(source) && source != "about:blank")
            {
                // Reload the current route instead of dropping the user back to the web home page.
                try { WebView.CoreWebView2.Reload(); } catch (Exception) { }
                return;
            }
            await NavigateHomeIfNeededAsync();
            if (_needsNavigate)
            {
                // No tokens yet: keep _needsNavigate so the next login/Activate navigates home.
                var source = WebView.CoreWebView2.Source;
                if (!string.IsNullOrEmpty(source) && source != "about:blank")
                {
                    try { WebView.CoreWebView2.Reload(); } catch (Exception) { }
                }
            }
            return;
        }
        await EnsureInitializedAsync();
    }

    private async Task ReinstallBootstrapAndNavigateAsync()
    {
        if (WebView.CoreWebView2 == null) return;
        if (!string.IsNullOrEmpty(_bootstrapScriptId))
        {
            WebView.CoreWebView2.RemoveScriptToExecuteOnDocumentCreated(_bootstrapScriptId);
        }
        _bootstrapScriptId = await WebView.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(WebBridge.BootstrapScript(_apiBaseUrl));
        var tokens = _auth != null ? await _auth.CurrentTokensAsync() : null;
        if (tokens == null)
        {
            // Not logged in yet (server switched then logging in): let the post-login Activate navigate.
            _needsNavigate = true;
            return;
        }
        await PushTokensAsync();
        _needsNavigate = false;
        WebView.CoreWebView2.Navigate(_webUrl);
    }

    private async Task PushTokensAsync()
    {
        if (WebView.CoreWebView2 == null || _auth == null) return;
        var tokens = await _auth.CurrentTokensAsync();
        if (tokens == null) return;
        if (!Uri.TryCreate(_webUrl, UriKind.Absolute, out var webUri)) return;

        var cookieManager = WebView.CoreWebView2.CookieManager;
        var domain = webUri.Host;
        var access = cookieManager.CreateCookie(WebBridge.AccessCookieName, tokens.Access, domain, "/");
        var refresh = cookieManager.CreateCookie(WebBridge.RefreshCookieName, tokens.Refresh, domain, "/");
        if (webUri.Scheme == "https")
        {
            access.IsSecure = true;
            refresh.IsSecure = true;
        }
        cookieManager.AddOrUpdateCookie(access);
        cookieManager.AddOrUpdateCookie(refresh);
    }

    private async Task NavigateAsync(string url)
    {
        if (!_ready || WebView.CoreWebView2 == null)
        {
            _pendingUrl = url;
            return;
        }
        await PushTokensAsync();
        WebView.CoreWebView2.Navigate(url);
    }

    private void OnNavigationStarting(CoreWebView2 sender, CoreWebView2NavigationStartingEventArgs args)
    {
        if (args.Uri == "about:blank") return;
        if (!IsAllowedWebUrl(args.Uri))
        {
            args.Cancel = true;
            LaunchExternal(args.Uri);
        }
    }

    private bool IsAllowedWebUrl(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return false;
        if (uri.Scheme != "http" && uri.Scheme != "https") return false;
        if (!Uri.TryCreate(_webUrl, UriKind.Absolute, out var web)) return false;
        if (SameOrigin(uri, web)) return true;
        var isLoopback = web.Host is "127.0.0.1" or "localhost" or "::1";
        return isLoopback && uri.Port == web.Port && uri.Scheme == web.Scheme && uri.Host is "127.0.0.1" or "localhost";
    }

    private static bool SameOrigin(Uri a, Uri b) =>
        a.Scheme == b.Scheme && a.Host == b.Host && a.Port == b.Port;

    private void OnNavigationCompleted(CoreWebView2 sender, CoreWebView2NavigationCompletedEventArgs args)
    {
        if (args.IsSuccess)
        {
            _autoReloadedAfterCrash = false;
            WebErrorPanel.Visibility = Visibility.Collapsed;
            return;
        }
        if (args.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled) return;
        AppLogger.Warn("web", $"Navigation failed: {args.WebErrorStatus}");
        ShowError($"页面加载失败（{args.WebErrorStatus}）。请检查网络或后端服务后重试。");
    }

    private void OnProcessFailed(CoreWebView2 sender, CoreWebView2ProcessFailedEventArgs args)
    {
        var kind = args.ProcessFailedKind;
        AppLogger.Warn("web", $"WebView2 process failed: kind={kind} reason={args.Reason} exit={args.ExitCode}");
        // Read the event args now, while the callback is active (don't touch them after returning).
        var appFrame = kind != CoreWebView2ProcessFailedKind.FrameRenderProcessExited || FailedFrameIsAppOrigin(args);
        DispatcherQueue?.TryEnqueue(() =>
        {
            switch (kind)
            {
                case CoreWebView2ProcessFailedKind.RenderProcessExited:
                case CoreWebView2ProcessFailedKind.FrameRenderProcessExited:
                    if (!appFrame)
                    {
                        break; // third-party iframe crash: don't reload the whole page
                    }
                    if (_autoReloadedAfterCrash)
                    {
                        ShowError("Web 内容进程反复异常退出，请点击重试。");
                        break;
                    }
                    _autoReloadedAfterCrash = true;
                    AppLogger.RunSafe(ReloadAfterCrashAsync, "web");
                    break;
                case CoreWebView2ProcessFailedKind.RenderProcessUnresponsive:
                    ShowError("Web 页面无响应，请点击重试。");
                    break;
                case CoreWebView2ProcessFailedKind.BrowserProcessExited:
                    _ready = false;
                    _eventsAttached = false;
                    ShowError("Web 浏览器进程异常退出，请点击重试。");
                    break;
            }
        });
    }

    private bool FailedFrameIsAppOrigin(CoreWebView2ProcessFailedEventArgs args)
    {
        try
        {
            foreach (var frame in args.FrameInfosForFailedProcess)
            {
                if (IsAllowedWebUrl(frame.Source)) return true;
            }
            return false;
        }
        catch (Exception)
        {
            return false;
        }
    }

    private void ShowError(string message)
    {
        WebErrorLabel.Text = message;
        WebErrorPanel.Visibility = Visibility.Visible;
    }

    private void OnNewWindowRequested(CoreWebView2 sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        args.Handled = true;
        if (IsAllowedWebUrl(args.Uri))
        {
            sender.Navigate(args.Uri);
        }
        else
        {
            LaunchExternal(args.Uri);
        }
    }

    private static void LaunchExternal(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return;
        if (uri.Scheme is not ("http" or "https")) return;
        try { _ = Launcher.LaunchUriAsync(uri); } catch (Exception) { }
    }

    private void OnWebMessageReceived(CoreWebView2 sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        string source;
        string raw;
        try
        {
            source = args.Source;
            raw = args.WebMessageAsJson;
        }
        catch (Exception)
        {
            return;
        }
        // Only the allowed web origin (or loopback dev origin) may drive the auth bridge.
        if (!IsAllowedWebUrl(source))
        {
            AppLogger.Warn("web", "Ignored web message from untrusted origin");
            return;
        }
        AppLogger.RunSafe(() => HandleWebMessageSerializedAsync(raw), "web");
    }

    /// <summary>Process bridge messages in arrival order (WebView2 guarantees order per page).</summary>
    private async Task HandleWebMessageSerializedAsync(string rawJson)
    {
        // Logout cancels any in-flight refresh first (so it doesn't wait out a 60s timeout), then
        // all auth messages (refresh / tokenUpdate / logout) stay serialized on the gate.
        if (GetMessageType(rawJson) == "logout")
        {
            try { _webRefreshCts?.Cancel(); } catch (ObjectDisposedException) { }
        }
        await _messageGate.WaitAsync();
        try
        {
            await HandleWebMessageAsync(rawJson);
        }
        finally
        {
            _messageGate.Release();
        }
    }

    private static string? GetMessageType(string rawJson)
    {
        try
        {
            using var doc = JsonDocument.Parse(rawJson);
            var root = doc.RootElement;
            return root.ValueKind == JsonValueKind.Object
                && root.TryGetProperty("type", out var t)
                && t.ValueKind == JsonValueKind.String
                ? t.GetString()
                : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    private async Task HandleWebMessageAsync(string rawJson)
    {
        JsonDocument doc;
        try { doc = JsonDocument.Parse(rawJson); }
        catch (JsonException) { return; }

        using (doc)
        {
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return;
            var type = root.TryGetProperty("type", out var t) && t.ValueKind == JsonValueKind.String ? t.GetString() : null;

            if (type == "refresh")
            {
                // Always answer the JS promise (payload or null) so the frontend never hangs.
                var idLiteral = TryGetRefreshIdLiteral(root);
                if (idLiteral == null) return;
                string? payload = null;
                var auth = _auth;
                using var cts = new CancellationTokenSource();
                _webRefreshCts = cts;
                try
                {
                    if (auth != null)
                    {
                        var pair = await auth.RefreshTokensAsync(cts.Token);
                        payload = JsonSerializer.Serialize(new { access = pair.Access, refresh = pair.Refresh });
                        if (ReferenceEquals(_auth, auth)) await PushTokensAsync();
                    }
                }
                catch (OperationCanceledException)
                {
                    payload = null;
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("web", $"Refresh bridge failed: {ex.GetType().Name}");
                    payload = null;
                }
                finally
                {
                    if (ReferenceEquals(_webRefreshCts, cts)) _webRefreshCts = null;
                }
                await ResolveRefreshAsync(idLiteral, payload);
                return;
            }

            if (_auth == null) return;
            switch (type)
            {
                case "tokenUpdate":
                {
                    var access = root.TryGetProperty("access", out var a) && a.ValueKind == JsonValueKind.String ? a.GetString() : null;
                    var refresh = root.TryGetProperty("refresh", out var r) && r.ValueKind == JsonValueKind.String ? r.GetString() : null;
                    if (string.IsNullOrEmpty(access) || string.IsNullOrEmpty(refresh)) return;
                    await _auth.SaveTokensAsync(new TokenPair { Access = access!, Refresh = refresh! });
                    await PushTokensAsync();
                    return;
                }
                case "logout":
                {
                    await ClearSessionAsync();
                    LogoutFromWebRequested?.Invoke();
                    return;
                }
            }
        }
    }

    private static string? TryGetRefreshIdLiteral(JsonElement root)
    {
        if (!root.TryGetProperty("id", out var idEl)) return null;
        if (idEl.ValueKind == JsonValueKind.Number && idEl.TryGetInt64(out var numId))
        {
            return numId.ToString();
        }
        if (idEl.ValueKind == JsonValueKind.String)
        {
            var s = idEl.GetString();
            if (!string.IsNullOrEmpty(s)) return WebBridge.JsStringLiteral(s!);
        }
        return null;
    }

    private async Task ResolveRefreshAsync(string idLiteral, string? payload)
    {
        if (WebView.CoreWebView2 == null) return;
        try
        {
            var script = payload != null
                ? $"window.__fachuanResolveRefresh({idLiteral}, {payload});"
                : $"window.__fachuanResolveRefresh({idLiteral}, null);";
            await WebView.CoreWebView2.ExecuteScriptAsync(script);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"Resolve refresh failed: {ex.GetType().Name}");
        }
    }

    private async void DownloadRuntimeButton_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            await Launcher.LaunchUriAsync(new Uri("https://developer.microsoft.com/microsoft-edge/webview2/"));
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"Launch WebView2 download page failed: {ex.GetType().Name}");
        }
    }

    private void RetryButton_Click(object sender, RoutedEventArgs e)
    {
        WebErrorPanel.Visibility = Visibility.Collapsed;
        _autoReloadedAfterCrash = false;
        if (_ready && WebView.CoreWebView2 != null)
        {
            AppLogger.RunSafe(ReloadAfterCrashAsync, "web");
        }
        else
        {
            AppLogger.RunSafe(EnsureInitializedAsync, "web");
        }
    }
}
