using System.Diagnostics;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Fachuan.Shell.Views;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;

namespace Fachuan.Shell;

/// <summary>
/// Slim top-level window coordinator. Delegates rendering, dialogs, theme tokens,
/// WebView2 bridging, sidebar virtualization, and notifications to dedicated modules.
/// </summary>
public sealed partial class MainWindow : Window
{
    private readonly AppSettings _settings;
    private readonly ThemeService _theme;
    private readonly DialogService _dialogs;
    private readonly NotificationService _notifications;
    private readonly string? _webUrl;
    private readonly string? _updateManifestUrl;
#if DEBUG
    private readonly string? _devLogin;
#endif

    private string _apiBaseUrl;
    private string? _startupConfigurationIssue;
    private AuthManager? _auth;
    private LiveCopilotApi? _api;
    private CopilotStore? _store;
    private LawyerUser? _user;
    private const double SidebarExpandedWidth = 272;
    private const double TabIndicatorGap = 2; // keep in sync with TabSwitchHost ColumnSpacing
    private bool _sidebarCollapsed;
    private bool _taskbarStreaming;
    // Explicit initializer: in Release the FrameSampler construction below is compiled out, and
    // an unassigned private field would trip CS0649 under TreatWarningsAsErrors.
    private Services.FrameSampler? _frameSampler = null;
    private bool _windowActive = true;
    private bool _hasSystemBackdrop;
    private bool _backdropRefreshQueued;
    private WebTabView? _webViewHost;
    private string? _lastSidebarActiveId;
    private string _sessionSubtitle = "";
    private bool _closed;
    // Bound queue: multiple toast/launch activations can arrive before login finishes; keep the
    // newest few instead of silently overwriting a single slot.
    private readonly Queue<NotificationActivation> _pendingNotifications = new();
    // Activations whose session id must be checked against the account's session list; held here
    // until BootBotAsync finishes loading sessions (cold-start --session / toast drained by EnterMain).
    private readonly Queue<NotificationActivation> _deferredSessionActivations = new();
    private const int MaxPendingNotifications = 4;
    private string? _approvalToastSessionId;
    private Windows.UI.ViewManagement.UISettings? _uiSettings;
    private Windows.Foundation.TypedEventHandler<Windows.UI.ViewManagement.UISettings, object>? _uiSettingsHandler;
    private EventHandler<object>? _energySaverHandler;
    private readonly TrayIconService _tray;
    private readonly TaskbarThumbBar _thumbBar;
    private bool _exiting;
    // True until BootBotAsync has restored the saved session/backend preferences: Store events raised
    // during the initial loads must not persist their default values over the user's saved ones.
    private bool _restoringBootPrefs = true;
    private readonly Dictionary<string, long> _lastRepeatSensitiveAccelMs = new();
    private const int QuickAskWidth = 580;
    private const int QuickAskHeight = 440;
    private readonly CaptureProtectionService _capture;
    private readonly SessionPrivacyService _sessionPrivacy;
    private readonly GlobalHotKeyService _hotKey;
    private readonly ClipboardGuard _clipboard;
    private Window? _quickAskWindow;
    private QuickAskPanel? _quickAskPanel;
    // The "速问" session is a throw-away backend session that belongs to one api client.
    private LiveCopilotApi? _quickAskSessionOwner;
    private string? _quickAskSessionId;
    // Deep link that arrived before login / before the session list finished loading.
    private DeepLinkTarget? _pendingDeepLink;
    // Last v2 contextSync pushed by the Web tab: the record the Web workspace is showing. Account
    // scoped like the Web cookies — dropped when the backend clients are rebuilt.
    private WebBridgeActiveContext? _lastWebContext;

    public MainWindow()
    {
        // Start the settings disk read off the UI thread and overlap it with XAML parsing.
        var settingsTask = Program.SettingsTask ?? AppSettings.LoadAsync();
        AppLogger.Checkpoint("window_ctor_begin", Program.ElapsedMs);
        InitializeComponent();
        ScreenReaderService.Attach(LiveRegion);
        TabSwitchHost.Loaded += (_, _) => SyncTabIndicator();
        TabSwitchHost.SizeChanged += (_, _) => SyncTabIndicator();
        AppLogger.Checkpoint("window_xaml_loaded", Program.ElapsedMs);
        Title = "法穿SI Copilot";

        var settingsWaitStart = Stopwatch.GetTimestamp();
        _settings = settingsTask.GetAwaiter().GetResult();
        AppLogger.Checkpoint("settings_ready", Program.ElapsedMs,
            $"wait_ms={Stopwatch.GetElapsedTime(settingsWaitStart).TotalMilliseconds:F1}");
        _theme = new ThemeService(this, RootGrid);
        _dialogs = new DialogService(RootGrid);
        _notifications = new NotificationService(_settings, HandleNotificationActivation);

        // C-03 / C-05：Release 默认指向生产 HTTPS 部署；本机开发栈只在显式
        // FACHUAN_DEBUG_LOCAL=1（或 Debug 构建）下启用。环境变量 / 历史地址均走统一校验器
        // （仅 https 或回环 http、拒 userinfo/query/fragment），非法值 fail-closed 不回退到其它 origin。
        var debugLocal = DeploymentUrl.DebugLocalEnabled(
            Environment.GetEnvironmentVariable("FACHUAN_DEBUG_LOCAL"), IsDebugBuild());
        var envApi = Environment.GetEnvironmentVariable("FACHUAN_API_BASE_URL");
        var apiResolution = DeploymentUrl.ResolveApiBaseUrl(envApi, _settings.LastServerUrl, debugLocal);
        _apiBaseUrl = apiResolution.Url;
        if (apiResolution.Issue != null)
        {
            AppLogger.Warn("startup", apiResolution.Issue);
            _startupConfigurationIssue = apiResolution.Issue;
        }
        var envWeb = Environment.GetEnvironmentVariable("FACHUAN_WEB_URL");
        var webResolution = DeploymentUrl.ResolveWebUrl(envWeb, debugLocal);
        _webUrl = webResolution.Url;
        if (webResolution.Url == null)
        {
            // Web 地址非法：不创建 WebView / 不注入 token（Web 标签页显示错误说明，Bot 不受影响）。
            AppLogger.Warn("startup", webResolution.Issue ?? "Web 地址无效");
        }
        _updateManifestUrl = Environment.GetEnvironmentVariable("FACHUAN_UPDATE_MANIFEST_URL");
#if DEBUG
        // Development-only auto login: Release builds neither read nor compile this path.
        _devLogin = DebugBuildGate.DevLogin(Environment.GetEnvironmentVariable("FACHUAN_DEV_LOGIN"), isDebugBuild: true);
#endif

        _theme.ApplyAppearanceIndex(_settings.Appearance);
        AppLogger.Checkpoint("theme_ready", Program.ElapsedMs);
        _hasSystemBackdrop = WindowService.ConfigureChrome(this, AppTitleBar, _theme);
        AppLogger.Checkpoint("chrome_ready", Program.ElapsedMs);
        ApplyRootBackground();
        WindowService.RestorePlacement(this, _settings);
        AppLogger.Checkpoint("placement_ready", Program.ElapsedMs);
        // Restore the persisted sidebar state before the main shell becomes visible.
        _sidebarCollapsed = _settings.SidebarCollapsed;
        SidebarColumn.Width = _sidebarCollapsed ? new GridLength(0) : new GridLength(SidebarExpandedWidth);

        RegisterExtraAccelerators();
        _tray = new TrayIconService(this, OnTrayOpen, OnTrayExit);
        _thumbBar = new TaskbarThumbBar(this, OnThumbBarClick);
        // Native privacy/permission services: created late so shell startup stays cheap, and none
        // of them touches Win32 until the matching setting is switched on.
        _capture = new CaptureProtectionService();
        // Nothing is loaded before login: the login gate is never protected content, so the
        // sign-out input is set before the shield switch (no hidden login frame on startup).
        _capture.SetSignedOut(true);
        _capture.RegisterWindow(this);
        _capture.SetEnabled(_settings.CaptureProtectionEnabled);
        _sessionPrivacy = new SessionPrivacyService(this);
        _sessionPrivacy.LockStateChanged += OnSessionLockChanged;
        _hotKey = new GlobalHotKeyService(this);
        _hotKey.HotKeyPressed += OnQuickAskHotKey;
        // BotChatView owns its own copy path for now; the guard instance is created here so the
        // high-sensitivity auto-clear timer exists for the lifetime of the window.
        _clipboard = new ClipboardGuard();
        ApplyGlobalHotKeySetting(announce: false);
        // When the toast platform is unavailable/disabled, fall back to a tray balloon so
        // background completions/approvals are not silently dropped.
        _notifications.SetBalloonFallback((title, body, activation) =>
            _tray.ShowBalloon(title, body, () => HandleNotificationActivation(activation)));
        try { AppWindow.Closing += OnAppWindowClosing; } catch (Exception) { }
        // Tray icon registration (Shell_NotifyIconW to Explorer) is deferred to after the first frame
        // (see InitializeAsync); EnsureVisible() still registers synchronously before hiding.

        RootGrid.ActualThemeChanged += (_, _) =>
        {
            _theme.ApplyCaptionButtons();
            ApplyRootBackground();
            ScheduleBotRefresh();
        };
        _theme.SystemThemeChanged += () =>
        {
            // Windows contrast theme toggled: drop/restore backdrop and rebuild rows so code-built
            // brushes re-resolve.
            _hasSystemBackdrop = WindowService.RefreshBackdrop(this, _theme);
            ApplyRootBackground();
            ScheduleBotRefresh();
        };
        try
        {
            // UISettings must be created on the UI thread; keep the instance for event unsubscribe.
            _uiSettings = SystemUi.UiSettings;
            _uiSettingsHandler = (_, _) => OnSystemBackdropSettingChanged();
            _uiSettings.AdvancedEffectsEnabledChanged += _uiSettingsHandler;
            _energySaverHandler = (_, _) => OnSystemBackdropSettingChanged();
            Windows.System.Power.PowerManager.EnergySaverStatusChanged += _energySaverHandler;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"Backdrop setting watchers unavailable ({ex.GetType().Name})");
        }

        Activated += (_, args) =>
        {
            _windowActive = args.WindowActivationState != WindowActivationState.Deactivated;
            if (_windowActive)
            {
                OnWindowBecameActive();
            }
            else
            {
                // Losing focus is a natural save point for the debounced draft; also clear IME
                // composition flags (TextCompositionEnded is not guaranteed on deactivate).
                BotView.FlushDraft();
                BotView.ResetImeState();
                SidebarView.ResetImeState();
                LoginView.ResetImeState();
            }
        };

        Closed += (_, _) =>
        {
            _closed = true;
            // Release the single-instance key first so a launch racing with a slow shutdown is not
            // redirected to a dying process (everything below is best-effort cleanup).
            try { Microsoft.Windows.AppLifecycle.AppInstance.GetCurrent().UnregisterKey(); } catch (Exception) { }
            // Each step below is isolated: one failing dispose must not skip the remaining cleanup.
            void Cleanup(string step, Action action)
            {
                try { action(); }
                catch (Exception ex) { AppLogger.Warn("close", $"{step} failed: {ex.GetType().Name}"); }
            }
            Cleanup("detach-closing", () => AppWindow.Closing -= OnAppWindowClosing);
            Cleanup("tray-dispose", () => _tray.Dispose());
            Cleanup("framesampler", () =>
            {
                _frameSampler?.Dispose();
                _frameSampler = null;
            });
            Cleanup("ui-settings", () =>
            {
                if (_uiSettings != null && _uiSettingsHandler != null)
                {
                    _uiSettings.AdvancedEffectsEnabledChanged -= _uiSettingsHandler;
                }
            });
            Cleanup("energy-saver", () =>
            {
                if (_energySaverHandler != null)
                {
                    Windows.System.Power.PowerManager.EnergySaverStatusChanged -= _energySaverHandler;
                }
            });
            Cleanup("min-size", () => WindowService.StopTrackingMinimumSize(this));
            Cleanup("placement", () => WindowService.SavePlacement(this, _settings));
            Cleanup("theme", () => _theme.Detach());
            Cleanup("a11y", () => ScreenReaderService.Detach());
            Cleanup("bot-timers", () => BotView.StopTimers());
            Cleanup("web-auth", () => _webViewHost?.DetachAuth());
            Cleanup("web-close", () => _webViewHost?.Close());
            Cleanup("quick-ask", CloseQuickAskWindow);
            Cleanup("capture", () => _capture.Dispose());
            Cleanup("privacy", () => _sessionPrivacy.Dispose());
            Cleanup("hotkey", () => _hotKey.Dispose());
            Cleanup("clipboard", () => _clipboard.Dispose());
            Cleanup("backend", DisposeBackendClients);
            Cleanup("notifications", () => _notifications.Dispose());
            Cleanup("dialogs", () => _dialogs.Dispose());
            Cleanup("thumbbar", () => _thumbBar.Dispose());
            Cleanup("taskbar", () => TaskbarProgress.Clear(this));
            App.ClearWindowReference(this);
        };

        WireViews();
#if DEBUG
        if (AppDiagnostics.Enabled && Environment.GetEnvironmentVariable("FACHUAN_FRAME_DIAG") == "1")
        {
            var hz = double.TryParse(Environment.GetEnvironmentVariable("FACHUAN_REFRESH_HZ"), out var parsedHz) && parsedHz > 1
                ? parsedHz
                : 60.0;
            _frameSampler = new Services.FrameSampler(hz, DispatcherQueue);
        }
#endif
        _notifications.Initialize();
        AppLogger.Checkpoint("notify_ready", Program.ElapsedMs);
        AppLogger.Checkpoint("window_ctor_complete", Program.ElapsedMs);
        AppLogger.RunSafe(InitializeAsync, "init");
    }

    private bool _botRefreshScheduled;

    /// <summary>
    /// Coalesces theme/settings-triggered row rebuilds into one low-priority UI pass so switching
    /// theme (which fires both ActualThemeChanged and SystemThemeChanged / settings callback) rebuilds once.
    /// </summary>
    private void ScheduleBotRefresh()
    {
        if (_botRefreshScheduled) return;
        _botRefreshScheduled = true;
        if (!DispatcherQueue.SafeEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            _botRefreshScheduled = false;
            if (_store != null && MainRoot.Visibility == Visibility.Visible)
            {
                BotView.RefreshAll();
            }
        }))
        {
            _botRefreshScheduled = false; // queue shut down: let a later refresh schedule again
        }
    }

    /// <summary>
    /// Close-to-tray: cancel the close and hide the window while the tray icon can restore it.
    /// Must stay synchronous (no awaits / ContentDialog inside Closing).
    /// </summary>
    private void OnAppWindowClosing(AppWindow sender, AppWindowClosingEventArgs args)
    {
        if (_exiting || !_settings.CloseToTray || TrayIconService.IsSessionShuttingDown())
        {
            // The HWND is still valid here: restore WDA_NONE for every shielded window before the
            // window is destroyed (a destroyed HWND can no longer be restored).
            _capture.RestoreAll();
            // Really exiting (explicit exit / CloseToTray off / OS shutdown): arm a last-resort
            // watchdog so a wedged WebView2/native cleanup cannot leave a zombie process.
            App.BeginExitWatchdog(TimeSpan.FromSeconds(15));
            // Dispose before the HWND goes away so the shell icon cannot be left behind.
            _tray.Dispose();
            return;
        }
        if (!_tray.EnsureVisible())
        {
            _tray.Dispose();
            AppLogger.Warn("tray", "Tray unavailable; allowing close");
            return;
        }
        args.Cancel = true;
        WindowService.SavePlacement(this, _settings);
        BotView.FlushDraft();
        try
        {
            AppWindow.Hide();
        }
        catch (Exception ex)
        {
            args.Cancel = false;
            AppLogger.Warn("tray", $"Hide failed: {ex.GetType().Name}");
            return;
        }
        _windowActive = false; // background completions/approvals must still raise toasts
        _webViewHost?.SetActive(false);
        BotView.SuspendForTray();
        BotView.ResetImeState();
        SidebarView.ResetImeState();
        LoginView.ResetImeState();
    }

    private void OnTrayOpen()
    {
        if (_closed || _exiting) return;
        WindowService.BringToForeground(this);
        // Same reconciliation as ActivateExistingWindow: if Activated did not fire, still resume
        // rendering and refresh the window-active state.
        SyncActivationState();
    }

    private void OnTrayExit()
    {
        if (_closed || _exiting) return;
        _exiting = true;
        App.BeginExitWatchdog(TimeSpan.FromSeconds(15));
        _tray.Dispose();
        Close();
    }

    private void OnWindowBecameActive()
    {
        if (_closed) return;
        // The user is back in the window: don't leave stale completion toasts behind.
        BotView.ResumeFromTray();
        _notifications.RemoveChatToasts();
        if (_webViewHost is { Visibility: Visibility.Visible } && MainRoot.Visibility == Visibility.Visible)
        {
            _webViewHost.SetActive(true);
        }
        // Taskbar progress changes made while hidden may not have reached the shell; re-apply.
        _taskbarStreaming = false;
        UpdateTaskbarProgress(_store?.IsStreaming == true);
    }

    /// <summary>
    /// Reconciles window-active state against the real foreground window. WASDK #6579: after a
    /// RedirectActivationToAsync the Activated/Deactivated events may not fire, leaving
    /// <c>_windowActive</c> stale (toasts/taskbar would misbehave). Called after ActivateExistingWindow.
    /// </summary>
    internal void SyncActivationState()
    {
        if (_closed) return;
        if (WindowService.IsForeground(this))
        {
            _windowActive = true;
            OnWindowBecameActive();
        }
    }

    private void OnSystemBackdropSettingChanged()
    {
        if (!DispatcherQueue.HasThreadAccess)
        {
            DispatcherQueue.TryEnqueue(OnSystemBackdropSettingChanged);
            return;
        }
        if (_closed || _backdropRefreshQueued) return;
        // UISettings + PowerManager can fire back-to-back; coalesce to one probe per dispatcher turn.
        _backdropRefreshQueued = true;
        if (!DispatcherQueue.SafeEnqueue(() =>
        {
            _backdropRefreshQueued = false;
            if (_closed) return;
            _hasSystemBackdrop = WindowService.RefreshBackdrop(this, _theme);
            ApplyRootBackground();
        }))
        {
            _backdropRefreshQueued = false;
        }
    }

    /// <summary>
    /// RootGrid stays transparent so Mica/Acrylic shows through; when no system backdrop
    /// is supported (e.g. Windows 10 without Acrylic), paint an opaque themed fallback.
    /// </summary>
    private void ApplyRootBackground()
    {
        if (_hasSystemBackdrop)
        {
            RootGrid.Background = new Microsoft.UI.Xaml.Media.SolidColorBrush(Microsoft.UI.Colors.Transparent);
            return;
        }
        RootGrid.Background = _theme.Brush("FachuanWindowBackground");
    }

    private void WireViews()
    {
        LoginView.ServerUrl = _apiBaseUrl;
        LoginView.LoginSubmitted += (server, username, password) =>
            AppLogger.RunSafe(() => DoLoginFromFormAsync(server, username, password), "auth");

        BotView.Initialize(this, _theme, _dialogs, () => Initial(_user?.RealName ?? _user?.Username));
        // MAC-04: every copy surface in BotChatView goes through the clipboard guard so the
        // Settings toggle (history/cloud exclusion + 60s auto-clear) has a real effect.
        BotView.CopyTextProvider = CopyTextWithGuard;
        SidebarView.Initialize(_theme);
        BotView.SessionTitleChanged += title =>
        {
            _sessionSubtitle = TitleBarSubtitle(title);
            if (BotPanel.Visibility == Visibility.Visible)
            {
                try { AppTitleBar.Subtitle = _sessionSubtitle; } catch (Exception) { }
            }
            // Taskbar preview tooltip carries the full session title (not the 24-char bar subtitle).
            _thumbBar.SetTooltip(string.IsNullOrWhiteSpace(title) ? null : $"法穿SI Copilot — {title.Trim()}");
        };

        SidebarView.SessionSelected += sessionId =>
        {
            if (_store != null) AppLogger.RunSafe(() => _store.SelectSessionAsync(sessionId), "bot");
        };
        SidebarView.NewSessionRequested += scope =>
        {
            if (_store != null) AppLogger.RunSafe(() => _store.CreateSessionAsync("", null, scope), "bot");
        };
        SidebarView.RenameRequested += session => AppLogger.RunSafe(() => PromptRenameAsync(session), "bot");
        SidebarView.DeleteRequested += session => AppLogger.RunSafe(() => ConfirmDeleteAsync(session), "bot");
        BotView.SettingsRequested += () =>
        {
            if (!_closed && !_dialogs.HasOpenDialog) AppLogger.RunSafe(ShowSettingsAsync, "settings");
        };
        SidebarView.SettingsRequested += () =>
        {
            // Same modal guard as the Ctrl+, accelerator: never stack Settings over a dialog.
            if (!_closed && !_dialogs.HasOpenDialog) AppLogger.RunSafe(ShowSettingsAsync, "settings");
        };
        SidebarView.LogoutRequested += () => AppLogger.RunSafe(LogoutAsync, "auth");

    }

    /// <summary>
    /// Creates the WebView2 host lazily on first use. Its XAML (including a WebView2 control)
    /// is otherwise parsed during <see cref="InitializeComponent"/> before the first frame.
    /// </summary>
    private WebTabView EnsureWebViewHost()
    {
        if (_webViewHost != null) return _webViewHost;
        var host = new WebTabView { Visibility = Visibility.Collapsed };
        _webViewHost = host;
        host.LogoutFromWebRequested += () => AppLogger.RunSafe(LogoutAsync, "auth");
        host.TokenUpdateVerified = HandleVerifiedWebTokenUpdateAsync;
        host.AcceleratorGestureRequested += HandleWebAcceleratorGesture;
        // The host is created once per window, so this subscription survives every account switch.
        host.ContextSynced += HandleWebContextSynced;
        MainRoot.Children.Add(host);
        if (_auth != null) host.Configure(_auth, _apiBaseUrl, _webUrl);
        return host;
    }

    private void CreateBackendClients(string baseUrl, bool clearDrafts = false, TokenPair? seedTokens = null)
    {
        DisposeBackendClients();
        // A logout disposes the old store first (its Dispose flushes the pending draft once more);
        // only then wipe drafts so nothing from the previous account survives into the new store.
        if (clearDrafts) new DraftStorage().ClearAll();
        _restoringBootPrefs = true;
        _lastSidebarActiveId = null;
        _apiBaseUrl = TrimSlash(baseUrl);
        _auth = new AuthManager(_apiBaseUrl);
        // A Web account switch already verified the candidate pair with /organization/me; seed it
        // before the API client/store are created so the first request of the new account uses it
        // (SaveTokensAsync persists synchronously and raises TokenChanged; no subscribers act on a
        // non-null pair). Logout/login pass null and keep their existing flow.
        if (seedTokens != null) _ = _auth.SaveTokensAsync(seedTokens);
        _auth.TokenChanged += OnAuthTokenChanged;
        _api = new LiveCopilotApi(_apiBaseUrl, _auth);
        _store = new CopilotStore(_api, _auth);
        _store.Changed += OnStoreChanged;
        _store.PumpFaulted += ex => AppLogger.Error("bot", "Stream pump faulted", ex, includeStack: true);
        _webViewHost?.Configure(_auth, _apiBaseUrl, _webUrl);
        BotView.BindStore(_store);
    }

    /// <summary>
    /// C-11: a Web bridge tokenUpdate was verified against /organization/me. Same-account refresh
    /// only saves the pair (no cleanup); a different account rebuilds the native clients and strips
    /// the previous account's sessions/drafts/toasts so it can never be inherited by the new one.
    /// </summary>
    private Task<TokenUpdateDecision> HandleVerifiedWebTokenUpdateAsync(LawyerUser verified, TokenPair candidate)
    {
        if (_closed) return Task.FromResult(TokenUpdateDecision.Reject);
        var action = AccountIdentity.DecideWebTokenUpdate(_user, verified);
        if (action == WebTokenUpdateAction.Reject)
        {
            AppLogger.Warn("web", "Ignored verified tokenUpdate: no active account or inactive user");
            return Task.FromResult(TokenUpdateDecision.Reject);
        }
        if (action == WebTokenUpdateAction.SameAccount)
        {
            // Normal refresh/rotation: keep sessions, drafts and the active turn untouched.
            return Task.FromResult(TokenUpdateDecision.Save);
        }
        return Task.FromResult(SwitchAccountFromWeb(verified, candidate)
            ? TokenUpdateDecision.Saved
            : TokenUpdateDecision.Reject);
    }

    /// <summary>
    /// Rebuilds the native account scope for a Web-initiated account switch (Web page already holds
    /// the new tokens). Mirrors the native logout cleanup, but does not clear WebView cookies or
    /// navigate away: the Web page is the source of the new login and keeps its own storage.
    /// Drafts are not account-namespaced on Windows yet, so the previous account's archive is wiped
    /// exactly like logout - an unsent draft from account A must not surface in account B.
    /// </summary>
    private bool SwitchAccountFromWeb(LawyerUser verified, TokenPair candidate)
    {
        try
        {
            AppLogger.Breadcrumb("auth", "web tokenUpdate account switch");
            BotView.StopTimers();
            BotView.ResetImeState();
            SidebarView.ResetImeState();
            _approvalToastSessionId = null;
            _pendingNotifications.Clear();
            _deferredSessionActivations.Clear();
            _pendingDeepLink = null;
            _notifications.RemoveApprovalToast();
            _notifications.RemoveChatToasts();
            // The previous account's last-session pointer must never be restored into the new one.
            if (_settings.LastSessionId != null)
            {
                _settings.LastSessionId = null;
                _settings.Save();
            }
            CreateBackendClients(_apiBaseUrl, clearDrafts: true, seedTokens: candidate);
            _user = verified;
            var name = string.IsNullOrWhiteSpace(verified.RealName) ? verified.Username : verified.RealName!;
            // Reset wipes sessions/search/badge/scope menu; then stamp the new account's badge.
            SidebarView.ResetForAccountSwitch();
            SidebarView.SetUser(name, Initial(name));
            _sessionSubtitle = "";
            try { AppTitleBar.Subtitle = ""; } catch (Exception) { }
            _thumbBar.SetTooltip(null);
            AppLogger.RunSafe(BootBotAsync, "bot");
            return true;
        }
        catch (Exception ex)
        {
            AppLogger.Error("auth", "Web account switch failed", ex, includeStack: true);
            return false;
        }
    }

    private void DisposeBackendClients()
    {
        if (_store != null)
        {
            _store.Changed -= OnStoreChanged;
            var store = _store;
            _store = null;
            try { store.Dispose(); } catch (Exception ex) { AppLogger.Warn("bot", $"Store dispose failed: {ex.GetType().Name}"); }
        }
        var api = _api;
        _api = null;
        // The quick-ask session belongs to the api client that created it (logout / account switch).
        _quickAskSessionOwner = null;
        _quickAskSessionId = null;
        try { api?.Dispose(); } catch (Exception ex) { AppLogger.Warn("bot", $"Api dispose failed: {ex.GetType().Name}"); }
        // The Web page context belongs to the account being torn down (the Web view clears its own
        // LastActiveContext in ClearSessionAsync).
        _lastWebContext = null;
        var auth = _auth;
        _auth = null;
        if (auth != null) auth.TokenChanged -= OnAuthTokenChanged;
        try { auth?.Dispose(); } catch (Exception ex) { AppLogger.Warn("auth", $"Auth dispose failed: {ex.GetType().Name}"); }
    }

    /// <summary>
    /// A 401 on refresh makes AuthManager clear the DPAPI token file and raise TokenChanged(null).
    /// Wipe the encrypted draft archive (and its backups) and, when a session is active, return
    /// to the login gate so the expired account's unsent text cannot resurface. Always marshalled
    /// to the dispatcher because AuthManager raises TokenChanged synchronously under its state
    /// lock; the re-check there also prevents a late queued clear from wiping a fresh login.
    /// Explicit logout is guarded by LogoutAsync's _loggingOut flag (its own AuthManager.LogoutAsync
    /// also raises null); startup restore runs with _user==null and only needs the draft wipe.
    /// </summary>
    private void OnAuthTokenChanged(TokenPair? pair)
    {
        if (pair != null || _loggingOut || _closed) return;
        if (!DispatcherQueue.SafeEnqueue(() => AppLogger.RunSafe(HandleAuthClearedAsync, "auth")))
        {
            AppLogger.Warn("auth", "Auth-cleared cleanup dropped: dispatcher unavailable");
        }
    }

    private async Task HandleAuthClearedAsync()
    {
        if (_closed || _loggingOut) return;
        var auth = _auth;
        if (auth != null)
        {
            var tokens = await auth.CurrentTokensAsync();
            // Re-check after the await: a fresh login may have replaced the auth manager or saved
            // new tokens while this queued cleanup was waiting; never wipe a live session.
            if (!ReferenceEquals(_auth, auth)) return;
            if (tokens != null && (!string.IsNullOrEmpty(tokens.Access) || !string.IsNullOrEmpty(tokens.Refresh))) return;
        }
        AppLogger.Breadcrumb("auth", "token cleared by auth failure");
        if (_user != null)
        {
            // Active session: the full logout path returns to the login gate, clears the Web
            // session and wipes drafts via CreateBackendClients(clearDrafts: true).
            await LogoutAsync();
            return;
        }
        // Pre-login (restore rejected by the server): no shell session to tear down, just wipe.
        try { new DraftStorage().ClearAll(); }
        catch (Exception ex) { AppLogger.Warn("auth", $"Draft clear after auth failure failed: {ex.GetType().Name}"); }
    }

    private async Task InitializeAsync()
    {
        // Let the window paint its first frame before any backend client / credential disk work.
        await WaitForFirstFrameAsync();
        if (_closed) return;

        // Defer tray registration (cross-process Shell_NotifyIconW) until after the first frame.
        if (DispatcherQueue.SafeEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            if (_closed) return;
            if (!_tray.Show()) AppLogger.Warn("tray", "Tray icon not registered yet; will retry on close");
            if (!_thumbBar.EnsureAdded()) AppLogger.Warn("thumbbar", "Taskbar thumbnail buttons not added yet (will retry on TaskbarButtonCreated)");
            AppLogger.Checkpoint("tray_ready", Program.ElapsedMs);
        }))
        {
        }

        // A corrupt or newer-version settings.json was backed up during Load: tell the user once
        // (non-blocking/queued through DialogService so login is not delayed).
        if (_settings.LoadNotice is { } loadNotice)
        {
            AppLogger.RunSafe(() => ShowSettingsNoticeAsync(loadNotice), "settings");
        }

        if (_startupConfigurationIssue != null)
        {
            AppLogger.Warn("startup", _startupConfigurationIssue);
        }
        try
        {
            CreateBackendClients(_apiBaseUrl);
        }
        catch (Exception ex)
        {
            LoginView.SetError(ex.Message);
            ShowLogin();
            return;
        }
        AppLogger.Checkpoint("clients_ready", Program.ElapsedMs);

#if DEBUG
        if (DebugBuildGate.TryParseDevLogin(_devLogin, isDebugBuild: true, out var devUser, out var devPass))
        {
            if (_closed) return;
            await DoLoginAsync(devUser, devPass);
            return;
        }

#endif
        if (_closed) return;
        var auth = _auth;
        // FileCredentialStore.Load (ReadAllBytes + DPAPI Unprotect + JSON) moves off the UI thread.
        var restored = auth != null ? await Task.Run(() => auth.RestoreSessionAsync()) : null;
        AppLogger.Checkpoint("restore_session_done", Program.ElapsedMs, $"outcome={(restored != null ? "restored" : "login")}");
        if (_closed) return;
        if (restored != null && ReferenceEquals(_auth, auth))
        {
            EnterMain(restored);
            return;
        }
        ShowLogin();
        if (_startupConfigurationIssue != null)
        {
            // 环境变量 / 历史服务器地址非法时显式提示（不回显敏感信息，仅说明原因与已回退的默认值）。
            LoginView.SetError($"{_startupConfigurationIssue}；已使用 {_apiBaseUrl}。", announcePrefix: "");
        }
    }

    private async Task ShowSettingsNoticeAsync(AppSettings.SettingsLoadNotice notice)
    {
        if (_closed) return;
        var future = notice.Kind == "future";
        var backup = notice.BackupFileName ?? "（备份失败）";
        var dialog = new ContentDialog
        {
            Title = future ? "设置文件来自更新版本" : "设置文件已损坏",
            Content = new TextBlock
            {
                TextWrapping = TextWrapping.Wrap,
                Text = future
                    ? $"检测到更新版本（v{notice.FutureVersion}）写入的设置，已备份为 {backup}，本次使用默认设置。"
                    : $"设置文件无法读取，已备份为 {backup}，本次使用默认设置。",
            },
            PrimaryButtonText = "打开配置目录",
            CloseButtonText = "知道了",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await _dialogs.ShowAsync(dialog, FocusPrimarySurface) == ContentDialogResult.Primary)
        {
            try
            {
                Process.Start(new ProcessStartInfo { FileName = AppLogger.AppDataDirectory, UseShellExecute = true });
            }
            catch (Exception ex)
            {
                AppLogger.Warn("settings", $"Open data dir failed: {ex.GetType().Name}");
            }
        }
    }

    /// <summary>
    /// Resolves after the first rendered frame (or a 1.5s fallback for occluded windows, or when
    /// the window closes during startup).
    /// </summary>
    private Task WaitForFirstFrameAsync()
    {
        var tcs = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        bool done = false;
        void Cleanup()
        {
            CompositionTarget.Rendered -= OnRendered;
            Closed -= OnClosed;
        }
        void OnRendered(object? sender, RenderedEventArgs args)
        {
            if (done || !RootGrid.IsLoaded) return;
            done = true;
            AppLogger.Checkpoint("first_frame", Program.ElapsedMs, "frame=rendered");
            Cleanup();
            tcs.TrySetResult();
        }
        void OnClosed(object sender, WindowEventArgs args)
        {
            done = true;
            Cleanup();
            tcs.TrySetCanceled();
        }
        CompositionTarget.Rendered += OnRendered;
        Closed += OnClosed;
        // Fallback callback must marshal back to the UI thread: both WinUI events and `done`
        // are UI-thread only (unsubscribing from a worker can throw RPC_E_WRONG_THREAD and leave
        // the TCS pending forever).
        var queue = DispatcherQueue;
        _ = Task.Delay(1500).ContinueWith(_ =>
        {
            try
            {
                if (!queue.TryEnqueue(() =>
                {
                    if (done) return;
                    done = true;
                    AppLogger.Checkpoint("first_frame", Program.ElapsedMs, "frame=timeout");
                    Cleanup();
                    tcs.TrySetResult();
                }))
                {
                    // Queue already shut down: complete anyway so startup never hangs.
                    tcs.TrySetResult();
                }
            }
            catch (Exception ex)
            {
                // Never leave the startup await hanging on a closed dispatcher.
                AppLogger.Warn("startup", $"first-frame fallback failed: {ex.GetType().Name}");
                tcs.TrySetResult();
            }
        }, TaskScheduler.Default);
        return tcs.Task;
    }

    // MARK: - Auth flow

    private async Task DoLoginFromFormAsync(string serverUrl, string username, string password)
    {
        if (!DeploymentUrl.TryValidate(serverUrl, out var normalized, out var urlError))
        {
            LoginView.SetError(urlError);
            ShowLogin();
            LoginView.FocusServer();
            return;
        }
        if (_auth == null || _api == null || _store == null
            || (!string.IsNullOrEmpty(normalized) && normalized != _apiBaseUrl))
        {
            try
            {
                CreateBackendClients(normalized);
            }
            catch (Exception ex)
            {
                // Malformed server URL used to escape to RunSafe and vanish silently.
                AppLogger.Error("auth", "CreateBackendClients failed", ex, includeStack: true);
                LoginView.SetError("登录失败，请检查服务器地址与网络后重试");
                ShowLogin();
                LoginView.FocusServer();
                return;
            }
        }
        await DoLoginAsync(username, password);
    }

    private async Task DoLoginAsync(string username, string password)
    {
        if (_auth == null) return;
        LoginView.SetError(null);
        LoginView.SetBusy(true);
        LawyerUser? user = null;
        try
        {
            user = await _auth.LoginAsync(username, password);
        }
        catch (FachuanException ex)
        {
            LoginView.SetError(ex.Kind == ErrorKind.Unauthorized ? "用户名或密码错误" : ex.Message);
            ShowLogin();
        }
        catch (OperationCanceledException)
        {
            // Cancellation must not leave the form permanently busy: cleanup lives in finally.
            AppLogger.Info("auth", "Login cancelled");
        }
        catch (Exception ex)
        {
            // Malformed server URL etc. used to escape to RunSafe and vanish silently.
            AppLogger.Error("auth", "Login failed (unexpected)", ex, includeStack: true);
            LoginView.SetError("登录失败，请检查服务器地址与网络后重试");
            ShowLogin();
        }
        finally
        {
            LoginView.SetBusy(false);
        }
        // ShowLogin() inside the catch called FocusFirst() while the form fields were still
        // disabled (busy): Focus() was a no-op. Now that the fields are re-enabled, focus the
        // username box so the reader/keyboard stays on the form after a failed login.
        if (user == null && !_closed && LoginView.Visibility == Visibility.Visible)
        {
            LoginView.FocusFirst();
        }
        if (user != null)
        {
            // Post-login steps run outside the catch: only the network/auth call can produce a
            // login-error banner; a failure while saving settings/entering main surfaces as-is.
            _settings.LastServerUrl = _apiBaseUrl;
            _settings.Save();
            LoginView.ClearPassword();
            EnterMain(user);
        }
    }

    private bool _loggingOut;
    private string? _logoutCredentialWarning;

    private async Task LogoutAsync()
    {
        if (_loggingOut) return;
        _loggingOut = true;
        try
        {
            BotView.StopTimers();
            _approvalToastSessionId = null;
            _pendingNotifications.Clear();
            _deferredSessionActivations.Clear();
            _pendingDeepLink = null;
            _notifications.RemoveApprovalToast();
            _notifications.RemoveChatToasts();
            // Clear the Web session and the local credentials in separate try blocks: a WebView2
            // failure must never skip wiping the DPAPI token file (otherwise the next start
            // would silently restore the logged-in session).
            try
            {
                if (_webViewHost != null) await _webViewHost.ClearSessionAsync();
            }
            catch (Exception ex)
            {
                AppLogger.Error("auth", "Clear web session failed", ex, includeStack: true);
            }
            if (_closed) return;
            try
            {
                if (_auth != null) await _auth.LogoutAsync();
            }
            catch (Exception ex)
            {
                AppLogger.Error("auth", "Auth logout failed", ex, includeStack: true);
                if (ex is FachuanException { Kind: ErrorKind.Storage })
                {
                    // Credential file could not be removed: warn after the login form is shown.
                    _logoutCredentialWarning = "已退出登录，但本机凭证未能清除；请检查配置目录权限，避免下次启动自动登录";
                    AppLogger.Breadcrumb("auth", "logout credential clear failed");
                }
            }
            if (_closed) return;
        }
        catch (Exception ex)
        {
            AppLogger.Error("auth", "Logout failed", ex, includeStack: true);
        }
        finally
        {
            _loggingOut = false;
            _user = null;
            if (!_closed)
            {
                // Clear the sidebar and session-derived chrome before any await/rebuild: a clear
                // failure in CreateBackendClients below must still not leave the previous
                // account's sessions, search query or badge on screen (audit R1 T1).
                SidebarView.ResetForAccountSwitch();
                _sessionSubtitle = "";
                _thumbBar.SetTooltip(null);
                var rebuildFailed = false;
                try
                {
                    CreateBackendClients(_apiBaseUrl, clearDrafts: true);
                }
                catch (Exception ex)
                {
                    // Never leave the user on a dead shell with null clients: rebuild failed, but the
                    // login form must still be usable (DoLogin retries CreateBackendClients if needed).
                    AppLogger.Error("auth", "Recreate clients after logout failed", ex, includeStack: true);
                    rebuildFailed = true;
                    LoginView.SetError("服务暂时不可用，请重试");
                }
                ShowLogin();
                if (rebuildFailed)
                {
                    // Keep the rebuild-failure message; don't overwrite it with a stale credential warning.
                    _logoutCredentialWarning = null;
                }
                else if (_logoutCredentialWarning is { } warning)
                {
                    _logoutCredentialWarning = null;
                    LoginView.SetError(warning, announcePrefix: "");
                }
            }
        }
    }

    // MARK: - Views & Tabs

    private void ShowLogin()
    {
        if (_closed) return;
        // Wipe every per-account sidebar field before the login gate is shown: a failed login or
        // account switch must never flash the previous account's session titles, search text or
        // user badge (audit R1 T1). Idempotent, so LogoutAsync's finally path may also call it.
        SidebarView.ResetForAccountSwitch();
        try { AppTitleBar.Subtitle = ""; } catch (Exception) { }
        LoginView.Visibility = Visibility.Visible;
        MainRoot.Visibility = Visibility.Collapsed;
        _webViewHost?.SetActive(false);
        // Signed out: the shield must not survive a logout (Core restores every ledger window).
        _capture.SetSignedOut(true);
        AppTitleBar.IsPaneToggleButtonVisible = false;
        BotTabButton.Visibility = Visibility.Collapsed;
        WebTabButton.Visibility = Visibility.Collapsed;
        TabSwitchTrack.Visibility = Visibility.Collapsed;
        StreamingIndicator.Visibility = Visibility.Collapsed;
        UpdateTaskbarProgress(false);
        LoginView.FocusFirst();
        AppLogger.Checkpoint("login_shown", Program.ElapsedMs);
    }

    private void EnterMain(LawyerUser user)
    {
        if (_closed) return;
        AppLogger.Breadcrumb("nav", "enter_main");
        _user = user;
        LoginView.Visibility = Visibility.Collapsed;
        MainRoot.Visibility = Visibility.Visible;
        AppTitleBar.IsPaneToggleButtonVisible = true;
        BotTabButton.Visibility = Visibility.Visible;
        WebTabButton.Visibility = Visibility.Visible;
        TabSwitchTrack.Visibility = Visibility.Visible;

        var name = string.IsNullOrWhiteSpace(user.RealName) ? user.Username : user.RealName!;
        SidebarView.SetUser(name, Initial(name));
        // Restore the last-used tab (WebView host is created lazily on demand; tokens are ready here).
        if (_settings.ActiveTab == "web")
        {
            ShowWebTab();
            FocusWebTabContent();
        }
        else
        {
            ShowBotTab();
            BotView.FocusComposer();
        }
        AppLogger.Checkpoint("main_shown", Program.ElapsedMs);
        _capture.SetSignedOut(false);
        ApplyPrivacyShields();
        while (_pendingNotifications.Count > 0)
        {
            ApplyNotificationActivation(_pendingNotifications.Dequeue());
        }
        if (_pendingDeepLink is { } pendingDeepLink)
        {
            _pendingDeepLink = null;
            ApplyDeepLink(pendingDeepLink);
        }
        AppLogger.RunSafe(BootBotAsync, "bot");
    }

    private static async Task LoadScopeOptionsQuietAsync(CopilotStore store)
    {
        try
        {
            await store.LoadScopeOptionsAsync();
            AppLogger.Checkpoint("scope_options_done", Program.ElapsedMs);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("boot", $"Scope options load failed: {ex.GetType().Name}");
        }
    }

    /// <summary>
    /// Preloads the data only the skills/MCP dialog, task center and usage surfaces read. Each
    /// store load already swallows its own failures, so this only logs the timing.
    /// </summary>
    private static async Task PreloadSecondaryAsync(CopilotStore store)
    {
        try
        {
            await Task.WhenAll(
                store.LoadApprovalModeAsync(),
                store.LoadSkillsAsync(),
                store.LoadMcpServersAsync(),
                store.LoadUsageAsync());
            AppLogger.Checkpoint("secondary_data_done", Program.ElapsedMs);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("boot", $"Secondary load failed: {ex.GetType().Name}");
        }
    }

    private async Task BootBotAsync()
    {
        var store = _store;
        if (store == null) return;
        // Snapshot before awaiting: Store events raised by the loads below are posted to the UI
        // queue ahead of this continuation, and while _restoringBootPrefs is true they must not
        // write defaults back into settings.json.
        var savedSession = _settings.LastSessionId;
        var savedBackend = _settings.LastBackend;
        var savedModel = _settings.LastModel;
        var savedThinking = _settings.LastThinking;
        try
        {
            // Scope options are not needed to pick/load a session: fetch them off the critical path
            // (the existing ScopeOptions store event fills the menu when they arrive).
            _ = LoadScopeOptionsQuietAsync(store);
            // Skills / MCP / approval mode / usage are only needed by dialogs and badges: preload
            // them off the critical path as well (each load is best-effort and never throws).
            _ = PreloadSecondaryAsync(store);
            // Two independent GETs run in parallel; SelectSessionAsync still runs afterwards
            // because it depends on Backends being loaded.
            await Task.WhenAll(
                store.LoadSessionsAsync(),
                store.LoadBackendsAsync());
            AppLogger.Checkpoint("bootbot_requests_done", Program.ElapsedMs);
            if (!ReferenceEquals(_store, store)) return;
            store.ApplySavedPreferences(savedBackend, savedModel, savedThinking);
            var sessions = store.GetSessionsSnapshot();
            if (store.ActiveSessionId == null && sessions.Count > 0)
            {
                var target = sessions.FirstOrDefault(s => s.SessionId == savedSession) ?? sessions[0];
                await store.SelectSessionAsync(target.SessionId);
            }
            if (!ReferenceEquals(_store, store)) return;
            SidebarView.UpdateSessions(store.GetSessionsSnapshot(), store.ActiveSessionId);
            _lastSidebarActiveId = store.ActiveSessionId;
            AppLogger.Checkpoint("bootbot_selected", Program.ElapsedMs);
            BotView.RefreshAll();
            // Persist the effective state once restore is done (also covers notification-selected sessions).
            _restoringBootPrefs = false;
            PersistLastSession(store.ActiveSessionId);
            PersistBackendPreferences(store);
            AppLogger.Checkpoint("bootbot_done", Program.ElapsedMs);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("boot", $"BootBot failed: {ex.GetType().Name}");
        }
        finally
        {
            // Never leave the flag stuck true: a non-FachuanException (e.g. ObjectDisposedException
            // during logout) would otherwise disable all later preference persistence for this store.
            if (ReferenceEquals(_store, store))
            {
                _restoringBootPrefs = false;
                // Activations held while sessions were loading (cold-start --session / toast drained
                // by EnterMain) are checked against the now-loaded current-account session list.
                while (!_closed && _deferredSessionActivations.Count > 0)
                {
                    ApplyNotificationActivation(_deferredSessionActivations.Dequeue());
                }
                // A cold-start deep link to a session could only be membership-checked once the
                // account's session list is in: run it now.
                if (!_closed && _pendingDeepLink is { } pendingDeepLink)
                {
                    _pendingDeepLink = null;
                    ApplyDeepLink(pendingDeepLink);
                }
            }
        }
    }

    private void ShowBotTab(bool persist = false)
    {
        var wasInWeb = _webViewHost != null && IsFocusWithin(FocusedElement(), _webViewHost);
        // WebView2 focus may live in a child HWND and not be reported by FocusManager; fall back
        // to the tab state so switching back to Bot always lands in the composer.
        if (WebTabButton.IsChecked == true) wasInWeb = true;
        BotTabButton.IsChecked = true;
        WebTabButton.IsChecked = false;
        SyncTabIndicator();
        BotPanel.Visibility = Visibility.Visible;
        BotPanel.Opacity = 1; // 0->1 tweened by OpacityTransition; instant when animations are off
        if (_webViewHost != null)
        {
            _webViewHost.Visibility = Visibility.Collapsed;
            _webViewHost.SetActive(false);
        }
        AppTitleBar.IsPaneToggleButtonVisible = true;
        try { AppTitleBar.Subtitle = _sessionSubtitle; } catch (Exception) { }
        if (persist) PersistActiveTab("bot");
        // Re-apply the pinned-to-bottom scroll now that the Bot panel participates in layout again.
        BotView.EnsureTailVisible();
        if (wasInWeb) BotView.FocusComposer();
    }

    /// <summary>
    /// Switches to the Web tab and, when the destination resolved to a site-relative route, asks the
    /// Web host to open it. Navigation is best-effort: <see cref="WebTabView.Navigate"/> queues the
    /// route when the app document is not up yet and logs its own refusals.
    /// </summary>
    private void ShowWebTabRoute(string? route)
    {
        if (MainRoot.Visibility != Visibility.Visible) return;
        ShowWebTab(persist: true);
        if (string.IsNullOrEmpty(route)) return;
        if (_webViewHost is { } web) AppLogger.RunSafe(() => web.Navigate(route), "web");
    }

    /// <summary>
    /// v2 <c>contextSync</c> from the Web tab (MAC-06): remembers the record the Web workspace is on
    /// for the follow-up wiring (scope capsule / task center). The log only carries the scope kind
    /// and only when the bound record actually moved — the title and selection quote are user content.
    /// </summary>
    private void HandleWebContextSynced(WebBridgeActiveContext context)
    {
        var moved = _lastWebContext?.ScopeKind != context.ScopeKind || _lastWebContext?.RefId != context.RefId;
        _lastWebContext = context;
        if (moved) AppLogger.Breadcrumb("webbridge", $"contextSync kind={context.ScopeKind}");
    }

    private void ShowWebTab(bool persist = false)
    {
        var wasInBot = IsFocusWithin(FocusedElement(), BotPanel);
        BotTabButton.IsChecked = false;
        WebTabButton.IsChecked = true;
        SyncTabIndicator();
        BotPanel.Opacity = 0; // reset while hidden so the next ShowBotTab fades in
        BotPanel.Visibility = Visibility.Collapsed;
        var web = EnsureWebViewHost();
        web.Visibility = Visibility.Visible;
        AppTitleBar.IsPaneToggleButtonVisible = false;
        try { AppTitleBar.Subtitle = ""; } catch (Exception) { }
        web.Activate();
        if (persist) PersistActiveTab("web");
        if (wasInBot) FocusWebTabContent();
    }

    /// <summary>Positions the segmented tab indicator under the checked tab (uses actual widths so
    /// text scaling keeps the highlight aligned).</summary>
    private void SyncTabIndicator()
    {
        var botWidth = BotTabButton.ActualWidth > 0 ? BotTabButton.ActualWidth : 64;
        var webWidth = WebTabButton.ActualWidth > 0 ? WebTabButton.ActualWidth : 64;
        var isWeb = WebTabButton.IsChecked == true;
        TabIndicator.Width = isWeb ? webWidth : botWidth;
        TabIndicator.Translation = isWeb
            ? new System.Numerics.Vector3((float)(botWidth + TabIndicatorGap), 0, 0)
            : System.Numerics.Vector3.Zero;
    }

    private void PersistActiveTab(string tab)
    {
        if (_settings.ActiveTab == tab) return;
        _settings.ActiveTab = tab;
        _settings.Save();
    }

    private void BotTabButton_Click(object sender, RoutedEventArgs e) => ShowBotTab(persist: true);
    private void WebTabButton_Click(object sender, RoutedEventArgs e) => ShowWebTab(persist: true);

    private void AppTitleBar_PaneToggleRequested(TitleBar sender, object args) => ToggleSidebar();

    private void ToggleSidebar()
    {
        var wasInSidebar = !_sidebarCollapsed && IsFocusWithin(FocusedElement(), SidebarView);
        _sidebarCollapsed = !_sidebarCollapsed;
        SidebarColumn.Width = _sidebarCollapsed ? new GridLength(0) : new GridLength(SidebarExpandedWidth);
        _settings.SidebarCollapsed = _sidebarCollapsed;
        _settings.Save();
        if (_sidebarCollapsed && wasInSidebar && BotPanel.Visibility == Visibility.Visible)
        {
            BotView.FocusComposer();
        }
    }

    private object? FocusedElement() =>
        RootGrid.XamlRoot is { } xr ? FocusManager.GetFocusedElement(xr) : null;

    private static bool IsFocusWithin(object? focused, DependencyObject ancestor)
    {
        for (var cur = focused as DependencyObject; cur != null; cur = VisualTreeHelper.GetParent(cur))
        {
            if (ReferenceEquals(cur, ancestor)) return true;
        }
        return false;
    }

    private void FocusWebTabContent()
    {
        if (_webViewHost is not { } web)
        {
            WebTabButton.Focus(FocusState.Programmatic);
            return;
        }
        if (web.FocusContent()) return;
        WebTabButton.Focus(FocusState.Programmatic);
        // First Web visit creates the host lazy (IsLoaded=false); retry once after layout unless
        // the user has already moved focus elsewhere.
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            if (_closed || web.Visibility != Visibility.Visible || !web.IsLoaded) return;
            var focused = FocusedElement();
            if (focused != null && !ReferenceEquals(focused, WebTabButton)) return;
            if (web.FocusContent()) return;
            WebTabButton.Focus(FocusState.Programmatic);
        });
    }

    // MARK: - Store events & desktop integration

    private void OnStoreChanged(StoreEvent evt)
    {
        void Handle()
        {
            try
            {
                HandleCore(evt);
            }
            catch (Exception ex)
            {
                // Store events are posted onto the WinUI dispatcher: an exception here would bypass
                // Application.UnhandledException and terminate the process.
                AppLogger.Error("ui-callback", "store event failed", ex, includeStack: true);
            }
        }
        // Store events are usually raised on the UI thread; run inline then instead of queueing.
        if (DispatcherQueue.HasThreadAccess) Handle();
        else DispatcherQueue.SafeEnqueue(Handle);
    }

    private void HandleCore(StoreEvent evt)
    {
        if (_store == null) return;
        var activeId = _store.ActiveSessionId;
        // Update the sidebar on session-list changes, or on Messages only when the active
        // session actually moved (streaming/tool events shouldn't reconcile O(n) every tick).
        if (evt is StoreEvent.Sessions
            || (evt is StoreEvent.Messages && activeId != _lastSidebarActiveId))
        {
            SidebarView.UpdateSessions(_store.GetSessionsSnapshot(), activeId);
            _lastSidebarActiveId = activeId;
            if (!_restoringBootPrefs) PersistLastSession(activeId);
        }
        if (evt == StoreEvent.ScopeOptions)
        {
            SidebarView.UpdateScopeOptions(_store.GetScopeOptionsSnapshot());
        }
        if (evt == StoreEvent.Backends && !_restoringBootPrefs)
        {
            PersistBackendPreferences(_store);
        }

        BotView.OnStoreEvent(evt);

        var streaming = _store.IsStreaming;
        StreamingIndicator.Visibility = streaming ? Visibility.Visible : Visibility.Collapsed;
        UpdateTaskbarProgress(streaming);

        if (evt == StoreEvent.StreamFinished)
        {
            var msgs = _store.GetMessagesSnapshot();
            var last = msgs.LastOrDefault(m => m.Role == MessageRole.Assistant);
            var failed = last?.Failed == true || _store.LastTurnOutcome == "error";
            var interrupted = last?.Truncated == true || last?.FinishReason == "cancelled" || _store.LastTurnOutcome == "cancelled";
            var outcome = failed ? "回答未完成" : interrupted ? "回答已中断" : "回答已完成";
            _notifications.Show(ToastCopy.ChatTitle,
                failed ? ToastCopy.ChatFailedBody : interrupted ? ToastCopy.ChatInterruptedBody : ToastCopy.ChatCompletedBody,
                _windowActive, kind: "chat", action: "open", sessionId: _store.ActiveSessionId ?? "");
            ScreenReaderService.Announce(outcome);
        }
        else if (evt == StoreEvent.Approvals)
        {
            var pendingApprovals = _store.GetApprovalsSnapshot();
            if (pendingApprovals.Count > 0)
            {
                var first = pendingApprovals[0];
                _approvalToastSessionId = first.SessionId;
                // C-24：审批通知只发固定通用文案，不把工具名等元数据写进系统通知中心。
                _notifications.Show(ToastCopy.ApprovalTitle, ToastCopy.ApprovalBody, _windowActive,
                    kind: "approval", action: "open-approval",
                    approvalId: first.ApprovalId, sessionId: first.SessionId ?? "");
            }
            else if (activeId == null || _approvalToastSessionId == null || _approvalToastSessionId == activeId)
            {
                // Approval resolved in the session that owns the toast: clear it from the center.
                // (Switching to a different session with no approvals must not delete the toast.)
                _approvalToastSessionId = null;
                _notifications.RemoveApprovalToast();
            }
        }
    }
    /// <summary>
    /// Routes a toast click (background thread from NotificationInvoked, or cold start) to the UI:
    /// opens the window and, for approval toasts, selects the originating session.
    /// </summary>
    private void HandleNotificationActivation(NotificationActivation activation)
    {
        if (!DispatcherQueue.HasThreadAccess)
        {
            if (!DispatcherQueue.SafeEnqueue(() => HandleNotificationActivation(activation)))
            {
                AppLogger.Warn("notify", "Notification activation dropped: dispatcher unavailable");
            }
            return;
        }
        if (_closed) return;
        // C-17: validate at the entry point so no downstream path can ever interpolate a malformed
        // session id into an API path (toast payloads and --session both arrive here).
        if (SanitizeActivationSession(activation) is not { } safe)
        {
            // A second-instance launch with a malformed --session still brings the window forward.
            App.ActivateExistingWindow();
            return;
        }
        if (_store == null || MainRoot.Visibility != Visibility.Visible)
        {
            // Consumed after login; keep the newest few so bursts don't overwrite each other.
            if (_pendingNotifications.Count >= MaxPendingNotifications) _pendingNotifications.Dequeue();
            _pendingNotifications.Enqueue(safe);
            App.ActivateExistingWindow();
            return;
        }
        ApplyNotificationActivation(safe);
    }

    /// <summary>
    /// C-17: a session id from a launch flag or toast payload is only accepted when it is a strict
    /// UUID. Invalid ids are stripped (approval activations keep their approval id) or the whole
    /// activation is dropped for chat/session kinds that exist solely to select a session.
    /// </summary>
    private static NotificationActivation? SanitizeActivationSession(NotificationActivation activation)
    {
        if (string.IsNullOrEmpty(activation.SessionId) || LaunchArguments.IsValidSessionId(activation.SessionId))
        {
            return activation;
        }
        AppLogger.Warn("notify", $"Dropped malformed session id in activation (kind={activation.Kind})");
        return activation.Kind is "chat" or "session" ? null : activation with { SessionId = "" };
    }

    /// <summary>
    /// Cold-start / redirected activation with a notification payload. Routes through the same
    /// path as NotificationInvoked so an already-logged-in window handles it immediately.
    /// </summary>
    public void HandleLaunchNotification(NotificationActivation activation)
    {
        HandleNotificationActivation(activation);
    }

    /// <summary>
    /// Selects a session from an activation only when it is a strict UUID AND belongs to the
    /// current account's loaded session list (C-17: blocks path traversal and cross-account jumps).
    /// </summary>
    private bool TrySelectActivationSession(string sessionId, string category)
    {
        var store = _store;
        if (store == null || !AccountIdentity.IsSelectableSession(sessionId, store.GetSessionsSnapshot()))
        {
            AppLogger.Breadcrumb("notify", "session activation ignored (not a current-account session)");
            return false;
        }
        if (string.Equals(sessionId, store.ActiveSessionId, StringComparison.Ordinal)) return true;
        AppLogger.RunSafe(() => store.SelectSessionAsync(sessionId), category);
        return true;
    }

    private void ApplyNotificationActivation(NotificationActivation activation)
    {
        AppLogger.Breadcrumb("notify", $"activate kind={activation.Kind}");
        var store = _store;
        var needsSession = !string.IsNullOrEmpty(activation.SessionId)
            && activation.Kind is "approval" or "chat" or "session";
        if (store != null && MainRoot.Visibility == Visibility.Visible && needsSession && _restoringBootPrefs
            && !AccountIdentity.IsSelectableSession(activation.SessionId, store.GetSessionsSnapshot()))
        {
            // Cold start: sessions are still loading, so the id cannot be membership-checked yet.
            // Retry after BootBotAsync completes instead of dropping --session or a tapped toast.
            if (_deferredSessionActivations.Count >= MaxPendingNotifications) _deferredSessionActivations.Dequeue();
            _deferredSessionActivations.Enqueue(activation);
            App.ActivateExistingWindow();
            return;
        }
        if (activation.Kind == "approval" && activation.Action == "open-approval" && _store != null)
        {
            // The approval dialog lives in the Bot panel; bring it back even if the session already matches.
            if (BotPanel.Visibility != Visibility.Visible) ShowBotTab();
            if (!string.IsNullOrEmpty(activation.SessionId))
            {
                TrySelectActivationSession(activation.SessionId, "notify");
            }
            // Clicking an approval toast re-opens a dialog the user deferred earlier.
            BotView.ReopenPendingDialogs();
        }
        else if (activation.Kind == "chat" && _store != null && !string.IsNullOrEmpty(activation.SessionId))
        {
            // A completion toast refers to a specific session: jump back to it so "已生成完成"
            // lands on the right transcript instead of whatever session is currently open.
            if (BotPanel.Visibility != Visibility.Visible) ShowBotTab();
            TrySelectActivationSession(activation.SessionId, "notify");
        }
        else if (activation.Kind == "session" && _store != null && !string.IsNullOrEmpty(activation.SessionId))
        {
            // --session <id> launch flag: open the Bot panel and select that session.
            if (BotPanel.Visibility != Visibility.Visible) ShowBotTab();
            TrySelectActivationSession(activation.SessionId, "launch");
        }
        App.ActivateExistingWindow();
    }

    private void PersistLastSession(string? sessionId)
    {
        if (_settings.LastSessionId == sessionId) return;
        _settings.LastSessionId = sessionId;
        _settings.Save();
    }

    private void PersistBackendPreferences(CopilotStore store)
    {
        if (_settings.LastBackend == store.SelectedBackend
            && _settings.LastModel == store.SelectedModel
            && _settings.LastThinking == store.SelectedThinkingLevel)
        {
            return;
        }
        _settings.LastBackend = store.SelectedBackend;
        _settings.LastModel = store.SelectedModel;
        _settings.LastThinking = store.SelectedThinkingLevel;
        _settings.Save();
    }

    private void UpdateTaskbarProgress(bool streaming)
    {
        if (streaming == _taskbarStreaming) return;
        _taskbarStreaming = streaming;
        TaskbarProgress.SetIndeterminate(this, streaming);
        _thumbBar.SetStreaming(streaming);
        _tray.SetStatus(streaming ? "法穿SI Copilot — 正在生成…" : null);
    }

    // Taskbar thumbnail toolbar buttons: 0 = 新建对话, 1 = 停止生成 (only visible while streaming).
    // Same guards as the in-window accelerators: a modal dialog blocks new-chat, and Stop is a
    // no-op unless a stream is actually running (a stale thumbnail click must not cancel anything).
    private void OnThumbBarClick(int id)
    {
        if (_closed) return;
        if (id == 0)
        {
            if (_dialogs.HasOpenDialog || MainRoot.Visibility != Visibility.Visible || _store == null) return;
            // Share the keyboard accelerator's 250ms repeat throttle: a fast double-click on the
            // thumbnail button must not create two empty sessions.
            if (!TryAcceptRepeatSensitiveAccelerator("new-chat")) return;
            AppLogger.RunSafe(() => _store.CreateSessionAsync("", null, SessionScope.Chat()), "bot");
        }
        else if (id == 1 && _store?.IsStreaming == true)
        {
            AppLogger.RunSafe(() => _store.StopAsync(), "bot");
        }
    }

    // MARK: - Session & Settings dialogs

    private async Task PromptRenameAsync(AgentSession session)
    {
        var store = _store;
        if (store == null) return;
        var box = new TextBox { Text = session.Title, PlaceholderText = "会话标题" };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(box, "会话标题");
        Services.ImeDialogGuard.Attach(box);
        var dialog = new ContentDialog
        {
            Title = "重命名会话",
            Content = box,
            PrimaryButtonText = "确定",
            CloseButtonText = "取消",
            DefaultButton = ContentDialogButton.Primary,
        };
        dialog.PrimaryButtonClick += (_, args) =>
        {
            if (string.IsNullOrWhiteSpace(box.Text))
            {
                // Keep the dialog open instead of silently closing and losing the input.
                args.Cancel = true;
                box.Focus(FocusState.Programmatic);
                ScreenReaderService.Announce("会话标题不能为空");
            }
        };
        if (await _dialogs.ShowAsync(dialog) != ContentDialogResult.Primary) return;
        // The dialog is modal but logout/close can still swap the store underneath it.
        if (!ReferenceEquals(_store, store)) return;
        var title = box.Text.Trim();
        if (title.Length == 0) return;
        await store.RenameSessionAsync(session.SessionId, title);
    }

    private async Task ConfirmDeleteAsync(AgentSession session)
    {
        var store = _store;
        if (store == null) return;
        var dialog = new ContentDialog
        {
            Title = "删除会话",
            Content = $"确定删除「{(string.IsNullOrEmpty(session.Title) ? "未命名会话" : session.Title)}」吗？此操作不可撤销。",
            PrimaryButtonText = "删除",
            CloseButtonText = "取消",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await _dialogs.ShowAsync(dialog) != ContentDialogResult.Primary) return;
        if (!ReferenceEquals(_store, store)) return;
        await store.DeleteSessionAsync(session.SessionId);
        if (_approvalToastSessionId == session.SessionId
            && !store.GetSessionsSnapshot().Any(s => s.SessionId == _approvalToastSessionId))
        {
            // The session owning the approval toast is gone: drop the toast instead of leaving a
            // clickable notification that would try to select a deleted session.
            _approvalToastSessionId = null;
            _notifications.RemoveApprovalToast();
        }
    }

    private Task ShowSettingsAsync() =>
        SettingsDialog.ShowAsync(_dialogs, _theme, _settings, _apiBaseUrl, _webUrl ?? "（Web 地址配置无效，已停用）", ScheduleBotRefresh,
            // Unset env var: omit the section entirely (README documents "not shown when unset").
            checkForUpdate: _updateManifestUrl != null ? CheckForUpdatesAsync : null,
            focusFallback: FocusPrimarySurface,
            // Settings is the single writer of these flags; the callbacks only re-apply the
            // already-persisted value to the live services.
            onCaptureProtectionChanged: _ => ApplyPrivacyShields(),
            onGlobalHotKeyChanged: _ => ApplyGlobalHotKeySetting(announce: true),
            onPrivacyShieldChanged: _ => ApplyPrivacyShields(),
            onClipboardGuardChanged: _ => ApplyClipboardGuard(),
            openSkillsMcp: ShowSkillMcpAsync,
            openTaskCenter: ShowTaskCenterAsync);

    private Task<UpdateCheckResult> CheckForUpdatesAsync() =>
        UpdateChecker.CheckAsync(_updateManifestUrl,
            AppVersion.Current(typeof(App).Assembly).ToString(), UpdateChecker.CurrentRid());

    private Task ShowCommandPaletteAsync()
    {
        var api = _api;
        var store = _store;
        if (api == null || store == null) return Task.CompletedTask;
        return CommandPaletteDialog.ShowAsync(_dialogs, _theme, api, store.GetSessionsSnapshot(),
            // Picked from the palette's own key handler while its dialog is still closing: run the
            // pick on the next dispatcher turn so a dialog it opens never queues behind it.
            result =>
            {
                if (!DispatcherQueue.SafeEnqueue(() =>
                    AppLogger.RunSafe(() => HandleCommandPalettePickAsync(result), "palette")))
                {
                    AppLogger.Warn("palette", "Palette pick dropped: dispatcher unavailable");
                }
            },
            FocusPrimarySurface);
    }

    /// <summary>
    /// Dispatches one palette pick by group + stable id (never by display text). Session rows
    /// switch sessions, the built-in actions reuse the window's own handlers, a skill row opens the
    /// skills dialog (enable/disable lives there) and a global-search hit lands on the Web tab.
    /// </summary>
    private async Task HandleCommandPalettePickAsync(CommandPaletteResult result)
    {
        if (_closed) return;
        var store = _store;
        switch (result.Group)
        {
            case CommandPaletteGroup.Session:
                if (store != null && !string.IsNullOrEmpty(result.Id))
                {
                    if (BotPanel.Visibility != Visibility.Visible) ShowBotTab(persist: true);
                    await store.SelectSessionAsync(result.Id);
                }
                return;
            case CommandPaletteGroup.Action:
                await RunCommandPaletteActionAsync(result.Id);
                return;
            case CommandPaletteGroup.Skill:
                await ShowSkillMcpAsync();
                return;
            default:
                OpenGlobalSearchHit(result.Id);
                return;
        }
    }

    private async Task RunCommandPaletteActionAsync(string id)
    {
        switch (id)
        {
            case CommandPaletteActionIds.NewChat:
                if (_store != null && MainRoot.Visibility == Visibility.Visible)
                {
                    await _store.CreateSessionAsync("", null, SessionScope.Chat());
                }
                return;
            case CommandPaletteActionIds.OpenSettings:
                await ShowSettingsAsync();
                return;
            case CommandPaletteActionIds.SwitchBotTab:
                if (MainRoot.Visibility == Visibility.Visible) ShowBotTab(persist: true);
                return;
            case CommandPaletteActionIds.SwitchWebTab:
                if (MainRoot.Visibility == Visibility.Visible) ShowWebTab(persist: true);
                return;
            case CommandPaletteActionIds.TaskCenter:
                await ShowTaskCenterAsync();
                return;
            case CommandPaletteActionIds.SkillMcp:
                await ShowSkillMcpAsync();
                return;
            default:
                AppLogger.Breadcrumb("palette", "unknown action id");
                return;
        }
    }

    /// <summary>
    /// A global-search hit is a Web-workspace record (<c>"{bucket}:{id}"</c>, see
    /// <see cref="CommandPaletteDialog"/>). The bucket maps to the Web route of the same record and
    /// the pick navigates there; court SMS and contacts have no Web page yet, so those picks still
    /// land on the Web tab. The log records the bucket name only (never the hit's title).
    /// </summary>
    private void OpenGlobalSearchHit(string id)
    {
        var bucket = id.Split(':', 2)[0];
        var route = GlobalSearchRoute(id);
        AppLogger.Breadcrumb("palette", $"global search pick bucket={bucket} navigated={route != null}");
        ShowWebTabRoute(route);
        ScreenReaderService.Announce(route == null ? "已切换到 Web 标签页" : "已在 Web 标签页打开所选记录");
    }

    /// <summary>
    /// Maps a palette global-search id to the Web route of the same record (paths from the frontend
    /// route table: <c>/clients/:id</c>, <c>/cases/:id</c>, <c>/projects/:id</c> for contracts,
    /// <c>/material-prep/:id</c> for inbox). Returns null when the bucket has no Web page or the id
    /// is not a positive integer. A case that hangs off a contract still opens through
    /// <c>/cases/:id</c>: the palette id does not carry the contract id.
    /// </summary>
    private static string? GlobalSearchRoute(string id)
    {
        var parts = id.Split(':', 2);
        if (parts.Length != 2) return null;
        if (!long.TryParse(parts[1], System.Globalization.NumberStyles.None,
                System.Globalization.CultureInfo.InvariantCulture, out var recordId) || recordId <= 0)
        {
            return null;
        }
        return parts[0] switch
        {
            "clients" => $"/clients/{recordId}",
            "cases" => $"/cases/{recordId}",
            "contracts" => $"/projects/{recordId}",
            "inbox" => $"/material-prep/{recordId}",
            _ => null,
        };
    }

    /// <summary>
    /// Task center: the dialog re-enumerates the collection it was handed after each refresh, so
    /// this method keeps owning the list and refills it from the store's fresh snapshot.
    /// </summary>
    private async Task ShowTaskCenterAsync()
    {
        var api = _api;
        var store = _store;
        if (api == null || store == null) return;
        var sessions = new List<AgentSession>(store.GetSessionsSnapshot());
        await TaskCenterDialog.ShowAsync(_dialogs, _theme, api, sessions,
            refresh: async () =>
            {
                await store.RefreshSessionsQuietAsync();
                sessions.Clear();
                sessions.AddRange(store.GetSessionsSnapshot());
            },
            onOpenSession: id =>
            {
                if (BotPanel.Visibility != Visibility.Visible) ShowBotTab(persist: true);
                return store.SelectSessionAsync(id);
            },
            currentSessionId: store.ActiveSessionId,
            focusFallback: FocusPrimarySurface);
    }

    private async Task ShowSkillMcpAsync()
    {
        var api = _api;
        if (api == null) return;
        await SkillMcpDialog.ShowAsync(_dialogs, _theme, api, FocusPrimarySurface, onChanged: async () =>
        {
            var store = _store;
            if (store == null) return;
            await store.LoadSkillsAsync();
            await store.LoadMcpServersAsync();
            await store.LoadApprovalModeAsync();
        });
    }

    // MARK: - Privacy shields, global hotkey & quick ask

    /// <summary>Windows session lock/unlock (WTS notification): the shield never survives a lock.</summary>
    private void OnSessionLockChanged(bool locked)
    {
        if (_closed) return;
        _capture.SetPrivacyShielded(locked && _settings.PrivacyShieldOnLock);
    }

    /// <summary>Re-applies both shield switches from settings + the current lock state.</summary>
    private void ApplyPrivacyShields()
    {
        _capture.SetPrivacyShielded(_sessionPrivacy.IsLocked && _settings.PrivacyShieldOnLock);
        _capture.SetEnabled(_settings.CaptureProtectionEnabled);
    }

    /// <summary>
    /// Registers or releases the global quick-ask hotkey. Registration is fail-closed: when Windows
    /// refuses the chord (another process owns it, or the window handle is unusable) the setting is
    /// rolled back to off so the toggle can never claim an active hotkey.
    /// </summary>
    private void ApplyGlobalHotKeySetting(bool announce)
    {
        if (!_settings.GlobalHotKeyEnabled)
        {
            _hotKey.Unregister();
            return;
        }
        if (_hotKey.TryRegister()) return;
        var reason = _hotKey.LastFailureReason ?? "未知原因";
        _settings.GlobalHotKeyEnabled = false;
        _settings.Save();
        if (announce) ScreenReaderService.AnnounceError($"全局速问热键不可用：{reason}");
    }

    /// <summary>
    /// Clipboard guard switch. The copy path is <see cref="CopyTextWithGuard"/>; while no surface is
    /// wired to it yet, switching protection off only releases a pending high-sensitivity
    /// auto-clear. The guard instance itself lives for the whole window.
    /// </summary>
    private void ApplyClipboardGuard()
    {
        if (!_settings.ClipboardGuardEnabled) _clipboard.CancelPendingAutoClear();
    }

    /// <summary>
    /// The shell's single copy path (MAC-04): with clipboard protection on, the write goes through
    /// <see cref="ClipboardGuard"/> so high-sensitivity text stays out of clipboard history and
    /// clears itself; with it off the clipboard is written directly. BotChatView takes this as its
    /// copy provider so <c>MarkdownRenderer</c>'s code/table copy buttons follow the same switch.
    /// </summary>
    internal bool CopyTextWithGuard(string text, bool sensitive)
    {
        if (string.IsNullOrEmpty(text)) return false;
        if (_settings.ClipboardGuardEnabled) return _clipboard.CopyText(text, sensitive);
        return Rendering.MarkdownRenderer.CopyText(text);
    }

    private void OnQuickAskHotKey()
    {
        if (_closed) return;
        AppLogger.Breadcrumb("hotkey", "quick-ask");
        ToggleQuickAsk();
    }

    /// <summary>
    /// Shows the frameless Quick Ask window (created on first use) or hides it when it is already
    /// up. The panel keeps its own throw-away transcript and never touches <see cref="CopilotStore"/>,
    /// so a background answer cannot disturb the chat surface.
    /// </summary>
    private void ToggleQuickAsk()
    {
        if (_closed) return;
        var window = _quickAskWindow;
        if (window == null)
        {
            window = CreateQuickAskWindow();
            if (window == null) return;
        }
        else if (window.AppWindow.IsVisible)
        {
            HideQuickAskWindow(window);
            return;
        }
        // No api client (login gate / logout): a null sender makes the panel report "暂不可用".
        if (_quickAskPanel != null) _quickAskPanel.Sender = _api != null ? SendQuickAskAsync : null;
        try
        {
            window.AppWindow.Show();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("quick-ask", $"Show failed: {ex.GetType().Name}");
        }
        window.Activate();
        _quickAskPanel?.FocusInput();
    }

    private Window? CreateQuickAskWindow()
    {
        try
        {
            var panel = new QuickAskPanel(_theme);
            var window = new Window { Title = "速问", Content = panel };
            if (window.AppWindow.Presenter is OverlappedPresenter presenter)
            {
                presenter.SetBorderAndTitleBar(false, false);
                presenter.IsResizable = false;
                presenter.IsMaximizable = false;
                presenter.IsMinimizable = false;
            }
            window.AppWindow.Resize(new Windows.Graphics.SizeInt32(QuickAskWidth, QuickAskHeight));
            // Esc cancels an in-flight answer and hides the window (the panel has no Esc of its own).
            panel.PreviewKeyDown += (_, e) =>
            {
                if (e.Key != Windows.System.VirtualKey.Escape) return;
                e.Handled = true;
                panel.Cancel();
                HideQuickAskWindow(window);
            };
            window.Closed += (_, _) =>
            {
                // Windows has no "window disappeared" notification: drop it from the shield ledger.
                _capture.UnregisterWindow(window);
                if (ReferenceEquals(_quickAskWindow, window))
                {
                    _quickAskWindow = null;
                    _quickAskPanel = null;
                }
            };
            _quickAskWindow = window;
            _quickAskPanel = panel;
            // Every window needs its own ledger entry or it stays capturable while the shield is on.
            _capture.RegisterWindow(window);
            return window;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("quick-ask", $"Window creation failed: {ex.GetType().Name}");
            return null;
        }
    }

    private void HideQuickAskWindow(Window window)
    {
        try
        {
            window.AppWindow.Hide();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("quick-ask", $"Hide failed: {ex.GetType().Name}");
        }
    }

    private void CloseQuickAskWindow()
    {
        var window = _quickAskWindow;
        _quickAskWindow = null;
        _quickAskPanel = null;
        if (window == null) return;
        try
        {
            window.Close();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("quick-ask", $"Close failed: {ex.GetType().Name}");
        }
    }

    /// <summary>
    /// Quick-ask streaming source: one throw-away backend session ("速问") created on first use and
    /// reused until the account changes. Deliberately bypasses <see cref="CopilotStore"/> so the
    /// sidebar, drafts and the active chat turn stay untouched.
    /// </summary>
    private async IAsyncEnumerable<SseFrame> SendQuickAskAsync(
        string text, [System.Runtime.CompilerServices.EnumeratorCancellation] CancellationToken ct)
    {
        var api = _api;
        if (api == null) yield break;
        var sessionId = await EnsureQuickAskSessionAsync(api, ct);
        if (sessionId == null) yield break;
        await foreach (var frame in api.SendMessageAsync(sessionId, text, null, Guid.NewGuid().ToString(), ct))
        {
            yield return frame;
        }
    }

    private async Task<string?> EnsureQuickAskSessionAsync(LiveCopilotApi api, CancellationToken ct)
    {
        if (ReferenceEquals(_quickAskSessionOwner, api) && !string.IsNullOrEmpty(_quickAskSessionId))
        {
            return _quickAskSessionId;
        }
        var session = await api.CreateSessionAsync("速问", null, SessionScope.Chat(), ct);
        if (string.IsNullOrEmpty(session.SessionId)) return null;
        // Logout / account switch may have swapped the client while the POST was in flight.
        if (!ReferenceEquals(_api, api)) return null;
        _quickAskSessionOwner = api;
        _quickAskSessionId = session.SessionId;
        return _quickAskSessionId;
    }

    /// <summary>Ctrl+Shift+P: flips the main window between normal and always-on-top.</summary>
    private void ToggleWindowPin()
    {
        var pinned = TopMostWindowHelper.ToggleAlwaysOnTop(this);
        AppLogger.Info("window", $"Always-on-top {(pinned ? "on" : "off")}");
        ScreenReaderService.Announce(new WindowPinState(pinned).StatusText);
    }

    // MARK: - Deep links (fachuan://)

    /// <summary>
    /// Entry point for a <c>fachuan://</c> launch (cold start), a redirected second instance or a
    /// protocol activation. Parsing stays in Core (<see cref="DeepLinkParser"/>); a rejected link
    /// only brings the window forward and never logs the raw url.
    /// </summary>
    public void HandleDeepLink(string raw)
    {
        if (!DispatcherQueue.HasThreadAccess)
        {
            if (!DispatcherQueue.SafeEnqueue(() => HandleDeepLink(raw)))
            {
                AppLogger.Warn("deeplink", "Deep link dropped: dispatcher unavailable");
            }
            return;
        }
        if (_closed) return;
        if (!DeepLinkParser.TryParse(raw, out var target, out var rejection) || target == null)
        {
            AppLogger.Breadcrumb("deeplink", $"rejected reason={rejection}");
            App.ActivateExistingWindow();
            return;
        }
        AppLogger.Breadcrumb("deeplink", $"kind={target.Kind}");
        if (_store == null || MainRoot.Visibility != Visibility.Visible)
        {
            // Not signed in yet: consume after login, like the queued toast activations.
            _pendingDeepLink = target;
            App.ActivateExistingWindow();
            return;
        }
        ApplyDeepLink(target);
        App.ActivateExistingWindow();
    }

    /// <summary>
    /// Routes a parsed target. A session target waits for the session list when a cold start has
    /// not loaded it yet (membership is checked against the current account, like --session);
    /// every other target is acted on immediately.
    /// </summary>
    private void ApplyDeepLink(DeepLinkTarget target)
    {
        var store = _store;
        if (store == null || MainRoot.Visibility != Visibility.Visible)
        {
            _pendingDeepLink = target;
            return;
        }
        switch (target.Kind)
        {
            case DeepLinkKind.Session:
                if (_restoringBootPrefs
                    && !AccountIdentity.IsSelectableSession(target.SessionId, store.GetSessionsSnapshot()))
                {
                    _pendingDeepLink = target; // BootBotAsync drains it once the sessions are in
                    return;
                }
                if (BotPanel.Visibility != Visibility.Visible) ShowBotTab(persist: true);
                if (!string.IsNullOrEmpty(target.SessionId)) TrySelectActivationSession(target.SessionId, "deeplink");
                return;
            case DeepLinkKind.NewChat:
                AppLogger.RunSafe(() => StartNewChatFromDeepLinkAsync(null), "deeplink");
                return;
            case DeepLinkKind.NewChatPrefill:
                AppLogger.RunSafe(() => StartNewChatFromDeepLinkAsync(target.Prefill), "deeplink");
                return;
            case DeepLinkKind.TaskCenter:
                if (_dialogs.HasOpenDialog) return;
                AppLogger.RunSafe(ShowTaskCenterAsync, "deeplink");
                return;
            default:
                // Web / case / contract / wechat-intake: every web-side destination lands on the Web
                // tab; only the kinds that map to a real Web route are navigated.
                OpenWebDestination(target);
                return;
        }
    }

    /// <summary>
    /// Routes a Web-side deep link target. The route is built from already validated parts: a
    /// positive numeric id (<c>/cases/:id</c>, <c>/projects/:id</c> for contracts) or the whitelisted
    /// site-relative <see cref="DeepLinkTarget.WebPath"/>; WeChat intake has no Web page yet, so it
    /// only switches tabs.
    /// </summary>
    private void OpenWebDestination(DeepLinkTarget target)
    {
        var route = target.Kind switch
        {
            DeepLinkKind.CaseDetail => $"/cases/{target.RefId}",
            DeepLinkKind.ContractDetail => $"/projects/{target.RefId}",
            DeepLinkKind.Web => target.WebPath,
            _ => null,
        };
        ShowWebTabRoute(route);
        AppLogger.Breadcrumb("deeplink", $"web destination kind={target.Kind} navigated={route != null}");
        ScreenReaderService.Announce(route == null ? "已切换到 Web 标签页" : "已在 Web 标签页打开链接指向的内容");
    }

    /// <summary>
    /// <c>fachuan://new-chat[?q=...]</c>: opens a fresh chat in the current scope and writes the
    /// prefill into the store draft (never auto-sends).
    /// </summary>
    private async Task StartNewChatFromDeepLinkAsync(string? prefill)
    {
        var store = _store;
        if (store == null) return;
        if (BotPanel.Visibility != Visibility.Visible) ShowBotTab(persist: true);
        var session = await store.CreateSessionAsync("", null, SessionScope.Chat());
        if (session == null || _closed || !ReferenceEquals(_store, store)) return;
        if (!string.IsNullOrEmpty(prefill) && store.ActiveSessionId == session.SessionId)
        {
            store.SetDraftText(prefill);
            // Mirror the deep-link prefill into the visible composer (same-session draft writes
            // do not refresh the box on their own).
            BotView.SetComposerText(prefill);
            ScreenReaderService.Announce("已新建会话并填入链接内容，请检查后发送");
        }
    }

    // MARK: - Keyboard accelerators

    /// <summary>
    /// XAML cannot express Ctrl+, (VirtualKey has no OemComma member; VK_OEM_COMMA = 0xBC), so the
    /// second settings gesture is registered in code against the same RootGrid accelerator list.
    /// </summary>
    private void RegisterExtraAccelerators()
    {
        var comma = new KeyboardAccelerator
        {
            Key = (Windows.System.VirtualKey)0xBC,
            Modifiers = Windows.System.VirtualKeyModifiers.Control,
        };
        comma.Invoked += (_, args) =>
        {
            if (TryHandleWindowAccelerator(WindowAccelerator.Settings)) args.Handled = true;
        };
        RootGrid.KeyboardAccelerators.Add(comma);
    }

    /// <summary>Global accelerators stay inert on the login gate and while a modal dialog is open.</summary>
    private bool CanHandleWindowAccelerator() =>
        !_closed && MainRoot.Visibility == Visibility.Visible && !_dialogs.HasOpenDialog;

    /// <summary>
    /// Throttles switch-like accelerators (Ctrl+Tab / Ctrl+N / Ctrl+R) so a held key or key-repeat
    /// cannot spawn a burst of session creations, reloads or tab flips. First press always passes.
    /// </summary>
    private bool TryAcceptRepeatSensitiveAccelerator(string key)
    {
        var now = Environment.TickCount64;
        lock (_lastRepeatSensitiveAccelMs)
        {
            if (_lastRepeatSensitiveAccelMs.TryGetValue(key, out var last) && now - last < 250) return false;
            _lastRepeatSensitiveAccelMs[key] = now;
            return true;
        }
    }

    private void AccelHelp_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.Help)) args.Handled = true;
    }

    private async Task ShowShortcutTableAsync()
    {
        var view = new ShortcutTableView();
        var dialog = new ContentDialog
        {
            Title = "键盘快捷键",
            Content = view,
            CloseButtonText = "关闭",
            DefaultButton = ContentDialogButton.Close,
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(dialog, "键盘快捷键");
        // Content is focusable: land on the list so arrow keys and Narrator read the rows.
        dialog.Opened += (_, _) => view.FocusFirstRow();
        await _dialogs.ShowAsync(dialog, focusFallback: FocusPrimarySurface);
    }

    private void FocusPrimarySurface()
    {
        if (BotPanel.Visibility == Visibility.Visible) BotView.FocusComposer();
        else if (_webViewHost != null) FocusWebTabContent();
    }

    private void AccelNewChat_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.NewChat)) args.Handled = true;
    }

    private void AccelFocusSearch_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.FocusSearch)) args.Handled = true;
    }

    private void AccelMessageSearch_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.MessageSearch)) args.Handled = true;
    }

    private void AccelDismissError_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.DismissError)) args.Handled = true;
    }

    private const uint WmClose = 0x0010;

    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    [return: System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)]
    private static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

    private void AccelCloseWindow_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.CloseWindow)) args.Handled = true;
    }

    /// <summary>Ctrl+W / close shortcut body shared by the XAML accelerator and the Web bridge.</summary>
    private void CloseWindowViaWmClose()
    {
        try
        {
            // Post WM_CLOSE (same path as the X button): Window.Close() bypasses AppWindow.Closing and
            // would skip CloseToTray / tray disposal / shutdown handling.
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(this);
            if (hwnd == IntPtr.Zero || !PostMessageW(hwnd, WmClose, IntPtr.Zero, IntPtr.Zero))
            {
                AppLogger.Warn("window", "Ctrl+W WM_CLOSE post failed");
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"Ctrl+W close failed: {ex.GetType().Name}");
        }
    }

    private void AccelReload_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.Reload)) args.Handled = true;
    }

    private void AccelTabBot_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.TabBot)) args.Handled = true;
    }

    private void AccelTabWeb_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.TabWeb)) args.Handled = true;
    }

    private void AccelNextTab_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.NextTab)) args.Handled = true;
    }

    private void AccelBack_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.Back)) args.Handled = true;
    }

    private void AccelSettings_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.Settings)) args.Handled = true;
    }

    private void AccelCommandPalette_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.CommandPalette)) args.Handled = true;
    }

    private void AccelTaskCenter_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.TaskCenter)) args.Handled = true;
    }

    private void AccelTogglePin_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (TryHandleWindowAccelerator(WindowAccelerator.TogglePin)) args.Handled = true;
    }

    /// <summary>
    /// Runs one window shortcut and returns true when the caller should mark the key handled.
    /// Shared by the XAML <c>KeyboardAccelerator</c> handlers and the WebView2 bridge
    /// (<see cref="WebTabView.AcceleratorGestureRequested"/>, R1 F-01): WinUI 3 hosts WebView2 via a
    /// composition controller and never raises <c>AcceleratorKeyPressed</c>, so while web content
    /// has focus the page posts the recognized gesture and it lands here — one implementation for
    /// both paths, so the "dialog open / login gate" guards can never drift apart.
    /// </summary>
    private bool TryHandleWindowAccelerator(WindowAccelerator action)
    {
        switch (action)
        {
            case WindowAccelerator.Help:
                if (!CanHandleWindowAccelerator()) return false;
                AppLogger.RunSafe(ShowShortcutTableAsync, "help");
                return true;
            case WindowAccelerator.NewChat:
                if (_dialogs.HasOpenDialog) return false; // modal dialog open: don't act behind it or swallow the key
                if (!TryAcceptRepeatSensitiveAccelerator("new-chat")) return true;
                if (MainRoot.Visibility == Visibility.Visible && _store != null)
                {
                    AppLogger.RunSafe(() => _store.CreateSessionAsync("", null, SessionScope.Chat()), "bot");
                }
                return true;
            case WindowAccelerator.FocusSearch:
                if (_dialogs.HasOpenDialog) return false;
                if (MainRoot.Visibility != Visibility.Visible) return true;
                // Ctrl+K on the Web tab must switch back to Bot before focusing the collapsed sidebar.
                if (BotPanel.Visibility != Visibility.Visible) ShowBotTab();
                // Ctrl+K must also reveal the sidebar if it was collapsed, otherwise the search box is unreachable.
                if (_sidebarCollapsed) ToggleSidebar();
                SidebarView.FocusSearch();
                return true;
            case WindowAccelerator.MessageSearch:
                if (_dialogs.HasOpenDialog) return false;
                if (MainRoot.Visibility != Visibility.Visible) return true;
                // Ctrl+Shift+F on the Web tab switches back to Bot first, like Ctrl+K does for the sidebar.
                if (BotPanel.Visibility != Visibility.Visible) ShowBotTab();
                BotView.FocusMessageSearch();
                return true;
            case WindowAccelerator.DismissError:
                if (_dialogs.HasOpenDialog) return false;
                if (MainRoot.Visibility != Visibility.Visible) return true;
                BotView.DismissError();
                return true;
            case WindowAccelerator.CloseWindow:
                if (_closed || _exiting) return false;
                if (_dialogs.HasOpenDialog) return false; // modal open: behave like every other accelerator (early-out)
                if (!TryAcceptRepeatSensitiveAccelerator("close-window")) return true;
                CloseWindowViaWmClose();
                return true;
            case WindowAccelerator.Reload:
                if (_dialogs.HasOpenDialog) return false;
                if (!TryAcceptRepeatSensitiveAccelerator("reload")) return true;
                if (MainRoot.Visibility != Visibility.Visible) return true;
                if (_webViewHost is { Visibility: Visibility.Visible })
                {
                    _webViewHost.Reload();
                }
                else if (_store != null && !string.IsNullOrEmpty(_store.ActiveSessionId))
                {
                    AppLogger.RunSafe(() => _store.SelectSessionAsync(_store.ActiveSessionId!), "bot");
                }
                return true;
            case WindowAccelerator.TabBot:
                if (_dialogs.HasOpenDialog) return false;
                if (MainRoot.Visibility == Visibility.Visible) ShowBotTab(persist: true);
                return true;
            case WindowAccelerator.TabWeb:
                if (_dialogs.HasOpenDialog) return false;
                if (MainRoot.Visibility == Visibility.Visible) ShowWebTab(persist: true);
                return true;
            case WindowAccelerator.NextTab:
                // Ctrl+Tab / Ctrl+Shift+Tab: with two tabs both directions toggle. Ignore on the login gate.
                if (_dialogs.HasOpenDialog) return false;
                if (!TryAcceptRepeatSensitiveAccelerator("next-tab")) return true;
                if (MainRoot.Visibility != Visibility.Visible) return true;
                if (BotPanel.Visibility == Visibility.Visible) ShowWebTab(persist: true);
                else ShowBotTab(persist: true);
                return true;
            case WindowAccelerator.Back:
                if (_dialogs.HasOpenDialog) return false;
                // Only consume Alt+Left when the Web tab is visible and has history; in the Bot composer
                // Alt+Left is word-wise caret movement and must stay untouched.
                if (MainRoot.Visibility != Visibility.Visible) return false;
                return _webViewHost is { Visibility: Visibility.Visible } && _webViewHost.GoBack();
            case WindowAccelerator.Settings:
                // Settings is only meaningful after login and must not queue a second dialog behind one.
                if (!CanHandleWindowAccelerator()) return false;
                AppLogger.RunSafe(ShowSettingsAsync, "settings");
                return true;
            case WindowAccelerator.CommandPalette:
                if (!CanHandleWindowAccelerator()) return false;
                if (_api == null || _store == null) return true;
                AppLogger.RunSafe(ShowCommandPaletteAsync, "palette");
                return true;
            case WindowAccelerator.TaskCenter:
                if (!CanHandleWindowAccelerator()) return false;
                if (_api == null || _store == null) return true;
                AppLogger.RunSafe(ShowTaskCenterAsync, "task-center");
                return true;
            case WindowAccelerator.TogglePin:
                if (!CanHandleWindowAccelerator()) return false;
                ToggleWindowPin();
                return true;
            default:
                return false;
        }
    }

    /// <summary>
    /// A window-level gesture recognized inside the web page (R1 F-01): the WebView2 bridge script
    /// posted it because XAML accelerators never fire while the web content holds focus. Ignores
    /// gestures while the login gate or a modal dialog is up, then runs the same handler as the
    /// XAML accelerator (including the 250ms repeat throttle).
    /// </summary>
    private void HandleWebAcceleratorGesture(string gesture)
    {
        if (_closed || MainRoot.Visibility != Visibility.Visible) return;
        var action = WindowAccelerators.Map(gesture);
        if (action == WindowAccelerator.None) return;
        // Logged so R1-style real-machine verification can tell "bridge delivered" from "XAML
        // accelerator fired" without a debugger (gesture only: no user content).
        AppLogger.Info("key", $"web accelerator {gesture} -> {action}");
        AppLogger.Breadcrumb("key", $"web accelerator {gesture}");
        TryHandleWindowAccelerator(action);
    }

    private static string TrimSlash(string value) => DisplayText.TrimTrailingSlash(value);

    /// <summary>True for a Debug build (local dev stack default without FACHUAN_DEBUG_LOCAL=1).</summary>
    private static bool IsDebugBuild()
    {
#if DEBUG
        return true;
#else
        return false;
#endif
    }

    private static string Initial(string? name) => DisplayText.Initial(name);

    private static string TitleBarSubtitle(string title) => DisplayText.TitleBarSubtitle(title);
}
