using System.Diagnostics;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Views;

/// <summary>
/// Modular Settings dialog: live appearance switching, desktop notification toggle, privacy &
/// security shields, server endpoints summary, version info, and one-click diagnostics log
/// folder open.
/// </summary>
public static class SettingsDialog
{
    /// <param name="onCaptureProtectionChanged">Host applies the screen-sharing shield (null = no shield wiring).</param>
    /// <param name="onGlobalHotKeyChanged">Host registers/releases the global Ctrl+Alt+Space hotkey; a failed
    /// registration must set <see cref="AppSettings.GlobalHotKeyEnabled"/> back to false so the toggle shows the truth.</param>
    /// <param name="onPrivacyShieldChanged">Host re-applies the lock privacy shield setting.</param>
    /// <param name="onClipboardGuardChanged">Host re-applies the clipboard guard setting.</param>
    /// <param name="openSkillsMcp">Entry button for the skills &amp; MCP dialog; hidden when null.</param>
    /// <param name="openTaskCenter">Entry button for the task center dialog; hidden when null.</param>
    public static async Task ShowAsync(
        DialogService dialogs,
        ThemeService theme,
        AppSettings settings,
        string apiBaseUrl,
        string webUrl,
        Action onThemeChanged,
        Func<Task<UpdateCheckResult>>? checkForUpdate = null,
        Action? focusFallback = null,
        Action<bool>? onCaptureProtectionChanged = null,
        Action<bool>? onGlobalHotKeyChanged = null,
        Action<bool>? onPrivacyShieldChanged = null,
        Action<bool>? onClipboardGuardChanged = null,
        Func<Task>? openSkillsMcp = null,
        Func<Task>? openTaskCenter = null)
    {
        var appearance = new RadioButtons { MaxColumns = 3 };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(appearance, "外观");
        appearance.Items.Add("跟随系统");
        appearance.Items.Add("浅色");
        appearance.Items.Add("深色");
        appearance.SelectedIndex = theme.CurrentAppearanceIndex;

        // Code-built elements don't re-resolve {ThemeResource}; register a refresher per brush so
        // appearance switches and ActualThemeChanged repaint cards/text/icons consistently.
        var themeRefreshers = new List<Action>();
        void TrackMuted(TextBlock tb) => themeRefreshers.Add(() => tb.Foreground = theme.Brush("FachuanMutedForeground"));
        void TrackCard(Border border) => themeRefreshers.Add(() =>
        {
            border.Background = theme.Brush("FachuanCard");
            border.BorderBrush = theme.Brush("FachuanBorder");
        });
        void RefreshThemeBrushes()
        {
            foreach (var refresh in themeRefreshers) refresh();
        }

        TextBlock SectionHeader(string text)
        {
            var header = new TextBlock
            {
                Text = text,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 8, 0, 0),
            };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetHeadingLevel(
                header, Microsoft.UI.Xaml.Automation.Peers.AutomationHeadingLevel.Level2);
            TrackMuted(header);
            return header;
        }

        Border Card(string? title, string? description, FrameworkElement content, string? glyph = null, bool stacked = false)
        {
            var head = new StackPanel { Spacing = 2 };
            if (!string.IsNullOrEmpty(title))
            {
                head.Children.Add(new TextBlock
                {
                    Text = title,
                    FontSize = 14,
                    FontWeight = FontWeights.SemiBold,
                    TextWrapping = TextWrapping.Wrap,
                });
            }
            if (!string.IsNullOrEmpty(description))
            {
                var desc = new TextBlock
                {
                    Text = description,
                    FontSize = 12,
                    TextWrapping = TextWrapping.Wrap,
                    Foreground = theme.Brush("FachuanMutedForeground"),
                };
                TrackMuted(desc);
                head.Children.Add(desc);
            }

            var body = new Grid { ColumnSpacing = 12, RowSpacing = 6 };
            var textColumn = 0;
            if (glyph != null)
            {
                var icon = new FontIcon
                {
                    Glyph = glyph,
                    FontSize = 16,
                    VerticalAlignment = VerticalAlignment.Top,
                    Margin = new Thickness(0, 2, 0, 0),
                    Foreground = theme.Brush("FachuanMutedForeground"),
                };
                themeRefreshers.Add(() => icon.Foreground = theme.Brush("FachuanMutedForeground"));
                body.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                body.Children.Add(icon);
                textColumn = 1;
            }
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            if (!stacked) body.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(head, textColumn);
            body.Children.Add(head);
            if (stacked)
            {
                // Explicit rows: Grid ignores Grid.Row=1 when RowDefinitions is empty.
                body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                Grid.SetRow(content, 1);
                Grid.SetColumn(content, textColumn);
            }
            else
            {
                Grid.SetColumn(content, textColumn + 1);
                content.VerticalAlignment = VerticalAlignment.Center;
            }
            body.Children.Add(content);

            var border = new Border
            {
                Background = theme.Brush("FachuanCard"),
                BorderBrush = theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(12, 10, 12, 10),
                Child = body,
            };
            // Border has no automation peer, so a Border-level Name would never reach UIA; the
            // card's title TextBlock is what Narrator reads.
            // The description doubles as HelpText for the content control unless it already has one
            // (Border has no automation peer, so a Border-level Name never reaches UIA).
            if (content is Control cardControl
                && string.IsNullOrWhiteSpace(Microsoft.UI.Xaml.Automation.AutomationProperties.GetHelpText(cardControl))
                && !string.IsNullOrWhiteSpace(description))
            {
                Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(cardControl, description);
            }
            TrackCard(border);
            return border;
        }

        ContentDialog? dialogRef = null;
        appearance.SelectionChanged += (_, _) =>
        {
            if (appearance.SelectedIndex < 0) return; // container recycling can raise -1: ignore
            var idx = Math.Clamp(appearance.SelectedIndex, 0, 2);
            theme.ApplyAppearanceIndex(idx);
            settings.Appearance = idx;
            settings.Save();
            // Follow "跟随系统" (Default) instead of pinning the dialog to the resolved Light/Dark.
            if (dialogRef != null) dialogRef.RequestedTheme = theme.RequestedTheme;
            RefreshThemeBrushes();
            onThemeChanged();
            ScreenReaderService.Announce($"外观已切换为{appearance.SelectedItem}");
        };

        var notifyToggle = new ToggleSwitch
        {
            IsOn = settings.NotificationsEnabled,
            OnContent = "开启",
            OffContent = "关闭",
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(notifyToggle, "后台桌面通知");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(notifyToggle, "回答完成或需审批时提醒");
        notifyToggle.Toggled += (_, _) =>
        {
            settings.NotificationsEnabled = notifyToggle.IsOn;
            settings.Save();
            ScreenReaderService.Announce(notifyToggle.IsOn ? "桌面通知已开启" : "桌面通知已关闭");
        };

        var trayToggle = new ToggleSwitch
        {
            IsOn = settings.CloseToTray,
            OnContent = "开启",
            OffContent = "关闭",
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(trayToggle, "关闭主窗口时最小化到托盘");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(trayToggle, "关闭窗口后继续在后台接收回答与审批提醒；从托盘菜单可退出");
        trayToggle.Toggled += (_, _) =>
        {
            settings.CloseToTray = trayToggle.IsOn;
            settings.Save();
            ScreenReaderService.Announce(trayToggle.IsOn ? "关闭到托盘已开启" : "关闭到托盘已关闭");
        };

        // 隐私与安全：四个开关全部写入 settings.json（缺字段时用默认值），每次切换立即生效。
        ToggleSwitch PrivacyToggle(bool isOn, string name, string help)
        {
            var toggle = new ToggleSwitch { IsOn = isOn, OnContent = "开启", OffContent = "关闭" };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(toggle, name);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(toggle, help);
            return toggle;
        }

        var captureToggle = PrivacyToggle(settings.CaptureProtectionEnabled, "屏幕共享隐身",
            "开启后本窗口从屏幕共享与录屏画面中剔除（需 Windows 10 2004 及以上）");
        captureToggle.Toggled += (_, _) =>
        {
            settings.CaptureProtectionEnabled = captureToggle.IsOn;
            settings.Save();
            onCaptureProtectionChanged?.Invoke(captureToggle.IsOn);
            ScreenReaderService.Announce(captureToggle.IsOn ? "屏幕共享隐身已开启" : "屏幕共享隐身已关闭");
        };

        var privacyShieldToggle = PrivacyToggle(settings.PrivacyShieldOnLock, "锁屏隐私遮罩",
            "Windows 锁屏时退出屏幕共享隐身，护盾状态不残留到锁屏与登录界面");
        privacyShieldToggle.Toggled += (_, _) =>
        {
            settings.PrivacyShieldOnLock = privacyShieldToggle.IsOn;
            settings.Save();
            onPrivacyShieldChanged?.Invoke(privacyShieldToggle.IsOn);
            ScreenReaderService.Announce(privacyShieldToggle.IsOn ? "锁屏隐私遮罩已开启" : "锁屏隐私遮罩已关闭");
        };

        var clipboardToggle = PrivacyToggle(settings.ClipboardGuardEnabled, "剪贴板保护",
            "复制的文本不写入剪贴板历史；高敏内容 60 秒后自动清空");
        clipboardToggle.Toggled += (_, _) =>
        {
            settings.ClipboardGuardEnabled = clipboardToggle.IsOn;
            settings.Save();
            onClipboardGuardChanged?.Invoke(clipboardToggle.IsOn);
            ScreenReaderService.Announce(clipboardToggle.IsOn ? "剪贴板保护已开启" : "剪贴板保护已关闭");
        };

        var hotkeyToggle = PrivacyToggle(settings.GlobalHotKeyEnabled, "全局速问热键 Ctrl+Alt+Space",
            "在任何程序里按下即可唤起速问窗口；热键被其它程序占用时会提示并保持关闭");
        var syncingHotkeyToggle = false;
        hotkeyToggle.Toggled += (_, _) =>
        {
            if (syncingHotkeyToggle) return;
            settings.GlobalHotKeyEnabled = hotkeyToggle.IsOn;
            settings.Save();
            onGlobalHotKeyChanged?.Invoke(hotkeyToggle.IsOn);
            // 注册失败时宿主把设置回滚为关闭：把开关也拨回去，不留一个未生效的“开启”。
            if (settings.GlobalHotKeyEnabled != hotkeyToggle.IsOn)
            {
                syncingHotkeyToggle = true;
                try { hotkeyToggle.IsOn = settings.GlobalHotKeyEnabled; }
                finally { syncingHotkeyToggle = false; }
                return; // 失败原因已由宿主播报
            }
            ScreenReaderService.Announce(hotkeyToggle.IsOn ? "全局速问热键已开启" : "全局速问热键已关闭");
        };

        // 技能与 MCP / 任务中心都是独立的 ContentDialog，而 DialogService 在整个对话框生命周期
        // 持有信号量：先关掉本对话框，再由调用方在 ShowAsync 返回后打开目标对话框（与“恢复默认”
        // 的确认框同一理由：嵌套 ShowAsync 只会排在后面等这里关）。
        Func<Task>? pendingEntry = null;
        Button EntryButton(string label, string help, Func<Task> action)
        {
            var button = new Button { Content = label, HorizontalAlignment = HorizontalAlignment.Left };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, label);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(button, help);
            button.Click += (_, _) =>
            {
                pendingEntry = action;
                dialogRef?.Hide();
            };
            return button;
        }

        var entries = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        if (openSkillsMcp != null)
        {
            entries.Children.Add(EntryButton("技能与 MCP", "管理技能启停、MCP 服务与全局审批模式", openSkillsMcp));
        }
        if (openTaskCenter != null)
        {
            entries.Children.Add(EntryButton("任务中心", "查看后台任务、取消任务并回到原会话", openTaskCenter));
        }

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
                ScreenReaderService.AnnounceError("无法打开日志目录，请手动打开：" + AppLogger.LogDirectory);
            }
        };

        var version = AppVersion.Current(typeof(SettingsDialog).Assembly).ToNormalizedString();
        var endpoints = new TextBlock
        {
            Text = $"API 地址：{apiBaseUrl}\nWeb 地址：{webUrl}\n版本：v{version}",
            FontSize = 12,
            Foreground = theme.Brush("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
        };
        TrackMuted(endpoints);

        // Manual update check only: a single GET on click, no download/install/polling. When no
        // manifest URL is configured (checkForUpdate == null) the section stays hidden.
        var updateStatus = new TextBlock
        {
            Text = $"当前版本 v{version}",
            FontSize = 12,
            Foreground = theme.Brush("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
        };
        TrackMuted(updateStatus);
        var checkUpdateBtn = new Button { Content = "检查更新", HorizontalAlignment = HorizontalAlignment.Left };
        var openReleaseBtn = new Button
        {
            Content = "打开发布页",
            HorizontalAlignment = HorizontalAlignment.Left,
            Visibility = Visibility.Collapsed,
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(checkUpdateBtn, "仅在点击时检查一次；不自动下载或安装");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(openReleaseBtn, "在默认浏览器中打开更新发布页");
        var updatePanel = new StackPanel { Spacing = 8 };
        updatePanel.Children.Add(updateStatus);
        updatePanel.Children.Add(checkUpdateBtn);
        updatePanel.Children.Add(openReleaseBtn);
        var dialogClosed = false;
        checkUpdateBtn.Click += async (_, _) =>
        {
            var check = checkForUpdate;
            if (check == null) return;
            // Keep the button enabled (disabling drops focus for keyboard/screen-reader users);
            // guard re-entry with a local flag instead and reflect busy state via text + Name.
            if (checkUpdateBtn.Tag as string == "busy") return;
            checkUpdateBtn.Tag = "busy";
            checkUpdateBtn.Content = "检查中…";
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(checkUpdateBtn, "正在检查更新");
            updateStatus.Text = "正在检查更新…";
            ScreenReaderService.Announce("正在检查更新");
            try
            {
                var r = await check();
                if (dialogClosed) return; // dialog was dismissed while the 8s check ran: don't touch old controls
                if (r.Status == UpdateCheckStatus.Failed)
                {
                    AppLogger.Warn("settings", $"Update check failed: {r.Error}");
                }
                var showRelease = r.Status == UpdateCheckStatus.UpdateAvailable && UpdateChecker.IsSafeHttpUrl(r.DownloadUrl);
                var failureText = r.Error switch
                {
                    "timeout" => "检查更新超时，请检查网络后重试",
                    "更新清单过大" => "更新清单过大，已取消检查",
                    var e when e.StartsWith("HTTP ", StringComparison.Ordinal) => $"检查更新失败（{e}），请稍后重试",
                    "无效的更新清单" or "更新清单版本号无效" or "当前版本号无效" => "更新清单或当前版本号无效，无法检查更新",
                    "更新下载地址无效" or "更新清单缺少有效 SHA256" => "更新清单校验失败，请检查更新源配置",
                    _ => "检查更新失败，请稍后重试",
                };
                updateStatus.Text = r.Status switch
                {
                    UpdateCheckStatus.UpdateAvailable =>
                        $"发现新版本 v{r.LatestVersion}（当前 v{r.CurrentVersion}）" +
                        (string.IsNullOrEmpty(r.Notes) ? "" : $"\n{r.Notes}") +
                        (string.IsNullOrEmpty(r.Sha256) ? "" : $"\nSHA256：{r.Sha256}"),
                    UpdateCheckStatus.UpToDate => $"已是最新版本 v{r.CurrentVersion}",
                    UpdateCheckStatus.NoAssetForRid => "暂无适用于当前架构的安装包",
                    UpdateCheckStatus.NotConfigured => "未配置更新源",
                    _ => failureText,
                };
                openReleaseBtn.Tag = r.DownloadUrl;
                openReleaseBtn.Visibility = showRelease ? Visibility.Visible : Visibility.Collapsed;
                // Announce a single line: the visible text may carry Notes + SHA256 (multi-line).
                var summary = r.Status switch
                {
                    UpdateCheckStatus.UpdateAvailable => $"发现新版本 v{r.LatestVersion}（当前 v{r.CurrentVersion}）",
                    UpdateCheckStatus.UpToDate => $"已是最新版本 v{r.CurrentVersion}",
                    UpdateCheckStatus.NoAssetForRid => "暂无适用于当前架构的安装包",
                    UpdateCheckStatus.NotConfigured => "未配置更新源",
                    _ => failureText,
                };
                if (r.Status == UpdateCheckStatus.Failed)
                {
                    ScreenReaderService.AnnounceError(summary);
                }
                else
                {
                    ScreenReaderService.Announce(summary);
                }
            }
            catch (Exception ex)
            {
                AppLogger.Warn("settings", $"Update check failed: {ex.GetType().Name}");
                if (dialogClosed) return;
                updateStatus.Text = "检查更新失败，请稍后重试";
                openReleaseBtn.Tag = null;
                openReleaseBtn.Visibility = Visibility.Collapsed;
                ScreenReaderService.AnnounceError(updateStatus.Text);
            }
            finally
            {
                checkUpdateBtn.Tag = null;
                checkUpdateBtn.Content = "检查更新";
                Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(checkUpdateBtn, "检查更新");
            }
        };
        openReleaseBtn.Click += (_, _) =>
        {
            var url = openReleaseBtn.Tag as string;
            if (!UpdateChecker.IsSafeHttpUrl(url)) return;
            try
            {
                Process.Start(new ProcessStartInfo { FileName = url!, UseShellExecute = true });
            }
            catch (Exception ex)
            {
                AppLogger.Warn("settings", $"Failed to open release page: {ex.GetType().Name}");
                ScreenReaderService.AnnounceError("无法打开发布页，请检查默认浏览器设置");
            }
        };

        var panel = new StackPanel { Spacing = 8, MinWidth = 380 };
        panel.Children.Add(SectionHeader("外观"));
        panel.Children.Add(Card(null, "主题实时生效，支持跟随 Windows 系统主题及高对比度模式。",
            appearance, glyph: "\uE790", stacked: true));
        panel.Children.Add(SectionHeader("通知"));
        var systemState = NotificationService.GetSystemNotificationState();
        var notifyHint = systemState switch
        {
            NotificationService.SystemNotificationState.Unsupported => "当前系统不支持应用通知。",
            NotificationService.SystemNotificationState.Disabled => "Windows 已关闭本应用通知，请在系统设置中开启。",
            NotificationService.SystemNotificationState.DisabledByPolicy => "通知已被系统策略禁用，请联系管理员。",
            _ => null,
        };
        if (notifyHint == null)
        {
            panel.Children.Add(Card("后台桌面通知", "回答完成或需审批时提醒", notifyToggle));
        }
        else
        {
            var notifyBody = new StackPanel { Spacing = 4 };
            notifyBody.Children.Add(notifyToggle);
            var hint = new TextBlock { Text = notifyHint, FontSize = 11, TextWrapping = TextWrapping.Wrap };
            TrackMuted(hint);
            notifyBody.Children.Add(hint);
            if (systemState == NotificationService.SystemNotificationState.Disabled)
            {
                var openNotifySettings = new HyperlinkButton
                {
                    Content = "打开 Windows 通知设置",
                    Padding = new Thickness(8, 4, 8, 4),
                };
                Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(openNotifySettings, "打开 Windows 通知设置");
                openNotifySettings.Click += (_, _) =>
                {
                    try
                    {
                        Process.Start(new ProcessStartInfo { FileName = "ms-settings:notifications", UseShellExecute = true });
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("settings", $"Failed to open notification settings: {ex.GetType().Name}");
                        ScreenReaderService.AnnounceError("无法打开 Windows 通知设置");
                    }
                };
                notifyBody.Children.Add(openNotifySettings);
            }
            panel.Children.Add(Card("后台桌面通知", "回答完成或需审批时提醒", notifyBody, stacked: true));
        }
        panel.Children.Add(Card("关闭主窗口时最小化到托盘",
            "关闭窗口后继续在后台接收回答与审批提醒；从托盘菜单可退出", trayToggle));
        panel.Children.Add(SectionHeader("隐私与安全"));
        panel.Children.Add(Card("屏幕共享隐身",
            "开启后本窗口从屏幕共享与录屏画面中剔除（需 Windows 10 2004 及以上）", captureToggle));
        panel.Children.Add(Card("锁屏隐私遮罩",
            "Windows 锁屏时退出屏幕共享隐身，护盾状态不残留到锁屏与登录界面", privacyShieldToggle));
        panel.Children.Add(Card("剪贴板保护",
            "复制的文本不写入剪贴板历史；高敏内容 60 秒后自动清空", clipboardToggle));
        panel.Children.Add(Card("全局速问热键 Ctrl+Alt+Space",
            "在任何程序里按下即可唤起速问窗口；热键被其它程序占用时会提示并保持关闭", hotkeyToggle));
        if (entries.Children.Count > 0)
        {
            panel.Children.Add(SectionHeader("功能入口"));
            panel.Children.Add(Card(null, null, entries, stacked: true));
        }
        panel.Children.Add(SectionHeader("连接与诊断"));
        panel.Children.Add(Card(null, null, endpoints, stacked: true));
        panel.Children.Add(Card("日志目录", "运行日志与崩溃信息保存在本机", openLogsBtn, glyph: "\uE8B7"));
        if (checkForUpdate != null)
        {
            panel.Children.Add(SectionHeader("关于与更新"));
            panel.Children.Add(Card(null, "仅在点击时检查一次；不自动下载或安装", updatePanel, stacked: true));
        }

        var dialog = new ContentDialog
        {
            Title = "设置",
            Content = new ScrollViewer { Content = panel, MaxHeight = 460 },
            SecondaryButtonText = "恢复默认",
            CloseButtonText = "完成",
            DefaultButton = ContentDialogButton.Close,
        };
        dialog.ActualThemeChanged += (_, _) => RefreshThemeBrushes();
        // High-contrast toggles don't change ActualTheme; listen to the system theme event too so
        // code-built brushes inside an open Settings dialog repaint instead of keeping stale colors.
        Action systemThemeHandler = RefreshThemeBrushes;
        theme.SystemThemeChanged += systemThemeHandler;
        dialogRef = dialog;
        dialog.Closed += (_, _) => dialogClosed = true;
        ContentDialogResult result;
        try
        {
            result = await dialogs.ShowAsync(dialog, focusFallback);
        }
        finally
        {
            theme.SystemThemeChanged -= systemThemeHandler;
        }
        // Entry buttons closed the dialog on purpose: only now may the host open the next dialog.
        if (pendingEntry != null)
        {
            var entry = pendingEntry;
            pendingEntry = null;
            await entry();
            return;
        }
        if (result != ContentDialogResult.Secondary) return;

        // Confirm only after the settings dialog has closed: DialogService holds its semaphore for
        // the whole lifetime of a dialog, so nesting ShowAsync here would show the confirm late.
        var confirm = new ContentDialog
        {
            Title = "恢复默认设置？",
            Content = "外观将恢复为“跟随系统”，后台桌面通知与关闭到托盘将恢复为“开启”。"
                    + "屏幕共享隐身与全局速问热键将恢复为“关闭”，锁屏隐私遮罩与剪贴板保护将恢复为“开启”。"
                    + "服务器地址、窗口位置、侧栏、当前标签页以及上次后端/模型/会话记忆不会被重置。",
            PrimaryButtonText = "恢复",
            CloseButtonText = "取消",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await dialogs.ShowAsync(confirm, focusFallback) != ContentDialogResult.Primary) return;

        settings.ResetUserPreferences();
        settings.Save();
        theme.ApplyAppearanceIndex(AppSettings.DefaultAppearance);
        onThemeChanged();
        // 隐私开关也在恢复默认范围内：把回滚后的值交给宿主重新落地（释放热键 / 还原护盾）。
        onCaptureProtectionChanged?.Invoke(settings.CaptureProtectionEnabled);
        onGlobalHotKeyChanged?.Invoke(settings.GlobalHotKeyEnabled);
        onPrivacyShieldChanged?.Invoke(settings.PrivacyShieldOnLock);
        onClipboardGuardChanged?.Invoke(settings.ClipboardGuardEnabled);
        ScreenReaderService.Announce("已恢复默认设置");
    }
}
