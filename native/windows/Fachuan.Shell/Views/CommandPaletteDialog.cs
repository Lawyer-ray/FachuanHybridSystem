using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Windows.System;

namespace Fachuan.Shell.Views;

/// <summary>Fixed groups of the command palette, in display order.</summary>
public enum CommandPaletteGroup
{
    Session,
    Action,
    Skill,
    GlobalSearch,
}

public static class CommandPaletteGroups
{
    public static string Title(this CommandPaletteGroup group) => group switch
    {
        CommandPaletteGroup.Session => "会话",
        CommandPaletteGroup.Action => "动作",
        CommandPaletteGroup.Skill => "技能",
        _ => "全局搜索",
    };
}

/// <summary>
/// Stable ids of the built-in palette actions. The host switches on
/// <see cref="CommandPaletteResult.Id"/> instead of on display text, so rewording a row never
/// breaks the wiring.
/// </summary>
public static class CommandPaletteActionIds
{
    public const string NewChat = "new-chat";
    public const string OpenSettings = "open-settings";
    public const string SwitchBotTab = "switch-bot";
    public const string SwitchWebTab = "switch-web";
    public const string TaskCenter = "task-center";
    public const string SkillMcp = "skill-mcp";
}

/// <summary>
/// One picked row. <see cref="Id"/> carries the group's own key: the session id
/// (<see cref="CommandPaletteGroup.Session"/>), a <see cref="CommandPaletteActionIds"/> constant
/// (<see cref="CommandPaletteGroup.Action"/>), the skill key
/// (<see cref="CommandPaletteGroup.Skill"/>), or <c>"{bucket}:{id}"</c> with a
/// <see cref="GlobalSearchResult"/> bucket name (<see cref="CommandPaletteGroup.GlobalSearch"/>).
/// </summary>
public sealed record CommandPaletteResult(
    CommandPaletteGroup Group,
    string Id,
    string Title,
    string Subtitle);

/// <summary>
/// Command palette (macOS <c>SessionCommandPaletteView</c> + omnibar), code-built so the host only
/// calls <see cref="ShowAsync"/>.
///
/// Four groups — sessions, actions, skills, global search — filtered live from the search box.
/// 会话排序复用核心 <see cref="SessionSearch"/>；技能/动作与全局搜索走子串匹配加"按顺序的子序列"
/// 匹配（Core 目前没有拼音表，macOS 的 <c>PinyinMatcher</c> 未移植，因此不做声母缩写匹配）。
/// Enter executes the highlighted row through <c>onPick</c>; Esc closes the dialog.
/// </summary>
public static class CommandPaletteDialog
{
    private const int MaxPerGroup = 6;
    private const int GlobalSearchDelayMs = 250;

    private sealed record PaletteAction(string Id, string Title, string Subtitle, string Keywords);

    // The action catalog is fixed here (not passed in) so every host offers the same rows; only
    // the dispatch in onPick differs. Keywords never render — they widen matching ("web" finds the
    // Web tab row).
    private static readonly PaletteAction[] Actions =
    {
        new(CommandPaletteActionIds.NewChat, "新建对话", "在当前作用域开启一个新会话", "new chat session"),
        new(CommandPaletteActionIds.OpenSettings, "打开设置", "外观、通知与托盘行为", "settings preferences"),
        new(CommandPaletteActionIds.SwitchBotTab, "切换到对话", "Bot 对话标签页", "bot chat tab"),
        new(CommandPaletteActionIds.SwitchWebTab, "切换到 Web", "Web 工作台标签页", "web tab browser"),
        new(CommandPaletteActionIds.TaskCenter, "打开任务中心", "后台任务、取消与回到原会话", "task center background"),
        new(CommandPaletteActionIds.SkillMcp, "技能与 MCP", "技能启停、MCP 服务与全局审批模式", "skill mcp approval"),
    };

    public static async Task ShowAsync(
        DialogService dialogs,
        ThemeService theme,
        ICopilotApi api,
        IReadOnlyList<AgentSession> sessions,
        Action<CommandPaletteResult> onPick,
        Action? focusFallback = null)
    {
        var themeRefreshers = new List<Action>();
        void Track(Action refreshBrush) => themeRefreshers.Add(refreshBrush);
        void RefreshThemeBrushes()
        {
            foreach (var refreshBrush in themeRefreshers) refreshBrush();
        }

        TextBlock GroupHeader(string text)
        {
            var header = new TextBlock
            {
                Text = text,
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 8, 0, 0),
            };
            AutomationProperties.SetHeadingLevel(header, AutomationHeadingLevel.Level3);
            header.Foreground = theme.Brush("FachuanMutedForeground");
            Track(() => header.Foreground = theme.Brush("FachuanMutedForeground"));
            return header;
        }

        TextBlock Note(string text)
        {
            var note = new TextBlock { Text = text, FontSize = 12, TextWrapping = TextWrapping.Wrap };
            note.Foreground = theme.Brush("FachuanMutedForeground");
            Track(() => note.Foreground = theme.Brush("FachuanMutedForeground"));
            return note;
        }

        var queryBox = new TextBox { PlaceholderText = "搜索会话、动作、技能…" };
        AutomationProperties.SetName(queryBox, "命令面板搜索框");
        AutomationProperties.SetHelpText(queryBox, "输入关键字过滤；上下键选择，回车执行，Esc 关闭");

        var listPanel = new StackPanel { Spacing = 4 };
        var emptyNote = Note("没有匹配的结果。");
        emptyNote.Visibility = Visibility.Collapsed;
        var statusNote = Note("");

        var rows = new List<(CommandPaletteResult Result, Button Button)>();
        var highlighted = -1;
        var picked = false;
        var closed = false;
        Action? closeDialog = null;

        IReadOnlyList<CommandPaletteResult> globalHits = Array.Empty<CommandPaletteResult>();
        var skills = new List<SkillOut>();
        var queryCts = new CancellationTokenSource();

        void ApplyHighlight()
        {
            for (var i = 0; i < rows.Count; i++)
            {
                var selected = i == highlighted;
                rows[i].Button.Background = selected ? theme.Brush("FachuanSidebarActive") : theme.Brush("FachuanCard");
            }
        }

        void MoveHighlight(int delta)
        {
            if (rows.Count == 0) return;
            var next = highlighted + delta;
            if (next < 0) next = 0;
            if (next >= rows.Count) next = rows.Count - 1;
            if (next == highlighted) return;
            highlighted = next;
            ApplyHighlight();
            ScreenReaderService.Announce($"{rows[highlighted].Result.Group.Title()}：{rows[highlighted].Result.Title}");
        }

        void Pick(CommandPaletteResult result)
        {
            if (picked) return;
            picked = true;
            queryBox.IsEnabled = false;
            ScreenReaderService.Announce($"已执行：{result.Title}");
            try
            {
                onPick(result);
            }
            catch (Exception ex)
            {
                AppLogger.Warn("palette", $"onPick failed: {ex.GetType().Name}");
            }
            closeDialog?.Invoke();
        }

        void AddGroup(CommandPaletteGroup group, IReadOnlyList<CommandPaletteResult> items)
        {
            if (items.Count == 0) return;
            listPanel.Children.Add(GroupHeader($"{group.Title()}（{items.Count}）"));
            foreach (var item in items)
            {
                var body = new StackPanel { Spacing = 2 };
                body.Children.Add(new TextBlock
                {
                    Text = item.Title,
                    FontSize = 14,
                    TextWrapping = TextWrapping.Wrap,
                });
                if (!string.IsNullOrWhiteSpace(item.Subtitle))
                {
                    body.Children.Add(Note(item.Subtitle));
                }
                var button = new Button
                {
                    Content = body,
                    HorizontalAlignment = HorizontalAlignment.Stretch,
                    HorizontalContentAlignment = HorizontalAlignment.Left,
                    Background = theme.Brush("FachuanCard"),
                    BorderBrush = theme.Brush("FachuanBorder"),
                    BorderThickness = new Thickness(1),
                };
                AutomationProperties.SetName(button,
                    $"{group.Title()}：{item.Title}{(string.IsNullOrWhiteSpace(item.Subtitle) ? "" : "，" + item.Subtitle)}");
                var captured = item;
                button.Click += (_, _) => Pick(captured);
                rows.Add((item, button));
                listPanel.Children.Add(button);
            }
        }

        // Repaint the highlighted/unhighlighted row backgrounds when the theme changes.
        Track(() => ApplyHighlight());

        void Render()
        {
            rows.Clear();
            listPanel.Children.Clear();
            highlighted = -1;
            var query = (queryBox.Text ?? "").Trim();

            var sessionRows = new List<CommandPaletteResult>();
            var hits = SessionSearch.Rank(sessions, query.Length == 0 ? null : query);
            foreach (var hit in hits.Take(MaxPerGroup))
            {
                var session = hit.Session;
                var title = string.IsNullOrWhiteSpace(session.Title) ? "未命名会话" : session.Title;
                var subtitle = string.IsNullOrWhiteSpace(session.ScopeName)
                    ? session.Status
                    : $"{session.ScopeName} · {session.Status}";
                sessionRows.Add(new CommandPaletteResult(
                    CommandPaletteGroup.Session, session.SessionId, title, subtitle));
            }
            AddGroup(CommandPaletteGroup.Session, sessionRows);

            var actionRows = Actions
                .Where(action => query.Length == 0
                    || Matches(action.Title, query)
                    || Matches(action.Subtitle, query)
                    || Matches(action.Keywords, query))
                .Take(MaxPerGroup)
                .Select(action => new CommandPaletteResult(
                    CommandPaletteGroup.Action, action.Id, action.Title, action.Subtitle))
                .ToList();
            AddGroup(CommandPaletteGroup.Action, actionRows);

            var skillRows = skills
                .Where(skill => query.Length == 0
                    || Matches(skill.Title, query)
                    || Matches(skill.Name, query)
                    || Matches(skill.Description, query))
                .Take(MaxPerGroup)
                .Select(skill => new CommandPaletteResult(
                    CommandPaletteGroup.Skill,
                    skill.Key,
                    string.IsNullOrWhiteSpace(skill.Title) ? skill.Name : skill.Title,
                    skill.Enabled ? $"{skill.Scope} · /{skill.Name} · 已启用" : $"{skill.Scope} · /{skill.Name} · 已停用"))
                .ToList();
            AddGroup(CommandPaletteGroup.Skill, skillRows);

            AddGroup(CommandPaletteGroup.GlobalSearch, globalHits);

            if (rows.Count == 0)
            {
                emptyNote.Visibility = Visibility.Visible;
                return;
            }
            emptyNote.Visibility = Visibility.Collapsed;
            highlighted = 0;
            ApplyHighlight();
        }

        async Task RunGlobalSearchAsync(string query)
        {
            if (query.Length < 2 || closed)
            {
                // One-character queries would hit the server on every keystroke for a list that is
                // already dominated by local sessions/actions; keeping the group empty is honest.
                if (globalHits.Count > 0)
                {
                    globalHits = Array.Empty<CommandPaletteResult>();
                    Render();
                }
                return;
            }
            try
            {
                await Task.Delay(GlobalSearchDelayMs, queryCts.Token);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            if (closed || queryCts.IsCancellationRequested) return;
            try
            {
                statusNote.Text = "正在搜索…";
                var result = await api.GlobalSearchAsync(query, 5, queryCts.Token);
                if (closed || queryCts.IsCancellationRequested) return;
                globalHits = FlattenGlobalSearch(result).Take(MaxPerGroup).ToList();
                statusNote.Text = globalHits.Count == 0 ? "" : $"全局搜索命中 {globalHits.Count} 条";
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (Exception ex)
            {
                AppLogger.Warn("palette", $"global search failed: {ex.GetType().Name}");
                if (closed) return;
                globalHits = Array.Empty<CommandPaletteResult>();
                statusNote.Text = "";
            }
            Render();
        }

        async Task LoadSkillsAsync()
        {
            if (closed) return;
            try
            {
                var list = await api.FetchSkillsAsync();
                if (closed) return;
                skills = list.Skills.ToList();
            }
            catch (Exception ex)
            {
                // A skill list failure must not break the palette: the group simply stays empty.
                AppLogger.Warn("palette", $"skill list failed: {ex.GetType().Name}");
                if (closed) return;
                skills = new List<SkillOut>();
            }
            Render();
        }

        queryBox.TextChanged += (_, _) =>
        {
            if (closed) return;
            Render();
            _ = RunGlobalSearchAsync((queryBox.Text ?? "").Trim());
        };

        queryBox.AddHandler(
            UIElement.KeyDownEvent,
            new KeyEventHandler((_, e) =>
            {
                if (e.Key == VirtualKey.Down)
                {
                    MoveHighlight(1);
                    e.Handled = true;
                }
                else if (e.Key == VirtualKey.Up)
                {
                    MoveHighlight(-1);
                    e.Handled = true;
                }
                else if (e.Key == VirtualKey.Enter)
                {
                    if (highlighted >= 0 && highlighted < rows.Count) Pick(rows[highlighted].Result);
                    e.Handled = true;
                }
            }),
            handledEventsToo: true);

        Render();

        var panel = new StackPanel { Spacing = 8, MinWidth = 460 };
        panel.Children.Add(queryBox);
        panel.Children.Add(statusNote);
        panel.Children.Add(emptyNote);
        panel.Children.Add(listPanel);

        var dialog = new ContentDialog
        {
            Title = "命令面板",
            Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
            CloseButtonText = "关闭",
            DefaultButton = ContentDialogButton.Close,
        };
        closeDialog = () => dialog.Hide();
        dialog.ActualThemeChanged += (_, _) => RefreshThemeBrushes();
        Action systemThemeHandler = RefreshThemeBrushes;
        theme.SystemThemeChanged += systemThemeHandler;
        dialog.Opened += async (_, _) =>
        {
            queryBox.Focus(FocusState.Programmatic);
            await LoadSkillsAsync();
        };
        try
        {
            await dialogs.ShowAsync(dialog, focusFallback);
        }
        finally
        {
            closed = true;
            theme.SystemThemeChanged -= systemThemeHandler;
            // Cancelled, never disposed: an in-flight debounced Task.Delay may still hold the token
            // (same reasoning as DialogService not disposing its SemaphoreSlim while a caller waits).
            queryCts.Cancel();
        }
    }

    /// <summary>
    /// Substring match, then an ordered-subsequence match: every query character must appear in
    /// order inside the candidate ("tb" finds "Task center background"). This is the stand-in for
    /// the macOS pinyin-initial matcher, which has no Core port yet — no table is invented here.
    /// </summary>
    private static bool Matches(string? candidate, string query)
    {
        if (string.IsNullOrEmpty(candidate)) return false;
        if (candidate.Contains(query, StringComparison.OrdinalIgnoreCase)) return true;
        var index = 0;
        foreach (var ch in candidate)
        {
            if (index == query.Length) break;
            if (char.ToLowerInvariant(ch) == char.ToLowerInvariant(query[index])) index++;
        }
        return index == query.Length;
    }

    private static IEnumerable<CommandPaletteResult> FlattenGlobalSearch(GlobalSearchResult result)
    {
        foreach (var item in result.Clients) yield return GlobalHit("clients", "客户", item);
        foreach (var item in result.Cases) yield return GlobalHit("cases", "案件", item);
        foreach (var item in result.Contracts) yield return GlobalHit("contracts", "合同", item);
        foreach (var item in result.Inbox) yield return GlobalHit("inbox", "收件箱", item);
        foreach (var item in result.CourtSms) yield return GlobalHit("court_sms", "法院短信", item);
        foreach (var item in result.Contacts) yield return GlobalHit("contacts", "联系人", item);
    }

    private static CommandPaletteResult GlobalHit(string bucket, string label, SearchResultItem item)
    {
        var title = string.IsNullOrWhiteSpace(item.Title) ? label : item.Title;
        var subtitle = string.IsNullOrWhiteSpace(item.Subtitle) ? label : $"{label} · {item.Subtitle}";
        return new CommandPaletteResult(CommandPaletteGroup.GlobalSearch, $"{bucket}:{item.Id}", title, subtitle);
    }
}
