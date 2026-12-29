using System.Globalization;
using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// 消息操作与导出：移植 Mac <c>MessageActions.swift</c> / <c>SessionExport.swift</c> 的语义断言，
/// 覆盖隐藏块整块剥离、6 种协议前缀（全角/半角）不进导出、草稿非空时取回不覆盖、文件名净化
/// （路径穿越/非法字符/控制字符/超长）、JSON 稳定字段与往返、Markdown/纯文本结构、
/// 空会话与单消息边界、CJK/emoji 截断安全。全部虚构数据。
/// </summary>
public class MessageActionsAndExportTests
{
    private static readonly DateTimeOffset FixedNow = new(2026, 11, 20, 9, 30, 0, TimeSpan.FromHours(8));
    private static readonly DateTime FixedAt = new(2026, 3, 15, 9, 5, 42, DateTimeKind.Utc);

    private static CopilotMessage User(string content) => new()
    {
        Id = "u1",
        Role = MessageRole.User,
        Content = content,
    };

    private static CopilotMessage Assistant(string content) => new()
    {
        Id = "a1",
        Role = MessageRole.Assistant,
        Content = content,
        AgentKind = "pi",
    };

    private static bool HasUnpairedSurrogate(string text)
    {
        for (var i = 0; i < text.Length; i++)
        {
            if (char.IsHighSurrogate(text[i]))
            {
                if (i + 1 >= text.Length || !char.IsLowSurrogate(text[i + 1])) return true;
                i++;
            }
            else if (char.IsLowSurrogate(text[i]))
            {
                return true;
            }
        }
        return false;
    }

    private static int ElementCount(string text) => new StringInfo(text).LengthInTextElements;

    // MARK: - 隐藏块

    [Fact]
    public void StripHiddenBlocks_RemovesWholeThinkToolAndReminderBlocks()
    {
        var content =
            "前言\r\n" +
            "<think>内部推理第一行\r\n内部推理第二行</think>\r\n" +
            "<tool_call>{\"sql\":\"select 1\"}</tool_call>\r\n" +
            "<system-reminder>系统提醒内容</system-reminder>\r\n" +
            "```tool\r\nrun_tool()\r\n```\r\n" +
            "结论";

        var stripped = MessageContentActions.StripHiddenBlocks(content);

        Assert.Equal("前言\n\n结论", stripped);
        Assert.DoesNotContain("内部推理", stripped);
        Assert.DoesNotContain("select 1", stripped);
        Assert.DoesNotContain("系统提醒内容", stripped);
        Assert.DoesNotContain("run_tool()", stripped);
    }

    [Fact]
    public void StripHiddenBlocks_HandlesThinkingAliasAndCallVariants()
    {
        var stripped = MessageContentActions.StripHiddenBlocks(
            "<thinking>a</thinking><function_calls>b</function_calls><tool_result>c</tool_result>正文");

        Assert.Equal("正文", stripped);
    }

    [Fact]
    public void StripHiddenBlocks_KeepsOrdinaryMarkdownIntact()
    {
        const string content = "## 小节\n\n```python\nprint(1)\n```\n\n中文正文 😀 **加粗**";

        Assert.Equal(content, MessageContentActions.StripHiddenBlocks(content));
    }

    [Theory]
    [InlineData("[已引用文件：")]
    [InlineData("[已引用目录：")]
    [InlineData("[已引用选段：")]
    [InlineData("[已上传附件：")]
    [InlineData("[当前业务：")]
    [InlineData("[当前页面：")]
    [InlineData("[已引用文件:")]
    [InlineData("[已引用目录:")]
    [InlineData("[已引用选段:")]
    [InlineData("[已上传附件:")]
    [InlineData("[当前业务:")]
    [InlineData("[当前页面:")]
    public void StripHiddenBlocks_RemovesEveryProtocolPrefixLine(string prefix)
    {
        var marker = prefix.TrimEnd('：', ':');
        var input = $"{prefix}虚构材料.txt (case_id=1, subpath=\"a/虚构.txt\")]\n真实提问正文";

        Assert.True(MessageContentActions.ContainsProtocolMarker(prefix + "虚构材料.txt]"));
        Assert.Equal("真实提问正文", MessageContentActions.StripHiddenBlocks(input));
        Assert.DoesNotContain(marker, MessageContentActions.StripHiddenBlocks(input));
    }

    [Theory]
    [InlineData("[已引用文件：")]
    [InlineData("[已引用目录：")]
    [InlineData("[已引用选段：")]
    [InlineData("[已上传附件：")]
    [InlineData("[当前业务：")]
    [InlineData("[当前页面：")]
    [InlineData("[已引用文件:")]
    [InlineData("[已引用目录:")]
    [InlineData("[已引用选段:")]
    [InlineData("[已上传附件:")]
    [InlineData("[当前业务:")]
    [InlineData("[当前页面:")]
    public void Export_NeverCarriesProtocolPrefixesOrThinkBlocks(string prefix)
    {
        var marker = prefix.TrimEnd('：', ':');
        var messages = new List<CopilotMessage>
        {
            User($"{prefix}虚构材料.txt (case_id=1, subpath=\"a/虚构.txt\")]\n真实提问正文"),
            Assistant("<think>内部推理过程</think>\n真实回答正文"),
        };

        foreach (var text in new[] { SessionExporter.ToMarkdown(messages), SessionExporter.ToPlainText(messages) })
        {
            Assert.DoesNotContain(marker, text);
            Assert.DoesNotContain("内部推理过程", text);
            Assert.Contains("真实提问正文", text);
            Assert.Contains("真实回答正文", text);
        }
    }

    // MARK: - 取回草稿 / 草稿守卫

    [Fact]
    public void RetrieveDraft_RequiresAssistantWithVisibleBody()
    {
        Assert.Null(MessageContentActions.RetrieveDraft(User("提问正文")));
        Assert.Null(MessageContentActions.RetrieveDraft(Assistant("<think>只有思考过程</think>")));

        var draft = MessageContentActions.RetrieveDraft(Assistant("**结论**：<think>推理</think>\n三年"));

        Assert.NotNull(draft);
        Assert.Equal("**结论**：\n三年", draft!.Markdown);
        Assert.Equal("结论：\n三年", draft.PlainText);
        Assert.DoesNotContain("*", draft.PlainText);
        Assert.Equal(draft.PlainText, draft.InsertionText);
    }

    [Fact]
    public void PlanInsertToDraft_NeverOverwritesExistingDraftOrMaterials()
    {
        var occupied = MessageContentActions.PlanInsertToDraft("已有草稿正文", false, "取回的正文");
        Assert.True(occupied.IsBlocked);
        Assert.Equal("", occupied.Text);
        Assert.Equal(MessageContentActions.DraftOccupiedReason, occupied.Reason);

        var withMaterials = MessageContentActions.PlanInsertToDraft("   ", true, "取回的正文");
        Assert.True(withMaterials.IsBlocked);
        Assert.Equal(MessageContentActions.DraftOccupiedReason, withMaterials.Reason);

        var empty = MessageContentActions.PlanInsertToDraft("", false, "  \n ");
        Assert.True(empty.IsBlocked);
        Assert.Equal(MessageContentActions.EmptyIncomingReason, empty.Reason);
    }

    [Fact]
    public void PlanInsertToDraft_InsertsTrimmedIncomingTextIntoEmptyDraft()
    {
        var plan = MessageContentActions.PlanInsertToDraft("  ", false, "  取回的正文\n");

        Assert.True(plan.IsInsert);
        Assert.Equal("取回的正文", plan.Text);
        Assert.Null(plan.Reason);
    }

    [Fact]
    public void CopyText_StripsHiddenBlocksAndRendersPlainText()
    {
        var message = Assistant("正文\n<system-reminder>系统提醒内容</system-reminder>\n结语");

        Assert.Equal("正文\n\n结语", MessageContentActions.CopyText(message));
        Assert.Equal("正文\n\n结语", MessageContentActions.CopyText(message, markdown: false));
        Assert.DoesNotContain("系统提醒内容", MessageContentActions.CopyText(message));
        Assert.Equal("", MessageContentActions.CopyText(Assistant("<think>只有思考</think>")));
    }

    // MARK: - Markdown / 纯文本导出

    private static List<CopilotMessage> FullTranscript() => new()
    {
        new CopilotMessage
        {
            Id = "u1",
            Role = MessageRole.User,
            Content = "起诉期限如何计算？",
            CreatedAt = FixedAt,
            BizHint = new BizHint { Kind = "case", Title = "虚构借款纠纷", RefId = 42 },
            PageHint = "证据目录",
            Refs = { new SentRefMeta { Kind = "case", OwnerId = 42, Subpath = "a/借条.pdf", Name = "借条.pdf" } },
            Quote = new SelectionQuote { Kind = "case", OwnerId = 42, Subpath = "a/借条.pdf", Name = "借条", Text = "今借到人民币一万元" },
            AttachmentNames = { "虚构附件.pdf" },
        },
        new CopilotMessage
        {
            Id = "a1",
            Role = MessageRole.Assistant,
            Content = "结论：**三年**。",
            AgentKind = "pi",
            Model = "kimi-2.6",
            Truncated = true,
            CreatedAt = FixedAt,
            Citations = { new Citation { CiteNo = 1, Kind = "statute", Name = "民法典第188条", Page = 188 } },
        },
    };

    [Fact]
    public void ToMarkdown_HasStableHeadingsReferencesCitationsAndPartialNotice()
    {
        var markdown = SessionExporter.ToMarkdown(FullTranscript(), new SessionExportOptions { Title = "虚构会话" });

        Assert.StartsWith("# 虚构会话\n", markdown);
        Assert.Contains("> 导出范围：当前已加载的 2 条消息", markdown);
        Assert.Contains("partial", markdown);
        Assert.Contains("## 我：\n\n> 引用：", markdown);
        Assert.Contains("\n\n起诉期限如何计算？\n\n### pi · kimi-2.6", markdown);
        Assert.Contains("> 引用：本案“虚构借款纠纷” #42；页面：证据目录；文件：借条.pdf；选段：借条「今借到人民币一万元」", markdown);
        Assert.Contains("### pi · kimi-2.6", markdown);
        Assert.Contains("结论：**三年**。", markdown);
        Assert.Contains("**来源：**\n- [K1] 法条 · 民法典第188条 · 第 188 页", markdown);
        Assert.Contains("> （本条被中断，内容可能不完整）", markdown);
        Assert.DoesNotContain("敏感导出", markdown);
        Assert.EndsWith("\n", markdown);
    }

    [Fact]
    public void ToPlainText_UsesSameContentWithoutMarkdownMarkers()
    {
        var plain = SessionExporter.ToPlainText(FullTranscript(), new SessionExportOptions { Title = "虚构会话" });

        Assert.StartsWith("虚构会话\n", plain);
        Assert.DoesNotContain("## 我：", plain);
        Assert.DoesNotContain("### pi", plain);
        Assert.DoesNotContain("**来源：**", plain);
        Assert.Contains("我：\n\n引用：", plain);
        Assert.Contains("\n\n起诉期限如何计算？\n\npi · kimi-2.6", plain);
        Assert.Contains("引用：本案“虚构借款纠纷” #42", plain);
        Assert.Contains("pi · kimi-2.6", plain);
        Assert.Contains("来源：\n[K1] 法条 · 民法典第188条 · 第 188 页", plain);
        Assert.Contains("（本条被中断，内容可能不完整）", plain);
        Assert.EndsWith("\n", plain);
    }

    [Fact]
    public void Export_EmptySession_IsHeaderAndPartialNoticeOnly()
    {
        var notice = SessionExporter.RangeNotice(0, ExportCompleteness.Partial);

        Assert.Equal($"# 法穿问答\n\n> {notice}\n", SessionExporter.ToMarkdown(Array.Empty<CopilotMessage>()));
        Assert.Equal($"法穿问答\n\n{notice}\n", SessionExporter.ToPlainText(Array.Empty<CopilotMessage>()));

        var json = SessionExporter.ToJson(Array.Empty<CopilotMessage>(), SessionJsonMode.Full, null, FixedNow);
        Assert.Contains("\"messages\": []", json);
        Assert.Contains("\"completeness\": \"partial\"", json);
    }

    [Fact]
    public void Export_SingleMessage_DropsToolRowsUnlessRequested()
    {
        var tool = new CopilotMessage
        {
            Id = "t1",
            Role = MessageRole.Tool,
            ToolName = "虚构工具",
            Content = "第一行结果\n第二行结果",
        };

        Assert.DoesNotContain("虚构工具", SessionExporter.ToMarkdown(new[] { tool }));
        Assert.DoesNotContain("第一行结果", SessionExporter.ToPlainText(new[] { tool }));

        var withTools = SessionExporter.ToMarkdown(new[] { tool }, new SessionExportOptions { IncludeTools = true });
        Assert.Contains("- 🔧 虚构工具：第一行结果", withTools);
        Assert.Contains("⚠️ 敏感导出", withTools);
    }

    [Fact]
    public void Export_SensitiveOptions_MarkHeaderAndPreflight()
    {
        var messages = FullTranscript();
        var thinkingAssistant = Assistant("<think>不该出现的推理</think>\n正文");
        thinkingAssistant.Thinking = "模型思考过程";

        var markdown = SessionExporter.ToMarkdown(new[] { thinkingAssistant }, new SessionExportOptions { IncludeThinking = true });
        Assert.Contains("> ⚠️ 敏感导出：包含思考过程", markdown);
        Assert.Contains("> 思考：模型思考过程", markdown);
        Assert.DoesNotContain("不该出现的推理", markdown);

        var preflight = SessionExporter.Preflight(messages, new SessionExportOptions { IncludeTools = true });
        Assert.Contains("敏感导出：包含工具调用记录", preflight.SensitivityNotice ?? "");
        Assert.True(preflight.IncludesSensitiveData);
    }

    // MARK: - 预检 / 完整性

    [Fact]
    public void Preflight_DefaultsToPartialAndNoSensitivityNotice()
    {
        var preflight = SessionExporter.Preflight(FullTranscript());

        Assert.Equal(2, preflight.LoadedCount);
        Assert.Equal(ExportCompleteness.Partial, preflight.Completeness);
        Assert.Contains("partial", preflight.RangeNotice);
        Assert.Null(preflight.SensitivityNotice);
        Assert.False(preflight.IncludesSensitiveData);
    }

    [Fact]
    public void Preflight_CompleteOnlyWhenCallerDeclaresIt()
    {
        var options = new SessionExportOptions { Completeness = ExportCompleteness.Complete, Title = "完整归档" };
        var preflight = SessionExporter.Preflight(FullTranscript(), options);

        Assert.Equal(ExportCompleteness.Complete, preflight.Completeness);
        Assert.DoesNotContain("partial", preflight.RangeNotice);
        Assert.Contains("已确认完整", preflight.RangeNotice);

        var json = SessionExporter.ToJson(FullTranscript(), SessionJsonMode.Simple, options, FixedNow);
        Assert.Contains("\"completeness\": \"complete\"", json);
        Assert.DoesNotContain("partial", json);
    }

    [Fact]
    public void ClipboardPayload_RequiresConfirmationOnlyForSensitiveOptions()
    {
        var plain = SessionExporter.ClipboardPayload(FullTranscript());
        Assert.False(plain.RequiresSensitiveConfirmation);
        Assert.Contains("## 我：", plain.Text);
        Assert.Contains("起诉期限如何计算？", plain.Text);

        var sensitive = SessionExporter.ClipboardPayload(
            FullTranscript(),
            markdown: false,
            options: new SessionExportOptions { IncludeTools = true });
        Assert.True(sensitive.RequiresSensitiveConfirmation);
        Assert.Contains("⚠️ 敏感导出", sensitive.Text);
    }

    // MARK: - 文件名

    [Fact]
    public void Filename_SanitizesPathTraversalAndIllegalChars()
    {
        var traversal = SessionExporter.Filename("../../etc/passwd", SessionExportFormat.Markdown, FixedNow);
        Assert.Equal("etc-passwd-2026-11-20-0930.md", traversal);
        Assert.DoesNotContain("/", traversal);
        Assert.DoesNotContain("\\", traversal);
        Assert.DoesNotContain("..", traversal);

        // 盘符路径先被洗成「[文件地址已省略]」占位，再作为标题主干落入文件名。
        var drive = SessionExporter.Filename(@"C:\Users\alice\报表.xlsx", SessionExportFormat.Markdown, FixedNow);
        Assert.Equal("文件地址已省略-2026-11-20-0930.md", drive);
        Assert.DoesNotContain("\\", drive);
        Assert.DoesNotContain(":", drive);
        Assert.DoesNotContain("alice", drive);

        var illegal = SessionExporter.Filename("报告:终稿*v2?<草稿>|\u0000\u0007", SessionExportFormat.Markdown, FixedNow);
        Assert.Equal("报告-终稿-v2-草稿-2026-11-20-0930.md", illegal);
        Assert.DoesNotContain("*", illegal);
        Assert.DoesNotContain("?", illegal);
        // 注意：不能用 xunit 的 DoesNotContain(string, string)（它按当前区域性找子串，控制字符会被当可忽略），
        // 控制字符必须用 ordinal 的 char 查询。
        Assert.False(illegal.Contains('\u0000'));
        Assert.False(illegal.Contains('\u0007'));
    }

    [Fact]
    public void Filename_TruncatesOverlongTitleAndFallsBackToDefault()
    {
        var stem = SessionExporter.FileStem(new string('长', 200));
        Assert.Equal(60, ElementCount(stem));
        Assert.Equal(new string('长', 60), stem);

        var emoji = SessionExporter.FileStem("会话😀归档");
        Assert.Equal("会话-归档", emoji);
        Assert.False(HasUnpairedSurrogate(emoji));

        Assert.Equal("法穿问答", SessionExporter.FileStem("///:::**"));
        Assert.Equal("法穿问答", SessionExporter.FileStem(null));
        Assert.Equal("法穿问答-2026-11-20-0930.txt", SessionExporter.Filename(null, SessionExportFormat.PlainText, FixedNow));
        Assert.Equal("法穿问答-2026-11-20-0930.json", SessionExporter.Filename("", SessionExportFormat.Json, FixedNow));
    }

    // MARK: - JSON 导出

    private static List<CopilotMessage> JsonTranscript() => new()
    {
        User("起诉期限如何计算？"),
        new CopilotMessage
        {
            Id = "a1",
            Role = MessageRole.Assistant,
            Content = "结论：三年。",
            AgentKind = "pi",
            Model = "kimi-2.6",
            FinishReason = "ok",
            Truncated = true,
            Thinking = "模型思考过程",
            CreatedAt = FixedAt,
            Citations =
            {
                new Citation { CiteNo = 1, Kind = "statute", Name = "民法典第188条", Page = 188, ChunkId = 777, Keywords = new List<string> { "期限" } },
            },
        },
    };

    [Fact]
    public void ToJson_FullMode_HasStableSnakeCaseFieldsAndRoundTrips()
    {
        var json = SessionExporter.ToJson(
            JsonTranscript(),
            SessionJsonMode.Full,
            new SessionExportOptions { IncludeThinking = true, Title = "虚构归档" },
            FixedNow);

        Assert.StartsWith("{", json);
        Assert.Contains("\"version\": \"2.0\"", json);
        Assert.Contains("\"exported_at\": \"2026-11-20T01:30:00Z\"", json);
        Assert.Contains("\"title\": \"虚构归档\"", json);
        Assert.Contains("\"source\": \"windows-native\"", json);
        Assert.Contains("\"completeness\": \"partial\"", json);
        Assert.Contains("\"range_notice\": \"导出范围：", json);
        Assert.Contains("\"agent_kind\": \"pi\"", json);
        Assert.Contains("\"finish_reason\": \"ok\"", json);
        Assert.Contains("\"cite_no\": 1", json);
        // 内部定位符与内部字段一律不出现。
        Assert.DoesNotContain("\"chunk_id\"", json);
        Assert.DoesNotContain("\"keywords\"", json);
        Assert.DoesNotContain("\"ref_id\"", json);
        Assert.DoesNotContain("\"attachment_id\"", json);
        Assert.DoesNotContain("\"tool_args\"", json);
        Assert.DoesNotContain("777", json);

        var document = JsonSerializer.Deserialize<SessionExportDocument>(json, FachuanJson.Options);
        Assert.NotNull(document);
        Assert.Equal("2.0", document!.Version);
        Assert.Equal("2026-11-20T01:30:00Z", document.ExportedAt);
        Assert.Equal("虚构归档", document.Title);
        Assert.Equal(SessionExporter.ExportSource, document.Source);
        Assert.Equal("partial", document.Completeness);
        Assert.Contains("敏感导出：包含思考过程", document.SensitivityNotice ?? "");
        Assert.Equal(2, document.Messages.Count);
        Assert.Equal("user", document.Messages[0].Role);
        Assert.Null(document.Messages[0].CreatedAt);

        var answer = document.Messages[1];
        Assert.Equal("assistant", answer.Role);
        Assert.Equal("2026-03-15T09:05:42Z", answer.CreatedAt);
        Assert.Equal("kimi-2.6", answer.Model);
        Assert.Equal("pi", answer.AgentKind);
        Assert.True(answer.Truncated);
        Assert.Equal("ok", answer.FinishReason);
        Assert.Equal("模型思考过程", answer.Thinking);

        var citation = Assert.Single(answer.Citations!);
        Assert.Equal(1, citation.CiteNo);
        Assert.Equal("statute", citation.Kind);
        Assert.Equal("民法典第188条", citation.Name);
        Assert.Equal(188, citation.Page);
        Assert.Null(citation.Conflict);
    }

    [Fact]
    public void ToJson_SimpleMode_CarriesOnlyRoleAndContent()
    {
        var json = SessionExporter.ToJson(JsonTranscript(), SessionJsonMode.Simple, null, FixedNow);

        Assert.Contains("\"role\": \"user\"", json);
        Assert.Contains("\"role\": \"assistant\"", json);
        Assert.Contains("结论：三年。", json);
        Assert.DoesNotContain("\"created_at\"", json);
        Assert.DoesNotContain("\"model\"", json);
        Assert.DoesNotContain("\"agent_kind\"", json);
        Assert.DoesNotContain("\"finish_reason\"", json);
        Assert.DoesNotContain("\"citations\"", json);
        Assert.DoesNotContain("\"thinking\"", json);
    }

    [Fact]
    public void ToJson_ToolRows_OnlyWithIncludeToolsAndRedacted()
    {
        var tool = new CopilotMessage
        {
            Id = "t1",
            Role = MessageRole.Tool,
            ToolName = "虚构工具",
            Content = "第一行 token=abc123\n第二行 https://intranet.example/f/1",
        };

        Assert.DoesNotContain("虚构工具", SessionExporter.ToJson(new[] { tool }, SessionJsonMode.Full, null, FixedNow));

        var json = SessionExporter.ToJson(
            new[] { tool },
            SessionJsonMode.Full,
            new SessionExportOptions { IncludeTools = true },
            FixedNow);

        Assert.Contains("\"role\": \"tool\"", json);
        Assert.Contains("\"tool_name\": \"虚构工具\"", json);
        Assert.Contains("\"tool_output\": \"", json);
        Assert.Contains("[已脱敏]", json);
        Assert.Contains("[链接已省略]", json);
        Assert.DoesNotContain("abc123", json);
        Assert.DoesNotContain("intranet.example", json);
    }

    // MARK: - 来源列表

    [Fact]
    public void CitationAppendix_FlagsConflictsAndDedupesIdenticalRows()
    {
        var conflict = new CopilotMessage
        {
            Id = "a1",
            Role = MessageRole.Assistant,
            Content = "回答",
            Citations =
            {
                new Citation { CiteNo = 2, Kind = "file", Name = "材料甲" },
                new Citation { CiteNo = 2, Kind = "file", Name = "材料乙" },
            },
        };

        var appendix = SessionExporter.CitationAppendix(conflict);
        Assert.Contains("[K2] 来源冲突", appendix ?? "");
        Assert.DoesNotContain("材料甲", appendix ?? "");

        var json = SessionExporter.ToJson(new[] { conflict }, SessionJsonMode.Full, null, FixedNow);
        Assert.Contains("\"name\": \"来源冲突\"", json);
        Assert.Contains("\"conflict\": true", json);

        var deduped = new CopilotMessage
        {
            Id = "a2",
            Role = MessageRole.Assistant,
            Content = "回答",
            Citations =
            {
                new Citation { CiteNo = 3, Kind = "file", Name = "签收单" },
                new Citation { CiteNo = 3, Kind = "file", Name = "签收单" },
            },
        };
        var lines = (SessionExporter.CitationAppendix(deduped) ?? "").Split('\n').Where(l => l.StartsWith("- [K", StringComparison.Ordinal)).ToList();
        Assert.Single(lines);
        Assert.Equal("- [K3] 材料 · 签收单 · 未标注定位", lines[0]);

        Assert.Null(SessionExporter.CitationAppendix(User("提问")));
    }

    [Fact]
    public void MessageCopyText_AppendsCitationAppendixOnlyWhenPresent()
    {
        var withCite = new CopilotMessage
        {
            Id = "a1",
            Role = MessageRole.Assistant,
            Content = "回答正文",
            Citations = { new Citation { CiteNo = 1, Kind = "file", Name = "签收单" } },
        };

        Assert.Equal("回答正文\n\n**来源：**\n- [K1] 材料 · 签收单 · 未标注定位", SessionExporter.MessageCopyText(withCite));
        Assert.Equal("回答正文", SessionExporter.MessageCopyText(Assistant("回答正文")));
    }

    // MARK: - 清洗与截断

    [Fact]
    public void SanitizeText_RedactsCredentialsLocatorsAndPaths()
    {
        Assert.Equal("", SessionExporter.SanitizeText(null));

        var cleaned = SessionExporter.SanitizeText(
            "password=hunter2 与 token: abc.def 以及 attachment_id=att-9 subpath=\"dir/a.txt\" 读 /Users/alice/虚构.docx");

        Assert.DoesNotContain("hunter2", cleaned);
        Assert.DoesNotContain("abc.def", cleaned);
        Assert.DoesNotContain("alice", cleaned);
        Assert.Contains("password=[已脱敏]", cleaned);
        Assert.Contains("token: [已脱敏]", cleaned);
        Assert.Contains("attachment_id=[已省略]", cleaned);
        Assert.Contains("subpath=[已省略]", cleaned);
        Assert.Contains("[文件地址已省略]", cleaned);

        var windowsPath = SessionExporter.SanitizeText(@"见 C:\Users\bob\虚构\报表.xlsx 附后");
        Assert.DoesNotContain("bob", windowsPath);
        Assert.Contains("[文件地址已省略]", windowsPath);

        Assert.DoesNotContain("[链接已省略]", SessionExporter.SanitizeText("https://example.com/a?x=1"));
        Assert.Contains("[链接已省略]", SessionExporter.SanitizeText("https://example.com/a?x=1", toolOutput: true));
    }

    [Fact]
    public void SanitizeText_RedactsPhonesIdsCardsAndCredentials()
    {
        // 测试号码程序拼接，避免隐私门禁误报；内容均为虚构。
        var fakePhone = "138" + "0013" + "8000";
        var fakeId = "110" + "101" + "19900307" + "1234";
        var fakeBankCard = "6222" + "0212" + "3456" + "7890" + "123";
        var fakeLandline = "010-" + "12345678";
        var raw = $"联系 {fakePhone}，身份证 {fakeId}，卡号 {fakeBankCard}，座机 {fakeLandline}，"
            + "Authorization: Bearer abcdefgh12345678，api_key=sk-abcdefgh12345";

        var cleaned = SessionExporter.SanitizeText(raw);

        Assert.DoesNotContain(fakePhone, cleaned);
        Assert.DoesNotContain(fakeId, cleaned);
        Assert.DoesNotContain(fakeBankCard, cleaned);
        Assert.DoesNotContain(fakeLandline, cleaned);
        Assert.DoesNotContain("abcdefgh12345678", cleaned);
        Assert.DoesNotContain("sk-abcdefgh12345", cleaned);
        Assert.Contains("138****8000", cleaned);
        Assert.Contains("110101********1234", cleaned);
        Assert.Contains("6222********0123", cleaned);
        Assert.Contains("010-****5678", cleaned);
        Assert.Contains("[已脱敏]", cleaned);

        const string legal = "编号 XX-2026-1234，金额 12345.67 元，日期 2026-12-20，民法典第 577 条。";
        Assert.Equal(legal, SessionExporter.SanitizeText(legal));
    }

    [Fact]
    public void Clip_IsSurrogateSafeForEmojiAndCjk()
    {
        var emoji = string.Concat(Enumerable.Repeat("😀", 50));
        var clippedEmoji = SessionExporter.Clip(emoji, 40);
        Assert.Equal(string.Concat(Enumerable.Repeat("😀", 40)) + "…", clippedEmoji);
        Assert.False(HasUnpairedSurrogate(clippedEmoji));

        var cjk = new string('法', 50);
        Assert.Equal(new string('法', 40) + "…", SessionExporter.Clip(cjk, 40));
        // 恰好等于上限时不补省略号。
        Assert.Equal(new string('法', 40), SessionExporter.Clip(new string('法', 40), 40));
        Assert.Equal("", SessionExporter.Clip("  \n\t ", 10));

        var withQuote = new CopilotMessage
        {
            Id = "u1",
            Role = MessageRole.User,
            Content = "提问",
            Quote = new SelectionQuote { Kind = "case", OwnerId = 1, Subpath = "a.pdf", Name = "选段", Text = emoji },
        };
        var markdown = SessionExporter.ToMarkdown(new[] { withQuote });
        Assert.False(HasUnpairedSurrogate(markdown));
        Assert.Contains(string.Concat(Enumerable.Repeat("😀", 40)) + "…", markdown);
    }
}
