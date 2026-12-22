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

    public void SetError(string? message)
    {
        var text = message ?? "";
        // Show first, then assign: changing Text while Collapsed may not raise LiveRegionChanged.
        LoginError.Visibility = string.IsNullOrEmpty(text) ? Visibility.Collapsed : Visibility.Visible;
        LoginError.Text = "";
        LoginError.Text = text;
        if (text.Length > 0) ScreenReaderService.AnnounceError($"登录失败：{text}");
    }

    public void FocusFirst() => UsernameBox.Focus(FocusState.Programmatic);

    public void SetBusy(bool busy)
    {
        LoginProgress.IsActive = busy;
        LoginButtonText.Text = busy ? "正在登录…" : "登录";
        LoginButton.IsEnabled = !busy;
        ServerBox.IsEnabled = !busy;
        UsernameBox.IsEnabled = !busy;
        PasswordBox.IsEnabled = !busy;
    }

    public void ClearPassword() => PasswordBox.Password = "";

    private void LoginButton_Click(object sender, RoutedEventArgs e) => Submit();

    private void Input_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == VirtualKey.Enter) Submit();
    }

    private void Submit()
    {
        if (!LoginButton.IsEnabled) return;
        var check = LoginForm.Validate(ServerBox.Text, UsernameBox.Text, PasswordBox.Password);
        if (check.Error is not null)
        {
            SetError(check.Error);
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
