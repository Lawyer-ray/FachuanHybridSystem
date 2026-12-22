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
    private AuthManager? _auth;
    private string _apiBaseUrl = "";
    private string _webUrl = "";
    private bool _initialized;
    private bool _ready;
    private string? _bootstrapScriptId;
    private string? _pendingUrl;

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

    public void Activate() => AppLogger.RunSafe(EnsureInitializedAsync, "web");

    public void Reload()
    {
        if (_ready && WebView.CoreWebView2 != null)
        {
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
        try
        {
            if (WebView.CoreWebView2 == null) return;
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
        if (_initialized)
        {
            if (_ready) await PushTokensAsync();
            return;
        }
        _initialized = true;
        WebErrorPanel.Visibility = Visibility.Collapsed;
        try
        {
            var userDataDir = Path.Combine(AppLogger.AppDataDirectory, "webview2");
            Directory.CreateDirectory(userDataDir);
            var env = await CoreWebView2Environment.CreateWithOptionsAsync(null, userDataDir, null);
            await WebView.EnsureCoreWebView2Async(env);

            var core = WebView.CoreWebView2;
            core.Settings.IsStatusBarEnabled = false;
            core.WebMessageReceived += OnWebMessageReceived;
            core.NewWindowRequested += OnNewWindowRequested;
            core.NavigationStarting += OnNavigationStarting;

            _bootstrapScriptId = await core.AddScriptToExecuteOnDocumentCreatedAsync(WebBridge.BootstrapScript(_apiBaseUrl));
            await PushTokensAsync();
            _ready = true;
            await NavigateAsync(_pendingUrl ?? _webUrl);
        }
        catch (Exception ex)
        {
            _initialized = false;
            AppLogger.Error("web", "WebView2 init failed", ex);
            WebErrorLabel.Text = $"WebView2 初始化失败：{ex.Message}";
            WebErrorPanel.Visibility = Visibility.Visible;
        }
    }

    private async Task ReinstallBootstrapAndNavigateAsync()
    {
        if (WebView.CoreWebView2 == null) return;
        if (!string.IsNullOrEmpty(_bootstrapScriptId))
        {
            WebView.CoreWebView2.RemoveScriptToExecuteOnDocumentCreated(_bootstrapScriptId);
        }
        _bootstrapScriptId = await WebView.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(WebBridge.BootstrapScript(_apiBaseUrl));
        await PushTokensAsync();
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
        string raw;
        try { raw = args.WebMessageAsJson; }
        catch (Exception) { return; }
        AppLogger.RunSafe(() => HandleWebMessageAsync(raw), "web");
    }

    private async Task HandleWebMessageAsync(string rawJson)
    {
        if (_auth == null) return;
        JsonDocument doc;
        try { doc = JsonDocument.Parse(rawJson); }
        catch (JsonException) { return; }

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
                    await PushTokensAsync();
                    return;
                }
                case "logout":
                {
                    await ClearSessionAsync();
                    LogoutFromWebRequested?.Invoke();
                    return;
                }
                case "refresh":
                {
                    if (!root.TryGetProperty("id", out var idEl)) return;
                    string idLiteral;
                    if (idEl.ValueKind == JsonValueKind.Number && idEl.TryGetInt64(out var numId))
                    {
                        idLiteral = numId.ToString();
                    }
                    else if (idEl.ValueKind == JsonValueKind.String && !string.IsNullOrEmpty(idEl.GetString()))
                    {
                        idLiteral = WebBridge.JsStringLiteral(idEl.GetString()!);
                    }
                    else
                    {
                        return;
                    }

                    string? payload = null;
                    try
                    {
                        var pair = await _auth.RefreshTokensAsync();
                        payload = JsonSerializer.Serialize(new { access = pair.Access, refresh = pair.Refresh });
                        await PushTokensAsync();
                    }
                    catch (FachuanException)
                    {
                        payload = null;
                    }

                    if (WebView.CoreWebView2 != null)
                    {
                        var script = payload != null
                            ? $"window.__fachuanResolveRefresh({idLiteral}, {payload});"
                            : $"window.__fachuanResolveRefresh({idLiteral}, null);";
                        await WebView.CoreWebView2.ExecuteScriptAsync(script);
                    }
                    return;
                }
            }
        }
    }

    private void RetryButton_Click(object sender, RoutedEventArgs e)
    {
        _initialized = false;
        AppLogger.RunSafe(EnsureInitializedAsync, "web");
    }
}
