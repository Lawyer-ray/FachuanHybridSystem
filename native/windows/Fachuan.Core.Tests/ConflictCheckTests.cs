using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Guards the W1d port of macOS <c>ConflictCheckModels.swift</c>: three-colour verdict mapping,
/// <c>/cc</c> slash-command parsing and the conflict-check wire / audit-trail models.
/// All fixtures are invented (示例甲公司 / 示例项目 / P-001); no real names or case numbers.
/// </summary>
public class ConflictCheckTests
{
    private static ConflictCheckHit SampleHit() => new()
    {
        ProjectName = "示例项目",
        ProjectNo = "P-001",
        CustomerName = "示例甲公司",
        Status = "在办中",
        StatusOpen = true,
        ManagerName = "示例律师",
        Relation = "",
        AppType = "诉讼",
        CardNo = "",
        Role = "案中他方",
        PartyType = "对方当事人",
        ManagerIsMe = false,
    };

    // MARK: - `/cc` 斜杠命令解析

    [Fact]
    public void Parse_EntityAfterPrefix_ReturnsCommandWithPrimaryEntity()
    {
        var single = ConflictCheckCommandParser.Parse("/cc 示例甲公司");
        Assert.Equal(ConflictCheckCommandStatus.Command, single.Status);
        Assert.True(single.IsCommand);
        Assert.Equal(new[] { "示例甲公司" }, single.Entities);
        Assert.Equal("示例甲公司", single.Command!.PrimaryEntity);

        var padded = ConflictCheckCommandParser.Parse("  /cc   示例甲科技有限公司  ");
        Assert.Equal(new[] { "示例甲科技有限公司" }, padded.Entities);

        var listed = ConflictCheckCommandParser.Parse("/cc 示例甲公司、示例乙公司，示例丙公司");
        Assert.Equal(new[] { "示例甲公司", "示例乙公司", "示例丙公司" }, listed.Entities);
    }

    [Fact]
    public void Parse_WhitespaceAndFullWidthSpace_SplitAndDedupeKeepingOrder()
    {
        var tabAndIdeographic = ConflictCheckCommandParser.Parse("/cc\t示例甲公司\u3000示例乙公司");
        Assert.Equal(new[] { "示例甲公司", "示例乙公司" }, tabAndIdeographic.Entities);

        var semicolons = ConflictCheckCommandParser.Parse("/cc 示例甲公司;示例乙公司；示例丙公司,示例丁公司");
        Assert.Equal(new[] { "示例甲公司", "示例乙公司", "示例丙公司", "示例丁公司" }, semicolons.Entities);

        // 重复主体去重保序
        var deduped = ConflictCheckCommandParser.Parse("/cc 示例甲公司 示例甲公司 示例乙公司");
        Assert.Equal(new[] { "示例甲公司", "示例乙公司" }, deduped.Entities);

        Assert.Empty(ConflictCheckCommandParser.EntityCandidates(" 、 ,，;； "));
        Assert.Equal(ConflictCheckCommandStatus.MissingEntity, ConflictCheckCommandParser.Parse("/cc").Status);
        Assert.Equal(ConflictCheckCommandStatus.MissingEntity, ConflictCheckCommandParser.Parse("/cc    ").Status);
        Assert.Equal(ConflictCheckCommandStatus.MissingEntity, ConflictCheckCommandParser.Parse("/cc 、, ,").Status);
        Assert.Empty(ConflictCheckCommandParser.Parse("/cc").Entities);
    }

    [Fact]
    public void Parse_RejectsNonCommandsAndMultilineInput()
    {
        foreach (var text in new[]
        {
            "示例甲公司",
            "cc 示例甲公司",
            "/c 示例甲公司",
            "/compact",
            "/ccc 示例甲公司",
            "/cc示例甲公司",
            // 只处理单行命令：换行后是正文，不能把整段话当实体
            "/cc 示例甲公司\n再帮我写一份起诉状",
            "/cc 示例甲公司\r\n再帮我写一份起诉状",
            "",
            "   ",
        })
        {
            var outcome = ConflictCheckCommandParser.Parse(text);
            Assert.Equal(ConflictCheckCommandStatus.NotCommand, outcome.Status);
            Assert.False(outcome.IsCommand);
            Assert.Null(outcome.Command);
        }
        Assert.Equal(ConflictCheckCommandStatus.NotCommand, ConflictCheckCommandParser.Parse(null).Status);
    }

    [Fact]
    public void Parse_EnforcesEntityLengthAndEntityCountLimits()
    {
        Assert.Equal(60, ConflictCheckCommandParser.MaxEntityLength);
        Assert.Equal(5, ConflictCheckCommandParser.MaxEntityCount);

        var atLimit = new string('案', ConflictCheckCommandParser.MaxEntityLength);
        var atLimitOutcome = ConflictCheckCommandParser.Parse("/cc " + atLimit);
        Assert.Equal(ConflictCheckCommandStatus.Command, atLimitOutcome.Status);
        Assert.Equal(new[] { atLimit }, atLimitOutcome.Entities);

        var overLimit = new string('案', ConflictCheckCommandParser.MaxEntityLength + 1);
        Assert.Equal(ConflictCheckCommandStatus.EntityTooLong, ConflictCheckCommandParser.Parse("/cc " + overLimit).Status);

        var five = Enumerable.Range(1, ConflictCheckCommandParser.MaxEntityCount).Select(i => $"示例{i}公司").ToArray();
        var fiveOutcome = ConflictCheckCommandParser.Parse("/cc " + string.Join(" ", five));
        Assert.Equal(ConflictCheckCommandStatus.Command, fiveOutcome.Status);
        Assert.Equal(five, fiveOutcome.Entities);

        var six = Enumerable.Range(1, ConflictCheckCommandParser.MaxEntityCount + 1).Select(i => $"示例{i}公司").ToArray();
        Assert.Equal(ConflictCheckCommandStatus.TooManyEntities, ConflictCheckCommandParser.Parse("/cc " + string.Join(" ", six)).Status);
    }

    // MARK: - 三色判定模型

    [Fact]
    public void Verdict_MapsBackendFiveLevelsToTrafficLight()
    {
        Assert.Equal(ConflictCheckVerdict.Red, ConflictCheckVerdicts.FromBackendVerdict("block"));
        Assert.Equal(ConflictCheckVerdict.Yellow, ConflictCheckVerdicts.FromBackendVerdict("review"));
        Assert.Equal(ConflictCheckVerdict.Yellow, ConflictCheckVerdicts.FromBackendVerdict("approve"));
        Assert.Equal(ConflictCheckVerdict.Green, ConflictCheckVerdicts.FromBackendVerdict("none"));
        Assert.Equal(ConflictCheckVerdict.Yellow, ConflictCheckVerdicts.FromBackendVerdict("unknown"));
        Assert.Equal(ConflictCheckVerdict.Yellow, ConflictCheckVerdicts.FromBackendVerdict(""));
        Assert.Equal(ConflictCheckVerdict.Yellow, ConflictCheckVerdicts.FromBackendVerdict(null));
        Assert.Equal(ConflictCheckVerdict.Red, ConflictCheckVerdicts.FromBackendVerdict(" BLOCK "));

        // 没查成（降级）绝不能亮绿灯
        Assert.Equal(ConflictCheckVerdict.Yellow, ConflictCheckVerdicts.FromBackendVerdict("none", degraded: true));
    }

    [Fact]
    public void Verdict_UnknownBackendValuesStayYellowNeverGreen()
    {
        foreach (var raw in new[] { "degraded", "error", "partial", "n/a", "黄灯", "\t\n" })
        {
            var verdict = ConflictCheckVerdicts.FromBackendVerdict(raw);
            Assert.Equal(ConflictCheckVerdict.Yellow, verdict);
            Assert.NotEqual(ConflictCheckVerdict.Green, verdict);
        }
    }

    [Fact]
    public void Verdict_WorstTakesStrictestAndCarriesCopy()
    {
        Assert.Equal(
            ConflictCheckVerdict.Red,
            ConflictCheckVerdicts.Worst(new[] { ConflictCheckVerdict.Green, ConflictCheckVerdict.Yellow, ConflictCheckVerdict.Red }));
        Assert.Equal(
            ConflictCheckVerdict.Yellow,
            ConflictCheckVerdicts.Worst(new[] { ConflictCheckVerdict.Green, ConflictCheckVerdict.Yellow }));
        Assert.Equal(ConflictCheckVerdict.Green, ConflictCheckVerdicts.Worst(new[] { ConflictCheckVerdict.Green }));
        Assert.Equal(ConflictCheckVerdict.Green, ConflictCheckVerdicts.Worst(Array.Empty<ConflictCheckVerdict>()));
        Assert.Equal(ConflictCheckVerdict.Green, ConflictCheckVerdicts.Worst(null));
        Assert.Equal(
            ConflictCheckVerdict.Red,
            ConflictCheckVerdicts.Worst(new[] { ConflictCheckVerdict.Red, ConflictCheckVerdict.Red, ConflictCheckVerdict.Yellow }));

        Assert.True(ConflictCheckVerdict.Red.SeverityRank() > ConflictCheckVerdict.Yellow.SeverityRank());
        Assert.True(ConflictCheckVerdict.Yellow.SeverityRank() > ConflictCheckVerdict.Green.SeverityRank());

        Assert.Equal("无记录", ConflictCheckVerdict.Green.Title());
        Assert.Equal("潜在关联需核查", ConflictCheckVerdict.Yellow.Title());
        Assert.Equal("直接利益冲突", ConflictCheckVerdict.Red.Title());
        Assert.Equal("绿灯", ConflictCheckVerdict.Green.ShortLabel());
        Assert.Equal("黄灯", ConflictCheckVerdict.Yellow.ShortLabel());
        Assert.Equal("红灯", ConflictCheckVerdict.Red.ShortLabel());

        foreach (var verdict in Enum.GetValues<ConflictCheckVerdict>())
        {
            Assert.NotEqual("", verdict.Title());
            Assert.NotEqual("", verdict.ShortLabel());
            Assert.NotEqual("", verdict.DefaultAdvice());
        }
    }

    // MARK: - 线缆模型

    [Fact]
    public void Result_DecodesBackendWirePayload()
    {
        const string wire = """
        {
          "verdict": "block",
          "advice": "命中的未结案件与本次立项构成直接冲突面",
          "hits": [{
            "role": "案中他方",
            "project_name": "示例项目",
            "project_no": "P-001",
            "customer_name": "示例甲公司",
            "status": "在办中",
            "status_open": true,
            "manager_name": "示例律师",
            "relation": "",
            "apptype": "诉讼",
            "card_no": "",
            "party_type": "对方当事人",
            "manager_is_me": false
          }],
          "degraded_reason": null
        }
        """;

        var decoded = JsonSerializer.Deserialize<ConflictCheckResult>(wire, FachuanJson.Options)!;
        Assert.Equal(ConflictCheckVerdict.Red, decoded.Verdict);
        Assert.Equal("block", decoded.BackendVerdict);
        Assert.False(decoded.IsDegraded);
        Assert.Single(decoded.Hits);
        // 后端没给 total：回落 hits.count
        Assert.Null(decoded.Total);
        Assert.Equal(1, decoded.TotalCount);
        Assert.Equal("示例项目", decoded.Hits[0].ProjectName);
        Assert.Equal("P-001", decoded.Hits[0].ProjectNo);
        Assert.Equal("示例甲公司", decoded.Hits[0].CustomerName);
        Assert.True(decoded.Hits[0].StatusOpen);
        Assert.Equal("诉讼", decoded.Hits[0].AppType);
        Assert.Equal("对方当事人", decoded.Hits[0].PartyType);
        Assert.Equal("P-001|示例项目|在办中|案中他方", decoded.Hits[0].Id);
        Assert.Equal("命中的未结案件与本次立项构成直接冲突面", decoded.DisplayAdvice);
    }

    [Fact]
    public void Result_UnknownOrDegradedIsYellowNeverGreen()
    {
        const string degradedWire = """
        {"verdict": "unknown", "advice": "", "total": 0, "hits": [], "degraded_reason": "OA 登录态失效"}
        """;
        var degraded = JsonSerializer.Deserialize<ConflictCheckResult>(degradedWire, FachuanJson.Options)!;
        Assert.Equal(ConflictCheckVerdict.Yellow, degraded.Verdict);
        Assert.True(degraded.IsDegraded);
        Assert.Equal(0, degraded.TotalCount);
        Assert.Equal(ConflictCheckVerdict.Yellow.DefaultAdvice(), degraded.DisplayAdvice);

        // 后端说 none，但调用方标了降级原因 —— 依旧不能亮绿灯
        var degradedNone = ConflictCheckResult.FromBackend("示例甲公司", "none", degradedReason: "OA 登录态失效");
        Assert.Equal(ConflictCheckVerdict.Yellow, degradedNone.Verdict);
        Assert.True(degradedNone.IsDegraded);
        Assert.NotEqual(ConflictCheckVerdict.Green, degradedNone.Verdict);

        // 空 verdict 与缺 degraded_reason 也算降级
        var emptyVerdict = ConflictCheckResult.FromBackend("示例甲公司", "");
        Assert.Equal(ConflictCheckVerdict.Yellow, emptyVerdict.Verdict);
        Assert.True(emptyVerdict.IsDegraded);
    }

    [Fact]
    public void Result_FromBackendNoneIsGreenAndRoundTrips()
    {
        var none = ConflictCheckResult.FromBackend("示例甲公司", "none");
        Assert.Equal(ConflictCheckVerdict.Green, none.Verdict);
        Assert.False(none.IsDegraded);
        Assert.Equal(0, none.TotalCount);
        Assert.Equal(ConflictCheckVerdict.Green.DefaultAdvice(), none.DisplayAdvice);

        var json = JsonSerializer.Serialize(none, FachuanJson.Options);
        var roundTripped = JsonSerializer.Deserialize<ConflictCheckResult>(json, FachuanJson.Options)!;
        Assert.Equal(ConflictCheckVerdict.Green, roundTripped.Verdict);
        Assert.Equal("示例甲公司", roundTripped.Entity);
        Assert.Equal("none", roundTripped.BackendVerdict);
        Assert.Equal(none.DisplayAdvice, roundTripped.DisplayAdvice);
        Assert.Equal(none.Verdict, roundTripped.Verdict);
        // 线缆字段用 snake_case
        Assert.Contains("\"verdict\":\"none\"", json);
    }

    [Fact]
    public void Result_HonoursBackendTotalWhenPresent()
    {
        var result = ConflictCheckResult.FromBackend(
            "示例甲公司",
            "review",
            hits: new[] { SampleHit() },
            total: 7);
        Assert.Equal(7, result.TotalCount);
        Assert.Single(result.Hits);
        Assert.Equal(ConflictCheckVerdict.Yellow, result.Verdict);
    }

    // MARK: - 留痕记录

    [Fact]
    public void Record_CarriesAuditTrailAndRoundTrips()
    {
        var checkedAt = DateTimeOffset.FromUnixTimeSeconds(1_780_000_000);
        var savedAt = DateTimeOffset.FromUnixTimeSeconds(1_780_000_100);
        var result = ConflictCheckResult.FromBackend(
            "示例甲公司",
            "review",
            hits: new[] { SampleHit() },
            checkedAt: checkedAt);
        var record = result.MakeRecord(operatorName: "示例律师", note: "已电话确认主体同一", savedAt: savedAt);

        Assert.Equal("示例甲公司", record.Entity);
        Assert.Equal(ConflictCheckVerdict.Yellow, record.Verdict);
        Assert.Equal("review", record.BackendVerdict);
        Assert.Equal(ConflictCheckVerdict.Yellow.DefaultAdvice(), record.Advice);
        Assert.Equal(1, record.HitCount);
        Assert.False(record.IsDegraded);
        Assert.Equal(checkedAt, record.CheckedAt);
        Assert.Equal(savedAt, record.SavedAt);
        Assert.Equal("示例律师", record.OperatorName);
        Assert.Equal("已电话确认主体同一", record.Note);
        Assert.False(string.IsNullOrEmpty(record.Id));

        Assert.Contains("示例甲公司", record.SummaryLine);
        Assert.Contains("黄灯", record.SummaryLine);
        Assert.Contains("命中 1 条", record.SummaryLine);
        Assert.DoesNotContain("降级", record.SummaryLine);

        var red = ConflictCheckResult.FromBackend("示例乙公司", "block").MakeRecord(operatorName: "示例律师");
        Assert.Contains("红灯", red.SummaryLine);

        var degraded = ConflictCheckResult.FromBackend(
            "示例丙公司",
            "unknown",
            degradedReason: "OA 登录态失效").MakeRecord(operatorName: "示例律师");
        Assert.Equal(ConflictCheckVerdict.Yellow, degraded.Verdict);
        Assert.Contains("降级", degraded.SummaryLine);

        var json = JsonSerializer.Serialize(record, FachuanJson.Options);
        // 留痕档里 verdict 写可读字符串，不是裸枚举数字
        Assert.Contains("\"verdict\":\"Yellow\"", json);
        Assert.Contains("\"backend_verdict\":\"review\"", json);
        Assert.Contains("\"hit_count\":1", json);
        var roundTripped = JsonSerializer.Deserialize<ConflictCheckRecord>(json, FachuanJson.Options)!;
        Assert.Equal(json, JsonSerializer.Serialize(roundTripped, FachuanJson.Options));
        Assert.Equal(record.Entity, roundTripped.Entity);
        Assert.Equal(record.Verdict, roundTripped.Verdict);
        Assert.Equal(record.Id, roundTripped.Id);
        Assert.Equal(record.CheckedAt, roundTripped.CheckedAt);
        Assert.Equal(record.SavedAt, roundTripped.SavedAt);
        Assert.Equal(record.Note, roundTripped.Note);
    }

    [Fact]
    public void Record_SummaryAndJson_DoNotLeakHitDetails()
    {
        var record = ConflictCheckResult.FromBackend(
            "示例甲公司",
            "block",
            hits: new[] { SampleHit() }).MakeRecord(operatorName: "示例经办人", note: "示例备注");

        var json = JsonSerializer.Serialize(record, FachuanJson.Options);
        // 留痕只记结论与命中条数：不得把命中案件名 / 案号 / 承办律师等明细带进摘要或留痕 JSON
        foreach (var secret in new[] { "示例项目", "P-001", "示例律师" })
        {
            Assert.DoesNotContain(secret, record.SummaryLine);
            Assert.DoesNotContain(secret, json);
        }
        Assert.DoesNotContain("在办中", json);
        Assert.DoesNotContain("对方当事人", json);
        Assert.Contains("命中 1 条", record.SummaryLine);
    }
}
