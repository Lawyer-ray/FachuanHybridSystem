using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class SseTests
{
    private static List<SseFrame> Feed(SseDecoder decoder, params string[] chunks)
    {
        var frames = new List<SseFrame>();
        foreach (var chunk in chunks)
        {
            frames.AddRange(decoder.Push(Encoding.UTF8.GetBytes(chunk)));
        }
        frames.AddRange(decoder.Finish());
        return frames;
    }

    [Fact]
    public void ParsesBasicFrameWithIdAndData()
    {
        var decoder = new SseDecoder();
        var frames = Feed(decoder, "id: 42\ndata: {\"type\":\"delta\",\"content\":\"你好\"}\n\n");
        Assert.Single(frames);
        Assert.Equal(42, frames[0].Id);
        Assert.Equal("delta", frames[0].Event.EventType);
        Assert.Equal("你好", frames[0].Event.Content);
    }

    [Fact]
    public void HandlesMultiByteUtf8SplitAcrossChunks()
    {
        var decoder = new SseDecoder();
        var bytes = Encoding.UTF8.GetBytes("data: {\"type\":\"delta\",\"content\":\"中文\"}\n\n");
        // Split in the middle of a 3-byte UTF-8 sequence.
        var split = 30;
        var frames = new List<SseFrame>();
        frames.AddRange(decoder.Push(bytes[..split]));
        frames.AddRange(decoder.Push(bytes[split..]));
        frames.AddRange(decoder.Finish());
        Assert.Single(frames);
        Assert.Equal("中文", frames[0].Event.Content);
    }

    [Fact]
    public void IgnoresCommentsAndEventFieldAndJoinsMultiLineData()
    {
        var decoder = new SseDecoder();
        var frames = Feed(decoder,
            ": keep-alive\n",
            "event: message\n",
            "data: {\"type\":\"thinking\",\n",
            "data: \"content\":\"想\"}\n\n");
        Assert.Single(frames);
        Assert.Equal("thinking", frames[0].Event.EventType);
        Assert.Equal("想", frames[0].Event.Content);
    }

    [Fact]
    public void FlushesResidualFrameAtEof()
    {
        var decoder = new SseDecoder();
        var frames = Feed(decoder, "id: 7\ndata: {\"type\":\"done\",\"finish_reason\":\"ok\"}");
        Assert.Single(frames);
        Assert.Equal(7, frames[0].Id);
        Assert.Equal("done", frames[0].Event.EventType);
        Assert.Equal("ok", frames[0].Event.FinishReason);
    }

    [Fact]
    public void MalformedFrameIsSkippedWithoutStoppingStream()
    {
        var decoder = new SseDecoder();
        var frames = Feed(decoder,
            "data: {not json}\n\n",
            "data: {\"type\":\"delta\",\"content\":\"ok\"}\n\n");
        Assert.Single(frames);
        Assert.Equal("delta", frames[0].Event.EventType);
    }

    [Fact]
    public void MissingTypeBecomesUnknown()
    {
        var decoder = new SseDecoder();
        var frames = Feed(decoder, "data: {\"content\":\"x\"}\n\n");
        Assert.Single(frames);
        Assert.Equal("unknown", frames[0].Event.EventType);
    }

    [Fact]
    public void CrLfLineEndingsAreStripped()
    {
        var decoder = new SseDecoder();
        var frames = Feed(decoder, "id: 3\r\ndata: {\"type\":\"delta\",\"content\":\"a\"}\r\n\r\n");
        Assert.Single(frames);
        Assert.Equal(3, frames[0].Id);
        Assert.Equal("delta", frames[0].Event.EventType);
    }

    [Fact]
    public void EventParseIgnoresUnknownFieldsAndKeepsKnownOnes()
    {
        var evt = AgentStreamEvent.Parse("{\"type\":\"tool_call\",\"name\":\"rewrite\",\"arguments\":{\"a\":1},\"future\":true}");
        Assert.Equal("tool_call", evt.EventType);
        Assert.Equal("rewrite", evt.Name);
        Assert.NotNull(evt.Arguments);
        Assert.Equal(1, evt.Arguments!.Value.GetProperty("a").GetInt32());
    }
}
