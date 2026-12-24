using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MarkdownTests
{
    [Fact]
    public void ParsesHeadingsParagraphsAndDividers()
    {
        var blocks = MarkdownParser.Parse("# 标题\n\n正文一段\n继续\n\n---\n\n## 二级");
        Assert.Equal(4, blocks.Count);
        Assert.IsType<MarkdownBlock.Heading>(blocks[0]);
        var p = Assert.IsType<MarkdownBlock.Paragraph>(blocks[1]);
        Assert.Equal("正文一段\n继续", p.Text);
        Assert.IsType<MarkdownBlock.Divider>(blocks[2]);
        var h2 = Assert.IsType<MarkdownBlock.Heading>(blocks[3]);
        Assert.Equal(2, h2.Level);
    }

    [Fact]
    public void ParsesFencedCodeWithLanguage()
    {
        var blocks = MarkdownParser.Parse("```python\nprint(1)\nprint(2)\n```\nafter");
        Assert.Equal(2, blocks.Count);
        var code = Assert.IsType<MarkdownBlock.Code>(blocks[0]);
        Assert.Equal("python", code.Language);
        Assert.Equal("print(1)\nprint(2)", code.Text);
        Assert.IsType<MarkdownBlock.Paragraph>(blocks[1]);
    }

    [Fact]
    public void ParsesTableAndSeparator()
    {
        var blocks = MarkdownParser.Parse("| 名称 | 金额 |\n| --- | ---: |\n| 甲 | 100 |\n| 乙 | 200 |");
        var table = Assert.IsType<MarkdownBlock.Table>(Assert.Single(blocks));
        Assert.Equal(new[] { "名称", "金额" }, table.Header);
        Assert.Equal(2, table.Rows.Count);
        Assert.Equal("乙", table.Rows[1][0]);
    }

    [Fact]
    public void StreamingTableTailWithoutSeparatorRendersAsTable()
    {
        var blocks = MarkdownParser.Parse("| 名称 | 金额 |\n| 甲 | 100 |", streaming: true);
        var table = Assert.IsType<MarkdownBlock.Table>(Assert.Single(blocks));
        Assert.Equal(new[] { "名称", "金额" }, table.Header);
        Assert.Single(table.Rows);
    }

    [Fact]
    public void NonStreamingTableTailIsParagraph()
    {
        var blocks = MarkdownParser.Parse("| 名称 | 金额 |\n| 甲 | 100 |", streaming: false);
        Assert.IsType<MarkdownBlock.Paragraph>(Assert.Single(blocks));
    }

    [Fact]
    public void ParsesBulletsNumberedAndQuotes()
    {
        var blocks = MarkdownParser.Parse("- 一\n- 二\n\n1. 甲\n2. 乙\n\n> 引用\n> 第二行");
        Assert.Equal(3, blocks.Count);
        var bullet = Assert.IsType<MarkdownBlock.Bullet>(blocks[0]);
        Assert.Equal(new[] { "一", "二" }, bullet.Items);
        var numbered = Assert.IsType<MarkdownBlock.Numbered>(blocks[1]);
        Assert.Equal(new[] { "甲", "乙" }, numbered.Items);
        var quote = Assert.IsType<MarkdownBlock.Quote>(blocks[2]);
        Assert.Equal("引用\n第二行", quote.Text);
    }

    [Fact]
    public void InlineParsesBoldItalicCodeAndStrike()
    {
        var spans = MarkdownInline.Parse("这是**加粗**和*斜体*以及`代码`和~~删除~~");
        Assert.Contains(spans, s => s is { Text: "加粗", Style: InlineStyle.Bold });
        Assert.Contains(spans, s => s is { Text: "斜体", Style: InlineStyle.Italic });
        Assert.Contains(spans, s => s is { Text: "代码", Style: InlineStyle.Code });
        Assert.Contains(spans, s => s is { Text: "删除", Style: InlineStyle.Strike });
    }

    [Fact]
    public void InlineBoldAdjacentToCjkPunctuationStillWorks()
    {
        // PIT-008: **原告：**张三 must still be bold despite CJK punctuation.
        var spans = MarkdownInline.Parse("**原告：**张三");
        Assert.Contains(spans, s => s is { Text: "原告：", Style: InlineStyle.Bold });
        Assert.Contains(spans, s => s.Text == "张三");
    }

    [Fact]
    public void InlineParsesLinksAndKnownCitations()
    {
        var spans = MarkdownInline.Parse("见[法条](https://example.com)与[K1]", new HashSet<int> { 1 });
        Assert.Contains(spans, s => s is { Text: "法条", Style: InlineStyle.Link, Href: "https://example.com" });
        Assert.Contains(spans, s => s is { Style: InlineStyle.Citation, CiteNo: 1 });
        // Unknown citation numbers stay plain text.
        var spans2 = MarkdownInline.Parse("见[K9]", new HashSet<int> { 1 });
        Assert.DoesNotContain(spans2, s => s.Style == InlineStyle.Citation);
        // Overflowing numbers must not throw (regression: int.Parse threw OverflowException).
        var overflow = MarkdownInline.Parse("见[K99999999999]", new HashSet<int> { 1 });
        Assert.DoesNotContain(overflow, s => s.Style == InlineStyle.Citation);
        Assert.Contains(overflow, s => s.Text.Contains("[K99999999999]"));
    }

    [Fact]
    public void PlainTextStripsMarkdown()
    {
        var plain = MarkdownInline.ToPlainText("# 标题\n\n**重点** 内容\n- 项一\n- 项二");
        Assert.Contains("标题", plain);
        Assert.Contains("重点 内容", plain);
        Assert.Contains("• 项一", plain);
        Assert.DoesNotContain("**", plain);
        Assert.DoesNotContain("#", plain);
    }

    [Fact]
    public void TableToTsvJoinsCells()
    {
        var table = new MarkdownBlock.Table(new[] { "A", "B" }, new List<IReadOnlyList<string>> { new[] { "1", "2" } });
        Assert.Equal("A\tB\n1\t2", MarkdownInline.TableToTsv(table));
    }
}

public class HelperTests
{
    [Fact]
    public void ToolShortNameTakesSegmentAfterDoubleUnderscore()
    {
        Assert.Equal("read_contract", ToolView.ShortName("mcp__fachuan__read_contract"));
        Assert.Equal("rewrite", ToolView.ShortName("rewrite"));
        Assert.Equal("工具", ToolView.ShortName(""));
    }

    [Fact]
    public void CitationKindLabelAndLocation()
    {
        Assert.Equal("法条", CitationView.KindLabel("statute"));
        Assert.Equal("材料", CitationView.KindLabel(""));
        Assert.Equal("第 3 条", CitationView.LocationNote(5, "3", "statute"));
        Assert.Equal("第 5 页", CitationView.LocationNote(5, null, "statute"));
        Assert.Equal("第 5 段（按解析分段）", CitationView.LocationNote(5, null, "file"));
        Assert.Equal("未标注定位", CitationView.LocationNote(null, null, "file"));
    }

    [Fact]
    public void ToolStateFallbackUsesContent()
    {
        var running = new CopilotMessage { ToolState = null, Content = "" };
        Assert.Equal(ToolState.Running, ToolView.StateOf(running));
        var ok = new CopilotMessage { ToolState = null, Content = "done" };
        Assert.Equal(ToolState.Ok, ToolView.StateOf(ok));
        Assert.Equal(("运行中", "warn"), ToolView.Label(ToolState.Running));
        Assert.Equal(("完成", "ok"), ToolView.Label(ToolState.Ok));
    }

    [Fact]
    public void TimeTextFormatsShortDates()
    {
        // ParseIso converts to the machine's local time (macOS does the same via
        // Calendar.current), so build expectations in local time to keep this
        // test timezone-independent (CI runs in UTC, dev machines in +08:00).
        var local = DateTimeOffset.Parse("2026-12-22T09:30:00+08:00").LocalDateTime;
        var now = local.Date.AddHours(10);
        Assert.Equal(local.ToString("HH:mm"), TimeText.ShortDate("2026-12-22T09:30:00+08:00", now));
        var nov3 = DateTimeOffset.Parse("2026-11-03T09:30:00+08:00").LocalDateTime;
        Assert.Equal($"{nov3.Month}月{nov3.Day}日", TimeText.ShortDate("2026-11-03T09:30:00+08:00", now));
        var jan5 = DateTimeOffset.Parse("2025-01-05T09:30:00+08:00").LocalDateTime;
        Assert.Equal($"{jan5.Year}/{jan5.Month}/{jan5.Day}", TimeText.ShortDate("2025-01-05T09:30:00+08:00", now));
        Assert.Equal("", TimeText.ShortDate("", now));
    }

    [Fact]
    public void TableRetainsColumnAlignmentFromSeparatorRow()
    {
        var blocks = MarkdownParser.Parse("| 名称 | 金额 | 备注 |\n| :--- | ---: | :---: |\n| A | 10 | x |");
        var table = Assert.IsType<MarkdownBlock.Table>(Assert.Single(blocks));
        Assert.Equal(new[] { TableAlign.Left, TableAlign.Right, TableAlign.Center }, table.Align);
        // Table equality must include alignment so incremental diffs pick up alignment changes.
        var right = MarkdownParser.Parse("| 名称 | 金额 | 备注 |\n| :---: | ---: | :---: |\n| A | 10 | x |");
        Assert.False(MarkdownBlockCache.BlockEquals(table, right[0]));
        // Streaming tail tables without a separator row keep Align == null.
        var tail = MarkdownParser.Parse("| 名称 | 金额 |\n| A | 10 |", streaming: true);
        var tailTable = Assert.IsType<MarkdownBlock.Table>(Assert.Single(tail));
        Assert.Null(tailTable.Align);

        // Plain separator without colons -> all Left.
        var plain = Assert.IsType<MarkdownBlock.Table>(
            Assert.Single(MarkdownParser.Parse("| A | B |\n| --- | --- |\n| 1 | 2 |")));
        Assert.Equal(new[] { TableAlign.Left, TableAlign.Left }, plain.Align);
        // Fewer separator cells than header cells: Align list is shorter; renderer guards bounds.
        var shortSep = Assert.IsType<MarkdownBlock.Table>(
            Assert.Single(MarkdownParser.Parse("| A | B |\n| --- |\n| 1 | 2 |")));
        Assert.NotNull(shortSep.Align);
        Assert.Single(shortSep.Align!);
        Assert.Equal(2, MarkdownLayout.TableColumnCount(shortSep));
        // Streaming tail table (Align null) becomes aligned once the separator arrives: the stable
        // prefix must stop before the table so it is re-rendered with alignment.
        var streamTail = MarkdownParser.Parse("| A | B |\n| 1 | 2 |", streaming: true);
        var fullTable = MarkdownParser.Parse("| A | B |\n| --- | --- |\n| 1 | 2 |");
        Assert.Equal(0, MarkdownBlockCache.StablePrefixCount(streamTail, fullTable));
    }
}
