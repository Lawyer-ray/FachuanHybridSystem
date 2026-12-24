using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class TranscriptTests
{
    [Fact]
    public void SplitRefBlocksParsesFileAndFolderLines()
    {
        var content = "[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]\n" +
                      "[已引用目录：虚构目录 (case_id=12, subpath=\"卷宗/子目录\")]\n请总结这些材料";
        var (refs, body) = Transcript.SplitRefBlocks(content);
        Assert.Equal(2, refs.Count);
        Assert.Equal("contract", refs[0].Kind);
        Assert.Equal(7, refs[0].OwnerId);
        Assert.Equal("dir/a.txt", refs[0].Subpath);
        Assert.Equal("虚构材料.txt", refs[0].Name);
        Assert.False(refs[0].IsFolder);
        Assert.Equal("case", refs[1].Kind);
        Assert.Equal(12, refs[1].OwnerId);
        Assert.Equal("虚构目录", refs[1].Name);
        Assert.True(refs[1].IsFolder);
        Assert.Equal("请总结这些材料", body);
    }

    [Fact]
    public void SplitRefBlocksWithoutRefsReturnsOriginalContent()
    {
        var content = "  普通正文\n第二行  ";
        var (refs, body) = Transcript.SplitRefBlocks(content);
        Assert.Empty(refs);
        Assert.Equal(content, body);
    }

    [Fact]
    public void SplitRefBlocksIgnoresMalformedLines()
    {
        var content = "[已引用文件：无编号 (contract_id=, subpath=\"a\")]\n正文";
        var (refs, body) = Transcript.SplitRefBlocks(content);
        Assert.Empty(refs);
        Assert.Equal(content, body);
    }

    [Fact]
    public void SplitQuoteBlockParsesFirstQuoteAndNameFromPath()
    {
        var content = "[已引用选段：\"含“引号”的虚构文本\" (case_id=101, subpath=\"卷宗/合同.md\")]\n" +
                      "[已引用选段：\"第二段\" (case_id=101, subpath=\"b.md\")]\n正文";
        var (quote, body) = Transcript.SplitQuoteBlock(content);
        Assert.NotNull(quote);
        Assert.Equal("case", quote!.Kind);
        Assert.Equal(101, quote.OwnerId);
        Assert.Equal("卷宗/合同.md", quote.Subpath);
        Assert.Equal("合同.md", quote.Name);
        Assert.Equal("含“引号”的虚构文本", quote.Text);
        Assert.Contains("第二段", body);
        Assert.EndsWith("正文", body);
    }

    [Fact]
    public void SplitPageHintAndBizHintParseLeadingAnchor()
    {
        var (hint, body) = Transcript.SplitPageHintLine("[当前页面：合同详情]\n\n正文内容");
        Assert.Equal("合同详情", hint);
        Assert.Equal("正文内容", body);

        var (biz, body2) = Transcript.SplitBizHintLine("[当前业务：本案“虚构项目甲” case_id=101]\n正文内容");
        Assert.NotNull(biz);
        Assert.Equal("case", biz!.Kind);
        Assert.Equal("虚构项目甲", biz.Title);
        Assert.Equal(101, biz.RefId);
        Assert.Equal("正文内容", body2);

        var (biz2, body3) = Transcript.SplitBizHintLine("[当前业务：本委托“虚构合同乙” contract_id=9]\n正文");
        Assert.NotNull(biz2);
        Assert.Equal("contract", biz2!.Kind);
        Assert.Equal("虚构合同乙", biz2.Title);
        Assert.Equal(9, biz2.RefId);
        Assert.Equal("正文", body3);
    }

    [Fact]
    public void AppendAttachmentBlockRoundTripsThroughUserBubble()
    {
        var message = Transcript.AppendAttachmentBlock("请看附件", "虚构材料.txt", "att-1");
        Assert.Equal("[已上传附件：虚构材料.txt (attachment_id=att-1)]", message.Split('\n').Last().Trim());
        var bubble = Transcript.UserBubble("u1", message);
        Assert.Equal("请看附件", bubble.Content);
        Assert.Equal(new[] { "虚构材料.txt" }, bubble.AttachmentNames);
    }

    [Fact]
    public void AppendAttachmentBlockDropsBidiAndControlCharactersFromName()
    {
        var message = Transcript.AppendAttachmentBlock("请看", "合同\u202Egnp.exe\u0007", "att-b");
        Assert.True(message.IndexOf('\u202E') < 0);
        Assert.True(message.IndexOf('\u0007') < 0);
        Assert.Contains("合同gnp.exe", message);
        // Round-trip: the parsed attachment name carries the sanitized text, not the raw bidi char.
        var bubble = Transcript.UserBubble("u1", message);
        Assert.Contains("合同gnp.exe", bubble.AttachmentNames);
        Assert.All(bubble.AttachmentNames, n => Assert.True(n.IndexOf('\u202E') < 0));
        // Historical/inbound block (as echoed by the server from an older build) is sanitized too.
        var legacy = Transcript.UserBubble("u2", "[已上传附件：合同\u202Egnp.exe\u0007 (attachment_id=att-old)]");
        Assert.Contains("合同gnp.exe", legacy.AttachmentNames);
        Assert.All(legacy.AttachmentNames, n => Assert.True(n.IndexOf('\u202E') < 0 && n.IndexOf('\u0007') < 0));
    }

    [Fact]
    public void AppendAttachmentBlockAloneReturnsJustTheBlock()
    {
        var message = Transcript.AppendAttachmentBlock("   ", "虚构.txt", "att-2");
        Assert.Equal("[已上传附件：虚构.txt (attachment_id=att-2)]", message);
    }

    [Fact]
    public void UserBubbleStripsAllBlocksAndKeepsMetadata()
    {
        var content = "[已引用选段：\"选段\" (case_id=5, subpath=\"a/b.md\")]\n" +
                      "[当前页面：文书]\n" +
                      "[当前业务：本案“虚构项目” case_id=5]\n" +
                      "[已引用文件：材料.pdf (contract_id=5, subpath=\"m.pdf\")]\n" +
                      "[已上传附件：附件.docx (attachment_id=att-9)]\n" +
                      "问题正文";
        var bubble = Transcript.UserBubble("u1", content);
        Assert.Equal("问题正文", bubble.Content);
        Assert.NotNull(bubble.Quote);
        Assert.Equal("选段", bubble.Quote!.Text);
        Assert.Equal("文书", bubble.PageHint);
        Assert.Equal("虚构项目", bubble.BizHint?.Title);
        Assert.Single(bubble.Refs);
        Assert.Equal("材料.pdf", bubble.Refs[0].Name);
        Assert.Equal(new[] { "附件.docx" }, bubble.AttachmentNames);
    }

    [Fact]
    public void HistoryToMessagesMapsRolesAndMetadata()
    {
        var rows = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "问题" },
            new()
            {
                MessageId = 2,
                Role = "assistant",
                Content = "回答",
                Metadata = JsonDocument.Parse("{\"model\":\"m1\",\"finish_reason\":\"ok\",\"rating\":\"up\"}").RootElement.Clone(),
            },
            new()
            {
                MessageId = 3,
                Role = "tool",
                Content = new string('x', 2500),
                ToolName = "rewrite",
                Metadata = JsonDocument.Parse("{\"is_error\":true}").RootElement.Clone(),
            },
        };
        var messages = Transcript.HistoryToMessages(rows);
        Assert.Equal(3, messages.Count);
        Assert.Equal(MessageRole.User, messages[0].Role);
        Assert.Equal("问题", messages[0].Content);
        Assert.Equal(MessageRole.Assistant, messages[1].Role);
        Assert.Equal("m1", messages[1].Model);
        Assert.Equal("ok", messages[1].FinishReason);
        Assert.Equal("up", messages[1].Rating);
        Assert.Equal(MessageRole.Tool, messages[2].Role);
        Assert.Equal(2000, messages[2].Content.Length);
        Assert.True(messages[2].Truncated);
        Assert.Equal(ToolState.Error, messages[2].ToolState);
    }

    [Fact]
    public void NarrowCitationsFiltersInvalidAndNormalisesKind()
    {
        var raw = new List<Citation>
        {
            new() { CiteNo = 0, Kind = "file", Name = "bad" },
            new() { CiteNo = 1, Kind = "file", Name = "" },
            new() { CiteNo = 2, Kind = "weird", Name = "材料", Page = -1, RefId = 0 },
            new() { CiteNo = 3, Kind = "statute", Name = "法条", Page = 5, Keywords = new List<string> { "", "kw" } },
        };
        var narrowed = Transcript.NarrowCitations(raw);
        Assert.Equal(2, narrowed.Count);
        Assert.Equal("file", narrowed[0].Kind);
        Assert.Null(narrowed[0].Page);
        Assert.Null(narrowed[0].RefId);
        Assert.Equal("statute", narrowed[1].Kind);
        Assert.Equal(new[] { "kw" }, narrowed[1].Keywords);
    }

    [Fact]
    public void MergeCitationsReplacesSameNumberInPlaceAndAppendsNewOnes()
    {
        var existing = new List<Citation>
        {
            new() { CiteNo = 1, Kind = "file", Name = "旧" },
            new() { CiteNo = 2, Kind = "file", Name = "二" },
        };
        var incoming = new List<Citation>
        {
            new() { CiteNo = 2, Kind = "file", Name = "二新" },
            new() { CiteNo = 3, Kind = "file", Name = "三" },
        };
        var merged = Transcript.MergeCitations(existing, incoming);
        Assert.Equal(3, merged.Count);
        Assert.Equal("旧", merged[0].Name);
        Assert.Equal("二新", merged[1].Name);
        Assert.Equal("三", merged[2].Name);
    }

    [Fact]
    public void MalformedSubpathTail_RefAndQuote_ReturnNoneNotThrow()
    {
        // A bare `, subpath="` tail (no value, no closing quote) used to slice [len..^1] with an
        // inverted range and throw ArgumentOutOfRangeException; Rust strip_prefix?.strip_suffix?
        // returns None, so the line must simply not parse as a ref/quote.
        Assert.Empty(Transcript.SplitRefBlocks("[已引用文件：x (case_id=1, subpath=\")]\n正文").Refs);
        Assert.Empty(Transcript.SplitRefBlocks("[已引用选段：\"abc\" (case_id=1, subpath=\")]\n正文").Refs);
        // Legit shapes still parse.
        Assert.Equal("a", Assert.Single(Transcript.SplitRefBlocks("[已引用文件：x (case_id=1, subpath=\"a\")]").Refs).Subpath);
        Assert.Empty(Transcript.SplitRefBlocks("[已引用文件：x (case_id=1, subpath=\"\")]").Refs);
    }

    [Fact]
    public void HistoryWithMalformedSubpathLine_DoesNotThrow()
    {
        // A transcript containing the malformed line must load whole (the bad line stays as text).
        var bubble = Transcript.UserBubble("u1", "正文\n[已引用文件：x (case_id=1, subpath=\")]\n后续");
        Assert.Empty(bubble.Refs);
        Assert.Contains("后续", bubble.Content);
    }
}
