using System.Text.Json;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;

namespace Fachuan.Shell.Rendering;

/// <summary>
/// Per-bubble live handles used by the 33ms incremental streaming fast path.
/// </summary>
public sealed class StreamingBubbleHandles
{
    public required StackPanel BodyPanel { get; init; }
    public required MarkdownRenderer.IncrementalState MarkdownState { get; init; }
    public TextBlock? ThinkingText { get; set; }
    public TextBlock? ThinkingHeader { get; set; }
    public ProgressRing? LeadRing { get; set; }
    public string VisibleContent { get; set; } = "";
    public string RenderedContent { get; set; } = "";
    public int CitationCount { get; set; }
}

public sealed class MessageRowCallbacks
{
    public required Func<string> GetUserInitial { get; init; }
    public required Action<string> OnQuickPrompt { get; init; }
    public required Action OnNewChat { get; init; }
    public required Action<Citation> OnOpenCitation { get; init; }
    public required Action<long, string> OnRegenerate { get; init; }
    public required Action<long, string> OnRate { get; init; }
    /// <summary>R1 F-05: retries a failed turn by re-sending the prompting user message.</summary>
    public required Action<string> OnRetry { get; init; }
    /// <summary>Same-origin state the context-menu planners gate on (read at menu-open time).</summary>
    public required Func<ContextMenuCapabilities> ContextCapabilities { get; init; }
    /// <summary>
    /// Writes an already-sanitised copy payload to the clipboard and returns whether it landed;
    /// <c>sensitive</c> marks a whole answer / summary payload the host must keep out of clipboard
    /// history. The payload always comes from
    /// <see cref="MessageContentActions.CopyText"/> / <see cref="SessionExporter.MessageCopyText"/>,
    /// so thinking blocks and outbound protocol markers can never be copied.
    /// </summary>
    public required Func<string, bool, bool> OnCopyText { get; init; }
    /// <summary>Puts one message back into the composer (draft guard lives in BotChatView).</summary>
    public required Action<CopilotMessage> OnRetrieveDraft { get; init; }
}

/// <summary>
/// Builds message rows (empty state, user bubbles, assistant bubbles, tool rows/groups)
/// with accurate persisted timestamps and incremental Markdown state handles.
/// </summary>
public sealed class MessageRowFactory
{
    private readonly ThemeService _theme;
    private readonly MarkdownRenderer _markdown;
    private readonly MessageRowCallbacks _callbacks;
    private static readonly BitmapImage MarkImage = new(new Uri("ms-appx:///Assets/FachuanMark.png"));

    public MessageRowFactory(ThemeService theme, MarkdownRenderer markdown, MessageRowCallbacks callbacks)
    {
        _theme = theme;
        _markdown = markdown;
        _callbacks = callbacks;
    }

    public FrameworkElement BuildEmptyState()
    {
        var panel = new StackPanel
        {
            Spacing = 12,
            HorizontalAlignment = HorizontalAlignment.Center,
            Padding = new Thickness(24, 60, 24, 24),
        };
        var emptyMark = new Image
        {
            Source = MarkImage,
            Width = 48,
            Height = 48,
            HorizontalAlignment = HorizontalAlignment.Center,
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAccessibilityView(
            emptyMark, Microsoft.UI.Xaml.Automation.Peers.AccessibilityView.Raw);
        panel.Children.Add(emptyMark);
        panel.Children.Add(new TextBlock
        {
            Text = "你好，我是法穿 Bot",
            FontSize = 18,
            FontWeight = FontWeights.SemiBold,
            Foreground = _theme.Brush("FachuanForeground"),
            HorizontalAlignment = HorizontalAlignment.Center,
        });
        panel.Children.Add(new TextBlock
        {
            Text = "可以帮你检索合同、案件材料，或起草文书。支持拖拽文件或粘贴图片直接上传。",
            FontSize = 12,
            Foreground = _theme.Brush("FachuanMutedForeground"),
            HorizontalAlignment = HorizontalAlignment.Center,
            TextWrapping = TextWrapping.Wrap,
        });

        var cards = new (string Icon, string Label, string Prompt)[]
        {
            ("\uE7C3", "今日待跟进", "我今天有哪些需要跟进的事项？"),
            ("\uE787", "到期期限", "近两周有哪些到期的期限？按紧急程度排一下。"),
        };
        var grid = new Grid { MaxWidth = 440, Margin = new Thickness(0, 8, 0, 0) };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        for (var idx = 0; idx < cards.Length; idx++)
        {
            var card = cards[idx];
            var btn = new Button
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left,
                Padding = new Thickness(12, 8, 12, 8),
                Background = _theme.Brush("FachuanCard"),
                BorderBrush = _theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(12),
                Content = new StackPanel
                {
                    Orientation = Orientation.Horizontal,
                    Spacing = 8,
                    Children =
                    {
                        new FontIcon { Glyph = card.Icon, FontSize = 14, Foreground = _theme.Brush("FachuanForeground"), VerticalAlignment = VerticalAlignment.Center },
                        new TextBlock { Text = card.Label, FontSize = 12, Foreground = _theme.Brush("FachuanForeground"), VerticalAlignment = VerticalAlignment.Center },
                    },
                },
            };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(btn, card.Label);
            btn.Click += (_, _) => _callbacks.OnQuickPrompt(card.Prompt);
            Grid.SetColumn(btn, idx * 2);
            grid.Children.Add(btn);
        }
        panel.Children.Add(grid);

        var newBtn = new Button
        {
            Content = "新建会话",
            HorizontalAlignment = HorizontalAlignment.Center,
            Style = (Style)Application.Current.Resources["AccentButtonStyle"],
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(16, 6, 16, 6),
            Margin = new Thickness(0, 4, 0, 0),
        };
        newBtn.Click += (_, _) => _callbacks.OnNewChat();
        panel.Children.Add(newBtn);
        return panel;
    }

    public FrameworkElement BuildUserRow(CopilotMessage m)
    {
        var outer = new Grid { HorizontalAlignment = HorizontalAlignment.Right, MaxWidth = 640 };
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var col = new StackPanel { Spacing = 4, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 0, 8, 0) };
        Grid.SetColumn(col, 0);

        if (m.BizHint is { } biz)
        {
            col.Children.Add(BuildChip($"{(biz.Kind == "case" ? "本案" : "本委托")} · {biz.Title} #{biz.RefId}", alignRight: true));
        }
        if (!string.IsNullOrEmpty(m.PageHint))
        {
            col.Children.Add(BuildIconChip("\uE707", m.PageHint!, alignRight: true));
        }
        if (m.Quote is { } quote && !string.IsNullOrEmpty(quote.Text))
        {
            col.Children.Add(new Border
            {
                Background = _theme.Brush("FachuanCard"),
                BorderBrush = _theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 4, 8, 4),
                MaxWidth = 320,
                HorizontalAlignment = HorizontalAlignment.Right,
                Child = new TextBlock
                {
                    Text = $"“{quote.Text}”",
                    FontSize = 11,
                    Foreground = _theme.Brush("FachuanMutedForeground"),
                    TextWrapping = TextWrapping.Wrap,
                    MaxLines = 2,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                },
            });
        }
        foreach (var r in m.Refs)
        {
            col.Children.Add(BuildIconChip(r.IsFolder ? "\uE8B7" : "\uE7C3", r.Name, alignRight: true));
        }
        foreach (var a in m.AttachmentNames)
        {
            col.Children.Add(BuildIconChip("\uE723", a, alignRight: true));
        }

        if (!string.IsNullOrWhiteSpace(m.Content))
        {
            var bubble = new Border
            {
                Background = _theme.Brush("FachuanPrimary"),
                CornerRadius = new CornerRadius(12, 12, 4, 12),
                Padding = new Thickness(12, 8, 12, 8),
                HorizontalAlignment = HorizontalAlignment.Right,
                Child = new TextBlock
                {
                    Text = m.Content,
                    FontSize = 13,
                    Foreground = _theme.Brush("FachuanPrimaryForeground"),
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                },
            };
            col.Children.Add(bubble);
        }

        var timeStr = FormatMessageTime(m.CreatedAt);
        if (!string.IsNullOrEmpty(timeStr))
        {
            col.Children.Add(new TextBlock
            {
                Text = timeStr,
                FontSize = 10,
                Foreground = _theme.Brush("FachuanMutedForeground"),
                HorizontalAlignment = HorizontalAlignment.Right,
            });
        }

        outer.Children.Add(col);
        AttachContextFlyout(outer, m, canRegenerate: false, canContinue: false, isUser: true);

        var avatar = new Border
        {
            Width = 24,
            Height = 24,
            CornerRadius = new CornerRadius(12),
            Background = _theme.Brush("FachuanMuted"),
            BorderBrush = _theme.Brush("FachuanBorder"),
            BorderThickness = new Thickness(1),
            VerticalAlignment = VerticalAlignment.Bottom,
            Child = new TextBlock
            {
                Text = _callbacks.GetUserInitial(),
                FontSize = 10,
                IsTextScaleFactorEnabled = false, // fixed 24px avatar circle: never grow past it
                Foreground = _theme.Brush("FachuanMutedForeground"),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
            },
        };
        // Decorative initial: set Raw on the TextBlock itself (Border creates no automation peer).
        if (avatar.Child is TextBlock avatarText)
        {
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAccessibilityView(
                avatarText, Microsoft.UI.Xaml.Automation.Peers.AccessibilityView.Raw);
        }
        Grid.SetColumn(avatar, 1);
        outer.Children.Add(avatar);
        return outer;
    }

    /// <param name="showLaneHeader">
    /// The turn ran multi-lane, so name the lane (backend kind + model) above the bubble; without
    /// it the row keeps the single-lane bare model line.
    /// </param>
    public (FrameworkElement Row, StreamingBubbleHandles? Handles) BuildAssistantRow(
        CopilotMessage m, bool canRegenerate = false, bool canContinue = false, bool canRetry = false,
        bool showLaneHeader = false)
    {
        var outer = new Grid { HorizontalAlignment = HorizontalAlignment.Left, MaxWidth = 780 };
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        var orb = new Image
        {
            Source = MarkImage,
            Width = 24,
            Height = 24,
            VerticalAlignment = VerticalAlignment.Top,
            Margin = new Thickness(0, 1, 8, 0),
        };
        // Decorative: the row text already conveys the speaker; keep the logo out of the UIA tree.
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAccessibilityView(
            orb, Microsoft.UI.Xaml.Automation.Peers.AccessibilityView.Raw);
        Grid.SetColumn(orb, 0);
        outer.Children.Add(orb);

        var col = new StackPanel { Spacing = 6 };
        Grid.SetColumn(col, 1);

        if (showLaneHeader && !string.IsNullOrEmpty(m.AgentKind))
        {
            col.Children.Add(new TextBlock
            {
                Text = string.IsNullOrEmpty(m.Model) ? m.AgentKind : $"{m.AgentKind} · {m.Model}",
                FontSize = 10,
                Foreground = _theme.Brush("FachuanMutedForeground"),
                TextTrimming = TextTrimming.CharacterEllipsis,
            });
        }
        else if (!string.IsNullOrEmpty(m.Model))
        {
            col.Children.Add(new TextBlock { Text = m.Model, FontSize = 10, Foreground = _theme.Brush("FachuanMutedForeground") });
        }

        TextBlock? thinkText = null;
        TextBlock? thinkHeader = null;
        if (!string.IsNullOrEmpty(m.Thinking) || (m.Streaming && !m.ThinkingDone && m.Thinking.Length == 0))
        {
            thinkText = new TextBlock
            {
                Text = m.Thinking,
                FontSize = 12,
                Foreground = _theme.Brush("FachuanMutedForeground"),
                TextWrapping = TextWrapping.Wrap,
                IsTextSelectionEnabled = true,
                Padding = new Thickness(0, 4, 0, 0),
            };
            var exp = new Expander
            {
                IsExpanded = !m.ThinkingDone,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                Padding = new Thickness(0),
                Header = thinkHeader = new TextBlock
                {
                    Text = m.ThinkingDone ? "思考过程" : "正在思考…",
                    FontSize = 11,
                    Foreground = _theme.Brush("FachuanMutedForeground"),
                },
                Content = thinkText,
            };
            col.Children.Add(exp);
        }

        void OnCiteClick(int citeNo)
        {
            var found = m.Citations.FirstOrDefault(c => c.CiteNo == citeNo);
            if (found != null) _callbacks.OnOpenCitation(found);
        }

        var mdState = new MarkdownRenderer.IncrementalState();
        var bodyPanel = new StackPanel { Spacing = 10 };
        ProgressRing? leadRing = null;

        if (!string.IsNullOrEmpty(m.Content))
        {
            _markdown.Patch(bodyPanel, mdState, m.Content, m.Citations, m.Streaming, OnCiteClick);
        }
        else if (m.Streaming)
        {
            leadRing = new ProgressRing
            {
                IsActive = true,
                Width = 16,
                Height = 16,
                HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 4, 0, 4),
            };
            bodyPanel.Children.Add(leadRing);
        }
        col.Children.Add(bodyPanel);

        StreamingBubbleHandles? handles = null;
        if (m.Streaming)
        {
            handles = new StreamingBubbleHandles
            {
                BodyPanel = bodyPanel,
                MarkdownState = mdState,
                ThinkingText = thinkText,
                ThinkingHeader = thinkHeader,
                LeadRing = leadRing,
                VisibleContent = m.Content,
                RenderedContent = m.Content,
                CitationCount = m.Citations.Count,
            };
        }

        if (m.Failed) col.Children.Add(BuildFailedRow(m, canRetry));
        if (m.Truncated) col.Children.Add(StatusBadge("回答已中断", "FachuanYellowBg", "FachuanYellowFg"));
        if (!m.Streaming)
        {
            // Normalize first (Trim + lower): " ok " must not add an empty/“完成” badge.
            var finish = FinishReasonText(m.FinishReason);
            if (finish.Length > 0 && finish != "完成")
            {
                col.Children.Add(StatusBadge(finish, "FachuanYellowBg", "FachuanYellowFg"));
            }
        }

        if (m.Citations.Count > 0) col.Children.Add(BuildCitationsRow(m));
        if (!m.Streaming && (!string.IsNullOrEmpty(m.Content) || m.ServerId != null)) col.Children.Add(BuildActionRow(m, canRegenerate, canContinue));

        outer.Children.Add(col);
        AttachContextFlyout(outer, m, canRegenerate, canContinue, isUser: false);
        return (outer, handles);
    }

    public FrameworkElement BuildToolRow(CopilotMessage m)
    {
        var state = ToolView.StateOf(m);
        var (stateText, tone) = ToolView.Label(state);
        var name = ToolView.ShortName(m.ToolName);
        var duration = ToolView.DurationText(m);
        var expanded = state is ToolState.Running or ToolState.Paused or ToolState.Preparing;

        var header = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6 };
        var chevron = new FontIcon
        {
            Glyph = expanded ? "\uE70D" : "\uE76C",
            FontSize = 10,
            Foreground = _theme.Brush("FachuanMutedForeground"),
            VerticalAlignment = VerticalAlignment.Center,
        };
        header.Children.Add(chevron);
        header.Children.Add(new FontIcon { Glyph = StateGlyph(state), FontSize = 12, VerticalAlignment = VerticalAlignment.Center, Foreground = ToneBrush(tone) });
        header.Children.Add(new TextBlock
        {
            Text = name,
            FontSize = 11,
            FontWeight = FontWeights.Medium,
            Foreground = _theme.Brush("FachuanForeground"),
            VerticalAlignment = VerticalAlignment.Center,
            MaxWidth = 280,
            TextTrimming = TextTrimming.CharacterEllipsis,
        });
        header.Children.Add(new TextBlock { Text = stateText, FontSize = 10, Foreground = ToneBrush(tone), VerticalAlignment = VerticalAlignment.Center });
        if (!string.IsNullOrEmpty(duration))
        {
            header.Children.Add(new TextBlock { Text = duration, FontSize = 10, Foreground = _theme.Brush("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center });
        }

        var body = new StackPanel
        {
            Spacing = 6,
            Margin = new Thickness(16, 6, 0, 0),
            Visibility = expanded ? Visibility.Visible : Visibility.Collapsed,
        };
        if (m.ToolArgs is { } args && args.ValueKind != JsonValueKind.Undefined && args.ValueKind != JsonValueKind.Null)
        {
            body.Children.Add(new TextBlock { Text = "入参", FontSize = 10, Foreground = _theme.Brush("FachuanMutedForeground") });
            body.Children.Add(new Border
            {
                Background = _theme.Brush("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 6, 8, 6),
                Child = new TextBlock
                {
                    Text = ToolView.FormatArgs(ToolRedaction.RedactArgs(args), 2000),
                    FontFamily = _theme.MonoFont,
                    FontSize = 11,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    Foreground = _theme.Brush("FachuanForeground"),
                },
            });
        }
        if (!string.IsNullOrEmpty(m.Content))
        {
            body.Children.Add(new TextBlock { Text = "返回", FontSize = 10, Foreground = _theme.Brush("FachuanMutedForeground") });
            body.Children.Add(new Border
            {
                Background = _theme.Brush("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 6, 8, 6),
                Child = new TextBlock
                {
                    Text = ToolView.TruncateContent(ToolRedaction.RedactText(m.Content), 2000),
                    FontFamily = _theme.MonoFont,
                    FontSize = 11,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    Foreground = _theme.Brush("FachuanForeground"),
                },
            });
        }

        var container = new Border
        {
            Background = _theme.Brush("FachuanMuted"),
            BorderBrush = state == ToolState.Error ? _theme.Brush("FachuanRed") : _theme.Brush("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(10, 8, 10, 8),
            HorizontalAlignment = HorizontalAlignment.Left,
            MaxWidth = 700,
        };
        // Header is a real Button so tool rows are reachable by Tab/Enter/Space and Narrator
        // (previously only PointerPressed, mouse-only).
        var headerButton = new Button
        {
            Content = header,
            Background = new SolidColorBrush(Colors.Transparent),
            BorderThickness = new Thickness(0),
            Padding = new Thickness(2, 2, 2, 2),
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        var headerLabel = string.IsNullOrEmpty(duration) ? $"{name}，{stateText}" : $"{name}，{stateText}，{duration}";
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(headerButton, headerLabel);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(headerButton, "展开或折叠工具调用详情");
        // Expose current expand state in the accessible name so screen readers announce what a
        // press will do (this is a plain Button, not a ToggleButton, so no ToggleState exists).
        void SyncHeaderState()
        {
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(
                headerButton, $"{headerLabel}，{(expanded ? "已展开" : "已折叠")}");
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(
                headerButton, expanded ? "按 Enter 折叠工具调用详情" : "按 Enter 展开工具调用详情");
        }
        SyncHeaderState();
        headerButton.Click += (_, _) =>
        {
            expanded = !expanded;
            body.Visibility = expanded ? Visibility.Visible : Visibility.Collapsed;
            chevron.Glyph = expanded ? "\uE70D" : "\uE76C";
            SyncHeaderState();
        };

        var stack = new StackPanel();
        stack.Children.Add(headerButton);
        stack.Children.Add(body);
        container.Child = stack;
        return container;
    }

    public FrameworkElement BuildToolGroup(List<CopilotMessage> run)
    {
        var running = run.Count(m => ToolView.StateOf(m) is ToolState.Running or ToolState.Paused or ToolState.Preparing);
        var failed = run.Count(m => ToolView.StateOf(m) == ToolState.Error);
        var summary = running > 0
            ? $"正在调用 {run.Count} 个工具…"
            : failed > 0
                ? $"调用 {run.Count} 个工具，{failed} 个失败"
                : $"已完成 {run.Count} 个工具调用";

        var expanded = running > 0;
        var list = new StackPanel { Spacing = 6, Visibility = expanded ? Visibility.Visible : Visibility.Collapsed };
        foreach (var m in run) list.Children.Add(BuildToolRow(m));

        var panel = new StackPanel { Spacing = 6, HorizontalAlignment = HorizontalAlignment.Left, MaxWidth = 700 };
        var groupChevron = new FontIcon
        {
            Glyph = expanded ? "\uE70D" : "\uE76C",
            FontSize = 10,
            Foreground = _theme.Brush("FachuanMutedForeground"),
            VerticalAlignment = VerticalAlignment.Center,
        };
        var groupLabel = new TextBlock
        {
            Text = summary,
            FontSize = 11,
            Foreground = _theme.Brush("FachuanMutedForeground"),
            VerticalAlignment = VerticalAlignment.Center,
        };
        var header = new Button
        {
            Content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6, Children = { groupChevron, groupLabel } },
            Background = new SolidColorBrush(Colors.Transparent),
            BorderThickness = new Thickness(0),
            Padding = new Thickness(2, 2, 2, 2),
        };
        void SyncGroupState()
        {
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(
                header, $"{summary}，{(expanded ? "已展开" : "已折叠")}");
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(
                header, expanded ? "按 Enter 折叠工具调用列表" : "按 Enter 展开工具调用列表");
        }
        SyncGroupState();
        header.Click += (_, _) =>
        {
            expanded = !expanded;
            list.Visibility = expanded ? Visibility.Visible : Visibility.Collapsed;
            groupChevron.Glyph = expanded ? "\uE70D" : "\uE76C";
            SyncGroupState();
        };
        panel.Children.Add(header);
        panel.Children.Add(list);
        return panel;
    }

    private sealed class IconFlashState
    {
        public Microsoft.UI.Dispatching.DispatcherQueueTimer? Timer;
    }

    // Weak keys: rows are replaced during streaming; a strong dictionary would keep old buttons alive.
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<FontIcon, IconFlashState> IconFlashes = new();

    /// <summary>Restores a copy button's glyph after 1.4s using a CWT-held timer (guarded tick).</summary>
    private static Task FlashIconBackAsync(FontIcon icon, string glyph)
    {
        var state = IconFlashes.GetOrCreateValue(icon);
        if (state.Timer == null)
        {
            state.Timer = icon.DispatcherQueue?.CreateTimer();
            if (state.Timer == null) return Task.CompletedTask;
            state.Timer.IsRepeating = false;
            state.Timer.Interval = TimeSpan.FromMilliseconds(1400);
            state.Timer.OnTick(_ =>
            {
                try { icon.Glyph = glyph; } catch (Exception) { }
            });
        }
        state.Timer.Stop();
        state.Timer.Start();
        return Task.CompletedTask;
    }

    private FrameworkElement BuildCitationsRow(CopilotMessage m)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4 };
        foreach (var c in m.Citations)
        {
            var citation = c;
            var btn = new Button
            {
                Padding = new Thickness(6, 2, 6, 2),
                Background = _theme.Brush("FachuanMuted"),
                BorderThickness = new Thickness(0),
                CornerRadius = new CornerRadius(4),
                Content = new StackPanel
                {
                    Orientation = Orientation.Horizontal,
                    Spacing = 3,
                    Children =
                    {
                        new TextBlock { Text = $"K{citation.CiteNo}", FontSize = 10, Foreground = _theme.Brush("FachuanMutedForeground") },
                        new TextBlock
                        {
                            Text = CitationView.DisplayName(citation),
                            FontSize = 10,
                            Foreground = _theme.Brush("FachuanForeground"),
                            MaxLines = 1,
                            TextTrimming = TextTrimming.CharacterEllipsis,
                            MaxWidth = 200,
                        },
                    },
                },
            };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(btn, $"来源 K{citation.CiteNo} {CitationView.DisplayName(citation)}");
            btn.Click += (_, _) => _callbacks.OnOpenCitation(citation);
            row.Children.Add(btn);
        }
        return row;
    }

    private FrameworkElement BuildActionRow(CopilotMessage m, bool canRegenerate, bool canContinue)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 2, Margin = new Thickness(0, 2, 0, 0) };
        Button IconButton(string glyph, string tip, Action onClick, bool active = false)
        {
            var icon = new FontIcon
            {
                Glyph = glyph,
                FontSize = 13,
                Foreground = active ? _theme.Brush("FachuanBlueFg") : _theme.Brush("FachuanMutedForeground"),
            };
            var b = new Button
            {
                Content = icon,
                Background = new SolidColorBrush(Colors.Transparent),
                BorderThickness = new Thickness(0),
                Padding = new Thickness(7, 4, 7, 4),
                CornerRadius = new CornerRadius(4),
                MinWidth = 0,
                MinHeight = 0,
            };
            ToolTipService.SetToolTip(b, tip);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(b, tip);
            b.Click += (_, _) => onClick();
            return b;
        }

        if (m.ServerId is { } sid)
        {
            // Gate is computed by MessageReplay in BotChatView (final turn + single lane); history
            // rows keep MessageActions semantics, but only the last safe row gets the buttons.
            if (canRegenerate) row.Children.Add(IconButton("\uE72C", "重生成", () => _callbacks.OnRegenerate(sid, "regenerate")));
            if (canContinue) row.Children.Add(IconButton("\uE72A", "继续写", () => _callbacks.OnRegenerate(sid, "continue")));
        }
        if (!string.IsNullOrEmpty(m.Content))
        {
            Button CopyBtn(string glyph, string tip, Func<string> payload)
            {
                var b = IconButton(glyph, tip, () => { });
                b.Click += (_, _) =>
                {
                    // Copying an answer is a highly sensitive payload: the host clipboard guard
                    // keeps it out of clipboard history and clears it shortly after. The callback
                    // announces the result (single announcement across every copy path), so this
                    // button only flashes its glyph so sighted users see the copy landed.
                    if (_callbacks.OnCopyText(payload(), true) && b.Content is FontIcon fi)
                    {
                        fi.Glyph = "\uE73E";
                        _ = FlashIconBackAsync(fi, glyph);
                    }
                };
                return b;
            }
            row.Children.Add(CopyBtn("\uE8C8", "复制 Markdown", () => MessageContentActions.CopyText(m, markdown: true)));
            row.Children.Add(CopyBtn("\uE77F", "复制纯文本", () => MessageContentActions.CopyText(m, markdown: false)));
        }
        if (m.ServerId is { } rateId)
        {
            row.Children.Add(IconButton("\uE8E1", "赞", () => _callbacks.OnRate(rateId, m.Rating == "up" ? "none" : "up"), m.Rating == "up"));
            row.Children.Add(IconButton("\uE8E0", "踩", () => _callbacks.OnRate(rateId, m.Rating == "down" ? "none" : "down"), m.Rating == "down"));
        }

        var timeStr = FormatMessageTime(m.CreatedAt);
        if (!string.IsNullOrEmpty(timeStr))
        {
            row.Children.Add(new TextBlock
            {
                Text = timeStr,
                FontSize = 10,
                Foreground = _theme.Brush("FachuanMutedForeground"),
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(4, 0, 0, 0),
            });
        }
        return row;
    }

    // MARK: - Row context menus (ContextMenuPlanner-driven)

    /// <summary>
    /// Attaches a per-row context flyout (never shared: each row owns its own instance) whose
    /// items are replanned on every open, so streaming / capability changes are picked up without
    /// rebuilding the row. Only the actions this Shell can actually perform are added; the rest of
    /// the planner's items (multi-lane session, memory note, candidate draft, copy to new session)
    /// are omitted until those surfaces land.
    /// </summary>
    private void AttachContextFlyout(FrameworkElement row, CopilotMessage m, bool canRegenerate, bool canContinue, bool isUser)
    {
        var flyout = new MenuFlyout();
        flyout.Opening += (_, _) =>
        {
            flyout.Items.Clear();
            var capabilities = _callbacks.ContextCapabilities();
            var items = isUser
                ? ContextMenuPlanner.UserBubble(
                    hasText: !string.IsNullOrWhiteSpace(m.Content),
                    hasAttachments: m.AttachmentNames.Count > 0,
                    hasRefs: m.Refs.Count > 0,
                    hasQuote: m.Quote != null && !string.IsNullOrEmpty(m.Quote.Text),
                    capabilities)
                : ContextMenuPlanner.AssistantRow(
                    hasContent: !string.IsNullOrWhiteSpace(m.Content),
                    hasServerId: m.ServerId != null,
                    canRegenerate: canRegenerate,
                    canContinue: canContinue,
                    canInsertToDraft: true,
                    canCopyToNewSession: false,
                    canOpenCandidateDraft: false,
                    canSaveAsMemoryNote: false,
                    capabilities);
            foreach (var item in items)
            {
                if (ToMenuAction(item.Id, m) is not { } action) continue;
                var menuItem = new MenuFlyoutItem
                {
                    Text = item.Title,
                    IsEnabled = item.IsEnabled,
                    Icon = new FontIcon { Glyph = item.Glyph, FontSize = 12 },
                };
                if (!item.IsEnabled && item.DisabledReason is { Length: > 0 } reason)
                {
                    ToolTipService.SetToolTip(menuItem, reason);
                }
                menuItem.Click += (_, _) => action();
                flyout.Items.Add(menuItem);
            }
        };
        row.ContextFlyout = flyout;
    }

    /// <summary>Maps a planner action id to the Shell callback for this row; null = not offered.</summary>
    private Action? ToMenuAction(string id, CopilotMessage m)
    {
        switch (id)
        {
            case "user.copyText":
                return () => _callbacks.OnCopyText(MessageContentActions.CopyText(m, markdown: false), false);
            case "user.editAndResend":
                return () => _callbacks.OnRetrieveDraft(m);
            case "assistant.copyMarkdown":
                return () => _callbacks.OnCopyText(MessageContentActions.CopyText(m, markdown: true), true);
            case "assistant.copyPlainText":
                return () => _callbacks.OnCopyText(MessageContentActions.CopyText(m, markdown: false), true);
            case "assistant.insertToDraft":
                return () => _callbacks.OnRetrieveDraft(m);
            case "assistant.regenerate":
                return m.ServerId is { } regenerateId
                    ? () => _callbacks.OnRegenerate(regenerateId, "regenerate")
                    : null;
            case "assistant.continueWriting":
                return m.ServerId is { } continueId
                    ? () => _callbacks.OnRegenerate(continueId, "continue")
                    : null;
            default:
                return null;
        }
    }

    private static string FinishReasonText(string? reason) => (reason ?? "").Trim().ToLowerInvariant() switch
    {
        "cancelled" or "canceled" => "已取消",
        "error" or "failed" => "生成失败",
        "degraded" => "降级完成",
        "ok" => "完成",
        "" => "",
        _ => "其他",
    };

    /// <summary>
    /// R1 F-05: a failed turn used to end at the red 「本轮未完成」 badge with no way forward. The
    /// badge now carries a 「重试」 action that re-sends the prompting user message as a fresh turn.
    /// </summary>
    private FrameworkElement BuildFailedRow(CopilotMessage m, bool canRetry)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        row.Children.Add(StatusBadge("本轮未完成", "FachuanRedBg", "FachuanRedFg"));
        if (!canRetry) return row;
        var retry = new Button
        {
            Padding = new Thickness(8, 2, 8, 2),
            CornerRadius = new CornerRadius(6),
            FontSize = 10,
            Content = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = 4,
                Children =
                {
                    new FontIcon { Glyph = "\uE72C", FontSize = 10, VerticalAlignment = VerticalAlignment.Center },
                    new TextBlock { Text = "重试", FontSize = 10, VerticalAlignment = VerticalAlignment.Center },
                },
            },
        };
        ToolTipService.SetToolTip(retry, "重新发送上一条消息");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(retry, "重试本轮");
        retry.Click += (_, _) => _callbacks.OnRetry(m.Id);
        row.Children.Add(retry);
        return row;
    }

    private FrameworkElement StatusBadge(string text, string bgKey, string fgKey) =>
        new Border
        {
            Background = _theme.Brush(bgKey),
            CornerRadius = new CornerRadius(999),
            Padding = new Thickness(8, 2, 8, 2),
            HorizontalAlignment = HorizontalAlignment.Left,
            Child = new TextBlock { Text = text, FontSize = 10, Foreground = _theme.Brush(fgKey) },
        };

    private FrameworkElement BuildIconChip(string glyph, string text, bool alignRight) =>
        new Border
        {
            Background = _theme.Brush("FachuanCard"),
            BorderBrush = _theme.Brush("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(6, 2, 6, 2),
            HorizontalAlignment = alignRight ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            Child = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = 4,
                Children =
                {
                    new FontIcon { Glyph = glyph, FontSize = 10, Foreground = _theme.Brush("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center },
                    new TextBlock
                    {
                        Text = text,
                        FontSize = 10,
                        Foreground = _theme.Brush("FachuanMutedForeground"),
                        MaxLines = 1,
                        TextTrimming = TextTrimming.CharacterEllipsis,
                        MaxWidth = 260,
                        VerticalAlignment = VerticalAlignment.Center,
                    },
                },
            },
        };

    private FrameworkElement BuildChip(string text, bool alignRight) =>
        new Border
        {
            Background = _theme.Brush("FachuanCard"),
            BorderBrush = _theme.Brush("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(6, 2, 6, 2),
            HorizontalAlignment = alignRight ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            Child = new TextBlock
            {
                Text = text,
                FontSize = 10,
                Foreground = _theme.Brush("FachuanMutedForeground"),
                MaxLines = 1,
                TextTrimming = TextTrimming.CharacterEllipsis,
                MaxWidth = 280,
            },
        };

    private static string StateGlyph(ToolState state) => state switch
    {
        ToolState.Preparing => "\uE9D5",
        ToolState.Running => "\uE9D5",
        ToolState.Paused => "\uE769",
        ToolState.Ok => "\uE73E",
        ToolState.Error => "\uE711",
        ToolState.Stopped => "\uE71A",
        _ => "\uE915",
    };

    private Brush ToneBrush(string tone) => tone switch
    {
        "ok" => _theme.Brush("FachuanGreenFg"),
        "warn" => _theme.Brush("FachuanYellowFg"),
        "error" => _theme.Brush("FachuanRedFg"),
        _ => _theme.Brush("FachuanMutedForeground"),
    };

    private static string FormatMessageTime(DateTime? dt) => TimeText.MessageClock(dt);
}
