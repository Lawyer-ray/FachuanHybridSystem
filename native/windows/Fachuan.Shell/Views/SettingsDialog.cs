using System.Diagnostics;
using System.Reflection;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Views;

/// <summary>
/// Modular Settings dialog: live appearance switching, desktop notification toggle,
/// server endpoints summary, version info, and one-click diagnostics log folder open.
/// </summary>
public static class SettingsDialog
{
    public static async Task ShowAsync(
        DialogService dialogs,
        ThemeService theme,
        AppSettings settings,
        string apiBaseUrl,
        string webUrl,
        Action onThemeChanged,
        Action? focusFallback = null)
    {
        var appearance = new RadioButtons { MaxColumns = 3 };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(appearance, "外观");
        appearance.Items.Add("跟随系统");
        appearance.Items.Add("浅色");
        appearance.Items.Add("深色");
        appearance.SelectedIndex = theme.CurrentAppearanceIndex;

        ContentDialog? dialogRef = null;
        appearance.SelectionChanged += (_, _) =>
        {
            var idx = Math.Clamp(appearance.SelectedIndex, 0, 2);
            theme.ApplyAppearanceIndex(idx);
            settings.Appearance = idx;
            settings.Save();
            if (dialogRef != null) dialogRef.RequestedTheme = theme.ActualTheme;
            onThemeChanged();
            ScreenReaderService.Announce($"外观已切换为{appearance.SelectedItem}");
        };

        var notifyToggle = new ToggleSwitch
        {
            Header = "后台桌面通知",
            IsOn = settings.NotificationsEnabled,
            OnContent = "开启（回答完成或需审批时提醒）",
            OffContent = "已关闭",
        };
        notifyToggle.Toggled += (_, _) =>
        {
            settings.NotificationsEnabled = notifyToggle.IsOn;
            settings.Save();
            ScreenReaderService.Announce(notifyToggle.IsOn ? "桌面通知已开启" : "桌面通知已关闭");
        };

        var openLogsBtn = new Button
        {
            Content = "打开日志目录",
            CornerRadius = new CornerRadius(6),
        };
        openLogsBtn.Click += (_, _) =>
        {
            try
            {
                Directory.CreateDirectory(AppLogger.LogDirectory);
                Process.Start(new ProcessStartInfo
                {
                    FileName = AppLogger.LogDirectory,
                    UseShellExecute = true,
                });
            }
            catch (Exception ex)
            {
                AppLogger.Warn("settings", $"Failed to open log directory: {ex.GetType().Name}");
            }
        };

        var version = Assembly.GetExecutingAssembly().GetName().Version?.ToString(3) ?? "1.0.0";

        var panel = new StackPanel { Spacing = 12, MinWidth = 380 };
        panel.Children.Add(new TextBlock { Text = "外观", FontWeight = FontWeights.SemiBold });
        panel.Children.Add(appearance);
        panel.Children.Add(new TextBlock
        {
            Text = "主题实时生效，支持跟随 Windows 11 系统主题及高对比度模式。",
            FontSize = 11,
            Foreground = theme.Brush("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
        });
        panel.Children.Add(notifyToggle);
        panel.Children.Add(new TextBlock { Text = "连接与诊断", FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 4, 0, 0) });
        panel.Children.Add(new TextBlock
        {
            Text = $"API：{apiBaseUrl}\nWeb：{webUrl}\n版本：v{version}",
            FontSize = 12,
            Foreground = theme.Brush("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
        });
        panel.Children.Add(openLogsBtn);

        var dialog = new ContentDialog
        {
            Title = "设置",
            Content = new ScrollViewer { Content = panel, MaxHeight = 460 },
            PrimaryButtonText = "完成",
            DefaultButton = ContentDialogButton.Primary,
        };
        dialogRef = dialog;
        await dialogs.ShowAsync(dialog, focusFallback);
    }
}
