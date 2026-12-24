using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Windows.System;

namespace Fachuan.Shell.Views;

public sealed partial class LoginView : UserControl
{
    public event Action<string, string, string>? LoginSubmitted;

    public LoginView()
    {
        InitializeComponent();
    }

    public string ServerUrl
    {
        get => ServerBox.Text.Trim();
        set => ServerBox.Text = value;
    }

    public void SetError(string? message, string announcePrefix = "登录失败：")
    {
        var text = message ?? "";
        // Show first, then assign: changing Text while Collapsed may not raise LiveRegionChanged.
        LoginError.Visibility = string.IsNullOrEmpty(text) ? Visibility.Collapsed : Visibility.Visible;
        LoginError.Text = "";
        LoginError.Text = text;
        if (text.Length > 0) ScreenReaderService.AnnounceError($"{announcePrefix}{text}");
    }

    public void FocusFirst() => UsernameBox.Focus(FocusState.Programmatic);

    public void FocusServer() => ServerBox.Focus(FocusState.Programmatic);

    public void SetBusy(bool busy)
    {
        LoginProgress.IsActive = busy;
        LoginButtonText.Text = busy ? "正在登录…" : "登录";
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(LoginButton, busy ? "正在登录" : "登录");
        LoginButton.IsEnabled = !busy;
        ServerBox.IsEnabled = !busy;
        UsernameBox.IsEnabled = !busy;
        PasswordBox.IsEnabled = !busy;
    }

    public void ClearPassword() => PasswordBox.Password = "";

    private void LoginButton_Click(object sender, RoutedEventArgs e) => Submit();

    private readonly ImeGuard _ime = new();
    private static long NowMs => Environment.TickCount64;

    private void Input_TextCompositionStarted(object sender, TextCompositionStartedEventArgs e) => _ime.OnStarted();

    private void Input_TextCompositionEnded(object sender, TextCompositionEndedEventArgs e) => _ime.OnEnded(NowMs);

    private void Input_LostFocus(object sender, RoutedEventArgs e) => _ime.OnLostFocus(NowMs);

    // Typing/edit after a validation or login error clears the stale banner (no announcement).
    private void Input_TextChanged(object sender, TextChangedEventArgs e)
    {
        if (LoginError.Visibility == Visibility.Visible) SetError(null);
    }

    private void PasswordBox_PasswordChanged(object sender, RoutedEventArgs e)
    {
        if (LoginError.Visibility == Visibility.Visible) SetError(null);
    }

    /// <summary>Resets IME state before the window deactivates/hides.</summary>
    public void ResetImeState() => _ime.Reset();

    private void Input_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key != VirtualKey.Enter) return;
        // Guard against IME-confirming Enter (229 or the 80ms trailing window after composition end)
        // and against pressing Enter right after focus left mid-composition.
        if (_ime.ShouldIgnoreKey(NowMs, (int)e.Key, (int)e.OriginalKey, imeSensitiveKey: true)) return;
        if (_ime.WasInterruptedRecently(NowMs)) return;
        Submit();
    }

    private void Submit()
    {
        if (!LoginButton.IsEnabled) return;
        var check = LoginForm.Validate(ServerBox.Text, UsernameBox.Text, PasswordBox.Password);
        if (check.Error is not null)
        {
            // Field validation messages already read as instructions ("请输入用户名…"), not a
            // failed login attempt: announce without the "登录失败：" prefix.
            SetError(check.Error, announcePrefix: "");
            var target = check.Field switch
            {
                LoginField.Server => (Control)ServerBox,
                LoginField.Username => UsernameBox,
                _ => PasswordBox,
            };
            target.Focus(FocusState.Programmatic);
            return;
        }
        LoginSubmitted?.Invoke(check.Server, check.Username, PasswordBox.Password);
    }
}
