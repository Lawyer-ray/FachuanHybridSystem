using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

// /tmp prototype tests for w41 F4 (CRLF content parsing) and F5 (scalar-based tool truncation).
public class CrlfTranscriptTests
{
    private static int ScalarCount(string value) => value.EnumerateRunes().Count();

    private static bool HasLoneSurrogate(string value)
    {
        for (var i = 0; i < value.Length; i++)
        {
            if (char.IsHighSurrogate(value[i]))
            {
                if (i + 1 >= value.Length || !char.IsLowSurrogate(value[i + 1])) return true;
                i++;
            }
            else if (char.IsLowSurrogate(value[i]))
            {
                return true;
            }
        }
        return false;
    }

    // ---------- F4: CRLF ----------

    [Fact]
    public void Repro_F4_UserBubble_CrlfAttachment_Parsed()
    {
        var bubble = Transcript.UserBubble("u", "正文\r\n[已上传附件：a.txt (attachment_id=att-1)]\r\n");
        Assert.Equal("正文", bubble.Content);
        Assert.Equal(new[] { "a.txt" }, bubble.AttachmentNames);
    }

    [Fact]
    public void Repro_F4_SplitPageHint_CrlfBody()
    {
        var (hint, body) = Transcript.SplitPageHintLine("[当前页面：合同]\r\n\r\n正文");
        Assert.Equal("合同", hint);
        Assert.Equal("正文", body);
    }

    [Fact]
    public void Repro_F4_SplitBizHint_CrlfBody()
    {
        var (biz, body) = Transcript.SplitBizHintLine("[当前业务：本案“虚构项目甲” case_id=101]\r\n\r\n正文");
        Assert.NotNull(biz);
        Assert.Equal("正文", body);
    }

    [Fact]
    public void Repro_F4_SplitRefBlocks_CrlfBodyNoTrailingCr()
    {
        var (refs, body) = Transcript.SplitRefBlocks("正文\r\n[已引用文件：x (case_id=1, subpath=\"a\")]\r\n");
        Assert.Single(refs);
        Assert.Equal("正文", body);
    }

    [Fact]
    public void Repro_F4_SplitQuoteBlock_CrlfBodyNoTrailingCr()
    {
        var (quote, body) = Transcript.SplitQuoteBlock("[已引用选段：\"abc\" (case_id=1, subpath=\"a\")]\r\n正文\r\n");
        Assert.NotNull(quote);
        Assert.Equal("正文", body);
    }

    [Fact]
    public void Repro_F4_UserBubble_CrlfFullWire_ParsesAllBlocks()
    {
        var content =
            "[已引用选段：\"摘要\" (case_id=101, subpath=\"dir/a.pdf\")]\r\n" +
            "[当前页面：案件详情]\r\n" +
            "[当前业务：本案“虚构项目甲” case_id=101]\r\n" +
            "请总结\r\n" +
            "[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]\r\n" +
            "[已上传附件：虚构附件.docx (attachment_id=att-2)]\r\n";
        var bubble = Transcript.UserBubble("u", content);
        Assert.Equal("请总结", bubble.Content);
        Assert.NotNull(bubble.Quote);
        Assert.Equal("案件详情", bubble.PageHint);
        Assert.Equal("虚构项目甲", bubble.BizHint?.Title);
        Assert.Single(bubble.Refs);
        Assert.Equal(new[] { "虚构附件.docx" }, bubble.AttachmentNames);
    }

    [Fact]
    public void Repro_F4_UserBubble_CrlfMultiLineBody_PreservesTwoLines()
    {
        var bubble = Transcript.UserBubble("u", "第一行\r\n第二行\r\n[已引用文件：x (case_id=1, subpath=\"a\")]\r\n");
        Assert.Single(bubble.Refs);
        Assert.Equal("第一行\r\n第二行", bubble.Content);
    }

    [Fact]
    public void ExistingLfBehavior_Unchanged()
    {
        var bubble = Transcript.UserBubble("u", "[当前页面：合同]\n\n正文\n[已上传附件：a.txt (attachment_id=att-1)]\n");
        Assert.Equal("合同", bubble.PageHint);
        Assert.Equal("正文", bubble.Content);
        Assert.Equal(new[] { "a.txt" }, bubble.AttachmentNames);
    }

    // ---------- F5: Unicode scalar truncation ----------

    [Fact]
    public void Repro_F5_ToolTruncation_NeverSplitsSurrogatePair()
    {
        var content = new string('a', 1999) + "😀" + "tail";
        var rows = new List<AgentHistoryMessage> { new() { MessageId = 1, Role = "tool", Content = content } };
        var message = Transcript.HistoryToMessages(rows)[0];
        Assert.True(message.Truncated);
        Assert.Equal(2000, ScalarCount(message.Content));
        Assert.EndsWith("😀", message.Content);
        Assert.False(HasLoneSurrogate(message.Content));
    }

    [Fact]
    public void Repro_F5_ToolTruncation_EmojiCountedAsOneScalar()
    {
        var content = string.Concat(Enumerable.Repeat("😀", 1000)) + "tail"; // 1004 scalars, 2004 UTF-16 units
        var rows = new List<AgentHistoryMessage> { new() { MessageId = 1, Role = "tool", Content = content } };
        var message = Transcript.HistoryToMessages(rows)[0];
        Assert.False(message.Truncated);
        Assert.Equal(content, message.Content);
    }

    [Fact]
    public void Repro_F5_ToolTruncation_Exactly2000Scalars_KeptWhole()
    {
        var content = string.Concat(Enumerable.Repeat("😀", 2000)); // 2000 scalars, 4000 UTF-16 units
        var rows = new List<AgentHistoryMessage> { new() { MessageId = 1, Role = "tool", Content = content } };
        var message = Transcript.HistoryToMessages(rows)[0];
        Assert.False(message.Truncated);
        Assert.Equal(content, message.Content);
    }

    [Fact]
    public void Repro_F5_ToolTruncation_2001Scalars_CutsAt2000Scalars()
    {
        var content = string.Concat(Enumerable.Repeat("😀", 2001));
        var rows = new List<AgentHistoryMessage> { new() { MessageId = 1, Role = "tool", Content = content } };
        var message = Transcript.HistoryToMessages(rows)[0];
        Assert.True(message.Truncated);
        Assert.Equal(2000, ScalarCount(message.Content));
        Assert.False(HasLoneSurrogate(message.Content));
    }

    [Fact]
    public void ExistingAsciiTruncation_Unchanged()
    {
        var rows = new List<AgentHistoryMessage> { new() { MessageId = 1, Role = "tool", Content = new string('x', 2500) } };
        var message = Transcript.HistoryToMessages(rows)[0];
        Assert.True(message.Truncated);
        Assert.Equal(2000, message.Content.Length);
    }
}
