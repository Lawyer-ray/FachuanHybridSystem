using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Wire-level coverage of the Mac-parity <see cref="ICopilotApi"/> surface: one assertion per new
/// endpoint on method / path / query / snake_case body, plus the pure guards (skill-key escaping,
/// trusted subpath, attachment identifier whitelist) and the model fields the new endpoints need.
/// Every payload is fictional.
///
/// Note on comparing bodies/URLs: <see cref="FachuanJson.Options"/> has no relaxed encoder, so
/// non-ASCII text goes out as \uXXXX in JSON bodies, and <see cref="Uri.ToString"/> decodes
/// non-ASCII percent-escapes in the recorded URL. Request-side assertions therefore use ASCII
/// values (plus the ASCII percent-escapes that really matter, like %2F), while response-side
/// assertions keep Chinese so the decoder is exercised too.
/// </summary>
public class LiveCopilotApiParityTests
{
    // MARK: - Fixtures

    private static string FreshAccess() =>
        "header." + Convert.ToBase64String(Encoding.UTF8.GetBytes(
                $"{{\"exp\":{DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600}}}"))
            .TrimEnd('=').Replace('+', '-').Replace('/', '_') + ".sig";

    private sealed class Scope : IDisposable
    {
        public LiveCopilotApi Api { get; }
        public FakeHttp Http { get; }
        private readonly HttpClient _client;

        public Scope(FakeHttp http)
        {
            Http = http;
            var store = new MemoryCredentialStore();
            store.Save(new TokenPair { Access = FreshAccess(), Refresh = "r1" });
            _client = new HttpClient(http);
            var auth = new AuthManager("http://x/api/v1", store, _client);
            Api = new LiveCopilotApi("http://x/api/v1", auth, _client);
        }

        public (string Method, string Url, string? Body) Single() => Assert.Single(Http.Requests);

        public void Dispose()
        {
            Api.Dispose();
            _client.Dispose();
        }
    }

    private static Scope Json(int status, string json) => new(new FakeHttp((_, _) => FakeHttp.Json(status, json)));

    private static Scope Fixed(Func<HttpResponseMessage> response) => new(new FakeHttp((_, _) => response()));

    // MARK: - Run control

    [Fact]
    public async Task FollowUp_PostsMessageBody_AndReadsSteerReceipt()
    {
        using var scope = Json(200, "{\"success\":true,\"disposition\":\"queued\"}");
        var receipt = await scope.Api.FollowUpAsync("s-1", "please-add-one-point");

        var request = scope.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/follow-up", request.Url);
        Assert.Equal("{\"message\":\"please-add-one-point\"}", request.Body);
        Assert.True(receipt.Success);
        Assert.Equal("queued", receipt.Disposition);
    }

    [Fact]
    public async Task ClearQueue_DeletesQueue_AndReturnsDroppedMessages()
    {
        using var scope = Json(200, "{\"success\":true,\"messages\":[\"第一条\",\"第二条\"]}");
        var receipt = await scope.Api.ClearQueueAsync("s-1");

        var request = scope.Single();
        Assert.Equal("DELETE", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/queue", request.Url);
        Assert.Null(request.Body);
        Assert.Equal(new[] { "第一条", "第二条" }, receipt.Messages);
    }

    [Fact]
    public async Task CancelTool_ToolAlreadyFinished_ReturnsOkFalseWithoutThrowing()
    {
        using var scope = Json(200, "{\"ok\":false,\"reason\":\"工具已结束\",\"tool_call_id\":\"tc-9\"}");
        var receipt = await scope.Api.CancelToolAsync("s-1", "tc-9");

        var request = scope.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/tools/tc-9/cancel", request.Url);
        Assert.False(receipt.Ok);
        Assert.Equal("工具已结束", receipt.Reason);
        Assert.Equal("tc-9", receipt.ToolCallId);
    }

    [Fact]
    public async Task ReplayEvents_SendsLastEventId_AndSkipsUnparsableFrame()
    {
        using var scope = Json(200,
            "[{\"type\":\"delta\",\"content\":\"续\"},{\"not\":\"an event\"}," +
            "{\"type\":\"activity\",\"status\":\"queued\",\"position\":2,\"reason\":\"降级\"}]");
        var events = await scope.Api.ReplayEventsAsync("s-1", 0);

        var request = scope.Single();
        Assert.Equal("GET", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/events/replay?last_event_id=0", request.Url);
        Assert.Equal(3, events.Count);
        Assert.Equal("delta", events[0].EventType);
        Assert.Equal("续", events[0].Content);
        Assert.Equal("unknown", events[1].EventType);
        Assert.Equal(2, events[2].Position);
        Assert.Equal("降级", events[2].Reason);
    }

    // MARK: - Background tasks

    [Fact]
    public async Task FetchBackground_GetsSessionBackground()
    {
        using var scope = Json(200,
            "{\"session_id\":\"s-1\",\"items\":[{\"kind\":\"task\",\"id\":\"t-1\",\"label\":\"梳理材料\"," +
            "\"status\":\"running\",\"agent\":\"pi\",\"started_at\":\"2026-12-28T10:00:00Z\"}],\"running\":1}");
        var background = await scope.Api.FetchBackgroundAsync("s-1");

        Assert.Equal("GET", scope.Single().Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/background", scope.Single().Url);
        Assert.Equal(1, background.Running);
        Assert.Equal("梳理材料", Assert.Single(background.Items).Label);
    }

    [Fact]
    public async Task SubmitTask_PostsSnakeCaseScopeKeys_AndChatScopeSendsNeither()
    {
        const string task = "{\"session_id\":\"s-task\",\"task_id\":\"t-1\",\"task_state\":\"queued\",\"title\":\"示例任务\"}";
        using var caseScope = Json(200, task);
        await caseScope.Api.SubmitTaskAsync("请梳理示例案卷", "示例任务",
            new SessionScope { Kind = ScopeKind.Case, RefId = 42 });
        var body = caseScope.Single().Body!;
        Assert.Equal("POST", caseScope.Single().Method);
        Assert.Equal("http://x/api/v1/agent/tasks", caseScope.Single().Url);
        Assert.Contains("\"case_id\":42", body);
        Assert.DoesNotContain("contract_id", body);
        Assert.DoesNotContain("bot_id", body);

        using var chatScope = Json(200, task);
        await chatScope.Api.SubmitTaskAsync("示例", "示例任务", SessionScope.Chat());
        Assert.DoesNotContain("case_id", chatScope.Single().Body!);
        Assert.DoesNotContain("contract_id", chatScope.Single().Body!);
    }

    [Fact]
    public async Task SubmitTask_BlankBotId_IsNotSent_BotIdIsSent()
    {
        const string task = "{\"session_id\":\"s-task\",\"task_id\":\"t-1\",\"task_state\":\"queued\"}";
        using var blank = Json(200, task);
        await blank.Api.SubmitTaskAsync("示例", "示例任务", SessionScope.Chat(), botId: "   ");
        Assert.DoesNotContain("bot_id", blank.Single().Body!);

        using var withBot = Json(200, task);
        await withBot.Api.SubmitTaskAsync("示例", "示例任务", SessionScope.Chat(), botId: " bot-1 ");
        Assert.Contains("\"bot_id\":\"bot-1\"", withBot.Single().Body!);
    }

    [Fact]
    public async Task CancelTask_DeletesTask_AndTaskStatusGetsReceipt()
    {
        using var cancel = Json(200, "{\"success\":false,\"task_state\":\"succeeded\",\"message\":\"任务已结束，无需取消\"}");
        var receipt = await cancel.Api.CancelTaskAsync("s-task");
        Assert.Equal("DELETE", cancel.Single().Method);
        Assert.Equal("http://x/api/v1/agent/tasks/s-task", cancel.Single().Url);
        Assert.False(receipt.Success);
        Assert.Equal("succeeded", receipt.TaskState);

        using var status = Json(200, "{\"session_id\":\"s-task\",\"task_id\":\"t-1\",\"task_state\":\"running\"}");
        var task = await status.Api.TaskStatusAsync("s-task");
        Assert.Equal("GET", status.Single().Method);
        Assert.Equal("http://x/api/v1/agent/tasks/s-task", status.Single().Url);
        Assert.Equal("running", task.TaskState);
    }

    // MARK: - Skills

    [Fact]
    public async Task FetchSkills_PassesScopeQuery_AndEmptyScopeIsOmitted()
    {
        const string list = "{\"skills\":[{\"key\":\"builtin:web-research\",\"title\":\"检索\",\"enabled\":true,\"effective\":true}]}";
        using var scoped = Json(200, list);
        var skills = await scoped.Api.FetchSkillsAsync("lawyer");
        Assert.Equal("GET", scoped.Single().Method);
        Assert.Equal("http://x/api/v1/agent/skills?scope=lawyer", scoped.Single().Url);
        Assert.Equal("builtin:web-research", Assert.Single(skills.Skills).Key);
        Assert.True(skills.Skills[0].Effective);

        using var unscoped = Json(200, list);
        await unscoped.Api.FetchSkillsAsync();
        Assert.Equal("http://x/api/v1/agent/skills", unscoped.Single().Url);
    }

    [Fact]
    public async Task ToggleSkill_PatchesEnabledBody_AndKeepsColonRaw()
    {
        using var scope = Json(200, "{\"key\":\"skill:00000000-0000-4000-8000-000000000001\",\"enabled\":false}");
        var receipt = await scope.Api.ToggleSkillAsync("skill:00000000-0000-4000-8000-000000000001", false);

        var request = scope.Single();
        Assert.Equal("PATCH", request.Method);
        Assert.Equal("http://x/api/v1/agent/skills/skill:00000000-0000-4000-8000-000000000001", request.Url);
        Assert.DoesNotContain("%3A", request.Url);
        Assert.DoesNotContain("%253A", request.Url);
        Assert.Contains("\"enabled\":false", request.Body);
        Assert.False(receipt.Enabled);
    }

    [Fact]
    public void SkillKeyPath_EscapesSeparatorsAndNonAscii_ExactlyOnce()
    {
        Assert.Equal("agent/skills/builtin:web-research", CopilotApiPaths.SkillKeyPath("builtin:web-research"));

        var escaped = CopilotApiPaths.SkillKeyPath("skill:中文 名/带?问#井%号");
        Assert.StartsWith("agent/skills/skill:%E4%B8%AD%E6%96%87%20%E5%90%8D", escaped);
        Assert.DoesNotContain("/", escaped["agent/skills/".Length..]);
        Assert.Contains("%2F", escaped);
        Assert.Contains("%3F", escaped);
        Assert.Contains("%23", escaped);
        Assert.Contains("%25", escaped);
        // Nothing was encoded twice.
        Assert.DoesNotContain("%25E4", escaped);
        Assert.DoesNotContain("%252F", escaped);
    }

    [Fact]
    public async Task CreateSkill_PostsBody_Create201_DeleteSkillAccepts204()
    {
        using var create = Json(201,
            "{\"key\":\"skill:00000000-0000-4000-8000-000000000002\",\"title\":\"演示技能\",\"body\":\"# 演示\",\"can_edit\":true}");
        var detail = await create.Api.CreateSkillAsync(new SkillCreateRequest
        {
            Name = "demo-skill",
            Title = "演示技能",
            Description = "演示用",
            Body = "# 演示",
            Scope = "lawyer",
        });
        var request = create.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/skills", request.Url);
        Assert.Contains("\"name\":\"demo-skill\"", request.Body);
        Assert.Contains("\"scope\":\"lawyer\"", request.Body);
        Assert.DoesNotContain("team_id", request.Body);
        Assert.Equal("skill:00000000-0000-4000-8000-000000000002", detail.Key);

        using var delete = Fixed(() => new HttpResponseMessage(HttpStatusCode.NoContent));
        await delete.Api.DeleteSkillAsync("builtin:web-research");
        Assert.Equal("DELETE", delete.Single().Method);
        Assert.Equal("http://x/api/v1/agent/skills/builtin:web-research", delete.Single().Url);
    }

    [Fact]
    public async Task GetSkill_GetsDetailWithEscapedKey()
    {
        using var scope = Json(200, "{\"key\":\"builtin:web-research\",\"title\":\"检索\",\"body\":\"# 检索\"}");
        var detail = await scope.Api.GetSkillAsync("builtin:web-research");

        Assert.Equal("GET", scope.Single().Method);
        Assert.Equal("http://x/api/v1/agent/skills/builtin:web-research", scope.Single().Url);
        Assert.Equal("# 检索", detail.Body);
    }

    // MARK: - MCP servers

    [Fact]
    public async Task McpServers_UseDocumentedVerbs_AndSnakeCaseBodies()
    {
        const string server =
            "{\"id\":\"ext-0001\",\"scope\":\"lawyer\",\"name\":\"demo-mcp\",\"title\":\"演示 MCP\"," +
            "\"transport\":\"sse\",\"url\":\"https://mcp.example.test/sse\",\"has_secret\":true," +
            "\"secret_hint\":\"sk-…1234\",\"enabled\":true,\"server_enabled\":true}";

        using var list = Json(200, "{\"builtin_servers\":[],\"external_servers\":[" + server + "],\"can_manage_firm\":true}");
        var servers = await list.Api.FetchMcpServersAsync();
        Assert.Equal("GET", list.Single().Method);
        Assert.Equal("http://x/api/v1/agent/mcp-servers", list.Single().Url);
        Assert.True(servers.CanManageFirm);
        Assert.Equal("sk-…1234", Assert.Single(servers.ExternalServers).SecretHint);

        using var create = Json(200, server);
        await create.Api.CreateMcpServerAsync(new McpServerCreateIn
        {
            Scope = "lawyer",
            Name = "demo-mcp",
            Title = "演示 MCP",
            Description = "虚构说明",
            Transport = "sse",
            Url = "https://mcp.example.test/sse",
            AuthType = "bearer",
            Secret = "fake-token-1234",
            ApprovalMode = "confirm_writes",
        });
        Assert.Equal("POST", create.Single().Method);
        Assert.Equal("http://x/api/v1/agent/mcp-servers", create.Single().Url);
        Assert.Contains("\"auth_type\":\"bearer\"", create.Single().Body);
        Assert.Contains("\"approval_mode\":\"confirm_writes\"", create.Single().Body);
        Assert.Contains("\"lazy_load\":true", create.Single().Body);

        using var update = Json(200, server);
        await update.Api.UpdateMcpServerAsync("ext-0001", new McpServerUpdateIn
        {
            Description = "更新后的说明",
            ClearSecret = true,
        });
        Assert.Equal("PATCH", update.Single().Method);
        Assert.Equal("http://x/api/v1/agent/mcp-servers/ext-0001", update.Single().Url);
        Assert.Contains("\"clear_secret\":true", update.Single().Body);
        Assert.DoesNotContain("\"secret\"", update.Single().Body!);
        Assert.DoesNotContain("\"title\"", update.Single().Body!);

        using var toggle = Json(200, server);
        await toggle.Api.ToggleMcpServerAsync("ext-0001", false);
        Assert.Equal("POST", toggle.Single().Method);
        Assert.Equal("http://x/api/v1/agent/mcp-servers/ext-0001/toggle", toggle.Single().Url);
        Assert.Contains("\"enabled\":false", toggle.Single().Body);

        using var probe = Json(200, "{\"ok\":false,\"tool_count\":0,\"error\":\"连接超时\",\"server\":null}");
        var probeReceipt = await probe.Api.ProbeMcpServerAsync("ext-0001");
        Assert.Equal("POST", probe.Single().Method);
        Assert.Equal("http://x/api/v1/agent/mcp-servers/ext-0001/probe", probe.Single().Url);
        Assert.Null(probe.Single().Body);
        Assert.False(probeReceipt.Ok);

        // DELETE answers 200 with a JSON body (not 204): the payload-less verb must still succeed.
        using var delete = Json(200, "{\"deleted\":true}");
        await delete.Api.DeleteMcpServerAsync("ext-0001");
        Assert.Equal("DELETE", delete.Single().Method);
        Assert.Equal("http://x/api/v1/agent/mcp-servers/ext-0001", delete.Single().Url);
    }

    // MARK: - Approval mode / usage

    [Fact]
    public async Task GlobalApprovalMode_GetAndPut_UseModeEndpoint()
    {
        using var get = Json(200, "{\"mode\":\"ask\",\"critical_protected\":true}");
        var current = await get.Api.FetchGlobalApprovalModeAsync();
        Assert.Equal("GET", get.Single().Method);
        Assert.Equal("http://x/api/v1/agent/approval/mode", get.Single().Url);
        Assert.Equal(GlobalApprovalMode.Ask, current.ResolvedMode);
        Assert.True(current.CriticalProtected);

        using var put = Json(200, "{\"mode\":\"allow_all\",\"critical_protected\":true}");
        var updated = await put.Api.SetGlobalApprovalModeAsync(GlobalApprovalMode.AllowAll);
        Assert.Equal("PUT", put.Single().Method);
        Assert.Equal("http://x/api/v1/agent/approval/mode", put.Single().Url);
        Assert.Contains("\"mode\":\"allow_all\"", put.Single().Body);
        Assert.Equal(GlobalApprovalMode.AllowAll, updated.ResolvedMode);
    }

    [Fact]
    public async Task FetchUsage_PassesDaysQuery()
    {
        using var scope = Json(200,
            "{\"runs\":12,\"ok_runs\":10,\"error_runs\":1,\"cancelled_runs\":1,\"input_tokens\":100," +
            "\"output_tokens\":50,\"total_tokens\":150,\"cache_read_tokens\":20,\"cache_write_tokens\":5," +
            "\"cache_hit_rate\":0.2,\"tool_calls\":7,\"avg_duration_ms\":1200,\"error_rate\":0.083," +
            "\"month_tokens\":900,\"budget_tokens\":5000,\"budget_warn\":false}");
        var usage = await scope.Api.FetchUsageAsync(30);

        Assert.Equal("GET", scope.Single().Method);
        Assert.Equal("http://x/api/v1/agent/usage?days=30", scope.Single().Url);
        Assert.Equal(12, usage.Runs);
        Assert.Equal(5000, usage.BudgetTokens);
    }

    // MARK: - Bound folders / attachment download

    [Fact]
    public async Task FetchFolderEntries_ChatScope_ShortCircuitsWithoutRequest()
    {
        using var scope = Json(200, "{}");
        var entries = await scope.Api.FetchFolderEntriesAsync(SessionScope.Chat(), "");

        Assert.Empty(scope.Http.Requests);
        Assert.False(entries.Browsable);
        Assert.Equal("该会话没有绑定文件夹", entries.Message);
    }

    [Fact]
    public async Task FetchFolderEntries_ContractAndCase_UsesTheirRoutes_EmptySubpathOmitted()
    {
        const string page =
            "{\"browsable\":true,\"path_display\":\"合同/一审\",\"subpath\":\"一审\",\"parent_subpath\":\"\"," +
            "\"folders\":[{\"name\":\"证据\",\"subpath\":\"一审/证据\",\"file_count\":3}]," +
            "\"files\":[{\"name\":\"起诉状.pdf\",\"subpath\":\"一审/起诉状.pdf\",\"size\":1024,\"modified_at\":\"2026-12-28\"}]}";

        using var contract = Json(200, page);
        var entries = await contract.Api.FetchFolderEntriesAsync(
            new SessionScope { Kind = ScopeKind.Contract, RefId = 7 }, "");
        Assert.Equal("GET", contract.Single().Method);
        Assert.Equal("http://x/api/v1/contracts/7/folder-entries", contract.Single().Url);
        Assert.True(entries.Browsable);
        Assert.Equal("一审/证据", Assert.Single(entries.Folders).Subpath);
        Assert.Equal(1024, Assert.Single(entries.Files).Size);

        using var kase = Json(200, page);
        await kase.Api.FetchFolderEntriesAsync(new SessionScope { Kind = ScopeKind.Case, RefId = 3 }, "stage1");
        Assert.Equal("http://x/api/v1/cases/3/folder-entries?subpath=stage1", kase.Single().Url);

        using var noRef = Json(200, "{}");
        var missing = await noRef.Api.FetchFolderEntriesAsync(new SessionScope { Kind = ScopeKind.Case }, "");
        Assert.Empty(noRef.Http.Requests);
        Assert.False(missing.Browsable);
        Assert.Equal("未指定案件", missing.Message);
    }

    [Fact]
    public async Task FetchFolderFile_DownloadsRawBytes_AndDowngradesDangerousMime()
    {
        var pdf = new byte[] { 0x25, 0x50, 0x44, 0x46, 0x2D, 0x31 }; // "%PDF-1" (fictional)
        using var safe = new Scope(new FakeHttp((_, _) =>
        {
            var resp = new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(pdf) };
            resp.Content.Headers.ContentType = new MediaTypeHeaderValue("application/pdf");
            resp.Content.Headers.TryAddWithoutValidation("Last-Modified", "Wed, 21 Oct 2026 07:28:00 GMT");
            return resp;
        }));
        var file = await safe.Api.FetchFolderFileAsync("contract", 7, "一审/证据.pdf");

        var request = safe.Single();
        Assert.Equal("GET", request.Method);
        Assert.StartsWith("http://x/api/v1/contracts/7/folder-file?subpath=", request.Url);
        Assert.Equal(pdf, file.Data);
        Assert.Equal("证据.pdf", file.Filename);
        Assert.Equal("application/pdf", file.Mime);
        Assert.False(file.IsDangerousInline);
        Assert.Equal("Wed, 21 Oct 2026 07:28:00 GMT", file.LastModified);

        using var dangerous = new Scope(new FakeHttp((_, _) =>
        {
            var resp = new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(new byte[] { 0x3C }) };
            resp.Content.Headers.ContentType = new MediaTypeHeaderValue("image/svg+xml");
            return resp;
        }));
        var svg = await dangerous.Api.FetchFolderFileAsync("case", 3, "stage1/pic.svg");
        // The value's own slash is escaped, so it can never be read as another path segment.
        Assert.Equal("http://x/api/v1/cases/3/folder-file?subpath=stage1%2Fpic.svg", dangerous.Single().Url);
        Assert.True(svg.IsDangerousInline);
        Assert.Equal("application/octet-stream", svg.Mime);
    }

    [Fact]
    public async Task FetchFolderFile_RejectsUntrustedSubpath_BeforeAnyRequest()
    {
        foreach (var subpath in new[]
                 {
                     "../secrets.pdf", "一审/../../secrets.pdf", "/etc/passwd", "~/私钥.pdf",
                     "一审/证据.pdf ", "一审\\证据.pdf", "一审/\u0007证据.pdf", "一审/%2e%2e/证据.pdf",
                     "一审/%2F证据.pdf", ".", "", "一审//证据.pdf",
                 })
        {
            using var scope = Json(200, "{}");
            var ex = await Assert.ThrowsAsync<FachuanException>(
                () => scope.Api.FetchFolderFileAsync("contract", 7, subpath));
            Assert.Equal(ErrorKind.Network, ex.Kind);
            Assert.Contains("文件路径不可信", ex.Body);
            Assert.Empty(scope.Http.Requests);
        }
    }

    [Fact]
    public async Task FetchFolderFile_RejectsUnknownOwnerKindOrNonPositiveOwner()
    {
        using var badKind = Json(200, "{}");
        await Assert.ThrowsAsync<FachuanException>(() => badKind.Api.FetchFolderFileAsync("inbox", 7, "一审/证据.pdf"));
        Assert.Empty(badKind.Http.Requests);

        using var badOwner = Json(200, "{}");
        await Assert.ThrowsAsync<FachuanException>(() => badOwner.Api.FetchFolderFileAsync("contract", 0, "一审/证据.pdf"));
        Assert.Empty(badOwner.Http.Requests);
    }

    [Fact]
    public async Task DownloadAttachment_SendsDownloadPath_AndRejectsUnsafeIdentifiers()
    {
        var bytes = Encoding.UTF8.GetBytes("虚构附件正文");
        using var scope = new Scope(new FakeHttp((_, _) =>
        {
            var resp = new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(bytes) };
            resp.Content.Headers.ContentType = new MediaTypeHeaderValue("text/plain");
            return resp;
        }));
        var file = await scope.Api.DownloadAttachmentAsync("s-1", "att-0001");

        var request = scope.Single();
        Assert.Equal("GET", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/attachments/att-0001/download", request.Url);
        Assert.Equal(bytes, file.Data);
        Assert.Equal("attachment-att-0001", file.Filename);
        Assert.False(file.IsDangerousInline);

        foreach (var (sessionId, attachmentId) in new[]
                 {
                     ("s-1", "../other"), ("s-1", "att/1"), ("s-1", "att?1"), ("s-1", ""), ("s 1", "att-1"),
                     ("s-1", new string('a', 129)),
                 })
        {
            using var guarded = Json(200, "{}");
            var ex = await Assert.ThrowsAsync<FachuanException>(
                () => guarded.Api.DownloadAttachmentAsync(sessionId, attachmentId));
            Assert.Equal(ErrorKind.Network, ex.Kind);
            Assert.Empty(guarded.Http.Requests);
        }
    }

    [Fact]
    public async Task CreateFolderRef_PostsSnakeCaseBody_AndReceiptCarriesReferenceTrio()
    {
        using var scope = Json(200,
            "{\"attachment_id\":\"att-ref\",\"filename\":\"证据\",\"size\":0,\"mime\":\"\"," +
            "\"ref_owner_kind\":\"contract\",\"ref_contract_id\":7,\"ref_subpath\":\"一审/证据\"}");
        var receipt = await scope.Api.CreateFolderRefAsync("s-1", "contract", 7, "stage1/evidence.pdf");

        var request = scope.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions/s-1/folder-refs", request.Url);
        Assert.Contains("\"kind\":\"contract\"", request.Body);
        Assert.Contains("\"owner_id\":7", request.Body);
        Assert.Contains("\"subpath\":\"stage1/evidence.pdf\"", request.Body);
        Assert.Equal("contract", receipt.RefOwnerKind);
        Assert.Equal(7, receipt.RefContractId);
        Assert.Equal("一审/证据", receipt.RefSubpath);
        Assert.True(receipt.IsFolderReference);
    }

    // MARK: - Search / WeChat intake / bots

    [Fact]
    public async Task GlobalSearch_ClampsLimitToOneThroughTen()
    {
        const string result = "{\"cases\":[{\"id\":9,\"title\":\"示例案件\",\"subtitle\":\"虚构\",\"side\":\"ours\"}],\"contracts\":[]}";
        using var high = Json(200, result);
        var hits = await high.Api.GlobalSearchAsync("sample", 99);
        Assert.Equal("GET", high.Single().Method);
        Assert.Equal("http://x/api/v1/search?q=sample&limit=10", high.Single().Url);
        Assert.Equal("示例案件", Assert.Single(hits.Cases).Title);

        using var low = Json(200, result);
        await low.Api.GlobalSearchAsync("sample", 0);
        Assert.EndsWith("limit=1", low.Single().Url);
    }

    [Fact]
    public async Task FetchWeChatIntakeRecords_ClampsLimit_AndSendsStatus()
    {
        const string page =
            "{\"total\":1,\"items\":[{\"id\":1,\"message_key\":\"mk-1\",\"username\":\"wx_demo\"," +
            "\"file_title\":\"虚构材料.docx\",\"status\":\"filed\",\"folder_subpath\":\"一审\"}]}";
        using var scope = Json(200, page);
        var result = await scope.Api.FetchWeChatIntakeRecordsAsync(500, "filed");

        Assert.Equal("GET", scope.Single().Method);
        Assert.Equal("http://x/api/v1/wechat-intake/records?limit=100&status=filed", scope.Single().Url);
        Assert.Equal(1, result.Total);
        Assert.Equal("虚构材料.docx", Assert.Single(result.Items).FileTitle);

        using var noStatus = Json(200, page);
        await noStatus.Api.FetchWeChatIntakeRecordsAsync(0);
        Assert.Equal("http://x/api/v1/wechat-intake/records?limit=1", noStatus.Single().Url);
    }

    [Fact]
    public async Task FetchBots_GetsBotList()
    {
        using var scope = Json(200,
            "[{\"bot_id\":\"bot-1\",\"name\":\"示例 Bot\",\"agent_kind\":\"pi\",\"model\":\"kimi-2.6\"," +
            "\"scope_origin\":\"global\",\"approval_tier\":\"ask_risky\",\"skills\":[\"builtin:web-research\"],\"is_builtin\":true}]");
        var bots = await scope.Api.FetchBotsAsync();

        Assert.Equal("GET", scope.Single().Method);
        Assert.Equal("http://x/api/v1/agent/bots", scope.Single().Url);
        var bot = Assert.Single(bots);
        Assert.Equal("bot-1", bot.BotId);
        Assert.True(bot.IsBuiltin);
        Assert.Equal("builtin:web-research", Assert.Single(bot.Skills));
    }

    // MARK: - Control-frame receipts

    [Fact]
    public async Task SubmitUiActionResult_PostsSnakeCaseBody()
    {
        using var scope = Json(200, "{\"accepted\":true,\"success\":true,\"note\":\"\"}");
        await scope.Api.SubmitUiActionResultAsync("call-1", "aborted", "unsupported", "not-implemented-here", "/copilot");

        var request = scope.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/ui-action-results", request.Url);
        Assert.Equal(
            "{\"call_id\":\"call-1\",\"outcome\":\"aborted\",\"code\":\"unsupported\"," +
            "\"detail\":\"not-implemented-here\",\"observed_location\":\"/copilot\"}", request.Body);
    }

    [Fact]
    public async Task SubmitUiSnapshot_PostsStateAndBlockedActionObjects()
    {
        using var scope = Json(200, "{\"acceptance\":\"accepted\"}");
        var state = JsonSerializer.SerializeToElement(new Dictionary<string, object?> { ["panel"] = "home" });
        var privateState = JsonSerializer.SerializeToElement(new Dictionary<string, object?> { ["draft"] = "sample-draft" });
        await scope.Api.SubmitUiSnapshotAsync("req-1", state, "native", "page-state-undeclared",
            new[] { "copilot_open" },
            new[] { new UiBlockedAction { Name = "copilot_send", Reason = "no-materials-selected" } },
            privateState);

        var request = scope.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/ui-snapshots/req-1", request.Url);
        Assert.Contains("\"state\":{\"panel\":\"home\"}", request.Body);
        Assert.Contains("\"route\":\"native\"", request.Body);
        Assert.Contains("\"note\":\"page-state-undeclared\"", request.Body);
        Assert.Contains("\"available_actions\":[\"copilot_open\"]", request.Body);
        Assert.Contains("\"blocked_actions\":[{\"name\":\"copilot_send\",\"reason\":\"no-materials-selected\"}]", request.Body);
        Assert.Contains("\"private_state\":{\"draft\":\"sample-draft\"}", request.Body);
    }

    [Fact]
    public async Task SubmitDeviceToolResult_OwnershipRejectionIs200AcceptedFalse()
    {
        using var scope = Json(200, "{\"accepted\":false,\"success\":false,\"error\":\"call_id 未知或已过期\"}");
        var receipt = await scope.Api.SubmitDeviceToolResultAsync("demo-call-001", "local_folder_list_and_grep",
            "denied", null, -5);

        var request = scope.Single();
        Assert.Equal("POST", request.Method);
        Assert.Equal("http://x/api/v1/agent/device-tool-results/demo-call-001", request.Url);
        Assert.Contains("\"tool_name\":\"local_folder_list_and_grep\"", request.Body);
        Assert.Contains("\"status\":\"denied\"", request.Body);
        Assert.Contains("\"duration_ms\":0", request.Body);
        Assert.DoesNotContain("\"output\"", request.Body!);
        Assert.False(receipt.Accepted);
        Assert.False(receipt.Success);
        Assert.Equal("call_id 未知或已过期", receipt.Error);
    }

    // MARK: - Session list / create overloads

    [Fact]
    public async Task ListSessions_WithFilters_SendsCaseAndContractIds()
    {
        using var scope = Json(200, "[]");
        await scope.Api.ListSessionsAsync("chat", 42, 7);

        var request = scope.Single();
        Assert.Equal("GET", request.Method);
        Assert.Equal("http://x/api/v1/agent/sessions?limit=200&origin=chat&case_id=42&contract_id=7", request.Url);
    }

    [Fact]
    public async Task CreateSession_WithBotId_SendsBotId_BlankBotIdIsOmitted()
    {
        const string session = "{\"session_id\":\"s-bot\",\"title\":\"示例\",\"origin\":\"chat\",\"bot_id\":\"bot-1\"}";
        using var withBot = Json(200, session);
        var created = await withBot.Api.CreateSessionAsync("示例", null, SessionScope.Chat(), " bot-1 ");
        Assert.Equal("POST", withBot.Single().Method);
        Assert.Equal("http://x/api/v1/agent/sessions", withBot.Single().Url);
        Assert.Contains("\"bot_id\":\"bot-1\"", withBot.Single().Body);
        Assert.DoesNotContain("agent_kind", withBot.Single().Body!);
        Assert.Equal("bot-1", created.BotId);

        using var blank = Json(200, "{\"session_id\":\"s-plain\"}");
        await blank.Api.CreateSessionAsync("示例", null, SessionScope.Chat(), "  ");
        Assert.DoesNotContain("bot_id", blank.Single().Body!);

        using var scoped = Json(200, "{\"session_id\":\"s-case\"}");
        await scoped.Api.CreateSessionAsync("示例", "pi", new SessionScope { Kind = ScopeKind.Case, RefId = 42 });
        Assert.Contains("\"case_id\":42", scoped.Single().Body);
        Assert.Contains("\"agent_kind\":\"pi\"", scoped.Single().Body);
    }

    // MARK: - Error handling / model fields

    [Fact]
    public async Task HttpError_NeverEchoesResponseBody_OnNewEndpoints()
    {
        using var conflict = Json(409, "{\"message\":\"虚构冲突明细-机密\"}");
        var ex = await Assert.ThrowsAsync<FachuanException>(
            () => conflict.Api.ToggleSkillAsync("builtin:web-research", true));

        Assert.Equal(ErrorKind.Http, ex.Kind);
        Assert.Equal(409, ex.Status);
        Assert.DoesNotContain("机密", ex.Message);
        Assert.Null(ex.Body);
    }

    [Fact]
    public void BackendOption_DecodesCapabilitiesAndModelFreshness()
    {
        const string json = """
        [{"kind":"pi","label":"Pi","description":"d","available":true,"reason":"",
          "capabilities":{"streaming":true,"tool_calls":true,"approval":false,"compaction":true,
            "manual_compaction":true,"steer":false,"concurrent_in_session":false,"skill_delivery":"prompt"},
          "models":["kimi-2.6"],"default_model":"kimi-2.6","thinking_levels":["off"],
          "models_age_seconds":120,"models_stale":true},
         {"kind":"dsh","label":"DSH","description":"d","available":false,"reason":"未配置"}]
        """;

        var options = JsonSerializer.Deserialize<List<BackendOption>>(json, FachuanJson.Options)!;

        var pi = options[0];
        Assert.NotNull(pi.Capabilities);
        Assert.True(pi.Capabilities!.Streaming);
        Assert.False(pi.Capabilities.Steer);
        Assert.False(pi.Capabilities.Approval);
        Assert.True(pi.Capabilities.ManualCompaction);
        Assert.Equal("prompt", pi.Capabilities.SkillDelivery);
        Assert.Equal(120, pi.ModelsAgeSeconds);
        Assert.True(pi.ModelsStale);

        // A backend that omits capabilities/models_* must stay decodable (no null dereference).
        var dsh = options[1];
        Assert.Null(dsh.Capabilities);
        Assert.Null(dsh.ModelsAgeSeconds);
        Assert.Null(dsh.ModelsStale);
        Assert.Empty(dsh.Models);
    }

    [Fact]
    public void AttachmentReceipt_NullReferenceTrioMeansUpload()
    {
        const string upload = "{\"attachment_id\":\"att-1\",\"filename\":\"虚构.pdf\",\"size\":12,\"mime\":\"application/pdf\"}";
        const string folderRef =
            "{\"attachment_id\":\"att-2\",\"filename\":\"证据.pdf\",\"size\":0,\"mime\":\"\"," +
            "\"ref_owner_kind\":\"case\",\"ref_contract_id\":3,\"ref_subpath\":\"一审/证据.pdf\"}";

        var uploaded = JsonSerializer.Deserialize<AttachmentReceipt>(upload, FachuanJson.Options)!;
        Assert.Null(uploaded.RefOwnerKind);
        Assert.Null(uploaded.RefContractId);
        Assert.Null(uploaded.RefSubpath);
        Assert.False(uploaded.IsFolderReference);

        var referenced = JsonSerializer.Deserialize<AttachmentReceipt>(folderRef, FachuanJson.Options)!;
        Assert.True(referenced.IsFolderReference);
        Assert.Equal("case", referenced.RefOwnerKind);
        Assert.Equal("一审/证据.pdf", referenced.RefSubpath);
    }

    [Fact]
    public void AgentStreamEvent_ParsesControlFrameFields()
    {
        var uiAction = AgentStreamEvent.Parse(
            "{\"type\":\"ui_action\",\"call_id\":\"call-1\",\"action\":\"copilot_open\",\"route\":\"/copilot\"," +
            "\"sequence\":7,\"batch_id\":\"batch-1\",\"batch_index\":2}");
        Assert.Equal("ui_action", uiAction.EventType);
        Assert.Equal("/copilot", uiAction.Route);
        Assert.Equal(7, uiAction.Sequence);
        Assert.Equal("batch-1", uiAction.BatchId);
        Assert.Equal(2, uiAction.BatchIndex);

        var deviceCall = AgentStreamEvent.Parse(
            "{\"type\":\"device_tool_call\",\"call_id\":\"c-2\",\"tool_name\":\"local_vision_ocr_extract\"," +
            "\"tool_args\":{\"page\":1},\"requires_approval\":true}");
        Assert.True(deviceCall.RequiresApproval);
        Assert.Equal("local_vision_ocr_extract", deviceCall.ToolName);

        var unknown = AgentStreamEvent.Parse("{\"type\":\"unknown\",\"raw\":{\"vendor\":\"dsh\",\"kind\":\"x\"}}");
        Assert.NotNull(unknown.Raw);
        Assert.Equal("dsh", unknown.Raw!.Value.GetProperty("vendor").GetString());

        // Absent control fields stay null instead of defaulting to a misleading false/0.
        var delta = AgentStreamEvent.Parse("{\"type\":\"delta\",\"content\":\"文本\"}");
        Assert.Null(delta.Route);
        Assert.Null(delta.RequiresApproval);
        Assert.Null(delta.Position);
        Assert.Null(delta.Sequence);
        Assert.Null(delta.BatchIndex);
        Assert.Null(delta.Raw);
    }

    [Fact]
    public void MessageRole_SystemIsAppended_KeepingExistingValues()
    {
        Assert.Equal(0, (int)MessageRole.User);
        Assert.Equal(1, (int)MessageRole.Assistant);
        Assert.Equal(2, (int)MessageRole.Tool);
        Assert.Equal(3, (int)MessageRole.System);
    }
}
