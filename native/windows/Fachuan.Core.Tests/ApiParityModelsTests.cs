using System.Net;
using System.Text;
using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Covers the wire models added for Mac parity (domain / skill / MCP + global approval mode) and
/// the three ApiClient verbs they need (PUT, payload-less DELETE, raw GET).
/// All payloads are fictional.
/// </summary>
public class ApiParityModelsTests
{
    // MARK: - ApiClient: PUT

    [Fact]
    public async Task PutAsync_ReplaysOnceAfter401_WithRefreshedToken()
    {
        var store = new FakeTokenStore();
        var puts = 0;
        string? secondAuth = null;
        var http = new FakeHttp((req, _) =>
        {
            puts++;
            if (puts == 2) secondAuth = req.Headers.Authorization?.ToString();
            return puts == 1
                ? FakeHttp.Json(401, "{}")
                : FakeHttp.Json(200, "{\"mode\":\"allow_all\",\"critical_protected\":true}");
        });
        using var api = new ApiClient("http://x/api/v1", store, new HttpClient(http));

        var receipt = await api.PutAsync<GlobalApprovalModeOut>("agent/approval/mode",
            new GlobalApprovalModeIn { Mode = GlobalApprovalModeValues.AllowAll });

        Assert.NotNull(receipt);
        Assert.Equal(GlobalApprovalMode.AllowAll, receipt!.ResolvedMode);
        Assert.Equal(2, puts);
        Assert.Equal(1, store.RefreshCalls);
        Assert.Equal("Bearer access-2", secondAuth);
        Assert.All(http.Requests, r => Assert.Equal("PUT", r.Method));
        Assert.Contains("\"mode\":\"allow_all\"", http.Requests[0].Body);
    }

    [Fact]
    public async Task PutAsync_Second401_ThrowsUnauthorized()
    {
        var store = new FakeTokenStore();
        var http = new FakeHttp((_, _) => FakeHttp.Json(401, "{}"));
        using var api = new ApiClient("http://x/api/v1", store, new HttpClient(http));

        var ex = await Assert.ThrowsAsync<FachuanException>(() =>
            api.PutAsync<GlobalApprovalModeOut>("agent/approval/mode", new GlobalApprovalModeIn { Mode = "ask" }));

        Assert.Equal(ErrorKind.Unauthorized, ex.Kind);
        Assert.Equal(2, http.Requests.Count);
        Assert.Equal(1, store.RefreshCalls);
    }

    [Fact]
    public async Task PutAsync_HttpError_NeverEchoesResponseBody()
    {
        var http = new FakeHttp((_, _) => FakeHttp.Json(409, "{\"message\":\"虚构冲突明细-机密\"}"));
        using var api = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(http));

        var ex = await Assert.ThrowsAsync<FachuanException>(() =>
            api.PutAsync<SkillDetailOut>("agent/skills/skill:00000000-0000-4000-8000-000000000001",
                new SkillUpdateRequest { Title = "t", Description = "d", Body = "b", Version = 1 }));

        Assert.Equal(ErrorKind.Http, ex.Kind);
        Assert.Equal(409, ex.Status);
        Assert.DoesNotContain("机密", ex.Message);
        Assert.Null(ex.Body);
    }

    // MARK: - ApiClient: payload-less DELETE

    [Fact]
    public async Task DeleteVoidAsync_Accepts204NoContent_AndEmpty200()
    {
        var noContent = new FakeHttp((_, _) => new HttpResponseMessage(HttpStatusCode.NoContent));
        using var api204 = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(noContent));
        await api204.DeleteVoidAsync("agent/skills/builtin:web-research");
        Assert.Equal("DELETE", Assert.Single(noContent.Requests).Method);

        var empty = new FakeHttp((_, _) => new HttpResponseMessage(HttpStatusCode.OK));
        using var api200 = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(empty));
        await api200.DeleteVoidAsync("agent/skills/builtin:web-research");
    }

    [Fact]
    public async Task DeleteVoidAsync_Accepts200WithJsonBody_AndReplaysOnceAfter401()
    {
        var store = new FakeTokenStore();
        var calls = 0;
        var http = new FakeHttp((_, _) =>
        {
            calls++;
            return calls == 1
                ? FakeHttp.Json(401, "{}")
                : FakeHttp.Json(200, "{\"deleted\":true}");
        });
        using var api = new ApiClient("http://x/api/v1", store, new HttpClient(http));

        await api.DeleteVoidAsync("agent/mcp-servers/ext-0001");

        Assert.Equal(2, calls);
        Assert.Equal(1, store.RefreshCalls);
    }

    [Fact]
    public async Task DeleteVoidAsync_Second401_ThrowsUnauthorized_AndHttpErrorThrowsHttp()
    {
        var store = new FakeTokenStore();
        var alwaysUnauthorized = new FakeHttp((_, _) => FakeHttp.Json(401, "{}"));
        using var api1 = new ApiClient("http://x/api/v1", store, new HttpClient(alwaysUnauthorized));
        var unauthorized = await Assert.ThrowsAsync<FachuanException>(
            () => api1.DeleteVoidAsync("agent/skills/builtin:web-research"));
        Assert.Equal(ErrorKind.Unauthorized, unauthorized.Kind);
        Assert.Equal(2, alwaysUnauthorized.Requests.Count);

        var forbidden = new FakeHttp((_, _) => FakeHttp.Json(403, "{\"message\":\"虚构无权限明细-机密\"}"));
        using var api2 = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(forbidden));
        var ex = await Assert.ThrowsAsync<FachuanException>(
            () => api2.DeleteVoidAsync("agent/skills/builtin:web-research"));
        Assert.Equal(ErrorKind.Http, ex.Kind);
        Assert.Equal(403, ex.Status);
        Assert.DoesNotContain("机密", ex.Message);
        Assert.Null(ex.Body);
    }

    // MARK: - ApiClient: raw GET

    [Fact]
    public async Task GetRawAsync_ReturnsBodyMimeLastModifiedAndStatus()
    {
        var payload = new byte[] { 0x25, 0x50, 0x44, 0x46, 0x2D, 0x31 }; // "%PDF-1" (fictional)
        var http = new FakeHttp((_, _) =>
        {
            var resp = new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(payload) };
            resp.Content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("application/pdf");
            resp.Content.Headers.TryAddWithoutValidation("Last-Modified", "Wed, 21 Oct 2026 07:28:00 GMT");
            return resp;
        });
        using var api = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(http));

        var raw = await api.GetRawAsync("contracts/7/folder-file",
            new Dictionary<string, string> { ["subpath"] = "一审/证据.pdf" });

        Assert.Equal(payload, raw.Body);
        Assert.Equal("application/pdf", raw.Mime);
        Assert.Equal("Wed, 21 Oct 2026 07:28:00 GMT", raw.LastModified);
        Assert.Equal(200, raw.Status);
        Assert.Contains("subpath=", Assert.Single(http.Requests).Url);
        Assert.Equal("GET", http.Requests[0].Method);
    }

    [Fact]
    public async Task GetRawAsync_DefaultsMimeWhenServerSendsNone()
    {
        var http = new FakeHttp((_, _) => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new ByteArrayContent(new byte[] { 1, 2, 3 }),
        });
        using var api = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(http));

        var raw = await api.GetRawAsync("agent/sessions/s-1/attachments/att-1/download");

        Assert.Equal("application/octet-stream", raw.Mime);
        Assert.Null(raw.LastModified);
    }

    [Fact]
    public async Task GetRawAsync_ReplaysOnceAfter401_AndRejectsOversizeBody()
    {
        var store = new FakeTokenStore();
        var calls = 0;
        var http = new FakeHttp((_, _) =>
        {
            calls++;
            return calls == 1
                ? FakeHttp.Json(401, "{}")
                : new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(new byte[] { 9, 9, 9 }) };
        });
        using var api = new ApiClient("http://x/api/v1", store, new HttpClient(http));
        Assert.Equal(new byte[] { 9, 9, 9 }, (await api.GetRawAsync("cases/3/folder-file")).Body);
        Assert.Equal(2, calls);
        Assert.Equal(1, store.RefreshCalls);

        var big = new FakeHttp((_, _) => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new ByteArrayContent(new byte[64]),
        });
        using var capped = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(big))
        {
            MaxRawResponseBytes = 16,
        };
        var ex = await Assert.ThrowsAsync<FachuanException>(() => capped.GetRawAsync("cases/3/folder-file"));
        Assert.Equal(ErrorKind.InvalidResponse, ex.Kind);
    }

    [Fact]
    public async Task GetRawAsync_Second401_ThrowsUnauthorized_AndHttpErrorKeepsBodyOut()
    {
        var store = new FakeTokenStore();
        var unauthorizedHttp = new FakeHttp((_, _) => FakeHttp.Json(401, "{}"));
        using var api1 = new ApiClient("http://x/api/v1", store, new HttpClient(unauthorizedHttp));
        var unauthorized = await Assert.ThrowsAsync<FachuanException>(() => api1.GetRawAsync("cases/3/folder-file"));
        Assert.Equal(ErrorKind.Unauthorized, unauthorized.Kind);
        Assert.Equal(2, unauthorizedHttp.Requests.Count);

        var notFound = new FakeHttp((_, _) => FakeHttp.Json(404, "{\"message\":\"虚构文件正文-机密\"}"));
        using var api2 = new ApiClient("http://x/api/v1", new FakeTokenStore(), new HttpClient(notFound));
        var ex = await Assert.ThrowsAsync<FachuanException>(() => api2.GetRawAsync("cases/3/folder-file"));
        Assert.Equal(ErrorKind.Http, ex.Kind);
        Assert.Equal(404, ex.Status);
        Assert.DoesNotContain("机密", ex.Message);
        Assert.Null(ex.Body);
    }

    // MARK: - MCP wire models

    [Fact]
    public void McpServerListOut_DeserializesSnakeCaseFields()
    {
        const string json = """
        {
          "builtin_servers": [
            {"id":"builtin:fachuan","name":"fachuan","title":"法穿内置","description":"d","transport":"streamable_http",
             "enabled":true,"lazy_load":true,"direct_tool_count":6,"approval_summary":"写操作需确认"}
          ],
          "external_servers": [
            {"id":"ext-0001","scope":"law_firm","name":"demo-mcp","runtime_key":"ext_demo-mcp","title":"演示 MCP",
             "description":"虚构说明","transport":"sse","url":"https://mcp.example.test/sse","auth_type":"header",
             "auth_header_name":"X-Api-Key","has_secret":true,"secret_hint":"sk-…1234",
             "extra_header_names":["X-Tenant","X-Trace"],"enabled":false,"server_enabled":true,"lazy_load":false,
             "approval_mode":"confirm_all","last_probe_status":"error","last_probe_error":"连接超时",
             "last_probed_at":null,"tool_count":2,
             "cached_tools":[{"name":"search_docs","description":"检索","read_only":true},{"name":"write_row","description":"","read_only":null}],
             "can_edit":true,"can_delete":false}
          ],
          "can_manage_firm":true
        }
        """;

        var list = JsonSerializer.Deserialize<McpServerListOut>(json, FachuanJson.Options)!;

        Assert.True(list.CanManageFirm);
        var builtin = Assert.Single(list.BuiltinServers);
        Assert.Equal("builtin:fachuan", builtin.Id);
        Assert.Equal("fachuan", builtin.Name);
        Assert.Equal(6, builtin.DirectToolCount);
        Assert.Equal("streamable_http", builtin.Transport);

        var external = Assert.Single(list.ExternalServers);
        Assert.Equal("ext-0001", external.Id);
        Assert.Equal("law_firm", external.Scope);
        Assert.Equal("ext_demo-mcp", external.RuntimeKey);
        Assert.Equal("header", external.AuthType);
        Assert.Equal("X-Api-Key", external.AuthHeaderName);
        Assert.True(external.HasSecret);
        Assert.Equal("sk-…1234", external.SecretHint);
        Assert.Equal(new[] { "X-Tenant", "X-Trace" }, external.ExtraHeaderNames);
        Assert.False(external.Enabled);
        Assert.True(external.ServerEnabled);
        Assert.False(external.LazyLoad);
        Assert.Equal("confirm_all", external.ApprovalMode);
        Assert.Equal("error", external.LastProbeStatus);
        Assert.Equal("连接超时", external.LastProbeError);
        Assert.Null(external.LastProbedAt);
        Assert.Equal(2, external.ToolCount);
        Assert.True(external.CachedTools[0].ReadOnly);
        Assert.Null(external.CachedTools[1].ReadOnly);
        Assert.True(external.CanEdit);
        Assert.False(external.CanDelete);
    }

    [Fact]
    public void McpServers_TolerNullyOrMissingFields()
    {
        var list = JsonSerializer.Deserialize<McpServerListOut>("{}", FachuanJson.Options)!;
        Assert.Empty(list.BuiltinServers);
        Assert.Empty(list.ExternalServers);
        Assert.False(list.CanManageFirm);

        // Only the fields the backend itself marks nullable are spelled out; everything else is
        // either defaulted or absent.
        const string sparse = """
        {"id":"ext-0002","scope":"lawyer","name":"demo","title":"演示","url":"https://mcp.example.test/http",
         "last_probed_at":null}
        """;
        var server = JsonSerializer.Deserialize<ExternalMcpServerOut>(sparse, FachuanJson.Options)!;
        Assert.Equal("ext-0002", server.Id);
        Assert.Equal("lawyer", server.Scope);
        Assert.Equal("", server.RuntimeKey);
        Assert.Equal("", server.AuthHeaderName);
        Assert.Equal("", server.SecretHint);
        Assert.Empty(server.ExtraHeaderNames);
        Assert.Empty(server.CachedTools);
        Assert.Null(server.LastProbedAt);
        Assert.False(server.CanEdit);

        // Explicit nulls never throw (the value simply stays null).
        const string nulled = """
        {"id":"ext-0003","auth_header_name":null,"secret_hint":null,"extra_header_names":null,"cached_tools":null}
        """;
        var nulledServer = JsonSerializer.Deserialize<ExternalMcpServerOut>(nulled, FachuanJson.Options)!;
        Assert.Equal("ext-0003", nulledServer.Id);
    }

    [Fact]
    public void McpServerRequests_SerializeSnakeCase_AndOmitNulls()
    {
        var create = new McpServerCreateIn
        {
            Scope = "lawyer",
            Name = "demo-mcp",
            Title = "demo mcp",
            Transport = "sse",
            Url = "https://mcp.example.test/sse",
            AuthType = "header",
            AuthHeaderName = "X-Api-Key",
            Secret = "fake-token-1234",
            ExtraHeaders = new Dictionary<string, string> { ["X-Tenant"] = "t-1" },
            LazyLoad = false,
            ApprovalMode = "confirm_all",
        };
        var createJson = JsonSerializer.Serialize(create, FachuanJson.Options);
        Assert.Contains("\"auth_type\":\"header\"", createJson);
        Assert.Contains("\"auth_header_name\":\"X-Api-Key\"", createJson);
        Assert.Contains("\"extra_headers\":{\"X-Tenant\":\"t-1\"}", createJson);
        Assert.Contains("\"lazy_load\":false", createJson);
        Assert.Contains("\"approval_mode\":\"confirm_all\"", createJson);
        Assert.Contains("\"secret\":\"fake-token-1234\"", createJson);

        // Omitted secret keeps the stored one; only clear_secret=true wipes it.
        var update = new McpServerUpdateIn { Description = "updated note", ClearSecret = true };
        var updateJson = JsonSerializer.Serialize(update, FachuanJson.Options);
        Assert.Contains("\"clear_secret\":true", updateJson);
        Assert.Contains("\"description\":\"updated note\"", updateJson);
        Assert.DoesNotContain("\"secret\"", updateJson);
        Assert.DoesNotContain("\"url\"", updateJson);

        var toggleJson = JsonSerializer.Serialize(new McpServerToggleIn { Enabled = false }, FachuanJson.Options);
        Assert.Equal("{\"enabled\":false}", toggleJson);
    }

    [Fact]
    public void McpServerProbeAndDeleteReceipts_Deserialize()
    {
        const string probeJson = """
        {"ok":false,"tool_count":0,"error":"连接被拒绝：Bearer ***","server":{"id":"ext-0001","scope":"lawyer","name":"demo",
         "runtime_key":"ext_demo","title":"演示","description":"","transport":"sse","url":"https://mcp.example.test/sse",
         "auth_type":"none","auth_header_name":"","has_secret":false,"secret_hint":"","extra_header_names":[],
         "enabled":true,"server_enabled":true,"lazy_load":true,"approval_mode":"confirm_writes","last_probe_status":"error",
         "last_probe_error":"连接被拒绝：Bearer ***","last_probed_at":null,"tool_count":0,"cached_tools":[],
         "can_edit":true,"can_delete":true}}
        """;
        var probe = JsonSerializer.Deserialize<McpServerProbeOut>(probeJson, FachuanJson.Options)!;
        Assert.False(probe.Ok);
        Assert.Equal("error", probe.Server!.LastProbeStatus);
        Assert.Equal("ext-0001", probe.Server.Id);

        var deleted = JsonSerializer.Deserialize<McpServerDeleteOut>("{\"deleted\":true}", FachuanJson.Options)!;
        Assert.True(deleted.Deleted);
    }

    // MARK: - Global approval mode

    [Fact]
    public void GlobalApprovalModeOut_UnknownModeFallsBackToAsk()
    {
        var known = JsonSerializer.Deserialize<GlobalApprovalModeOut>(
            "{\"mode\":\"allow_all\",\"critical_protected\":true}", FachuanJson.Options)!;
        Assert.Equal(GlobalApprovalMode.AllowAll, known.ResolvedMode);
        Assert.True(known.CriticalProtected);

        var unknown = JsonSerializer.Deserialize<GlobalApprovalModeOut>(
            "{\"mode\":\"never_heard_of_it\"}", FachuanJson.Options)!;
        Assert.Equal(GlobalApprovalMode.Ask, unknown.ResolvedMode);
        Assert.True(unknown.CriticalProtected);

        var missing = JsonSerializer.Deserialize<GlobalApprovalModeOut>("{}", FachuanJson.Options)!;
        Assert.Equal(GlobalApprovalMode.Ask, missing.ResolvedMode);

        Assert.Equal("allow_all", GlobalApprovalModeValues.ToWire(GlobalApprovalMode.AllowAll));
        Assert.Equal("ask", GlobalApprovalModeValues.ToWire(GlobalApprovalMode.Ask));
        Assert.Equal("{\"mode\":\"ask\"}", JsonSerializer.Serialize(
            new GlobalApprovalModeIn { Mode = GlobalApprovalModeValues.ToWire(GlobalApprovalMode.Ask) },
            FachuanJson.Options));
    }

    // MARK: - Slug helper

    [Theory]
    [InlineData("Feishu Docs!!", "feishu-docs")]
    [InlineData("  demo_mcp_1  ", "demo_mcp_1")]
    [InlineData("A--B", "a-b")]
    [InlineData("ext_Demo", "ext_demo")]
    [InlineData("合同助手", "")]
    [InlineData("   ", "")]
    [InlineData("---", "")]
    [InlineData("demo-mcp-", "demo-mcp")]
    public void McpServerSlugSanitize_NormalizesToBackendSlug(string raw, string expected)
    {
        Assert.Equal(expected, McpServerSlug.Sanitize(raw));
    }

    [Fact]
    public void McpServerSlugSanitize_CapsAt48AndDropsTrailingDash()
    {
        var raw = new string('a', 47) + "-tail";
        var slug = McpServerSlug.Sanitize(raw);
        Assert.Equal(47, slug.Length);
        Assert.DoesNotContain("-", slug);

        var exact = new string('b', 48);
        Assert.Equal(exact, McpServerSlug.Sanitize(exact));

        var longer = new string('c', 60);
        Assert.Equal(new string('c', 48), McpServerSlug.Sanitize(longer));
    }

    // MARK: - Skill wire models

    [Fact]
    public void SkillListOut_DeserializesShadowedFieldsThatMacLacked()
    {
        const string json = """
        {"skills":[
          {"key":"skill:00000000-0000-4000-8000-000000000001","name":"contract-review","title":"合同审查",
           "description":"虚构说明","scope":"lawyer","scope_weight":30,"source":"user","enabled":true,"editable":true,
           "version":3,"status":"active","review_status":"approved","review_note":"","published_version":3,
           "has_unpublished_changes":false,
           "shadowed":[{"key":"builtin:contract-review","scope":"builtin","title":"内置合同审查"}],
           "effective":true,"shadowed_by":null,
           "can_edit":true,"can_submit":false,"can_review":false,"can_archive":true,"can_restore":false,"can_promote":true}
        ]}
        """;

        var list = JsonSerializer.Deserialize<SkillListOut>(json, FachuanJson.Options)!;
        var skill = Assert.Single(list.Skills);
        Assert.Equal("skill:00000000-0000-4000-8000-000000000001", skill.Key);
        Assert.Equal(30, skill.ScopeWeight);
        Assert.Equal(3, skill.PublishedVersion);
        Assert.True(skill.Effective);
        Assert.Null(skill.ShadowedBy);
        var shadowed = Assert.Single(skill.Shadowed);
        Assert.Equal("builtin:contract-review", shadowed.Key);
        Assert.Equal("builtin", shadowed.Scope);
        Assert.Equal("内置合同审查", shadowed.Title);
        Assert.True(skill.CanPromote);
    }

    [Fact]
    public void SkillDetailOut_DecodesCreateReceipt_WithoutEffectiveField()
    {
        // POST /agent/skills answers SkillDetailOut: it carries `body` and no `effective`.
        const string createReceipt = """
        {"key":"skill:00000000-0000-4000-8000-000000000002","name":"fictional-skill","title":"虚构技能",
         "description":"虚构说明","scope":"lawyer","scope_weight":30,"source":"user","enabled":true,"editable":true,
         "version":1,"status":"draft","review_status":"none","review_note":"","published_version":0,
         "has_unpublished_changes":true,"shadowed":[],"body":"# 虚构技能\n正文",
         "can_edit":true,"can_submit":true,"can_review":false,"can_archive":false,"can_restore":false,"can_promote":false}
        """;
        var detail = JsonSerializer.Deserialize<SkillDetailOut>(createReceipt, FachuanJson.Options)!;
        Assert.Equal("虚构技能", detail.Title);
        Assert.Contains("正文", detail.Body);
        Assert.True(detail.CanSubmit);

        // The two outlets stay separate types: `effective`/`shadowed_by` are list-only, `body` is
        // detail-only. Collapsing them is exactly the bug that broke the macOS createSkill decode.
        Assert.Null(typeof(SkillDetailOut).GetProperty("Effective"));
        Assert.Null(typeof(SkillDetailOut).GetProperty("ShadowedBy"));
        Assert.Null(typeof(SkillOut).GetProperty("Body"));
        Assert.NotNull(typeof(SkillOut).GetProperty("Effective"));
    }

    [Fact]
    public void SkillToggleAndQuotaAndContent_Deserialize()
    {
        var toggle = JsonSerializer.Deserialize<SkillToggleReceipt>(
            "{\"key\":\"builtin:web-research\",\"enabled\":false}", FachuanJson.Options)!;
        Assert.Equal("builtin:web-research", toggle.Key);
        Assert.False(toggle.Enabled);

        const string quotaJson = """
        {"max_skills":110,"used":3,"by_scope":{"lawyer":2,"team":1,"law_firm":0},
         "max_by_scope":{"lawyer":20,"team":30,"law_firm":60},"can_create_firm":true,
         "promotable_scopes":["team","law_firm"]}
        """;
        var quota = JsonSerializer.Deserialize<SkillQuotaOut>(quotaJson, FachuanJson.Options)!;
        Assert.Equal(110, quota.MaxSkills);
        Assert.Equal(2, quota.ByScope.Lawyer);
        Assert.Equal(60, quota.MaxByScope.LawFirm);
        Assert.True(quota.CanCreateFirm);
        Assert.Equal(new[] { "team", "law_firm" }, quota.PromotableScopes);

        const string contentJson = """
        {"key":"builtin:web-research","name":"web-research","title":"检索","scope":"builtin","version":2,
         "content":"# 检索","start":0,"total_bytes":16000,"truncated":false,"next_start":null}
        """;
        var content = JsonSerializer.Deserialize<SkillContentOut>(contentJson, FachuanJson.Options)!;
        Assert.Equal(16000, content.TotalBytes);
        Assert.False(content.Truncated);
        Assert.Null(content.NextStart);
    }

    [Fact]
    public void SkillValidateAndTrialReceipts_Deserialize()
    {
        const string validateJson = """
        {"ok":false,"errors":[{"field":"title","message":"标题不能为空"}],"preview":"渲染预览",
         "safety":[{"code":"PII_PHONE","level":"hard","field":"body","message":"疑似手机号","excerpt":"138****"}]}
        """;
        var validate = JsonSerializer.Deserialize<SkillValidateOut>(validateJson, FachuanJson.Options)!;
        Assert.False(validate.Ok);
        Assert.Equal("title", Assert.Single(validate.Errors).Field);
        var finding = Assert.Single(validate.Safety);
        Assert.Equal("hard", finding.Level);
        Assert.Equal("PII_PHONE", finding.Code);

        const string trialJson = """
        {"ok":false,"text":"","backend":"pi","mode":"inline","model":null,"duration_ms":1200,
         "skill_key":"skill:00000000-0000-4000-8000-000000000001","skill_name":"fictional-skill",
         "skill_scope":"lawyer","skill_version":1,"injected":"渲染正文","tool_calls":["search_docs"],
         "tool_errors":[{"tool":"search_docs","message":"虚构错误"}],"trial_id":"trial-1","error":"后端不可用"}
        """;
        var trial = JsonSerializer.Deserialize<SkillTrialOut>(trialJson, FachuanJson.Options)!;
        Assert.False(trial.Ok);
        Assert.Null(trial.Model);
        Assert.Equal(1200, trial.DurationMs);
        Assert.Equal("fictional-skill", trial.SkillName);
        Assert.Equal("search_docs", Assert.Single(trial.ToolCalls));
        Assert.Equal("虚构错误", Assert.Single(trial.ToolErrors).Message);

        var diff = JsonSerializer.Deserialize<SkillDiffOut>(
            "{\"v1\":1,\"v2\":2,\"hunks\":[{\"op\":\"ins\",\"lines\":[\"+一行\"]}]}", FachuanJson.Options)!;
        Assert.Equal(1, diff.V1);
        Assert.Equal("ins", Assert.Single(diff.Hunks).Op);
    }

    [Fact]
    public void SkillRequests_SerializeSnakeCase_IncludingTeamId()
    {
        var create = new SkillCreateRequest
        {
            Name = "fictional-skill",
            Title = "虚构技能",
            Description = "虚构说明",
            Body = "# 虚构技能",
            Scope = "team",
            TeamId = 42,
        };
        var json = JsonSerializer.Serialize(create, FachuanJson.Options);
        Assert.Contains("\"team_id\":42", json);
        Assert.Contains("\"scope\":\"team\"", json);
        Assert.Contains("\"name\":\"fictional-skill\"", json);

        var withoutTeam = JsonSerializer.Serialize(new SkillCreateRequest { Title = "t", Description = "d", Body = "b" },
            FachuanJson.Options);
        Assert.DoesNotContain("team_id", withoutTeam);
        Assert.Contains("\"scope\":\"lawyer\"", withoutTeam);

        var update = JsonSerializer.Serialize(new SkillUpdateRequest { Title = "t", Description = "d", Body = "b", Version = 3 },
            FachuanJson.Options);
        Assert.Contains("\"version\":3", update);

        var submit = JsonSerializer.Serialize(new SkillSubmitRequest { TargetScope = "law_firm", AcknowledgedFirmWide = true },
            FachuanJson.Options);
        Assert.Contains("\"target_scope\":\"law_firm\"", submit);
        Assert.Contains("\"acknowledged_firm_wide\":true", submit);

        var review = JsonSerializer.Serialize(new SkillReviewRequest { Decision = "reject", Note = "需补充依据" },
            FachuanJson.Options);
        Assert.Contains("\"decision\":\"reject\"", review);
    }

    // MARK: - Domain wire models

    [Fact]
    public void UsageSummary_DeserializesSnakeCaseRatesAndIntegerDuration()
    {
        const string json = """
        {"runs":12,"ok_runs":10,"error_runs":1,"cancelled_runs":1,"input_tokens":1000,"output_tokens":250,
         "total_tokens":1300,"cache_read_tokens":400,"cache_write_tokens":50,"cache_hit_rate":0.42,
         "tool_calls":7,"avg_duration_ms":1830,"error_rate":0.083,"month_tokens":9000,
         "budget_tokens":50000,"budget_warn":false}
        """;
        var usage = JsonSerializer.Deserialize<UsageSummary>(json, FachuanJson.Options)!;
        Assert.Equal(12, usage.Runs);
        Assert.Equal(1, usage.CancelledRuns);
        Assert.Equal(1300, usage.TotalTokens);
        Assert.Equal(400, usage.CacheReadTokens);
        Assert.Equal(0.42, usage.CacheHitRate, 6);
        Assert.Equal(1830, usage.AvgDurationMs);
        Assert.Equal(0.083, usage.ErrorRate, 6);
        Assert.Equal(9000, usage.MonthTokens);
        Assert.Equal(50000, usage.BudgetTokens);
        Assert.False(usage.BudgetWarn);

        // Missing fields keep their zero defaults instead of throwing.
        Assert.Equal(0, JsonSerializer.Deserialize<UsageSummary>("{}", FachuanJson.Options)!.TotalTokens);
    }

    [Fact]
    public void BackgroundAndTaskReceipts_Deserialize()
    {
        const string backgroundJson = """
        {"session_id":"s-1","items":[
          {"kind":"turn","id":"t-1","label":"续跑上一轮","status":"running","agent":"pi","started_at":"2026-12-28T10:00:00Z"},
          {"kind":"subtask","id":"st-1","label":"子任务","status":"queued","agent":"","started_at":""}],
         "running":2}
        """;
        var background = JsonSerializer.Deserialize<BackgroundOut>(backgroundJson, FachuanJson.Options)!;
        Assert.Equal("s-1", background.SessionId);
        Assert.Equal(2, background.Running);
        Assert.Equal("turn", background.Items[0].Kind);
        Assert.Equal("2026-12-28T10:00:00Z", background.Items[0].StartedAt);
        Assert.Equal("", background.Items[1].Agent);

        var task = JsonSerializer.Deserialize<AgentTaskReceipt>(
            "{\"session_id\":\"s-2\",\"task_id\":\"task-1\",\"task_state\":\"queued\",\"title\":\"虚构任务\"}",
            FachuanJson.Options)!;
        Assert.Equal("task-1", task.TaskId);
        Assert.Equal("queued", task.TaskState);
        Assert.Equal("虚构任务", task.Title);

        var cancelled = JsonSerializer.Deserialize<TaskCancelReceipt>(
            "{\"success\":false,\"task_state\":\"succeeded\",\"message\":\"任务已结束\"}", FachuanJson.Options)!;
        Assert.False(cancelled.Success);
        Assert.Equal("succeeded", cancelled.TaskState);
    }

    [Fact]
    public void SteerClearQueueToolCancel_Deserialize()
    {
        var steer = JsonSerializer.Deserialize<SteerReceipt>(
            "{\"success\":false,\"disposition\":\"queue_full\"}", FachuanJson.Options)!;
        Assert.False(steer.Success);
        Assert.Equal("queue_full", steer.Disposition);

        var clear = JsonSerializer.Deserialize<ClearQueueReceipt>(
            "{\"success\":true,\"messages\":[\"第一条排队消息\",\"第二条排队消息\"]}", FachuanJson.Options)!;
        Assert.Equal(2, clear.Messages.Count);

        var cancel = JsonSerializer.Deserialize<ToolCancelReceipt>(
            "{\"ok\":false,\"reason\":\"工具已执行完毕\",\"tool_call_id\":\"call-abc\"}", FachuanJson.Options)!;
        Assert.False(cancel.Ok);
        Assert.Equal("工具已执行完毕", cancel.Reason);
        Assert.Equal("call-abc", cancel.ToolCallId);
    }

    [Fact]
    public void FolderEntriesAndRefReceipt_Deserialize()
    {
        const string entriesJson = """
        {"browsable":true,"message":null,"path_display":"/虚构合同/一审","subpath":"一审",
         "parent_subpath":"","folders":[{"name":"证据","subpath":"一审/证据","file_count":3}],
         "files":[{"name":"起诉状.pdf","subpath":"一审/起诉状.pdf","size":2048,"modified_at":"2026-12-20T08:00:00Z"}]}
        """;
        var entries = JsonSerializer.Deserialize<FolderEntries>(entriesJson, FachuanJson.Options)!;
        Assert.True(entries.Browsable);
        Assert.Null(entries.Message);
        Assert.Equal("/虚构合同/一审", entries.PathDisplay);
        Assert.Equal("一审", entries.Subpath);
        Assert.Equal("", entries.ParentSubpath);
        Assert.Equal(3, Assert.Single(entries.Folders).FileCount);
        Assert.Equal(2048, Assert.Single(entries.Files).Size);

        // Non-browsable binding is a normal 200 payload, not an error.
        var unbrowsable = JsonSerializer.Deserialize<FolderEntries>(
            "{\"browsable\":false,\"message\":\"该会话没有绑定文件夹\"}", FachuanJson.Options)!;
        Assert.False(unbrowsable.Browsable);
        Assert.Equal("该会话没有绑定文件夹", unbrowsable.Message);
        Assert.Empty(unbrowsable.Folders);

        const string refJson = """
        {"attachment_id":"att-1","filename":"起诉状.pdf","size":2048,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":88,"ref_subpath":"一审/起诉状.pdf"}
        """;
        var reference = JsonSerializer.Deserialize<FolderRefReceipt>(refJson, FachuanJson.Options)!;
        Assert.Equal("contract", reference.RefOwnerKind);
        Assert.Equal(88, reference.RefContractId);
        Assert.Equal("一审/起诉状.pdf", reference.RefSubpath);

        // Upload-style receipt: the reference trio is absent, not empty strings.
        var uploaded = JsonSerializer.Deserialize<FolderRefReceipt>(
            "{\"attachment_id\":\"att-2\",\"filename\":\"a.pdf\",\"size\":3,\"mime\":\"application/pdf\"}",
            FachuanJson.Options)!;
        Assert.Null(uploaded.RefOwnerKind);
        Assert.Null(uploaded.RefContractId);
        Assert.Null(uploaded.RefSubpath);
    }

    [Fact]
    public void DownloadedFolderFile_FromRaw_MarksDangerousInlineFormats()
    {
        var html = DownloadedFolderFile.FromRaw(
            new RawResponse(Encoding.UTF8.GetBytes("<html></html>"), "text/html", "Wed, 21 Oct 2026 07:28:00 GMT", 200),
            "说明.html");
        Assert.True(html.IsDangerousInline);
        Assert.Equal("application/octet-stream", html.Mime);
        Assert.Equal("Wed, 21 Oct 2026 07:28:00 GMT", html.LastModified);

        var svg = DownloadedFolderFile.FromRaw(
            new RawResponse(Encoding.UTF8.GetBytes("<svg/>"), "image/svg+xml", null, 200), "图标");
        Assert.True(svg.IsDangerousInline);
        Assert.Equal("application/octet-stream", svg.Mime);

        var pdf = DownloadedFolderFile.FromRaw(
            new RawResponse(new byte[] { 0x25, 0x50, 0x44, 0x46 }, "application/pdf", null, 200), "一审/起诉状.pdf");
        Assert.False(pdf.IsDangerousInline);
        Assert.Equal("application/pdf", pdf.Mime);
        Assert.Equal("一审/起诉状.pdf", pdf.Filename);
    }

    [Fact]
    public void GlobalSearchResult_DeserializesEveryBucket()
    {
        const string json = """
        {"clients":[{"id":1,"title":"虚构公司","subtitle":"委托人","side":"","case_type":"","contract_id":null,"contract_name":""}],
         "cases":[{"id":2,"title":"虚构案件","subtitle":"","side":"ours","case_type":"civil","contract_id":null,"contract_name":""}],
         "contracts":[{"id":3,"title":"虚构合同","subtitle":"","side":"opposing","case_type":"","contract_id":3,"contract_name":"虚构合同"}],
         "inbox":[],"court_sms":[],"contacts":[]}
        """;
        var result = JsonSerializer.Deserialize<GlobalSearchResult>(json, FachuanJson.Options)!;
        Assert.Equal("虚构公司", Assert.Single(result.Clients).Title);
        Assert.Equal("ours", Assert.Single(result.Cases).Side);
        Assert.Equal("civil", result.Cases[0].CaseType);
        Assert.Equal(3, Assert.Single(result.Contracts).ContractId);
        Assert.Empty(result.Inbox);
        Assert.Empty(result.CourtSms);
        Assert.Empty(result.Contacts);

        // A degraded category comes back empty, never as a failure.
        var degraded = JsonSerializer.Deserialize<GlobalSearchResult>("{\"cases\":null}", FachuanJson.Options)!;
        Assert.Null(degraded.Cases);
        Assert.Empty(degraded.Clients);
    }

    [Fact]
    public void WeChatIntakeRecordsPage_AndBots_Deserialize()
    {
        const string pageJson = """
        {"total":1,"items":[{"id":9,"message_key":"mk-1","username":"wxid_fictional","local_id":1001,
         "file_title":"起诉状.pdf","file_path":"C:/虚构/起诉状.pdf","file_ext":"pdf","message_timestamp":1767000000,
         "status":"filed","client_id":5,"client_name":"虚构公司","contract_id":88,"contract_name":"虚构合同",
         "contract_log_id":null,"review_task_id":null,"folder_subpath":"一审","error_message":"","created_at":"2026-12-28T09:00:00Z"}]}
        """;
        var page = JsonSerializer.Deserialize<WeChatIntakeRecordsPage>(pageJson, FachuanJson.Options)!;
        Assert.Equal(1, page.Total);
        var record = Assert.Single(page.Items);
        Assert.Equal("mk-1", record.MessageKey);
        Assert.Equal(5, record.ClientId);
        Assert.Null(record.ContractLogId);
        Assert.Equal("一审", record.FolderSubpath);

        const string botJson = """
        {"bot_id":"bot-1","name":"虚构助手","agent_kind":"pi","model":"kimi-2.6","scope_origin":"contract",
         "scope_ref_id":88,"scope_title":"虚构合同","approval_tier":"ask_risky","skills":["builtin:web-research"],
         "instructions":"虚构指令","is_builtin":false,"owner_id":5,"created_at":"2026-12-01T00:00:00Z",
         "updated_at":"2026-12-20T00:00:00Z"}
        """;
        var bot = JsonSerializer.Deserialize<AgentBotSummary>(botJson, FachuanJson.Options)!;
        Assert.Equal("bot-1", bot.BotId);
        Assert.Equal("contract", bot.ScopeOrigin);
        Assert.Equal(88, bot.ScopeRefId);
        Assert.Equal("ask_risky", bot.ApprovalTier);
        Assert.Equal("builtin:web-research", Assert.Single(bot.Skills));
        Assert.Equal(5, bot.OwnerId);
        Assert.False(bot.IsBuiltin);

        // Missing optional fields stay null/empty rather than throwing.
        var minimalBot = JsonSerializer.Deserialize<AgentBotSummary>("{\"bot_id\":\"bot-2\",\"name\":\"极简\"}",
            FachuanJson.Options)!;
        Assert.Null(minimalBot.ScopeRefId);
        Assert.Null(minimalBot.OwnerId);
        Assert.Empty(minimalBot.Skills);
    }

    // MARK: - Test double

    /// <summary>Token store that hands back a new access token on every refresh and counts calls.</summary>
    private sealed class FakeTokenStore : ITokenStore
    {
        private string _access = "access-1";

        public int RefreshCalls { get; private set; }

        public Task<string?> AccessTokenAsync(CancellationToken ct = default) => Task.FromResult<string?>(_access);

        public Task<TokenPair> RefreshTokensAsync(CancellationToken ct = default)
        {
            RefreshCalls++;
            _access = "access-2";
            return Task.FromResult(new TokenPair { Access = _access, Refresh = "refresh-2" });
        }
    }
}
