using System.Diagnostics;
using Fachuan.Core;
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
        var appearance = new RadioButtons { MaxColumns = 3, Header = "外观" };
        appearance.Items.Add("跟随系统");
        appearance.Items.Add("浅色");
        appearance.Items.Add("深色");
        appearance.SelectedIndex = theme.CurrentAppearanceIndex;

        var mutedTexts = new List<TextBlock>();
        ContentDialog? dialogRef = null;
        appearance.SelectionChanged += (_, _) =>
        {
            var idx = Math.Clamp(appearance.SelectedIndex, 0, 2);
            theme.ApplyAppearanceIndex(idx);
            settings.Appearance = idx;
            settings.Save();
            // Follow "跟随系统" (Default) instead of pinning the dialog to the resolved Light/Dark.
            if (dialogRef != null) dialogRef.RequestedTheme = theme.RequestedTheme;
            RefreshMutedForegrounds();
            onThemeChanged();
            ScreenReaderService.Announce($"外观已切换为{appearance.SelectedItem}");
        };

        var notifyToggle = new ToggleSwitch
        {
            Header = "后台桌面通知",
            IsOn = settings.NotificationsEnabled,
            OnContent = "开启",
            OffContent = "关闭",
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(notifyToggle, "回答完成或需审批时提醒");
        notifyToggle.Toggled += (_, _) =>
        {
            settings.NotificationsEnabled = notifyToggle.IsOn;
            settings.Save();
            ScreenReaderService.Announce(notifyToggle.IsOn ? "桌面通知已开启" : "桌面通知已关闭");
        };

        var trayToggle = new ToggleSwitch
        {
            Header = "关闭主窗口时最小化到托盘",
            IsOn = settings.CloseToTray,
            OnContent = "开启",
            OffContent = "关闭",
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(trayToggle, "关闭窗口后继续在后台接收回答与审批提醒；从托盘菜单可退出");
        trayToggle.Toggled += (_, _) =>
        {
            settings.CloseToTray = trayToggle.IsOn;
            settings.Save();
            ScreenReaderService.Announce(trayToggle.IsOn ? "关闭到托盘已开启" : "关闭到托盘已关闭");
        };

        var openLogsBtn = new Button
        {
            Content = "打开日志目录",
            HorizontalAlignment = HorizontalAlignment.Left,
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

        var version = AppVersion.Current().ToNormalizedString();

        var panel = new StackPanel { Spacing = 12, MinWidth = 380 };
        panel.Children.Add(appearance);
        var themeHint = new TextBlock
        {
            Text = "主题实时生效，支持跟随 Windows 11 系统主题及高对比度模式。",
            FontSize = 12,
            Foreground = theme.Brush("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
        };
        mutedTexts.Add(themeHint);
        panel.Children.Add(themeHint);
        panel.Children.Add(notifyToggle);
        panel.Children.Add(trayToggle);
        panel.Children.Add(new TextBlock { Text = "连接与诊断", FontWeight = FontWeights.SemiBold, FontSize = 14, Margin = new Thickness(0, 4, 0, 0) });
        var endpoints = new TextBlock
        {
            Text = $"API 地址：{apiBaseUrl}\nWeb 地址：{webUrl}\n版本：v{version}",
            FontSize = 12,
            Foreground = theme.Brush("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
        };
        mutedTexts.Add(endpoints);
        panel.Children.Add(endpoints);
        panel.Children.Add(openLogsBtn);

        void RefreshMutedForegrounds()
        {
            // Code-built TextBlocks don't re-resolve {ThemeResource}; refresh them on theme change.
            foreach (var tb in mutedTexts)
            {
                tb.Foreground = theme.Brush("FachuanMutedForeground");
            }
        }

        var dialog = new ContentDialog
        {
            Title = "设置",
            Content = new ScrollViewer { Content = panel, MaxHeight = 460 },
            CloseButtonText = "完成",
            DefaultButton = ContentDialogButton.Close,
        };
        dialog.ActualThemeChanged += (_, _) => RefreshMutedForegrounds();
        dialogRef = dialog;
        await dialogs.ShowAsync(dialog, focusFallback);
    }
}
