using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class StreamAccumulatorTests
{
    private static List<CopilotMessage> StreamingAssistant() => new()
    {
        new CopilotMessage { Id = "assistant-1", Role = MessageRole.Assistant, Streaming = true },
    };

    private static AgentStreamEvent Ev(string type) => new() { EventType = type };

    private static AgentStreamEvent Ev(string type, Action<AgentStreamEvent> configure)
    {
        var e = new AgentStreamEvent { EventType = type };
        configure(e);
        return e;
    }

    private static JsonElement Json(string raw) => JsonDocument.Parse(raw).RootElement.Clone();

    [Fact]
    public void DeltaAndThinkingAccumulateIntoStreamingAssistant()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();

        StreamAccumulator.Apply(Ev("thinking", e => e.Content = "想"), messages, approvals, questions);
        Assert.Equal("想", messages[0].Thinking);
        Assert.False(messages[0].ThinkingDone);

        StreamAccumulator.Apply(Ev("delta", e => e.Content = "你"), messages, approvals, questions);
        Assert.Equal("你", messages[0].Content);
        Assert.True(messages[0].ThinkingDone);

        StreamAccumulator.Apply(Ev("delta", e => e.Content = "好"), messages, approvals, questions);
        Assert.Equal("你好", messages[0].Content);
    }

    [Fact]
    public void EmptyDeltaDoesNotTouchThinkingDone()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("thinking", e => e.Content = "想"), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("delta", e => e.Content = ""), messages, approvals, questions);
        Assert.False(messages[0].ThinkingDone);
        Assert.Equal("", messages[0].Content);
    }

    [Fact]
    public void ToolCallAndResultFillTheToolRow()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();

        StreamAccumulator.Apply(Ev("tool_call", e =>
        {
            e.ToolCallId = "call-1";
            e.Name = "rewrite";
            e.Arguments = Json("{\"path\":\"a.txt\"}");
        }), messages, approvals, questions);

        Assert.Equal(2, messages.Count);
        var tool = messages[1];
        Assert.Equal(MessageRole.Tool, tool.Role);
        Assert.Equal(ToolState.Running, tool.ToolState);
        Assert.True(tool.Streaming);
        Assert.Equal("rewrite", tool.ToolName);

        StreamAccumulator.Apply(Ev("tool_result", e =>
        {
            e.ToolCallId = "call-1";
            e.Result = "done";
            e.IsError = false;
        }), messages, approvals, questions);

        Assert.Equal("done", tool.Content);
        Assert.Equal(ToolState.Ok, tool.ToolState);
        Assert.False(tool.Streaming);
        Assert.NotNull(tool.ToolEndedAt);
    }

    [Fact]
    public void DuplicateToolResultAfterTerminalIsIgnored()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("tool_call", e => { e.ToolCallId = "call-1"; e.Name = "t"; }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("tool_result", e => { e.ToolCallId = "call-1"; e.Result = "first"; }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("tool_result", e => { e.ToolCallId = "call-1"; e.Result = "second"; }), messages, approvals, questions);
        Assert.Equal("first", messages[1].Content);
    }

    [Fact]
    public void ToolCancelledMarksStopped()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("tool_call", e => { e.ToolCallId = "c"; e.Name = "t"; }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("tool_cancelled", e => e.ToolCallId = "c"), messages, approvals, questions);
        Assert.Equal(ToolState.Stopped, messages[1].ToolState);
        Assert.False(messages[1].Streaming);
    }

    [Fact]
    public void ApprovalAndQuestionRequestsAppendPendingCardsDeduplicated()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("approval_request", e =>
        {
            e.ApprovalId = "ap-1";
            e.SessionId = "s-1";
            e.ToolName = "rewrite";
            e.ToolArgs = Json("{\"x\":1}");
            e.RiskLevel = "high";
        }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("approval_request", e => e.ApprovalId = "ap-1"), messages, approvals, questions);
        Assert.Single(approvals);
        Assert.Equal("rewrite", approvals[0].ToolName);
        Assert.Equal("s-1", approvals[0].SessionId);

        var spec = new QuestionSpec { Id = "q1", Question = "选一个？", Options = new List<QuestionOption> { new() { Label = "A" } } };
        StreamAccumulator.Apply(Ev("question_request", e =>
        {
            e.QuestionId = "qq-1";
            e.SessionId = "s-1";
            e.Questions = new List<QuestionSpec> { spec };
        }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("question_request", e =>
        {
            e.QuestionId = "qq-1";
            e.Questions = new List<QuestionSpec> { spec };
        }), messages, approvals, questions);
        Assert.Single(questions);
        Assert.Equal("qq-1", questions[0].QuestionId);
        Assert.Single(questions[0].Questions);
    }

    [Fact]
    public void CitationsMergeByNumber()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("citations", e =>
        {
            e.Citations = new List<Citation> { new() { CiteNo = 1, Kind = "file", Name = "一" } };
        }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("citations", e =>
        {
            e.Citations = new List<Citation>
            {
                new() { CiteNo = 1, Kind = "file", Name = "一新" },
                new() { CiteNo = 2, Kind = "file", Name = "二" },
            };
        }), messages, approvals, questions);
        Assert.Equal(2, messages[0].Citations.Count);
        Assert.Equal("一新", messages[0].Citations[0].Name);
    }

    [Fact]
    public void ErrorMarksFailedAndDoneClosesWithMetadata()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("error", e => e.Message = "boom"), messages, approvals, questions);
        Assert.True(messages[0].Failed);

        StreamAccumulator.Apply(Ev("done", e =>
        {
            e.MessageId = 99;
            e.FinishReason = "ok";
            e.ContextUsedTokens = 10;
            e.ContextTotalTokens = 100;
        }), messages, approvals, questions);
        Assert.False(messages[0].Streaming);
        Assert.Equal(99, messages[0].ServerId);
        Assert.Equal("ok", messages[0].FinishReason);
        Assert.Equal(10, messages[0].ContextUsedTokens);
        Assert.Equal(100, messages[0].ContextTotalTokens);
    }

    [Fact]
    public void UsageFromExtractsFourTokenCounters()
    {
        var evt = Ev("usage", e =>
        {
            e.OutputTokens = 1;
            e.InputTokens = 2;
            e.CacheReadTokens = 3;
            e.CacheWriteTokens = 4;
        });
        Assert.Equal((1L, 2L, 3L, 4L), StreamAccumulator.UsageFrom(evt));
        Assert.Null(StreamAccumulator.UsageFrom(Ev("usage")));
        Assert.Null(StreamAccumulator.UsageFrom(Ev("delta")));
    }

    [Fact]
    public void DeltaAndThinkingAppendWithoutRebuildingStrings()
    {
        // Streaming accumulation must not reassign Content per delta (O(n^2) + LOH); the getter
        // must still return the same string reference until the next append (UI row diffing
        // compares Content by ReferenceEquals).
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("thinking", e => e.Content = "想"), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("delta", e => e.Content = "你"), messages, approvals, questions);
        var snapshot = messages[0].Content;
        Assert.Same(snapshot, messages[0].Content);
        StreamAccumulator.Apply(Ev("delta", e => e.Content = "好"), messages, approvals, questions);
        Assert.Equal("你好", messages[0].Content);
        Assert.NotSame(snapshot, messages[0].Content);

        // 10k tiny deltas stay linear and the final text is exact.
        var big = StreamingAssistant();
        StreamAccumulator.Apply(Ev("delta", e => e.Content = "ab"), big, approvals, questions);
        for (var i = 0; i < 5000; i++)
        {
            StreamAccumulator.Apply(Ev("delta", e => e.Content = "xy"), big, approvals, questions);
        }
        Assert.Equal(2 + 5000 * 2, big[0].Content.Length);
        Assert.StartsWith("abxy", big[0].Content);
    }

    [Fact]
    public void DoneSealsStreamingTextAndSetterResetsBuffer()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("delta", e => e.Content = "第一段"), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("done", e => e.MessageId = 42), messages, approvals, questions);
        Assert.False(messages[0].Streaming);
        Assert.Equal("第一段", messages[0].Content);
        // After sealing, the setter replaces the text and the old buffer no longer leaks in.
        messages[0].Content = "替换";
        Assert.Equal("替换", messages[0].Content);
        messages[0].AppendContent("续");
        Assert.Equal("替换续", messages[0].Content);
        messages[0].AppendContent("");
        Assert.Equal("替换续", messages[0].Content);
        // Thinking behaves the same way.
        Assert.Equal("", messages[0].Thinking);
        messages[0].AppendThinking("思");
        messages[0].AppendThinking("考");
        Assert.Equal("思考", messages[0].Thinking);
    }

    [Fact]
    public void ApplyToBubbleTargetsTheGivenPlaceholder()
    {
        var messages = new List<CopilotMessage>
        {
            new() { Id = "a1", Role = MessageRole.Assistant, Streaming = false },
            new() { Id = "a2", Role = MessageRole.Assistant, Streaming = true },
        };
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.ApplyToBubble(Ev("delta", e => e.Content = "x"), messages, "a1", null, approvals, questions);
        Assert.Equal("x", messages[0].Content);
        Assert.Equal("", messages[1].Content);
    }

    [Fact]
    public void DoneAfterThinking_MarksThinkingDone()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        StreamAccumulator.Apply(Ev("thinking", e => e.Content = "想"), messages, approvals, questions);
        Assert.False(messages[0].ThinkingDone);
        StreamAccumulator.Apply(Ev("done", e => { e.MessageId = 5; e.FinishReason = "ok"; }), messages, approvals, questions);
        Assert.False(messages[0].Streaming);
        Assert.True(messages[0].ThinkingDone);
        Assert.Equal("想", messages[0].Thinking);
    }

    [Fact]
    public void ControlFramesNeverEnterTheTranscript()
    {
        var messages = StreamingAssistant();
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();

        StreamAccumulator.Apply(Ev("device_tool_call", e =>
        {
            e.CallId = "d-1";
            e.ToolName = "list_dir";
            e.ToolArgs = Json("""{"path":"/x"}""");
            e.RequiresApproval = false;
        }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("ui_action", e => { e.CallId = "c-1"; e.Action = "ui_copilot_open"; e.Route = "/cases"; }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("ui_snapshot_request", e => e.RequestId = "r-1"), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("activity", e => { e.Status = "queued"; e.Position = 2; }), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("meta", e => e.Agent = "pi"), messages, approvals, questions);
        StreamAccumulator.Apply(Ev("unknown", e => e.Raw = Json("""{"k":1}""")), messages, approvals, questions);

        var only = Assert.Single(messages);
        Assert.Equal("", only.Content);
        Assert.Equal("", only.Thinking);
        Assert.True(only.Streaming);
        Assert.Empty(approvals);
        Assert.Empty(questions);
    }
}
