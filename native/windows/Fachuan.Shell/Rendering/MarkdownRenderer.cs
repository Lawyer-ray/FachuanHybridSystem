using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using Windows.ApplicationModel.DataTransfer;
using Windows.UI.Text;

namespace Fachuan.Shell.Rendering;

/// <summary>
/// Incremental block-level Markdown renderer for WinUI 3.
/// Uses <see cref="MarkdownBlockCache"/> so streaming updates keep all finalized
/// leading blocks intact and only rebuild the active trailing block.
/// Supports syntax-highlighted code blocks, strikethrough, clickable [Kn] citations,
/// nested &amp; task lists, and horizontally scrollable rich-text tables with TSV copy.
/// </summary>
public sealed class MarkdownRenderer
{
    private readonly ThemeService _theme;

    public MarkdownRenderer(ThemeService theme)
    {
        _theme = theme;
    }

    public sealed class IncrementalState
    {
        public MarkdownBlockCache Cache { get; } = new();
        public IReadOnlyList<MarkdownBlock> LastBlocks { get; set; } = Array.Empty<MarkdownBlock>();
        public HashSet<int> LastKnownCitations { get; set; } = new();
        public MarkdownInlineCache InlineCache { get; } = new();
    }

    public StackPanel RenderFull(string text, IReadOnlyList<Citation> citations, bool streaming, Action<int>? onCite)
    {
        var panel = new StackPanel { Spacing = 10 };
        var state = new IncrementalState();
        Patch(panel, state, text, citations, streaming, onCite);
        return panel;
    }

    /// <summary>
    /// Incrementally patch <paramref name="panel"/> in place: preserves existing
    /// UI elements for the unchanged block prefix and only replaces trailing blocks.
    /// </summary>
    public void Patch(
        StackPanel panel,
        IncrementalState state,
        string text,
        IReadOnlyList<Citation> citations,
        bool streaming,
        Action<int>? onCite)
        => PatchBlocks(panel, state, state.Cache.Parse(text, streaming), citations, streaming, onCite);

    /// <summary>
    /// Message-aware overload (audit R1 T4): when <paramref name="visibleText"/> covers the whole
    /// message (pacing off or caught up), the cache reads the message buffer directly
    /// (<see cref="MarkdownBlockCache.Parse(CopilotMessage, bool)"/>) and only re-parses the trailing
    /// block instead of re-normalizing and comparing the full string every 33ms tick. While smooth
    /// pacing shows a shorter prefix the prefix string is parsed instead, so the paced reveal is
    /// unchanged.
    /// </summary>
    public void Patch(
        StackPanel panel,
        IncrementalState state,
        CopilotMessage message,
        string visibleText,
        IReadOnlyList<Citation> citations,
        bool streaming,
        Action<int>? onCite)
    {
        // The store thread may append between computing visibleText and reading ContentLength:
        // then visibleText is a prefix shorter than the message and the string path is used.
        var blocks = visibleText.Length >= message.ContentLength
            ? state.Cache.Parse(message, streaming)
            : state.Cache.Parse(visibleText, streaming);
        PatchBlocks(panel, state, blocks, citations, streaming, onCite);
    }

    private void PatchBlocks(
        StackPanel panel,
        IncrementalState state,
        IReadOnlyList<MarkdownBlock> blocks,
        IReadOnlyList<Citation> citations,
        bool streaming,
        Action<int>? onCite)
    {
        var known = citations.Where(c => c.CiteNo > 0).Select(c => c.CiteNo).ToHashSet();
        // A citation set change only affects blocks containing a changed [K<n>] token; keep the
        // stable prefix up to the first such block instead of rebuilding the whole message.
        var keep = MarkdownIncremental.CitationAwareKeepCount(
            state.LastBlocks, blocks, state.LastKnownCitations, known);

        // Trim divergent tail nodes.
        while (panel.Children.Count > keep)
        {
            panel.Children.RemoveAt(panel.Children.Count - 1);
        }

        // A newly appended block finalizes the previous tail: entries cached while it was the
        // tail are never looked up again, so drop them before building the new tail.
        if (streaming && blocks.Count > state.LastBlocks.Count) state.InlineCache.Clear();

        // Append newly created / updated trailing blocks.
        for (var i = keep; i < blocks.Count; i++)
        {
            // Only the streaming tail block is rebuilt every tick. A trailing paragraph/heading/
            // quote is a single inline source that grows each tick, so caching it can never hit
            // and would evict still-useful table/list entries; multi-source blocks (table/list)
            // keep caching because unchanged cells/items keep hitting.
            var cacheInline = !(streaming && i == blocks.Count - 1
                && (blocks[i] is MarkdownBlock.Paragraph or MarkdownBlock.Heading or MarkdownBlock.Quote));
            panel.Children.Add(BuildBlock(blocks[i], known, onCite, state.InlineCache, cacheInline));
        }

        state.LastBlocks = blocks;
        state.LastKnownCitations = known;
        // Finalized rows are no longer patched: drop cached spans so long sessions don't hold them.
        if (!streaming) state.InlineCache.Clear();
    }

    private FrameworkElement BuildBlock(MarkdownBlock block, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache, bool cacheInline = true)
    {
        return block switch
        {
            MarkdownBlock.Heading h => BuildHeading(h, known, onCite, cache, cacheInline),
            MarkdownBlock.Paragraph p => BuildParagraph(p, known, onCite, cache, cacheInline),
            MarkdownBlock.Code c => BuildCodeBlock(c),
            MarkdownBlock.Table t => BuildTable(t, known, onCite, cache),
            MarkdownBlock.Bullet b => BuildBulletList(b, known, onCite, cache),
            MarkdownBlock.Numbered n => BuildNumberedList(n, known, onCite, cache),
            MarkdownBlock.Quote q => BuildQuote(q, known, onCite, cache, cacheInline),
            MarkdownBlock.Divider => new Rectangle
            {
                Height = 1,
                Fill = _theme.Brush("FachuanBorder"),
                Margin = new Thickness(0, 4, 0, 4),
            },
            _ => new TextBlock(),
        };
    }

    private FrameworkElement BuildHeading(MarkdownBlock.Heading h, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache, bool cacheInline = true)
    {
        var size = h.Level <= 1 ? 21 : h.Level == 2 ? 18 : h.Level == 3 ? 16 : 14;
        var host = BuildTextHost(
            h.Text, known, onCite, cache, size,
            h.Level <= 2 ? FontWeights.SemiBold : FontWeights.Medium,
            _theme.Brush("FachuanForeground"), cacheInline: cacheInline);
        // Expose heading level to UIA so Narrator/heading navigation can jump between sections.
        try
        {
            AutomationProperties.SetHeadingLevel(host, h.Level switch
            {
                1 => AutomationHeadingLevel.Level1,
                2 => AutomationHeadingLevel.Level2,
                3 => AutomationHeadingLevel.Level3,
                4 => AutomationHeadingLevel.Level4,
                5 => AutomationHeadingLevel.Level5,
                _ => AutomationHeadingLevel.Level6,
            });
        }
        catch (Exception)
        {
        }
        return host;
    }

    private FrameworkElement BuildParagraph(MarkdownBlock.Paragraph p, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache, bool cacheInline = true)
    {
        return BuildTextHost(
            p.Text, known, onCite, cache, 13, FontWeights.Normal,
            _theme.Brush("FachuanForeground"), lineHeight: 21, cacheInline: cacheInline);
    }

    /// <summary>
    /// Builds the cheapest text host for a source string: plain single-style text (the common
    /// case in answers) uses TextBlock.Text (DWrite fast path, far fewer UIA nodes), while any
    /// bold/italic/code/link/citation content falls back to RichTextBlock with Runs.
    /// </summary>
    private FrameworkElement BuildTextHost(
        string source,
        HashSet<int> known,
        Action<int>? onCite,
        MarkdownInlineCache cache,
        double fontSize,
        FontWeight weight,
        Brush foreground,
        double lineHeight = 0,
        double maxWidth = double.PositiveInfinity,
        bool selectable = true,
        TextAlignment alignment = TextAlignment.Left,
        bool cacheInline = true)
    {
        var spans = cache.GetOrParse(source, known, cacheInline);
        if (MarkdownInline.IsPlain(spans))
        {
            var tb = new TextBlock
            {
                Text = spans.Count == 1 ? spans[0].Text : "",
                FontSize = fontSize,
                FontWeight = weight,
                Foreground = foreground,
                IsTextSelectionEnabled = selectable,
                TextWrapping = TextWrapping.Wrap,
                TextAlignment = alignment,
            };
            if (lineHeight > 0) tb.LineHeight = lineHeight;
            if (!double.IsPositiveInfinity(maxWidth)) tb.MaxWidth = maxWidth;
            return tb;
        }

        var rtb = new RichTextBlock
        {
            FontSize = fontSize,
            FontWeight = weight,
            Foreground = foreground,
            IsTextSelectionEnabled = selectable,
            TextWrapping = TextWrapping.Wrap,
            TextAlignment = alignment,
        };
        if (lineHeight > 0) rtb.LineHeight = lineHeight;
        if (!double.IsPositiveInfinity(maxWidth)) rtb.MaxWidth = maxWidth;
        AddSpans(rtb, spans, onCite);
        return rtb;
    }

    private FrameworkElement BuildBulletList(MarkdownBlock.Bullet b, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache)
    {
        var list = new StackPanel { Spacing = 4 };
        if (b.RichItems is { Count: > 0 } rich)
        {
            foreach (var item in rich)
            {
                var marker = item.Checked switch
                {
                    true => "☑",
                    false => "☐",
                    _ => item.Indent > 0 ? "◦" : "•",
                };
                list.Children.Add(BuildListItem(marker, item.Text, item.Indent, item.Checked == true, known, onCite, cache));
            }
        }
        else
        {
            foreach (var item in b.Items)
            {
                list.Children.Add(BuildListItem("•", item, 0, false, known, onCite, cache));
            }
        }
        return list;
    }

    private FrameworkElement BuildNumberedList(MarkdownBlock.Numbered n, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache)
    {
        var list = new StackPanel { Spacing = 4 };
        var idx = n.Start < 1 ? 1 : n.Start;
        if (n.RichItems is { Count: > 0 } rich)
        {
            foreach (var item in rich)
            {
                list.Children.Add(BuildListItem($"{idx}.", item.Text, item.Indent, false, known, onCite, cache));
                idx++;
            }
        }
        else
        {
            foreach (var item in n.Items)
            {
                list.Children.Add(BuildListItem($"{idx}.", item, 0, false, known, onCite, cache));
                idx++;
            }
        }
        return list;
    }

    private FrameworkElement BuildListItem(
        string marker, string item, int indent, bool strikeDone, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache)
    {
        var grid = new Grid { Margin = new Thickness(indent * 16, 0, 0, 0) };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        var markerTb = new TextBlock
        {
            Text = marker,
            FontSize = 13,
            Foreground = strikeDone ? _theme.Brush("FachuanGreenFg") : _theme.Brush("FachuanMutedForeground"),
            Margin = new Thickness(0, 0, 8, 0),
            VerticalAlignment = VerticalAlignment.Top,
        };
        Grid.SetColumn(markerTb, 0);
        grid.Children.Add(markerTb);

        var tb = BuildTextHost(
            item, known, onCite, cache, 13, FontWeights.Normal,
            strikeDone ? _theme.Brush("FachuanMutedForeground") : _theme.Brush("FachuanForeground"),
            lineHeight: 21);
        Grid.SetColumn(tb, 1);
        grid.Children.Add(tb);
        return grid;
    }

    private FrameworkElement BuildQuote(MarkdownBlock.Quote q, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache, bool cacheInline = true)
    {
        var border = new Border
        {
            BorderBrush = _theme.Brush("FachuanBorder"),
            BorderThickness = new Thickness(3, 0, 0, 0),
            Padding = new Thickness(10, 2, 0, 2),
        };
        border.Child = BuildTextHost(
            q.Text, known, onCite, cache, 13, FontWeights.Normal,
            _theme.Brush("FachuanMutedForeground"), lineHeight: 20, cacheInline: cacheInline);
        return border;
    }

    private void AddSpans(RichTextBlock target, IReadOnlyList<InlineSpan> spans, Action<int>? onCite)
    {
        var para = new Paragraph();
        foreach (var span in spans)
        {
            switch (span.Style)
            {
                case InlineStyle.Bold:
                    para.Inlines.Add(new Run { Text = span.Text, FontWeight = FontWeights.Bold });
                    break;
                case InlineStyle.Italic:
                    para.Inlines.Add(new Run { Text = span.Text, FontStyle = FontStyle.Italic });
                    break;
                case InlineStyle.BoldItalic:
                    para.Inlines.Add(new Run { Text = span.Text, FontWeight = FontWeights.Bold, FontStyle = FontStyle.Italic });
                    break;
                case InlineStyle.Code:
                    para.Inlines.Add(new Run
                    {
                        Text = span.Text,
                        FontFamily = _theme.MonoFont,
                        FontSize = 12,
                        Foreground = _theme.Brush("FachuanForeground"),
                    });
                    break;
                case InlineStyle.Strike:
                    para.Inlines.Add(new Run
                    {
                        Text = span.Text,
                        TextDecorations = TextDecorations.Strikethrough,
                        Foreground = _theme.Brush("FachuanMutedForeground"),
                    });
                    break;
                case InlineStyle.Link:
                {
                    if (Uri.TryCreate(span.Href, UriKind.Absolute, out var u)
                        && (u.Scheme == "http" || u.Scheme == "https" || u.Scheme == "mailto"))
                    {
                        var link = new Hyperlink { NavigateUri = u };
                        link.Inlines.Add(new Run { Text = span.Text });
                        para.Inlines.Add(link);
                    }
                    else
                    {
                        para.Inlines.Add(new Run { Text = span.Text });
                    }
                    break;
                }
                case InlineStyle.Citation:
                {
                    var citeNo = span.CiteNo ?? 0;
                    if (onCite != null && citeNo > 0)
                    {
                        var link = new Hyperlink
                        {
                            Foreground = _theme.Brush("FachuanBlueFg"),
                            UnderlineStyle = UnderlineStyle.None,
                        };
                        link.Inlines.Add(new Run { Text = span.Text, FontWeight = FontWeights.SemiBold });
                        link.Click += (_, _) => onCite(citeNo);
                        para.Inlines.Add(link);
                    }
                    else
                    {
                        para.Inlines.Add(new Run
                        {
                            Text = span.Text,
                            Foreground = _theme.Brush("FachuanBlueFg"),
                            FontWeight = FontWeights.SemiBold,
                        });
                    }
                    break;
                }
                default:
                    para.Inlines.Add(new Run { Text = span.Text });
                    break;
            }
        }
        target.Blocks.Add(para);
    }

    private FrameworkElement BuildCodeBlock(MarkdownBlock.Code code)
    {
        var dock = new StackPanel { Spacing = 4 };
        var headerRow = new Grid();
        headerRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        headerRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var langLabel = string.IsNullOrEmpty(code.Language) ? "code" : code.Language;
        headerRow.Children.Add(new TextBlock
        {
            Text = langLabel,
            FontSize = 10,
            Foreground = _theme.Brush("FachuanMutedForeground"),
            VerticalAlignment = VerticalAlignment.Center,
        });

        var copyBtn = new Button
        {
            Content = "复制",
            FontSize = 10,
            Padding = new Thickness(8, 2, 8, 2),
            Background = new SolidColorBrush(Colors.Transparent),
            BorderThickness = new Thickness(0),
            Foreground = _theme.Brush("FachuanMutedForeground"),
        };
        copyBtn.Click += (_, _) =>
        {
            if (CopyText(code.Text))
            {
                ShowBriefCopyFeedback(copyBtn, "复制");
                ScreenReaderService.Announce("已复制");
            }
            else
            {
                ScreenReaderService.AnnounceError("复制失败，请重试");
                ShowBriefCopyFeedback(copyBtn, "复制", "复制失败");
            }
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(copyBtn, "复制代码");
        Grid.SetColumn(copyBtn, 1);
        headerRow.Children.Add(copyBtn);
        dock.Children.Add(headerRow);

        // Bounded streaming cost: beyond 8k chars skip per-token coloring (single run); a single
        // line over 4k chars switches to Wrap to avoid the NoWrap long-line layout crash.
        const int HighlightMaxChars = 8_000;
        const int NoWrapMaxLineChars = 4_000;
        var longestLine = 0;
        var lineLen = 0;
        foreach (var ch in code.Text)
        {
            if (ch == '\n')
            {
                if (lineLen > longestLine) longestLine = lineLen;
                lineLen = 0;
            }
            else
            {
                lineLen++;
            }
        }
        if (lineLen > longestLine) longestLine = lineLen;
        var rtb = new RichTextBlock
        {
            FontFamily = _theme.MonoFont,
            FontSize = 12,
            Foreground = _theme.Brush("FachuanForeground"),
            IsTextSelectionEnabled = true,
            TextWrapping = longestLine > NoWrapMaxLineChars ? TextWrapping.Wrap : TextWrapping.NoWrap,
        };
        var para = new Paragraph();
        if (code.Text.Length <= HighlightMaxChars)
        {
            foreach (var token in CodeHighlighter.Tokenize(code.Text, code.Language))
            {
                var run = new Run { Text = token.Text };
                switch (token.Kind)
                {
                    case CodeTokenKind.Keyword:
                        run.Foreground = _theme.Brush("FachuanCodeKeyword");
                        run.FontWeight = FontWeights.SemiBold;
                        break;
                    case CodeTokenKind.String:
                        run.Foreground = _theme.Brush("FachuanCodeString");
                        break;
                    case CodeTokenKind.Comment:
                        run.Foreground = _theme.Brush("FachuanCodeComment");
                        run.FontStyle = FontStyle.Italic;
                        break;
                    case CodeTokenKind.Number:
                        run.Foreground = _theme.Brush("FachuanCodeNumber");
                        break;
                    case CodeTokenKind.TypeName:
                        run.Foreground = _theme.Brush("FachuanCodeType");
                        break;
                }
                para.Inlines.Add(run);
            }
        }
        else
        {
            para.Inlines.Add(new Run { Text = code.Text });
        }
        rtb.Blocks.Add(para);

        dock.Children.Add(new Border
        {
            Background = _theme.Brush("FachuanMuted"),
            BorderBrush = _theme.Brush("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(10, 8, 10, 8),
            Child = new ScrollViewer
            {
                HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
                VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Content = rtb,
            },
        });
        return dock;
    }

    private FrameworkElement BuildTable(MarkdownBlock.Table table, HashSet<int> known, Action<int>? onCite, MarkdownInlineCache cache)
    {
        var outer = new StackPanel { Spacing = 4 };
        var topRow = new Grid();
        topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var copyTsv = new Button
        {
            Content = "复制表格",
            FontSize = 10,
            Padding = new Thickness(8, 2, 8, 2),
            Background = new SolidColorBrush(Colors.Transparent),
            BorderThickness = new Thickness(0),
            Foreground = _theme.Brush("FachuanMutedForeground"),
        };
        copyTsv.Click += (_, _) =>
        {
            if (CopyText(MarkdownInline.TableToTsv(table)))
            {
                ShowBriefCopyFeedback(copyTsv, "复制表格");
                ScreenReaderService.Announce("已复制");
            }
            else
            {
                ScreenReaderService.AnnounceError("复制失败，请重试");
                ShowBriefCopyFeedback(copyTsv, "复制表格", "复制失败");
            }
        };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(copyTsv, "复制表格");
        Grid.SetColumn(copyTsv, 1);
        topRow.Children.Add(copyTsv);
        outer.Children.Add(topRow);

        var grid = new Grid();
        var columns = MarkdownLayout.TableColumnCount(table);
        for (var c = 0; c < columns; c++)
        {
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        }

        var totalRows = 1 + table.Rows.Count;
        var rowIndex = 0;
        void AddRow(IReadOnlyList<string> cells, bool header)
        {
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            for (var c = 0; c < columns; c++)
            {
                var cellText = c < cells.Count ? cells[c] : "";
                var cellHost = BuildTextHost(
                    cellText, known, onCite, cache, 12,
                    header ? FontWeights.SemiBold : FontWeights.Normal,
                    _theme.Brush("FachuanForeground"), maxWidth: 300,
                    alignment: table.Align is { } aligns && c < aligns.Count
                        ? aligns[c] switch
                        {
                            TableAlign.Center => TextAlignment.Center,
                            TableAlign.Right => TextAlignment.Right,
                            _ => TextAlignment.Left,
                        }
                        : TextAlignment.Left);

                var cellBorder = new Border
                {
                    Padding = new Thickness(10, 6, 10, 6),
                    Background = header ? _theme.Brush("FachuanMuted") : new SolidColorBrush(Colors.Transparent),
                    BorderBrush = _theme.Brush("FachuanBorder"),
                    BorderThickness = new Thickness(0, 0, c < columns - 1 ? 1 : 0, rowIndex < totalRows - 1 ? 1 : 0),
                    Child = cellHost,
                };
                Grid.SetRow(cellBorder, rowIndex);
                Grid.SetColumn(cellBorder, c);
                grid.Children.Add(cellBorder);
            }
            rowIndex++;
        }

        AddRow(table.Header, true);
        foreach (var row in table.Rows) AddRow(row, false);

        var scroller = new ScrollViewer
        {
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
            Content = new Border
            {
                BorderBrush = _theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                HorizontalAlignment = HorizontalAlignment.Left,
                Child = grid,
            },
        };
        outer.Children.Add(scroller);
        return outer;
    }

    /// <summary>Copies text to the clipboard; returns false when the clipboard call failed.</summary>
    public static bool CopyText(string text)
    {
        try
        {
            var dp = new DataPackage();
            dp.SetText(text);
            Clipboard.SetContent(dp);
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    private sealed class CopyFlashState
    {
        public string Original = "";
        public int Generation;
        public int PendingGeneration;
        public Microsoft.UI.Dispatching.DispatcherQueueTimer? Timer;
    }

    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Button, CopyFlashState> CopyFlashes = new();

    private static void ShowBriefCopyFeedback(Button button, string originalLabel, string flashText = "已复制 ✓")
    {
        // Rapid clicks must not stack timers or restore a stale label: only the last click's
        // timer restores the first-seen original caption. Compare against PendingGeneration (not
        // the lambda-captured gen) or the second click would never restore the label.
        var state = CopyFlashes.GetOrCreateValue(button);
        if (state.Generation == 0) state.Original = originalLabel;
        state.PendingGeneration = ++state.Generation;
        if (state.Timer == null)
        {
            state.Timer = button.DispatcherQueue?.CreateTimer();
            if (state.Timer == null) return;
            state.Timer.IsRepeating = false;
            // One timer per button: every click restarts it, so the last click restores the
            // original caption 1.4s later (no captured gen that would go stale).
            var flashButton = button;
            state.Timer.OnTick(_ => flashButton.Content = state.Original);
        }
        button.Content = flashText;
        state.Timer.Stop();
        state.Timer.Interval = TimeSpan.FromMilliseconds(1400);
        state.Timer.Start();
    }
}
