using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// Pure fold of SSE events into transcript messages and pending cards.
/// Mirrors `native/linux/crates/fachuan-core/src/stream_accumulator.rs`.
/// </summary>
public static class StreamAccumulator
{
    /// <summary>
    /// Apply one event to the transcript (single-lane: targets the last
    /// streaming assistant bubble) and pending approvals / questions.
    /// </summary>
    public static void Apply(
        AgentStreamEvent evt,
        List<CopilotMessage> messages,
        List<PendingApproval> approvals,
        List<PendingQuestion> questions)
    {
        ApplyCore(evt, messages, approvals, questions, CurrentAssistantIndex, null);
    }

    public static void ApplyToBubble(
        AgentStreamEvent evt,
        List<CopilotMessage> messages,
        string? bubbleId,
        string? turnId,
        List<PendingApproval> approvals,
        List<PendingQuestion> questions)
    {
        ApplyCore(evt, messages, approvals, questions, rows =>
        {
            if (bubbleId == null) return -1;
            for (var i = rows.Count - 1; i >= 0; i--)
            {
                if (rows[i].Role == MessageRole.Assistant && rows[i].Id == bubbleId) return i;
            }
            return -1;
        }, turnId);
    }

    public static (long Output, long Input, long CacheRead, long CacheWrite)? UsageFrom(AgentStreamEvent evt)
    {
        if (evt.EventType != "usage") return null;
        if (evt.OutputTokens == null && evt.InputTokens == null && evt.CacheReadTokens == null && evt.CacheWriteTokens == null)
        {
            return null;
        }
        return (
            evt.OutputTokens ?? 0,
            evt.InputTokens ?? 0,
            evt.CacheReadTokens ?? 0,
            evt.CacheWriteTokens ?? 0);
    }

    private static void ApplyCore(
        AgentStreamEvent evt,
        List<CopilotMessage> messages,
        List<PendingApproval> approvals,
        List<PendingQuestion> questions,
        Func<List<CopilotMessage>, int> assistantIndex,
        string? turnId)
    {
        var count = messages.Count;
        ApplyInner(evt, messages, approvals, questions, assistantIndex, turnId);
        if (messages.Count > count)
        {
            messages[count].LocalTurn = turnId;
        }
    }

    private static void ApplyInner(
        AgentStreamEvent evt,
        List<CopilotMessage> messages,
        List<PendingApproval> approvals,
        List<PendingQuestion> questions,
        Func<List<CopilotMessage>, int> assistantIndex,
        string? turnId)
    {
        switch (evt.EventType)
        {
            case "delta":
            {
                var chunk = evt.Content;
                if (string.IsNullOrEmpty(chunk)) return;
                var index = assistantIndex(messages);
                if (index < 0) return;
                messages[index].AppendContent(chunk);
                messages[index].ThinkingDone = true;
                return;
            }
            case "thinking":
            {
                var index = assistantIndex(messages);
                if (index < 0) return;
                messages[index].AppendThinking(evt.Content);
                messages[index].ThinkingDone = false;
                return;
            }
            case "tool_call":
                ApplyToolCall(evt, messages);
                return;
            case "tool_result":
                ApplyToolResult(evt, messages);
                return;
            case "tool_cancelled":
            {
                var index = ToolIndex(evt, messages);
                if (index < 0) return;
                messages[index].Streaming = false;
                messages[index].SealStreamingText();
                if (messages[index].ToolState is null or ToolState.Running or ToolState.Paused)
                {
                    messages[index].ToolState = ToolState.Stopped;
                }
                messages[index].ToolEndedAt ??= DateTime.UtcNow;
                return;
            }
            case "citations":
            {
                var incoming = Transcript.NarrowCitations(evt.Citations);
                if (incoming.Count == 0) return;
                var index = assistantIndex(messages);
                if (index < 0) return;
                messages[index].Citations = Transcript.MergeCitations(messages[index].Citations, incoming);
                return;
            }
            case "approval_request":
            {
                var approvalId = evt.ApprovalId;
                if (string.IsNullOrEmpty(approvalId)) return;
                if (approvals.Any(a => a.ApprovalId == approvalId)) return;
                approvals.Add(new PendingApproval
                {
                    ApprovalId = approvalId,
                    SessionId = evt.SessionId,
                    ToolName = evt.ToolName ?? "",
                    ToolArgs = evt.ToolArgs ?? EmptyObject(),
                    Message = evt.Message ?? "",
                    RiskLevel = evt.RiskLevel,
                    NeedsSecondConfirmation = evt.NeedsSecondConfirmation ?? false,
                    Agent = evt.Agent,
                    WaiterDead = false,
                });
                return;
            }
            case "question_request":
            {
                var questionId = evt.QuestionId;
                if (string.IsNullOrEmpty(questionId)) return;
                if (evt.Questions.Count == 0) return;
                if (questions.Any(q => q.QuestionId == questionId)) return;
                questions.Add(new PendingQuestion
                {
                    QuestionId = questionId,
                    SessionId = evt.SessionId ?? "",
                    Questions = evt.Questions,
                    TimeoutSeconds = evt.TimeoutSeconds,
                    AgentKind = evt.Agent,
                });
                return;
            }
            case "error":
            {
                var index = assistantIndex(messages);
                if (index < 0) return;
                messages[index].Failed = true;
                return;
            }
            case "done":
            {
                var index = assistantIndex(messages);
                if (index < 0) return;
                messages[index].Streaming = false;
                // Terminal: never leave the thinking header at "正在思考…" after the turn ended.
                messages[index].ThinkingDone = true;
                messages[index].SealStreamingText();
                if (evt.MessageId is { } messageId) messages[index].ServerId = messageId;
                // The persisted assistant row carries agent_kind; mirror it on the live bubble so
                // MessageReplay lane checks match what a history reload would show.
                if (!string.IsNullOrEmpty(evt.Agent)) messages[index].AgentKind ??= evt.Agent;
                messages[index].FinishReason = evt.FinishReason ?? "ok";
                if (evt.ContextUsedTokens is { } used) messages[index].ContextUsedTokens = used;
                if (evt.ContextTotalTokens is { } total) messages[index].ContextTotalTokens = total;
                return;
            }
        }
        _ = turnId;
    }

    private static int CurrentAssistantIndex(List<CopilotMessage> messages)
    {
        for (var i = messages.Count - 1; i >= 0; i--)
        {
            if (messages[i].Role == MessageRole.Assistant && messages[i].Streaming) return i;
        }
        return -1;
    }

    private static int ToolIndex(AgentStreamEvent evt, List<CopilotMessage> messages)
    {
        var callId = evt.ToolCallId;
        if (string.IsNullOrEmpty(callId)) return -1;
        for (var i = messages.Count - 1; i >= 0; i--)
        {
            var msg = messages[i];
            if (msg.Role == MessageRole.Tool
                && msg.ToolCallId == callId
                && (evt.Agent == null || msg.AgentKind == null || evt.Agent == msg.AgentKind))
            {
                return i;
            }
        }
        return -1;
    }

    private static void ApplyToolCall(AgentStreamEvent evt, List<CopilotMessage> messages)
    {
        var state = evt.Status == "paused" ? ToolState.Paused : ToolState.Running;
        var index = ToolIndex(evt, messages);
        if (index >= 0)
        {
            var ended = messages[index].ToolState is ToolState.Ok or ToolState.Error or ToolState.Stopped;
            if (ended) return;
            if (!string.IsNullOrEmpty(evt.Name)) messages[index].ToolName = evt.Name;
            if (!string.IsNullOrEmpty(evt.Agent)) messages[index].AgentKind = evt.Agent;
            messages[index].Streaming = true;
            messages[index].ToolState = state;
            messages[index].ToolStartedAt ??= DateTime.UtcNow;
            if (evt.Arguments is { } args) messages[index].ToolArgs = args;
            return;
        }
        messages.Add(new CopilotMessage
        {
            Id = Guid.NewGuid().ToString(),
            Role = MessageRole.Tool,
            Streaming = true,
            AgentKind = NonEmpty(evt.Agent),
            ToolName = NonEmpty(evt.Name),
            ToolCallId = NonEmpty(evt.ToolCallId),
            ToolState = state,
            ToolStartedAt = DateTime.UtcNow,
            ToolArgs = evt.Arguments,
        });
    }

    private static void ApplyToolResult(AgentStreamEvent evt, List<CopilotMessage> messages)
    {
        var result = evt.Result ?? "";
        var state = evt.IsError == true ? ToolState.Error : ToolState.Ok;
        var index = ToolIndex(evt, messages);
        if (index >= 0)
        {
            var alreadyFinal = !messages[index].Streaming
                && (messages[index].ToolState is ToolState.Ok or ToolState.Error);
            if (alreadyFinal) return;
            messages[index].Content = result;
            messages[index].Truncated = false;
            messages[index].Streaming = false;
            if (messages[index].ToolState != ToolState.Stopped) messages[index].ToolState = state;
            messages[index].ToolEndedAt = DateTime.UtcNow;
            if (messages[index].ToolName == null && !string.IsNullOrEmpty(evt.Name))
            {
                messages[index].ToolName = evt.Name;
            }
            return;
        }
        messages.Add(new CopilotMessage
        {
            Id = Guid.NewGuid().ToString(),
            Role = MessageRole.Tool,
            Content = result,
            Streaming = false,
            Truncated = false,
            AgentKind = NonEmpty(evt.Agent),
            ToolName = NonEmpty(evt.Name),
            ToolCallId = NonEmpty(evt.ToolCallId),
            ToolState = state,
            ToolEndedAt = DateTime.UtcNow,
        });
    }

    private static string? NonEmpty(string? value) => string.IsNullOrEmpty(value) ? null : value;

    private static JsonElement EmptyObject()
    {
        using var doc = JsonDocument.Parse("{}");
        return doc.RootElement.Clone();
    }
}
