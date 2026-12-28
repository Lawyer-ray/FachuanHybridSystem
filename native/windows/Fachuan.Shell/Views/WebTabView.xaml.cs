using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.Web.WebView2.Core;
using Windows.System;

namespace Fachuan.Shell.Views;

/// <summary>How the shell wants a verified Web tokenUpdate (access+refresh) handled.</summary>
public enum TokenUpdateDecision
{
    /// <summary>Do not persist the candidate tokens (rejected identity / logged out / inactive).</summary>
    Reject,
    /// <summary>Same account: save the pair and push cookies; no session/draft cleanup.</summary>
    Save,
    /// <summary>Account switch: shell already rebuilt native clients and saved the pair; only push cookies.</summary>
    Saved,
}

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
    // C-05：null = 启动配置的 Web 地址未通过校验（fail-closed）：不创建 WebView、不写 token cookie。
    private string? _webUrl = "";
    private bool _ready;
    private bool _eventsAttached;
    private long _sessionEpoch;
    private CoreWebView2Environment? _envWithVersionHook;
    private bool _needsNavigate;
    private int _clearDepth;
    private bool _autoReloadedAfterCrash;
    private string? _bootstrapScriptId;
    private string? _acceleratorScriptId;
    private string? _pendingUrl;
    // 站内路由（深链 / 命令面板全局搜索命中）在应用文档还没起来时先存这里，
    // 下一次应用源导航完成后由 FlushPendingRoute 推进 SPA 历史。
    private string? _pendingRoute;
    private CoreWebView2Environment? _environment;
    private CancellationTokenSource? _webRefreshCts;
    private bool _needsClearCookiesOnInit;
    private bool _needsClearLocalStorageOnInit;
    private bool _closed;
    private bool _isActive;
    private string? _userDataDir;
    private bool _legacyProfilePurged;

    public event Action? LogoutFromWebRequested;

    /// <summary>
    /// A window-level shortcut recognized inside the web page (R1 F-01): WinUI 3 hosts WebView2 via a
    /// composition controller and never raises CoreWebView2Controller.AcceleratorKeyPressed, so the
    /// document-start script posts the gesture through the message bridge; the shell maps it to the
    /// same window handler as the XAML KeyboardAccelerator.
    /// </summary>
    public event Action<string>? AcceleratorGestureRequested;

    /// <summary>
    /// Called after a Web bridge tokenUpdate was verified against /organization/me. The shell
    /// decides whether to treat it as a same-account refresh or an account switch (C-11): a refresh
    /// must not wipe drafts/sessions, while a switch must rebuild native clients under the new
    /// identity and keep the Web page's cookie/storage in the same window without logging out.
    /// </summary>
    public Func<LawyerUser, TokenPair, Task<TokenUpdateDecision>>? TokenUpdateVerified;

    /// <summary>
    /// MAC-06：Web 上报的当前业务上下文（v2 <c>contextSync</c>，已通过来源校验与字段校验）。
    /// 主控据此驱动「吸附当前网页案件」范围胶囊 —— 本轮只广播，不自动改会话范围。
    /// </summary>
    public event Action<WebBridgeActiveContext>? ContextSynced;

    /// <summary>
    /// MAC-06：并排态下 OnlyOffice 画布脏态（v2 <c>onlyOfficeDirty</c>）。<c>Dirty == true</c>
    /// 表示磁盘已领先画布，接线方据此提示刷新/合并而不是用旧缓存覆盖新稿。
    /// </summary>
    public event Action<OnlyOfficeDirtyEvent>? OnlyOfficeDirtySeen;

    /// <summary>
    /// MAC-06：Web 对下行 v2 命令的回执（<c>uiActionAck</c> / <c>uiSnapshotReply</c>），已解析且
    /// 字段合规；接线方按 <see cref="NativeBridgeMessageKind"/> 区分 <c>Ack</c> 与 <c>Snapshot</c>。
    /// </summary>
    public event Action<NativeBridgeMessage>? NativeBridgeAck;

    /// <summary>
    /// 最近一次通过校验的 <c>contextSync</c>；清会话 / 登出时清空，
    /// 避免新账号继承上一个账号的案件上下文。
    /// </summary>
    public WebBridgeActiveContext? LastActiveContext { get; private set; }

    public WebTabView()
    {
        InitializeComponent();
        Loaded += (_, _) => AnnouncePendingErrorIfVisible();
    }

    public void Configure(AuthManager auth, string apiBaseUrl, string? webUrl)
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
        AnnouncePendingErrorIfVisible();
        AppLogger.RunSafe(EnsureInitializedAsync, "web");
    }

    /// <summary>True when the WebView2 history can navigate back (for Alt+Left / mouse back button).</summary>
    public bool CanGoBack => _ready && WebView.CoreWebView2?.CanGoBack == true;

    /// <summary>Navigates the WebView2 history back when possible; returns false when nothing to undo.</summary>
    public bool GoBack()
    {
        if (!CanGoBack) return false;
        try
        {
            WebView.CoreWebView2!.GoBack();
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    private void Root_PointerPressed(object sender, PointerRoutedEventArgs e)
    {
        // Mouse XButton1 (back) navigates the embedded web history instead of doing nothing.
        if (e.GetCurrentPoint(this).Properties.IsXButton1Pressed && GoBack())
        {
            e.Handled = true;
        }
    }

    /// <summary>Moves keyboard focus into the Web tab: web content, or the retry button when the error panel is visible.</summary>
    public bool FocusContent()
    {
        if (!IsLoaded) return false;
        if (WebErrorPanel.Visibility == Visibility.Visible)
        {
            return RetryButton.Focus(FocusState.Programmatic);
        }
        return WebView.Focus(FocusState.Programmatic);
    }

    /// <summary>
    /// Lowers the WebView2 memory target while the Web tab is hidden and restores it on return.
    /// Never combined with TrySuspendAsync (the two are mutually exclusive).
    /// </summary>
    public void SetActive(bool active)
    {
        _isActive = active;
        if (!_ready) return;
        try
        {
            if (WebView.CoreWebView2 is not { } core) return;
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
        if (_closed) return;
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

    /// <summary>
    /// In-app navigation entry point (<c>fachuan://</c> 深链、命令面板的全局搜索命中）。
    /// 只接受站内相对路由（单斜杠开头、拒 <c>//</c> / 反斜杠 / 控制字符、≤ 512 scalar，
    /// 校验口径复用 <see cref="WebBridgeActiveContext.SanitizeRoute"/>）。应用文档已在时用
    /// <c>history.pushState</c> + <c>popstate</c> 走 SPA 路由（不整页重载）；应用文档还没起来
    /// （首次初始化 / 登出清会话 / 进程崩溃重建）时先记住，下一次应用源导航完成后推进。
    /// 路由被拒或宿主不可用时返回 false，路径原文永不进日志。
    /// </summary>
    public async Task<bool> Navigate(string path)
    {
        if (_closed || string.IsNullOrEmpty(_webUrl))
        {
            AppLogger.Warn("web", "Ignored in-app navigation: web host unavailable");
            return false;
        }
        var route = WebBridgeActiveContext.SanitizeRoute(path);
        if (route == null)
        {
            AppLogger.Warn("web", "Ignored in-app navigation: route failed validation");
            return false;
        }
        if (!_ready || _needsNavigate || WebView.CoreWebView2 is not { } core || !IsOnAppDocument(core))
        {
            _pendingRoute = route;
            return true;
        }
        if (await TryPushRouteAsync(core, route)) return true;
        // 页面拒绝了 pushState（文档状态异常）：退回整页导航，由错误面板报失败。
        AppLogger.Warn("web", "In-app pushState rejected; falling back to a full navigation");
        await NavigateAsync(_webUrl + route);
        return true;
    }

    /// <summary>活着的文档是不是应用源（<c>history.pushState</c> 只在该文档里有意义）。</summary>
    private bool IsOnAppDocument(CoreWebView2 core)
    {
        try { return IsAllowedWebUrl(core.Source); }
        catch (Exception) { return false; }
    }

    /// <summary>
    /// 把已校验的站内路由推进活着的 SPA 历史；页面拒绝（返回 false 或脚本抛异常）时返回 false。
    /// 脚本内没有任何外部输入以外的拼接：<paramref name="route"/> 必须已过
    /// <see cref="WebBridgeActiveContext.SanitizeRoute"/>，字面量用 <see cref="WebBridge.JsStringLiteral"/>。
    /// </summary>
    private static async Task<bool> TryPushRouteAsync(CoreWebView2 core, string route)
    {
        var script = "(function(){try{window.history.pushState({}, '', " + WebBridge.JsStringLiteral(route)
            + ");window.dispatchEvent(new PopStateEvent('popstate'));return true;}catch(e){return false;}})()";
        try
        {
            return await core.ExecuteScriptAsync(script) == "true";
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"In-app pushState failed: {ex.GetType().Name}");
            return false;
        }
    }

    /// <summary>
    /// 推进在应用文档起来之前记下的站内路由。只在应用源导航完成时调用（pushState 必须落在
    /// 真实文档里）：登出清会话进行中或文档不是应用源时保持待办，等下一次导航。
    /// </summary>
    private void FlushPendingRoute(CoreWebView2 core)
    {
        var route = _pendingRoute;
        if (route == null || _closed || _clearDepth != 0 || _needsNavigate) return;
        if (!IsOnAppDocument(core)) return;
        _pendingRoute = null;
        AppLogger.RunSafe(async () =>
        {
            if (!await TryPushRouteAsync(core, route))
            {
                AppLogger.Warn("web", "Pending in-app navigation rejected by page");
            }
        }, "web");
    }

    /// <summary>Clear cookies and localStorage so switching accounts never leaks the prior lawyer's session.</summary>
    public async Task ClearSessionAsync()
    {
        // Bump the session epoch: any bridge message queued before this logout is discarded when it
        // reaches the gate (a late tokenUpdate must never resurrect the session).
        Interlocked.Increment(ref _sessionEpoch);
        // 账号切换后不得沿用上一个账号的案件上下文（v2 contextSync）。
        LastActiveContext = null;
        // 上一个账号的站内深链目的地同样不能带进新账号。
        _pendingRoute = null;
        // Cancel any in-flight bridge refresh so it cannot resolve after logout / land stale tokens.
        try { _webRefreshCts?.Cancel(); } catch (ObjectDisposedException) { }
        // Mark first: even if the script/cookie calls throw, the next login must navigate home.
        _needsNavigate = true;
        _clearDepth++;
        try
        {
            if (WebView.CoreWebView2 == null)
            {
                // Core is gone after a browser-process crash; clear stored cookies + origin storage
                // before the next init.
                _needsClearCookiesOnInit = true;
                _needsClearLocalStorageOnInit = true;
                return;
            }
            // Prefer ClearBrowsingData (cookies + all DOM storage incl. IndexedDB/CacheStorage/
            // service workers); fall back to the cookie + 2-key localStorage wipe on old runtimes.
            var cleared = false;
            try
            {
                await WebView.CoreWebView2.Profile.ClearBrowsingDataAsync(
                    CoreWebView2BrowsingDataKinds.Cookies | CoreWebView2BrowsingDataKinds.AllDomStorage
                    | CoreWebView2BrowsingDataKinds.DiskCache);
                cleared = true;
            }
            catch (Exception ex)
            {
                AppLogger.Warn("web", $"ClearBrowsingData unavailable: {ex.GetType().Name}");
            }
            if (!cleared)
            {
                WebView.CoreWebView2.CookieManager.DeleteAllCookies();
                var src = WebView.CoreWebView2.Source;
                if (!string.IsNullOrEmpty(src) && IsAllowedWebUrl(src))
                {
                    await WebView.CoreWebView2.ExecuteScriptAsync(
                        "try { localStorage.removeItem('access_token'); localStorage.removeItem('refresh_token'); } catch (e) {}");
                }
                else
                {
                    // about:blank (or another origin): executing a script here cannot touch the app
                    // origin's localStorage, so defer the wipe to the next real navigation.
                    _needsClearLocalStorageOnInit = true;
                }
            }
            WebView.CoreWebView2.Navigate("about:blank");
        }
        catch (Exception ex)
        {
            // Retry both wipes on the next init so a failed logout cleanup cannot leak the prior
            // account's cookies/localStorage into the next login.
            _needsClearCookiesOnInit = true;
            _needsClearLocalStorageOnInit = true;
            AppLogger.Warn("web", $"ClearSession failed: {ex.GetType().Name}");
        }
        finally
        {
            // A completion from a navigation that was already in flight can arrive while the
            // clear awaits; it must not clear _needsNavigate (the new FlushDeferredWipes gate would
            // then discard the flags set below). Restore the "must navigate before bridge is
            // valid" state when the clear finishes.
            // Nested/overlapping ClearSession calls: only the outermost exit restores the
            // "must navigate" state, and the shield stays up until every await has finished.
            if (--_clearDepth == 0) _needsNavigate = true;
        }
    }

    /// <summary>Release the WebView2 controller when the owning window is closing.</summary>
    public void Close()
    {
        _closed = true;
        _ready = false;
        try { _webRefreshCts?.Cancel(); } catch (ObjectDisposedException) { }
        _webRefreshCts = null;
        DetachCoreEvents();
        try { WebView.Close(); } catch (Exception) { }
        // Disposable profile: remove this launch's UDF so no WebView2 cookies/localStorage remain.
        if (_userDataDir != null)
        {
            WebViewProfilePolicy.RemoveDirectory(_userDataDir);
            _userDataDir = null;
        }
    }

    private void OnBrowserVersionAvailable(CoreWebView2Environment sender, object args)
        => AppLogger.Info("web", "WebView2 runtime updated; restart app to apply");

    /// <summary>Unsubscribes from the current CoreWebView2 so the control/window can be collected.</summary>
    private void DetachCoreEvents()
    {
        if (_envWithVersionHook != null)
        {
            try { _envWithVersionHook.NewBrowserVersionAvailable -= OnBrowserVersionAvailable; } catch (Exception) { }
            _envWithVersionHook = null;
        }
        try
        {
            var core = WebView.CoreWebView2;
            if (core != null)
            {
                core.WebMessageReceived -= OnWebMessageReceived;
                core.NewWindowRequested -= OnNewWindowRequested;
                core.NavigationStarting -= OnNavigationStarting;
                core.NavigationCompleted -= OnNavigationCompleted;
                core.ProcessFailed -= OnProcessFailed;
                core.PermissionRequested -= OnPermissionRequested;
                core.DownloadStarting -= OnDownloadStarting;
                core.ServerCertificateErrorDetected -= OnServerCertificateErrorDetected;
                core.BasicAuthenticationRequested -= OnBasicAuthenticationRequested;
            }
        }
        catch (Exception)
        {
            // Control may already be closed.
        }
        _eventsAttached = false;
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
                // Tokens restored (e.g. after a session clear): push cookies and navigate home if the
                // page is still on about:blank.
                AppLogger.RunSafe(EnsureInitializedAsync, "web");
            }
        });
    }

    /// <summary>Consumes deferred cookie/localStorage wipe flags (set when ClearSession failed).</summary>
    private async Task FlushDeferredWipesAsync()
    {
        var core = WebView.CoreWebView2;
        if (core == null) return;
        if (!_needsClearCookiesOnInit && !_needsClearLocalStorageOnInit) return;
        // A deferred wipe belongs to a cleared session (ClearSessionAsync sets _needsNavigate; only a
        // successful navigation back clears it). Drop a leftover flag instead of deleting the NEW
        // account's cookies/localStorage tokens from the live logged-in document.
        if (!_needsNavigate)
        {
            _needsClearCookiesOnInit = false;
            _needsClearLocalStorageOnInit = false;
            return;
        }
        // Prefer ClearBrowsingData: unlike ExecuteScriptAsync it works regardless of the current
        // document (about:blank/opaque origin) and covers IndexedDB/CacheStorage/service workers.
        try
        {
            await core.Profile.ClearBrowsingDataAsync(
                CoreWebView2BrowsingDataKinds.Cookies | CoreWebView2BrowsingDataKinds.AllDomStorage
                | CoreWebView2BrowsingDataKinds.DiskCache);
            _needsClearCookiesOnInit = false;
            _needsClearLocalStorageOnInit = false;
            return;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"Deferred ClearBrowsingData unavailable: {ex.GetType().Name}");
        }
        if (_needsClearCookiesOnInit)
        {
            try
            {
                core.CookieManager.DeleteAllCookies();
                // Cookies are gone: clear the flag before the script so a script failure cannot
                // make a later browser-process reinit wipe a freshly logged-in session.
                _needsClearCookiesOnInit = false;
                _needsClearLocalStorageOnInit = true;
            }
            catch (Exception ex)
            {
                AppLogger.Warn("web", $"Deferred cookie clear failed: {ex.GetType().Name}");
            }
        }
        if (_needsClearLocalStorageOnInit)
        {
            try
            {
                // ExecuteScriptAsync only touches the current document's origin: only clear the
                // flag when that document is actually the app origin (else keep retrying).
                var src = core.Source;
                if (string.IsNullOrEmpty(src) || !IsAllowedWebUrl(src)) return;
                await core.ExecuteScriptAsync(
                    "try { localStorage.removeItem('access_token'); localStorage.removeItem('refresh_token'); } catch (e) {}");
                _needsClearLocalStorageOnInit = false;
            }
            catch (Exception ex)
            {
                // Retry the storage wipe on the next init without touching fresh cookies.
                AppLogger.Warn("web", $"Deferred storage clear failed: {ex.GetType().Name}");
            }
        }
    }

    private async Task EnsureInitializedAsync()
    {
        if (_closed) return;
        if (string.IsNullOrEmpty(_webUrl))
        {
            // C-05 fail-closed：Web 地址未通过校验时不创建 WebView2、不写 token cookie。
            ShowError("Web 地址配置无效：非本机地址必须使用 https，且不能包含用户名/密码或 ?/#。请在设置中修正 FACHUAN_WEB_URL 后重启。");
            return;
        }
        if (_ready)
        {
            // A ClearSession failure while the core is still alive sets the deferred-wipe flags;
            // consume them here too, not only in the full (re)init path.
            await FlushDeferredWipesAsync();
            await PushTokensAsync();
            await NavigateHomeIfNeededAsync();
            return;
        }
        await _initGate.WaitAsync();
        try
        {
            if (_closed) return;
            if (_ready)
            {
                await FlushDeferredWipesAsync();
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

            // Disposable per-launch WebView2 profile (temp dir + InPrivate profile): cookies and
            // localStorage hold bearer tokens and must not persist across restarts. The native
            // AuthManager re-injects DPAPI-stored tokens via PushTokensAsync before every
            // navigation, and the bootstrap script restores localStorage from those cookies.
            // The legacy persistent UDF (%LOCALAPPDATA%\...\webview2) is purged once on upgrade.
            var ephemeralRoot = WebViewProfilePolicy.EphemeralRoot(Path.GetTempPath(), AppLogger.AppDataDirectory);
            WebViewProfilePolicy.CleanupStaleRuns(ephemeralRoot, _userDataDir);
            if (!_legacyProfilePurged)
            {
                _legacyProfilePurged = true;
                WebViewProfilePolicy.PurgeLegacyUserData(
                    WebViewProfilePolicy.LegacyUserDataDirectory(AppLogger.AppDataDirectory));
            }
            var userDataDir = _userDataDir ??= WebViewProfilePolicy.NewRunDirectory(ephemeralRoot);
            Directory.CreateDirectory(userDataDir);
            // Reuse one Environment across retries: EnsureCoreWebView2Async rejects a different
            // Environment instance once the control is initialized, and WebView2.Close() would make
            // the control permanently unusable (RO_E_CLOSED). After BrowserProcessExited the control
            // nulls CoreWebView2 itself and re-creates with the same Environment.
            if (_environment == null)
            {
                _environment = await CoreWebView2Environment.CreateWithOptionsAsync(null, userDataDir, null);
                // Running WebView2 keeps its loaded runtime; just note that a restart would pick it up.
                // Named handler + tracked env so Close() can unsubscribe (environment is per-host).
                _envWithVersionHook = _environment;
                _environment.NewBrowserVersionAvailable += OnBrowserVersionAvailable;
            }
            if (_closed) return;
            if (WebView.CoreWebView2 == null)
            {
                CoreWebView2ControllerOptions? options = null;
                try
                {
                    options = _environment.CreateCoreWebView2ControllerOptions();
                    options.IsInPrivateModeEnabled = true;
                }
                catch (Exception ex)
                {
                    // Older Evergreen runtimes lack ICoreWebView2Environment10: fall back to the
                    // disposable temp UDF alone (still per-launch, removed on close).
                    options = null;
                    AppLogger.Warn("web", $"InPrivate profile unavailable: {ex.GetType().Name}");
                }
                if (options != null)
                {
                    await WebView.EnsureCoreWebView2Async(_environment, options);
                }
                else
                {
                    await WebView.EnsureCoreWebView2Async(_environment);
                }
            }
            if (_closed) return;

            var core = WebView.CoreWebView2;
            if (core == null)
            {
                ShowError("WebView2 初始化失败：请确认 WebView2 Runtime 可用后重试。");
                return;
            }
            await FlushDeferredWipesAsync();
            core.Settings.IsStatusBarEnabled = false;
            // Security baseline (Release): no DevTools / Inspect entry points (tokens live in
            // localStorage + non-HttpOnly cookies). Host objects are unused -> disallow; autofill
            // and SmartScreen URL reputation off for law-firm data minimization (w16-webview2 F2/F12).
            // Newer settings/events are guarded: an older Evergreen runtime may not implement the
            // newer interfaces (Settings4/Settings8) and must degrade instead of breaking init.
#if DEBUG
            try { core.Settings.AreDevToolsEnabled = DebugBuildGate.DevToolsEnabled(true, System.Diagnostics.Debugger.IsAttached); } catch (Exception ex) { AppLogger.Warn("web", $"AreDevToolsEnabled unavailable: {ex.GetType().Name}"); }
#else
            // Release: FACHUAN_DIAG no longer exists at compile time; DevTools are always off.
            try { core.Settings.AreDevToolsEnabled = false; } catch (Exception ex) { AppLogger.Warn("web", $"AreDevToolsEnabled unavailable: {ex.GetType().Name}"); }
#endif
            try { core.Settings.AreHostObjectsAllowed = false; } catch (Exception ex) { AppLogger.Warn("web", $"AreHostObjectsAllowed unavailable: {ex.GetType().Name}"); }
            try { core.Settings.IsGeneralAutofillEnabled = false; } catch (Exception ex) { AppLogger.Warn("web", $"IsGeneralAutofillEnabled unavailable: {ex.GetType().Name}"); }
            try { core.Settings.IsReputationCheckingRequired = false; } catch (Exception ex) { AppLogger.Warn("web", $"IsReputationCheckingRequired unavailable: {ex.GetType().Name}"); }
            if (!_eventsAttached)
            {
                core.WebMessageReceived += OnWebMessageReceived;
                core.NewWindowRequested += OnNewWindowRequested;
                core.NavigationStarting += OnNavigationStarting;
                core.NavigationCompleted += OnNavigationCompleted;
                core.ProcessFailed += OnProcessFailed;
                AttachOptionalEvent(() => core.PermissionRequested += OnPermissionRequested);
                AttachOptionalEvent(() => core.DownloadStarting += OnDownloadStarting);
                AttachOptionalEvent(() => core.ServerCertificateErrorDetected += OnServerCertificateErrorDetected);
                AttachOptionalEvent(() => core.BasicAuthenticationRequested += OnBasicAuthenticationRequested);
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
            await RegisterAcceleratorBridgeAsync(core);
            if (_closed) return;
            await PushTokensAsync();
            if (_closed) return;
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
            var initialUrl = _pendingUrl ?? _webUrl!;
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
        await NavigateAsync(_webUrl!);
    }

    private async Task ReloadAfterCrashAsync()
    {
        if (_closed) return;
        if (_ready && WebView.CoreWebView2 != null)
        {
            var currentSource = WebView.CoreWebView2.Source;
            if (!_needsNavigate && !string.IsNullOrEmpty(currentSource) && currentSource != "about:blank")
            {
                // Reload the current route instead of dropping the user back to the web home page.
                try { WebView.CoreWebView2.Reload(); } catch (Exception) { }
                return;
            }
            await NavigateHomeIfNeededAsync();
            if (_needsNavigate)
            {
                // No tokens yet: keep _needsNavigate so the next login/Activate navigates home.
                var pendingSource = WebView.CoreWebView2.Source;
                if (!string.IsNullOrEmpty(pendingSource) && pendingSource != "about:blank")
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
        if (WebView.CoreWebView2 == null || string.IsNullOrEmpty(_webUrl)) return;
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
        WebView.CoreWebView2.Navigate(_webUrl!);
    }

    private async Task PushTokensAsync()
    {
        if (WebView.CoreWebView2 == null || _auth == null) return;
        var tokens = await _auth.CurrentTokensAsync();
        if (tokens == null) return;
        if (string.IsNullOrEmpty(_webUrl) || !Uri.TryCreate(_webUrl, UriKind.Absolute, out var webUri)) return;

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
            // Only hand off to the system browser when the user actually clicked/navigated and the
            // target is not the result of a redirect: script-driven location changes or redirect
            // chains must not silently spawn the default browser.
            if (args.IsUserInitiated && !args.IsRedirected)
            {
                LaunchExternal(args.Uri);
            }
            else
            {
                AppLogger.Info("web", "Blocked non-user-initiated external navigation");
            }
        }
    }

    private bool IsAllowedWebUrl(string url) => OriginPolicy.IsAllowed(url, _webUrl);

    private void OnNavigationCompleted(CoreWebView2 sender, CoreWebView2NavigationCompletedEventArgs args)
    {
        if (args.IsSuccess)
        {
            _autoReloadedAfterCrash = false;
            WebErrorPanel.Visibility = Visibility.Collapsed;
            // Navigation to an allowed origin completed: normal bridge messages are valid again.
            try { if (_clearDepth == 0 && IsAllowedWebUrl(sender.Source)) _needsNavigate = false; } catch (Exception) { }
            FlushPendingRoute(sender);
            return;
        }
        if (args.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled) return;
        // 4xx/5xx come back as IsSuccess=false with a plain "Unknown" WebErrorStatus; show the
        // real HTTP status instead of masking the server's response as "未知错误".
        var status = 0;
        try { status = args.HttpStatusCode; } catch (Exception ex) { AppLogger.Warn("web", $"HttpStatusCode unavailable: {ex.GetType().Name}"); }
        if (status >= 400)
        {
            AppLogger.Warn("web", $"Navigation failed: HTTP {status}");
            ShowError($"页面加载失败：服务器返回 HTTP {status}。请稍后重试或联系管理员。");
            return;
        }
        AppLogger.Warn("web", $"Navigation failed: {args.WebErrorStatus}");
        ShowError($"页面加载失败：{WebErrorText(args.WebErrorStatus)}。请检查网络或后端服务后重试。");
    }

    private void OnProcessFailed(CoreWebView2 sender, CoreWebView2ProcessFailedEventArgs args)
    {
        var kind = args.ProcessFailedKind;
        string reason = "", exitCode = "";
        try { reason = args.Reason.ToString(); } catch (Exception) { }
        try { exitCode = args.ExitCode.ToString(); } catch (Exception) { }
        AppLogger.Warn("web", $"WebView2 process failed: kind={kind} reason={reason} exit={exitCode}");
        // Read the event args now, while the callback is active (don't touch them after returning).
        var appFrame = kind != CoreWebView2ProcessFailedKind.FrameRenderProcessExited || FailedFrameIsAppOrigin(args);
        DispatcherQueue?.SafeEnqueue(() =>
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
                    // The old core (and its document-start script) is gone with the browser process;
                    // clear the script id so the retry registers a fresh one. Keep _environment: the
                    // control re-creates CoreWebView2 with the same Environment (a different instance
                    // is rejected once the control is initialized).
                    _bootstrapScriptId = null;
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

    private static string WebErrorText(CoreWebView2WebErrorStatus status) => status switch
    {
        CoreWebView2WebErrorStatus.CannotConnect or CoreWebView2WebErrorStatus.ServerUnreachable or CoreWebView2WebErrorStatus.HostNameNotResolved
            => "无法连接到服务器",
        CoreWebView2WebErrorStatus.Timeout => "连接超时",
        CoreWebView2WebErrorStatus.ConnectionAborted or CoreWebView2WebErrorStatus.ConnectionReset => "连接被中断",
        CoreWebView2WebErrorStatus.Disconnected => "网络已断开",
        CoreWebView2WebErrorStatus.CertificateCommonNameIsIncorrect or CoreWebView2WebErrorStatus.CertificateExpired
            or CoreWebView2WebErrorStatus.CertificateIsInvalid or CoreWebView2WebErrorStatus.ClientCertificateContainsErrors
            or CoreWebView2WebErrorStatus.CertificateRevoked
            => "服务器证书错误",
        CoreWebView2WebErrorStatus.ErrorHttpInvalidServerResponse => "服务器响应异常",
        _ => "未知错误",
    };

    private void ShowError(string message)
    {
        var wasHidden = WebErrorPanel.Visibility != Visibility.Visible;
        WebErrorLabel.Text = message;
        WebErrorPanel.Visibility = Visibility.Visible;
        // Screen-reader/keyboard users must learn about a failed load and get a reachable retry
        // button (focus otherwise stays on a dead WebView). Announce only while this tab is
        // actually visible; otherwise remember the pending error and speak once when shown/loaded.
        if (wasHidden && Visibility == Visibility.Visible && IsLoaded)
        {
            ScreenReaderService.AnnounceError(message);
            _errorAnnouncePending = false;
        }
        else if (wasHidden || Visibility != Visibility.Visible || !IsLoaded)
        {
            // Any error that could not be announced immediately stays pending until Loaded/Activate.
            _errorAnnouncePending = true;
        }
        if (Visibility == Visibility.Visible && IsLoaded)
        {
            try { RetryButton.Focus(FocusState.Programmatic); } catch (Exception) { }
        }
    }

    private bool _errorAnnouncePending;

    private void AnnouncePendingErrorIfVisible()
    {
        if (!_errorAnnouncePending) return;
        if (Visibility != Visibility.Visible || !IsLoaded) return;
        if (WebErrorPanel.Visibility != Visibility.Visible) return;
        _errorAnnouncePending = false;
        ScreenReaderService.AnnounceError(WebErrorLabel.Text);
    }

    private void OnNewWindowRequested(CoreWebView2 sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        args.Handled = true;
        if (!args.IsUserInitiated)
        {
            // Scripts calling window.open() without a user gesture are dropped entirely.
            AppLogger.Info("web", "Blocked non-user-initiated window.open");
            return;
        }
        if (IsAllowedWebUrl(args.Uri))
        {
            sender.Navigate(args.Uri);
        }
        else
        {
            LaunchExternal(args.Uri);
        }
    }

    private static void AttachOptionalEvent(Action subscribe)
    {
        try { subscribe(); } catch (Exception ex) { AppLogger.Warn("web", $"Optional WebView2 event unavailable: {ex.GetType().Name}"); }
    }

    private void OnPermissionRequested(CoreWebView2 sender, CoreWebView2PermissionRequestedEventArgs args)
    {
        // The product uses none of these capabilities (camera/mic/geolocation/notifications/clipboard
        // read): deny explicitly and never persist an allow in the profile (default would prompt).
        // Set the v1 fields first, then the newer SavesInProfile (may be missing on old runtimes).
        try
        {
            args.State = CoreWebView2PermissionState.Deny;
            args.Handled = true;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"Permission deny failed: {ex.GetType().Name}");
        }
        try { args.SavesInProfile = false; } catch (Exception) { }
        try { AppLogger.Info("web", $"Permission denied: {args.PermissionKind}"); } catch (Exception) { }
    }

    private void OnDownloadStarting(CoreWebView2 sender, CoreWebView2DownloadStartingEventArgs args)
    {
        // Keep the default download UX and Downloads folder; just log a privacy-safe summary
        // (scheme/host/extension only — never the path, filename or ticket query).
        try
        {
            _ = args;
            var uri = args.DownloadOperation?.Uri;
            var ext = "";
            try
            {
                var path = args.ResultFilePath ?? "";
                ext = Path.GetExtension(path);
            }
            catch (Exception)
            {
            }
            var host = "";
            if (Uri.TryCreate(uri, UriKind.Absolute, out var u)) host = u.Host;
            AppLogger.Info("web", $"Download starting host={host} ext={ext} bytes={args.DownloadOperation?.TotalBytesToReceive}");
        }
        catch (Exception ex)
        {
            AppLogger.Warn("web", $"DownloadStarting log failed: {ex.GetType().Name}");
        }
    }

    private void OnServerCertificateErrorDetected(CoreWebView2 sender, CoreWebView2ServerCertificateErrorDetectedEventArgs args)
    {
        // Never auto-continue past a TLS error; cancel explicitly and log host + error status.
        try { args.Action = CoreWebView2ServerCertificateErrorAction.Cancel; }
        catch (Exception ex) { AppLogger.Warn("web", $"TLS cancel failed: {ex.GetType().Name}"); }
        string host = "";
        try
        {
            if (Uri.TryCreate(args.RequestUri, UriKind.Absolute, out var u)) host = u.Host;
        }
        catch (Exception)
        {
        }
        try { AppLogger.Warn("web", $"TLS certificate error host={host} status={args.ErrorStatus}"); } catch (Exception) { }
    }

    private void OnBasicAuthenticationRequested(CoreWebView2 sender, CoreWebView2BasicAuthenticationRequestedEventArgs args)
    {
        // JWT-only product: never show the WebView2 credential challenge (phishing surface).
        try { args.Cancel = true; }
        catch (Exception ex) { AppLogger.Warn("web", $"Basic auth cancel failed: {ex.GetType().Name}"); }
        string host = "";
        try
        {
            if (Uri.TryCreate(args.Uri, UriKind.Absolute, out var u)) host = u.Host;
        }
        catch (Exception)
        {
        }
        AppLogger.Warn("web", $"Basic auth challenge cancelled host={host}");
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
        // Bound the message size: the protocol only carries small auth payloads.
        if (raw.Length > 64 * 1024)
        {
            AppLogger.Warn("web", "Ignored oversized web message");
            return;
        }
        // R1 F-01: window shortcuts recognized inside the web page (Ctrl+1/2/Tab/","/F1/...).
        // Independent of the auth bridge (different message type, never enters the auth switch).
        if (WindowAccelerators.TryParseBridgeMessage(raw, out var gesture))
        {
            var handler = AcceleratorGestureRequested;
            if (handler == null) return;
            try { handler(gesture); }
            catch (Exception ex) { AppLogger.Warn("web", $"Accelerator bridge failed: {ex.GetType().Name}"); }
            return;
        }
        // MAC-06 WebBridge v2：非 v2 信封（缺 v / v != 2 / 非对象 / 解析失败）返回 null，
        // 继续走下面的 v1 nativeAuth 路径，两条通道互不干扰。
        var bridge = NativeBridgeProtocol.Parse(raw);
        if (bridge != null)
        {
            HandleNativeBridgeMessage(bridge);
            return;
        }
        var epoch = Interlocked.Read(ref _sessionEpoch);
        AppLogger.RunSafe(() => HandleWebMessageSerializedAsync(raw, epoch), "web");
    }

    /// <summary>
    /// MAC-06 WebBridge v2 上行分流。消息已在 <see cref="OnWebMessageReceived"/> 过过来源白名单与
    /// 长度上限，且不进 v1 的 token 闸门（这里不碰 token / 会话）；登出或清会话进行中一律丢弃。
    /// 未知 type 与非法 payload 只记 type（经 <see cref="LogRedaction.Redact"/> 去换行 + 截断，
    /// 永不记 payload 原文）并丢弃。
    /// </summary>
    private void HandleNativeBridgeMessage(NativeBridgeMessage message)
    {
        if (_closed || _needsNavigate) return;
        switch (message.Kind)
        {
            case NativeBridgeMessageKind.ContextSync:
                if (message.Context is not { } context) return;
                LastActiveContext = context;
                InvokeNativeBridgeHandler(ContextSynced, context, "ContextSynced");
                return;
            case NativeBridgeMessageKind.OnlyOfficeDirty:
                if (message.OnlyOfficeDirty is not { } dirty) return;
                InvokeNativeBridgeHandler(OnlyOfficeDirtySeen, dirty, "OnlyOfficeDirtySeen");
                return;
            case NativeBridgeMessageKind.UiActionAck:
            case NativeBridgeMessageKind.UiSnapshotReply:
                if (message.Ack == null && message.Snapshot == null) return;
                InvokeNativeBridgeHandler(NativeBridgeAck, message, "NativeBridgeAck");
                return;
            default:
                AppLogger.Warn("web",
                    $"Ignored WebBridge v2 {message.Kind} message type={LogRedaction.Redact(message.Type, 64)}");
                return;
        }
    }

    /// <summary>一个抛异常的订阅者不能把桥消息循环弄挂（同 AcceleratorGestureRequested 的做法）。</summary>
    private static void InvokeNativeBridgeHandler<T>(Action<T>? handler, T payload, string name)
    {
        if (handler == null) return;
        try { handler(payload); }
        catch (Exception ex) { AppLogger.Warn("web", $"{name} handler failed: {ex.GetType().Name}"); }
    }

    /// <summary>
    /// Document-start script that posts recognized window shortcuts (Ctrl+1/2/Tab/F1/Ctrl+,/...) from
    /// the web page to the host; the WinUI WebView2 control exposes no AcceleratorKeyPressed event.
    /// Re-registered on every (re)init because a browser-process crash recreates the CoreWebView2.
    /// </summary>
    private async Task RegisterAcceleratorBridgeAsync(CoreWebView2 core)
    {
        if (!string.IsNullOrEmpty(_acceleratorScriptId))
        {
            try { core.RemoveScriptToExecuteOnDocumentCreated(_acceleratorScriptId); }
            catch (Exception) { }
            _acceleratorScriptId = null;
        }
        _acceleratorScriptId = await core.AddScriptToExecuteOnDocumentCreatedAsync(WindowAccelerators.WebAcceleratorBridgeScript());
    }

    /// <summary>Process bridge messages in arrival order (WebView2 guarantees order per page).</summary>
    private async Task HandleWebMessageSerializedAsync(string rawJson, long epoch)
    {
        // Logout cancels any in-flight refresh first (so it doesn't wait out a 60s timeout), then
        // all auth messages (refresh / tokenUpdate / logout) stay serialized on the gate.
        if (WebBridgeProtocol.MessageType(rawJson) == "logout")
        {
            try { _webRefreshCts?.Cancel(); } catch (ObjectDisposedException) { }
        }
        await _messageGate.WaitAsync();
        try
        {
            // A logout (ClearSessionAsync) may have run while this message waited on the gate: drop
            // it so a late tokenUpdate/refresh cannot write tokens back after logout started.
            if (_closed || epoch != Interlocked.Read(ref _sessionEpoch)) return;
            await HandleWebMessageAsync(rawJson);
        }
        finally
        {
            _messageGate.Release();
        }
    }

    private async Task HandleWebMessageAsync(string rawJson)
    {
        if (_closed || _needsNavigate) return; // logout/clear in progress: never accept auth messages
        var message = WebBridgeProtocol.Parse(rawJson);
        switch (message.Kind)
        {
            case WebBridgeMessageKind.Refresh:
            {
                // Always answer the JS promise (payload or null) so the frontend never hangs.
                var idLiteral = message.RefreshIdLiteral;
                if (idLiteral == null) return;
                TokenPair? tokens = null;
                var auth = _auth;
                using var cts = new CancellationTokenSource();
                // Answer inside ky's 10s fetch timeout: without a bound a slow refresh could still
                // be running (and later land tokens) after the frontend already timed out and
                // logged out. 8s keeps the native answer deterministic and logged.
                try { cts.CancelAfter(TimeSpan.FromSeconds(8)); } catch (ObjectDisposedException) { }
                _webRefreshCts = cts;
                try
                {
                    var startEpoch = Interlocked.Read(ref _sessionEpoch);
                    if (auth != null)
                    {
                        tokens = await auth.RefreshTokensAsync(cts.Token);
                        // A logout may have run while the refresh was in flight: never push tokens
                        // back into the cleared profile or resolve the old page.
                        if (Interlocked.Read(ref _sessionEpoch) != startEpoch || _needsNavigate)
                        {
                            tokens = null;
                        }
                        else if (ReferenceEquals(_auth, auth))
                        {
                            await PushTokensAsync();
                        }
                        else
                        {
                            tokens = null; // auth replaced mid-refresh: never hand old tokens to the new page
                        }
                    }
                }
                catch (OperationCanceledException)
                {
                    tokens = null;
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("web", $"Refresh bridge failed: {ex.GetType().Name}");
                    tokens = null;
                }
                finally
                {
                    if (ReferenceEquals(_webRefreshCts, cts)) _webRefreshCts = null;
                }
                ResolveRefresh(idLiteral, tokens);
                return;
            }
            case WebBridgeMessageKind.TokenUpdate:
            {
                if (_auth == null || message.Access == null || message.Refresh == null) return;
                var auth = _auth;
                var startEpoch = Interlocked.Read(ref _sessionEpoch);
                var candidate = new TokenPair { Access = message.Access, Refresh = message.Refresh };
                // Capture the auth write generation BEFORE the async /organization/me check: if a
                // native refresh rotation, login, logout or another tokenUpdate lands while the
                // verification is in flight, SaveTokensIfNewer rejects this (older) candidate
                // instead of overwriting a fresher refresh token (audit R1 T7).
                var observedGeneration = auth.CaptureTokenGeneration();
                // C-11: a page script (or a different Web account signing in) can post arbitrary
                // tokens. Confirm whose tokens they are BEFORE saving them, so a Web account switch
                // can never inherit the old user's native CopilotStore/sessions/drafts, and a
                // revoked/foreign token cannot overwrite the active login.
                LawyerUser? verified;
                using var cts = new CancellationTokenSource();
                try { cts.CancelAfter(TimeSpan.FromSeconds(10)); } catch (ObjectDisposedException) { }
                try
                {
                    verified = await auth.VerifyTokensAsync(candidate, cts.Token);
                }
                catch (OperationCanceledException)
                {
                    verified = null;
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("web", $"TokenUpdate verification failed: {ex.GetType().Name}");
                    verified = null;
                }
                // Logout/clear may have run while verification was in flight: never save or push
                // candidate tokens into a cleared profile or a replaced auth manager.
                if (verified == null || !ReferenceEquals(_auth, auth)
                    || Interlocked.Read(ref _sessionEpoch) != startEpoch || _needsNavigate)
                {
                    AppLogger.Warn("web", "Ignored unverified or stale tokenUpdate");
                    return;
                }
                var handler = TokenUpdateVerified;
                if (handler != null)
                {
                    TokenUpdateDecision decision;
                    try
                    {
                        decision = await handler(verified, candidate);
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("web", $"TokenUpdate account switch failed: {ex.GetType().Name}");
                        return;
                    }
                    if (decision == TokenUpdateDecision.Reject) return;
                    if (decision == TokenUpdateDecision.Saved)
                    {
                        // The shell rebuilt AuthManager/store for the new account and already saved
                        // the candidate tokens; push them to cookies without navigating away from
                        // the Web page (it is the source of this login).
                        await PushTokensAsync();
                        return;
                    }
                }
                // Same-account page tokens: only persist when no newer token write happened while
                // verification was in flight. A stale candidate is dropped (the native side keeps
                // the fresher pair); PushTokensAsync pushes whatever pair is current so the page
                // cookies catch up either way.
                if (!auth.SaveTokensIfNewer(candidate, observedGeneration))
                {
                    AppLogger.Warn("web", "Ignored stale tokenUpdate: a newer token write landed during verification");
                }
                await PushTokensAsync();
                return;
            }
            case WebBridgeMessageKind.Logout:
            {
                if (_auth == null) return;
                await ClearSessionAsync();
                LogoutFromWebRequested?.Invoke();
                return;
            }
        }
    }

    private void ResolveRefresh(string idLiteral, TokenPair? tokens)
    {
        if (_closed || _needsNavigate) return;
        try
        {
            var core = WebView.CoreWebView2;
            if (core == null) return;
            var src = core.Source;
            if (!string.IsNullOrEmpty(src) && !IsAllowedWebUrl(src)) return;
            // Post a structured message instead of ExecuteScriptAsync calling a global function:
            // page scripts can no longer forge refresh results by calling a known window function.
            core.PostWebMessageAsJson(WebBridgeProtocol.RefreshResultMessageJson(idLiteral, tokens));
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
