using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Views;

/// <summary>
/// Task center (macOS <c>TaskCenterView</c>): the background tasks this account can see, grouped by
/// running / ended, with cancel and "open the original session".
///
/// There is no "list every task" endpoint, so the rows come from the caller's session list: only
/// <c>origin=task</c> rows become task entries (<see cref="TaskItem.FromSession"/>). A non-empty
/// <c>currentSessionId</c> additionally folds that session's
/// <c>GET /agent/sessions/{id}/background</c> items in, which is how the work still running behind
/// the dialog stays visible. Pending approvals/questions are deliberately not part of this dialog —
/// they are answered in the chat surface.
/// </summary>
public static class TaskCenterDialog
{
    private const string LoadFailedText = "任务列表加载失败，请稍后重试。";
    private const string BackgroundFailedText = "当前会话后台信息加载失败，其余任务仍可查看。";
    private const string OpenSessionUnavailableText = "该任务没有可打开的会话。";
    private const string EmptyAllText = "还没有后台任务。提交长时间运行的任务后，它会出现在这里。";

    private static readonly TaskCenterCategory[] Categories =
    {
        TaskCenterCategory.Running,
        TaskCenterCategory.Ended,
    };

    public static async Task ShowAsync(
        DialogService dialogs,
        ThemeService theme,
        ICopilotApi api,
        IEnumerable<AgentSession> sessions,
        Func<Task>? refresh = null,
        Func<string, Task>? onOpenSession = null,
        string? currentSessionId = null,
        Action? focusFallback = null)
    {
        var themeRefreshers = new List<Action>();
        void Track(Action refreshBrush) => themeRefreshers.Add(refreshBrush);
        void RefreshThemeBrushes()
        {
            foreach (var refreshBrush in themeRefreshers) refreshBrush();
        }

        static string ToneKey(TaskCenterStatusTone tone) => tone switch
        {
            TaskCenterStatusTone.Running => "FachuanBlueFg",
            TaskCenterStatusTone.Pending => "FachuanYellowFg",
            TaskCenterStatusTone.Success => "FachuanGreenFg",
            TaskCenterStatusTone.Failure => "FachuanRedFg",
            _ => "FachuanMutedForeground",
        };

        TextBlock Note(string text)
        {
            var note = new TextBlock { Text = text, FontSize = 12, TextWrapping = TextWrapping.Wrap };
            note.Foreground = theme.Brush("FachuanMutedForeground");
            Track(() => note.Foreground = theme.Brush("FachuanMutedForeground"));
            return note;
        }

        TextBlock Toned(string text, TaskCenterStatusTone tone)
        {
            var line = new TextBlock { Text = text, FontSize = 12, TextWrapping = TextWrapping.Wrap };
            var key = ToneKey(tone);
            line.Foreground = theme.Brush(key);
            Track(() => line.Foreground = theme.Brush(key));
            return line;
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
            AutomationProperties.SetHeadingLevel(header, AutomationHeadingLevel.Level2);
            header.Foreground = theme.Brush("FachuanMutedForeground");
            Track(() => header.Foreground = theme.Brush("FachuanMutedForeground"));
            return header;
        }

        Border Card(FrameworkElement content)
        {
            var border = new Border
            {
                Background = theme.Brush("FachuanCard"),
                BorderBrush = theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(12, 10, 12, 10),
                Child = content,
            };
            Track(() =>
            {
                border.Background = theme.Brush("FachuanCard");
                border.BorderBrush = theme.Brush("FachuanBorder");
            });
            return border;
        }

        var status = Note("正在加载任务…");
        var feedback = new TextBlock { Text = "", FontSize = 12, TextWrapping = TextWrapping.Wrap };
        var feedbackBrushKey = "FachuanMutedForeground";
        feedback.Foreground = theme.Brush(feedbackBrushKey);
        Track(() => feedback.Foreground = theme.Brush(feedbackBrushKey));
        var listPanel = new StackPanel { Spacing = 6 };
        var taskItems = new Dictionary<string, TaskItem>(StringComparer.Ordinal);
        var currentModel = new TaskCenterModel();
        // Assigned right after the dialog exists; the row handlers run only after that (dialog.Opened).
        Action? closeDialog = null;

        void ShowFeedback(TaskCenterCancelFeedback cancelFeedback, string spoken)
        {
            feedback.Text = cancelFeedback.Text;
            feedbackBrushKey = ToneKey(cancelFeedback.Tone);
            feedback.Foreground = theme.Brush(feedbackBrushKey);
            if (cancelFeedback.Tone == TaskCenterStatusTone.Failure) ScreenReaderService.AnnounceError(spoken);
            else ScreenReaderService.Announce(spoken);
        }

        Border BuildRow(TaskCenterEntry entry)
        {
            var title = string.IsNullOrWhiteSpace(entry.Title) ? "后台任务" : entry.Title;
            var head = new StackPanel { Spacing = 2 };
            head.Children.Add(new TextBlock
            {
                Text = title,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                TextWrapping = TextWrapping.Wrap,
            });
            var typeLine = string.IsNullOrWhiteSpace(entry.ScopeText)
                ? entry.TypeText
                : $"{entry.TypeText} · {entry.ScopeText}";
            head.Children.Add(Note(typeLine));
            head.Children.Add(Toned(entry.StatusText, entry.StatusTone));
            if (!string.IsNullOrWhiteSpace(entry.NextStepText)) head.Children.Add(Note(entry.NextStepText));
            if (entry.ShowsRunningLockHint) head.Children.Add(Note("运行中的任务不支持强停，请回原会话查看进度。"));

            var actions = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = 8,
                VerticalAlignment = VerticalAlignment.Center,
            };

            if (entry.CanOpenSession && onOpenSession is { } openSession && entry.SessionId is { } openId)
            {
                var open = new Button { Content = "打开", VerticalAlignment = VerticalAlignment.Center };
                AutomationProperties.SetName(open, $"打开任务 {title} 的会话");
                AutomationProperties.SetHelpText(open, "关闭本对话框并跳到原会话");
                open.Click += async (_, _) =>
                {
                    try
                    {
                        await openSession(openId);
                        closeDialog?.Invoke();
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("task-center", $"open session failed: {ex.GetType().Name}");
                        ScreenReaderService.AnnounceError(OpenSessionUnavailableText);
                    }
                };
                actions.Children.Add(open);
            }

            if (entry.SupportsCancel && entry.SessionId is { } cancelId)
            {
                var cancel = new Button { Content = "取消任务", VerticalAlignment = VerticalAlignment.Center };
                AutomationProperties.SetName(cancel, $"取消任务 {title}");
                AutomationProperties.SetHelpText(cancel, "仅排队中的任务可取消；以服务端回执为准");
                cancel.Click += async (_, _) =>
                {
                    if (cancel.Tag as string == "busy") return;
                    cancel.Tag = "busy";
                    var item = taskItems.TryGetValue(cancelId, out var found) ? found : null;
                    // Precheck keeps a terminal/unknown task from sending the DELETE at all.
                    if (TaskCancel.Precheck(item) is { } precheck)
                    {
                        ShowFeedback(TaskCenterModel.CancelFeedback(precheck), precheck.Message);
                        cancel.Tag = null;
                        return;
                    }
                    try
                    {
                        var receipt = await api.CancelTaskAsync(cancelId);
                        var outcome = TaskCancel.Interpret(receipt);
                        ShowFeedback(TaskCenterModel.CancelFeedback(outcome),
                            outcome.IsCancelled ? "任务已取消" : "任务未能取消");
                        await LoadAsync();
                    }
                    catch (FachuanException ex)
                    {
                        AppLogger.Warn("task-center", $"cancel failed: {ex.GetType().Name}");
                        // The server message is passed as null on purpose: fixed copy only on screen.
                        var outcome = ex.Status is { } code
                            ? TaskCancel.InterpretHttpFailure(code, null)
                            : new TaskCancelOutcome(TaskCancelOutcomeKind.Failed, "");
                        ShowFeedback(TaskCenterModel.CancelFeedback(outcome), "取消任务失败");
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("task-center", $"cancel failed: {ex.GetType().Name}");
                        ShowFeedback(TaskCenterModel.CancelFeedback(new TaskCancelOutcome(TaskCancelOutcomeKind.Failed, "")),
                            "取消任务失败");
                    }
                    finally
                    {
                        cancel.Tag = null;
                    }
                };
                actions.Children.Add(cancel);
            }

            var body = new Grid { ColumnSpacing = 12 };
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            body.Children.Add(head);
            if (actions.Children.Count > 0)
            {
                Grid.SetColumn(actions, 1);
                body.Children.Add(actions);
            }
            return Card(body);
        }

        void RenderEntries()
        {
            listPanel.Children.Clear();
            var total = 0;
            foreach (var category in Categories)
            {
                var entries = currentModel.Entries(category);
                total += entries.Count;
                listPanel.Children.Add(SectionHeader($"{category.Title()}（{entries.Count}）"));
                if (entries.Count == 0)
                {
                    listPanel.Children.Add(Note(currentModel.EmptyStateText(category)));
                    continue;
                }
                foreach (var entry in entries) listPanel.Children.Add(BuildRow(entry));
            }
            if (total == 0) status.Text = EmptyAllText;
        }

        async Task LoadAsync()
        {
            status.Text = "正在加载任务…";
            try
            {
                var rows = sessions.ToList();
                var tasks = new List<TaskItem>();
                var scopes = new Dictionary<string, SessionScope>(StringComparer.Ordinal);
                foreach (var row in rows)
                {
                    if (TaskItem.FromSession(row) is not { } item) continue;
                    tasks.Add(item);
                    scopes[item.SessionId] = ScopeOf(row);
                }

                var background = new Dictionary<string, BackgroundOut>(StringComparer.Ordinal);
                var backgroundNote = "";
                if (!string.IsNullOrWhiteSpace(currentSessionId))
                {
                    try
                    {
                        background[currentSessionId!] = await api.FetchBackgroundAsync(currentSessionId!);
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("task-center", $"background failed: {ex.GetType().Name}");
                        backgroundNote = BackgroundFailedText;
                    }
                }

                taskItems.Clear();
                foreach (var task in tasks) taskItems[task.SessionId] = task;
                currentModel = new TaskCenterModel(tasks, pending: null, background, scopes);
                RenderEntries();
                status.Text = backgroundNote.Length > 0
                    ? backgroundNote
                    : $"运行中 {currentModel.Count(TaskCenterCategory.Running)} 个，已结束 {currentModel.Count(TaskCenterCategory.Ended)} 个";
            }
            catch (Exception ex)
            {
                AppLogger.Warn("task-center", $"task list failed: {ex.GetType().Name}");
                taskItems.Clear();
                currentModel = new TaskCenterModel();
                RenderEntries();
                status.Text = LoadFailedText;
                ScreenReaderService.AnnounceError(LoadFailedText);
            }
        }

        var resync = new Button { Content = "重新同步", HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(resync, "重新同步任务列表");
        AutomationProperties.SetHelpText(resync, "重新拉取会话与后台任务，确认任务状态");
        resync.Click += async (_, _) =>
        {
            if (resync.Tag as string == "busy") return;
            resync.Tag = "busy";
            try
            {
                if (refresh != null)
                {
                    try
                    {
                        await refresh();
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("task-center", $"refresh failed: {ex.GetType().Name}");
                    }
                }
                await LoadAsync();
                ScreenReaderService.Announce("任务列表已重新同步");
            }
            finally
            {
                resync.Tag = null;
            }
        };

        var panel = new StackPanel { Spacing = 8, MinWidth = 460 };
        panel.Children.Add(resync);
        panel.Children.Add(status);
        panel.Children.Add(feedback);
        panel.Children.Add(listPanel);

        var dialog = new ContentDialog
        {
            Title = "任务中心",
            Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
            CloseButtonText = "关闭",
            DefaultButton = ContentDialogButton.Close,
        };
        closeDialog = () => dialog.Hide();
        dialog.ActualThemeChanged += (_, _) => RefreshThemeBrushes();
        Action systemThemeHandler = RefreshThemeBrushes;
        theme.SystemThemeChanged += systemThemeHandler;
        dialog.Opened += async (_, _) => await LoadAsync();
        try
        {
            await dialogs.ShowAsync(dialog, focusFallback);
        }
        finally
        {
            theme.SystemThemeChanged -= systemThemeHandler;
        }
    }

    private static SessionScope ScopeOf(AgentSession row) => row switch
    {
        { Origin: "case", CaseId: { } caseId } => new SessionScope { Kind = ScopeKind.Case, RefId = caseId, Title = row.ScopeName ?? "" },
        { Origin: "contract", ContractId: { } contractId } => new SessionScope { Kind = ScopeKind.Contract, RefId = contractId, Title = row.ScopeName ?? "" },
        _ => SessionScope.Chat(),
    };
}
