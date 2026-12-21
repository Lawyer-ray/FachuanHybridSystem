using System.Text.Json;
using Fachuan.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.Web.WebView2.Core;
using Windows.System;

namespace Fachuan.Shell;

public sealed partial class MainWindow : Window
{
    private readonly string _apiBaseUrl;
    private readonly string _webUrl;
    private readonly string? _devLogin;

    private AuthManager _auth = null!;
    private LiveCopilotApi _api = null!;
    private CopilotStore _store = null!;
    private LawyerUser? _user;
    private bool _webInitialized;
    private bool _webReady;
    private string? _pendingWebUrl;
    private readonly Dictionary<string, (CoreWebView2WebMessageReceivedEventArgs Args, string? Access, string? Refresh)> _pendingWebRefresh = new();

    public MainWindow()
    {
        InitializeComponent();
        Title = "法穿SI Copilot";

        _apiBaseUrl = TrimSlash(Environment.GetEnvironmentVariable("FACHUAN_API_BASE_URL") ?? "http://127.0.0.1:8002/api/v1");
        _webUrl = Environment.GetEnvironmentVariable("FACHUAN_WEB_URL") ?? "http://127.0.0.1:5090";
        _devLogin = Environment.GetEnvironmentVariable("FACHUAN_DEV_LOGIN");

        ServerBox.Text = _apiBaseUrl;
        WebUrlLabel.Text = _webUrl;

        _ = InitializeAsync();
    }

    private static string TrimSlash(string value) => value.TrimEnd('/');

    private async Task InitializeAsync()
    {
        try
        {
            _auth = new AuthManager(_apiBaseUrl);
            _api = new LiveCopilotApi(_apiBaseUrl, _auth);
            _store = new CopilotStore(_api, _auth);
            _store.Changed += OnStoreChanged;
        }
        catch (Exception e)
        {
            ShowLoginError(e.Message);
            ShowLogin();
            return;
        }

        // Dev auto-login (debug builds only; the env var is opt-in).
        if (!string.IsNullOrEmpty(_devLogin))
        {
            var idx = _devLogin.IndexOf(':');
            if (idx > 0)
            {
                var username = _devLogin[..idx];
                var password = _devLogin[(idx + 1)..];
                await DoLoginAsync(username, password);
                return;
            }
        }

        var restored = await _auth.RestoreSessionAsync();
        if (restored != null)
        {
            EnterMain(restored);
            return;
        }
        ShowLogin();
    }

    // MARK: - Tabs / panels

    private void ShowLogin()
    {
        LoginPanel.Visibility = Visibility.Visible;
        BotPanel.Visibility = Visibility.Collapsed;
        WebPanel.Visibility = Visibility.Collapsed;
        LogoutButton.Visibility = Visibility.Collapsed;
        UserLabel.Text = "";
    }

    private void EnterMain(LawyerUser user)
    {
        _user = user;
        LoginPanel.Visibility = Visibility.Collapsed;
        UserLabel.Text = user.RealName ?? user.Username;
        LogoutButton.Visibility = Visibility.Visible;
        ShowBotTab();
        _ = BootBotAsync();
    }

    private void ShowBotTab()
    {
        BotTabButton.IsChecked = true;
        WebTabButton.IsChecked = false;
        BotPanel.Visibility = Visibility.Visible;
        WebPanel.Visibility = Visibility.Collapsed;
    }

    private void ShowWebTab()
    {
        BotTabButton.IsChecked = false;
        WebTabButton.IsChecked = true;
        BotPanel.Visibility = Visibility.Collapsed;
        WebPanel.Visibility = Visibility.Visible;
        _ = EnsureWebAsync();
    }

    private async Task BootBotAsync()
    {
        await _store.LoadSessionsAsync();
        await _store.LoadBackendsAsync();
        await _store.LoadPendingAsync();
        if (_store.ActiveSessionId == null && _store.Sessions.Count > 0)
        {
            await _store.SelectSessionAsync(_store.Sessions[0].SessionId);
        }
        RefreshAll();
    }

    private void BotTabButton_Click(object sender, RoutedEventArgs e) => ShowBotTab();

    private void WebTabButton_Click(object sender, RoutedEventArgs e) => ShowWebTab();

    // MARK: - Login

    private void ShowLoginError(string? message)
    {
        LoginError.Text = message ?? "";
        LoginError.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
    }

    private async void LoginButton_Click(object sender, RoutedEventArgs e) => await DoLoginFromFormAsync();

    private async void PasswordBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == VirtualKey.Enter) await DoLoginFromFormAsync();
    }

    private async Task DoLoginFromFormAsync()
    {
        var baseUrl = TrimSlash(ServerBox.Text.Trim());
        if (!string.IsNullOrEmpty(baseUrl) && baseUrl != _apiBaseUrl)
        {
            // Base URL changed: rebuild auth/api/store against it.
            _auth = new AuthManager(baseUrl);
            _api = new LiveCopilotApi(baseUrl, _auth);
            _store = new CopilotStore(_api, _auth);
            _store.Changed -= OnStoreChanged;
            _store.Changed += OnStoreChanged;
        }
        await DoLoginAsync(UsernameBox.Text.Trim(), PasswordBox.Password);
    }

    private async Task DoLoginAsync(string username, string password)
    {
        ShowLoginError(null);
        LoginProgress.IsActive = true;
        LoginButton.IsEnabled = false;
        try
        {
            var user = await _auth.LoginAsync(username, password);
            EnterMain(user);
        }
        catch (FachuanException e)
        {
            ShowLoginError(e.Kind == ErrorKind.Unauthorized ? "用户名或密码错误" : e.Message);
            ShowLogin();
        }
        finally
        {
            LoginProgress.IsActive = false;
            LoginButton.IsEnabled = true;
        }
    }

    private void LogoutButton_Click(object sender, RoutedEventArgs e)
    {
        _ = LogoutAsync();
    }

    private async Task LogoutAsync()
    {
        await _auth.LogoutAsync();
        _store.Dispose();
        _user = null;
        ShowLogin();
    }

    // MARK: - Bot UI

    private void OnStoreChanged(StoreEvent evt)
    {
        DispatcherQueue.TryEnqueue(() =>
        {
            if (evt == StoreEvent.Sessions) RenderSessions();
            if (evt == StoreEvent.Messages || evt == StoreEvent.StreamStarted || evt == StoreEvent.StreamFinished) RenderMessages();
            if (evt == StoreEvent.Approvals) RenderApprovals();
            if (evt == StoreEvent.Questions) RenderQuestions();
            RenderStatus();
        });
    }

    private void RefreshAll()
    {
        RenderSessions();
        RenderMessages();
        RenderStatus();
    }

    private void RenderSessions()
    {
        SessionList.Items.Clear();
        foreach (var session in _store.Sessions)
        {
            var title = string.IsNullOrEmpty(session.Title) ? "未命名会话" : session.Title;
            var item = new ListViewItem
            {
                Content = new TextBlock
                {
                    Text = title,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                },
                Tag = session.SessionId,
            };
            SessionList.Items.Add(item);
            var active = session.SessionId == _store.ActiveSessionId;
            var isActive = active;
            item.Loaded += (_, _) =>
            {
                if (isActive && item.Content is TextBlock tb)
                {
                    tb.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
                }
            };
        }
        var current = _store.Sessions.FirstOrDefault(s => s.SessionId == _store.ActiveSessionId);
        SessionTitle.Text = current == null
            ? "未选择会话"
            : (string.IsNullOrEmpty(current.Title) ? "未命名会话" : current.Title);
    }

    private void SessionList_ItemClick(object sender, ItemClickEventArgs e)
    {
        if (e.ClickedItem is ListViewItem item && item.Tag is string sessionId)
        {
            _ = _store.SelectSessionAsync(sessionId);
        }
    }

    private async void NewChatButton_Click(object sender, RoutedEventArgs e)
    {
        await _store.CreateSessionAsync("", null, SessionScope.Chat());
    }

    /// <summary>
    /// Build lightweight chat rows from the snapshot. Simple plain text for
    /// v1; markdown rendering is a later iteration (mirrors linux first cut).
    /// </summary>
    private void RenderMessages()
    {
        MessagePanel.Children.Clear();
        foreach (var m in _store.Messages)
        {
            MessagePanel.Children.Add(BuildMessageRow(m));
        }
        MessageScroller.UpdateLayout();
        MessageScroller.ChangeView(null, MessageScroller.ScrollableHeight, null);
    }

    private FrameworkElement BuildMessageRow(CopilotMessage m)
    {
        var panel = new StackPanel { Spacing = 4 };
        if (m.Role == MessageRole.Tool)
        {
            var stateText = m.ToolState switch
            {
                ToolState.Running => "运行中",
                ToolState.Paused => "已暂停",
                ToolState.Ok => "完成",
                ToolState.Error => "失败",
                ToolState.Stopped => "已停止",
                _ => "",
            };
            var label = $"工具: {m.ToolName ?? "工具"} {stateText}".Trim();
            panel.Children.Add(new Border
            {
                Background = (Brush)Application.Current.Resources["FachuanToolBubble"],
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(10, 6, 10, 6),
                Child = new TextBlock
                {
                    Text = label + (string.IsNullOrEmpty(m.Content) ? "" : "\n" + Truncate(m.Content, 500)),
                    TextWrapping = TextWrapping.Wrap,
                    FontSize = 12,
                    Foreground = (Brush)Application.Current.Resources["FachuanMutedForeground"],
                },
            });
            return panel;
        }

        var isUser = m.Role == MessageRole.User;
        var bubble = new Border
        {
            Background = (Brush)Application.Current.Resources[isUser ? "FachuanUserBubble" : "FachuanAssistantBubble"],
            BorderBrush = (Brush)Application.Current.Resources["FachuanBorder"],
            BorderThickness = new Thickness(isUser ? 0 : 1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(12, 8, 12, 8),
            HorizontalAlignment = isUser ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            MaxWidth = 720,
        };
        var text = new StackPanel { Spacing = 4 };
        if (!string.IsNullOrEmpty(m.Thinking) && !m.ThinkingDone)
        {
            text.Children.Add(new TextBlock
            {
                Text = "思考中…",
                FontSize = 11,
                Foreground = (Brush)Application.Current.Resources["FachuanMutedForeground"],
            });
        }
        var body = m.Content;
        if (m.Streaming && string.IsNullOrEmpty(body)) body = "…";
        text.Children.Add(new TextBlock
        {
            Text = body,
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
            Foreground = (Brush)Application.Current.Resources["FachuanForeground"],
        });
        if (string.IsNullOrEmpty(m.Content)) text.Children.RemoveAt(text.Children.Count - 1);

        if (m.Failed || m.Truncated || !string.IsNullOrEmpty(m.FinishReason))
        {
            var marks = new List<string>();
            if (m.Failed) marks.Add("失败");
            if (m.Truncated) marks.Add("已截断");
            if (!string.IsNullOrEmpty(m.FinishReason) && m.FinishReason != "ok") marks.Add(m.FinishReason!);
            if (marks.Count > 0)
            {
                text.Children.Add(new TextBlock
                {
                    Text = string.Join(" · ", marks),
                    FontSize = 11,
                    Foreground = (Brush)Application.Current.Resources["FachuanMutedForeground"],
                });
            }
        }
        bubble.Child = text;
        panel.Children.Add(bubble);
        return panel;
    }

    private static string Truncate(string value, int max) =>
        value.Length <= max ? value : value[..max] + "…";

    private void RenderStatus()
    {
        StatusLabel.Text = _store.IsLoadingHistory
            ? "加载中…"
            : _store.IsStreaming ? "生成中…" : "";
        var used = _store.ContextUsedTokens;
        var total = _store.ContextTotalTokens;
        ContextLabel.Text = used != null && total != null ? $"上下文 {used} / {total}" : "";
        ErrorLabel.Text = _store.LastError ?? "";
        SendButton.Content = _store.IsStreaming ? "停止" : "发送";
    }

    private async void ComposerBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == VirtualKey.Enter)
        {
            var ctrl = Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Control);
            var isCtrl = ctrl.HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down);
            if (isCtrl)
            {
                e.Handled = true;
                await SendFromComposerAsync();
            }
            // Plain Enter inserts a newline (PIT-006: never send on bare Enter).
        }
    }

    private async void SendButton_Click(object sender, RoutedEventArgs e)
    {
        if (_store.IsStreaming)
        {
            await _store.StopAsync();
            return;
        }
        await SendFromComposerAsync();
    }

    private async Task SendFromComposerAsync()
    {
        var text = ComposerBox.Text;
        if (string.IsNullOrWhiteSpace(text) || _store.IsStreaming) return;
        ComposerBox.Text = "";
        await _store.SendAsync(text);
    }

    // MARK: - Approvals / questions

    private void RenderApprovals()
    {
        if (_store.Approvals.Count == 0) return;
        var approval = _store.Approvals[0];
        _ = ShowApprovalDialogAsync(approval);
    }

    private async Task ShowApprovalDialogAsync(PendingApproval approval)
    {
        var argsText = approval.ToolArgs.ValueKind == JsonValueKind.Undefined
            ? "{}"
            : approval.ToolArgs.ToString();
        if (argsText.Length > 2000) argsText = argsText[..2000] + "…";

        var panel = new StackPanel { Spacing = 8 };
        panel.Children.Add(new TextBlock { Text = $"工具：{approval.ToolName}", FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        if (!string.IsNullOrEmpty(approval.RiskLevel))
        {
            panel.Children.Add(new TextBlock { Text = $"风险级别：{approval.RiskLevel}", Foreground = (Brush)Application.Current.Resources["FachuanWarning"] });
        }
        if (!string.IsNullOrEmpty(approval.Message))
        {
            panel.Children.Add(new TextBlock { Text = approval.Message, TextWrapping = TextWrapping.Wrap });
        }
        panel.Children.Add(new TextBox
        {
            Text = argsText,
            IsReadOnly = true,
            AcceptsReturn = true,
            TextWrapping = TextWrapping.Wrap,
            MaxHeight = 200,
        });
        var reasonBox = new TextBox { PlaceholderText = "拒绝理由（可选）" };
        panel.Children.Add(reasonBox);

        var dialog = new ContentDialog
        {
            Title = "需要你的审批",
            Content = panel,
            PrimaryButtonText = "同意",
            CloseButtonText = "拒绝",
            DefaultButton = ContentDialogButton.Primary,
            XamlRoot = Content.XamlRoot,
        };
        if (approval.NeedsSecondConfirmation)
        {
            dialog.PrimaryButtonText = "同意（需二次确认）";
        }
        var result = await dialog.ShowAsync();
        var approved = result == ContentDialogResult.Primary;
        await _store.ApproveAsync(approval.ApprovalId, approved, approved ? null : reasonBox.Text);
        RenderApprovals();
    }

    private void RenderQuestions()
    {
        if (_store.Questions.Count == 0) return;
        var pending = _store.Questions[0];
        _ = ShowQuestionDialogAsync(pending);
    }

    private async Task ShowQuestionDialogAsync(PendingQuestion pending)
    {
        var panel = new StackPanel { Spacing = 10 };
        var inputs = new List<(QuestionSpec Spec, RadioButtons? Radio, TextBox? FreeText)>();
        foreach (var spec in pending.Questions)
        {
            panel.Children.Add(new TextBlock { Text = spec.Question, TextWrapping = TextWrapping.Wrap, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
            if (!string.IsNullOrEmpty(spec.Context))
            {
                panel.Children.Add(new TextBlock { Text = spec.Context, TextWrapping = TextWrapping.Wrap, FontSize = 12, Foreground = (Brush)Application.Current.Resources["FachuanMutedForeground"] });
            }
            RadioButtons? radio = null;
            if (spec.Options.Count > 0)
            {
                radio = new RadioButtons { MaxColumns = 1 };
                foreach (var option in spec.Options)
                {
                    radio.Items.Add(string.IsNullOrEmpty(option.Description) ? option.Label : $"{option.Label} — {option.Description}");
                }
                panel.Children.Add(radio);
            }
            TextBox? free = null;
            if (spec.AllowFreeform)
            {
                free = new TextBox { PlaceholderText = "自由文本" };
                panel.Children.Add(free);
            }
            inputs.Add((spec, radio, free));
        }

        var dialog = new ContentDialog
        {
            Title = "需要你回答",
            Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
            PrimaryButtonText = "提交",
            CloseButtonText = "跳过",
            DefaultButton = ContentDialogButton.Primary,
            XamlRoot = Content.XamlRoot,
        };
        var result = await dialog.ShowAsync();
        if (result == ContentDialogResult.None) return; // dismissed: leave pending for next pull
        var skipped = result == ContentDialogResult.Secondary;
        var answers = new List<QuestionAnswerItem>();
        foreach (var (spec, radio, free) in inputs)
        {
            var item = new QuestionAnswerItem { Id = spec.Id };
            if (radio?.SelectedItem is string selected)
            {
                // RadioButtons renders the "label — description" string; map back to the option label.
                var label = spec.Options.FirstOrDefault(o => (string.IsNullOrEmpty(o.Description) ? o.Label : $"{o.Label} — {o.Description}") == selected)?.Label ?? selected;
                item.Selections.Add(label);
            }
            if (free != null && !string.IsNullOrWhiteSpace(free.Text)) item.Text = free.Text.Trim();
            answers.Add(item);
        }
        await _store.AnswerAsync(pending.QuestionId, answers, skipped);
        RenderQuestions();
    }

    // MARK: - WebView2 bridge

    private async Task EnsureWebAsync()
    {
        if (_webInitialized) return;
        _webInitialized = true;
        try
        {
            var userDataDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "top.xlaw.fachuan", "webview2");
            Directory.CreateDirectory(userDataDir);
            var env = await CoreWebView2Environment.CreateWithOptionsAsync(null, userDataDir, null);
            await WebView.EnsureCoreWebView2Async(env);

            var core = WebView.CoreWebView2;
            core.Settings.IsStatusBarEnabled = false;
            core.WebMessageReceived += OnWebMessageReceived;
            core.NewWindowRequested += OnNewWindowRequested;
            core.NavigationStarting += OnNavigationStarting;

            await core.AddScriptToExecuteOnDocumentCreatedAsync(WebBridge.BootstrapScript(_apiBaseUrl));
            await PushTokensToWebAsync();
            _webReady = true;
            await NavigateWebAsync(_pendingWebUrl ?? _webUrl);
        }
        catch (Exception e)
        {
            WebUrlLabel.Text = $"WebView2 初始化失败：{e.Message}";
        }
    }

    private async Task PushTokensToWebAsync()
    {
        if (WebView.CoreWebView2 == null) return;
        var tokens = await _auth.CurrentTokensAsync();
        if (tokens == null) return;
        var cookieManager = WebView.CoreWebView2.CookieManager;
        var webUri = new Uri(_webUrl);
        var domain = webUri.Host;
        var access = cookieManager.CreateCookie(WebBridge.AccessCookieName, tokens.Access, domain, "/");
        var refresh = cookieManager.CreateCookie(WebBridge.RefreshCookieName, tokens.Refresh, domain, "/");
        if (webUri.Scheme == "https") { access.IsSecure = true; refresh.IsSecure = true; }
        cookieManager.AddOrUpdateCookie(access);
        cookieManager.AddOrUpdateCookie(refresh);
    }

    private async Task NavigateWebAsync(string url)
    {
        if (!_webReady || WebView.CoreWebView2 == null)
        {
            _pendingWebUrl = url;
            return;
        }
        await PushTokensToWebAsync();
        WebView.CoreWebView2.Navigate(url);
    }

    private void OnNavigationStarting(CoreWebView2 sender, CoreWebView2NavigationStartingEventArgs args)
    {
        if (!IsAllowedWebUrl(args.Uri))
        {
            args.Cancel = true;
            try
            {
                _ = Launcher.LaunchUriAsync(new Uri(args.Uri));
            }
            catch (Exception)
            {
                // Invalid URI from page: ignore.
            }
        }
    }

    private bool IsAllowedWebUrl(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return false;
        if (uri.Scheme != "http" && uri.Scheme != "https") return false;
        if (!Uri.TryCreate(_webUrl, UriKind.Absolute, out var web)) return false;
        if (SameOrigin(uri, web)) return true;
        var isLoopback = web.Host is "127.0.0.1" or "localhost" or "::1";
        if (isLoopback && uri.Port == web.Port && uri.Scheme == web.Scheme
            && uri.Host is "127.0.0.1" or "localhost")
        {
            return true;
        }
        return false;
    }

    private static bool SameOrigin(Uri a, Uri b) =>
        a.Scheme == b.Scheme && a.Host == b.Host && a.Port == b.Port;

    private void OnNewWindowRequested(CoreWebView2 sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        args.Handled = true;
        try
        {
            _ = Launcher.LaunchUriAsync(new Uri(args.Uri));
        }
        catch (Exception)
        {
        }
    }

    private async void OnWebMessageReceived(CoreWebView2 sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        string raw;
        try
        {
            raw = args.WebMessageAsJson;
        }
        catch (Exception)
        {
            return;
        }
        await HandleWebMessageAsync(raw, args);
    }

    private async Task HandleWebMessageAsync(string rawJson, CoreWebView2WebMessageReceivedEventArgs? args)
    {
        JsonDocument doc;
        try
        {
            doc = JsonDocument.Parse(rawJson);
        }
        catch (JsonException)
        {
            return;
        }
        using (doc)
        {
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return;
            var type = root.TryGetProperty("type", out var t) && t.ValueKind == JsonValueKind.String ? t.GetString() : null;
            switch (type)
            {
                case "tokenUpdate":
                {
                    var access = root.TryGetProperty("access", out var a) && a.ValueKind == JsonValueKind.String ? a.GetString() : null;
                    var refresh = root.TryGetProperty("refresh", out var r) && r.ValueKind == JsonValueKind.String ? r.GetString() : null;
                    if (string.IsNullOrEmpty(access) || string.IsNullOrEmpty(refresh)) return;
                    await _auth.SaveTokensAsync(new TokenPair { Access = access!, Refresh = refresh! });
                    await PushTokensToWebAsync();
                    return;
                }
                case "logout":
                {
                    await _auth.LogoutAsync();
                    ShowLogin();
                    return;
                }
                case "refresh":
                {
                    var id = root.TryGetProperty("id", out var idEl)
                        ? (idEl.ValueKind == JsonValueKind.Number ? idEl.GetInt64().ToString() : idEl.GetString()) : null;
                    if (string.IsNullOrEmpty(id)) return;
                    string? payload = null;
                    try
                    {
                        var pair = await _auth.RefreshTokensAsync();
                        payload = JsonSerializer.Serialize(new { access = pair.Access, refresh = pair.Refresh });
                        await PushTokensToWebAsync();
                    }
                    catch (FachuanException)
                    {
                        payload = "null";
                    }
                    if (payload != "null")
                    {
                        var rawPayload = payload;
                        var script = $"window.__fachuanResolveRefresh({id}, {rawPayload});";
                        if (WebView.CoreWebView2 != null) await WebView.CoreWebView2.ExecuteScriptAsync(script);
                    }
                    else
                    {
                        if (WebView.CoreWebView2 != null)
                            await WebView.CoreWebView2.ExecuteScriptAsync($"window.__fachuanResolveRefresh({id}, null);");
                    }
                    return;
                }
            }
        }
    }
}
