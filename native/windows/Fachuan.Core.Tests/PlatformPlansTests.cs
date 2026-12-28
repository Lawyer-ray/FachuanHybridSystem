using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// 平台纯模型（W2d）：Nudge 熔断器 + <c>fachuan://</c> 深链解析 + 捕获保护 / 剪贴板 / 置顶状态。
/// 夹具全部虚构（示例甲公司 / 示例乙公司），不含真实人名、手机号或案号；隐私相关用例均带反向「不泄露」断言。
/// </summary>
public class PlatformPlansTests
{
    // 虚构 UUID（非真实会话凭据）
    private const string SessionA = "3f2c1d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f";

    private static ProactiveNudge Nudge(
        string key,
        NudgeCategory? category = null,
        NudgeSeverity? severity = null,
        string title = "示例甲公司开庭提醒",
        string body = "示例甲公司与示例乙公司合同纠纷开庭安排临近。",
        string actionLabel = "查看提醒",
        long? caseId = 42,
        string createdAt = "2026-12-30T09:00:00+08:00") => new()
    {
        NudgeDedupeKey = key,
        Category = category ?? NudgeCategory.ReminderDue,
        Severity = severity ?? NudgeSeverity.Medium,
        Title = title,
        Body = body,
        ActionLabel = actionLabel,
        CaseId = caseId,
        CreatedAt = createdAt,
    };

    // MARK: - Nudge 熔断器

    [Fact]
    public void FirstNudgePresentsByDefault()
    {
        var breaker = new NudgeCircuitBreaker();
        var first = Nudge("reminder_due:1");
        Assert.True(breaker.ShouldPresent(first));
        Assert.Empty(breaker.TombstonedKeys);
        Assert.Empty(breaker.MutedCategories);
        Assert.Equal(0, breaker.ConsecutiveIgnores(NudgeCategory.ReminderDue));
    }

    [Fact]
    public void IgnoredDedupeKeyIsPermanentlyTombstoned()
    {
        var breaker = new NudgeCircuitBreaker();
        var item = Nudge("reminder_due:1");

        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(item));
        Assert.False(NudgeIgnoreOutcome.Tombstoned.ShouldShowMuteHint());
        Assert.Null(NudgeIgnoreOutcome.Tombstoned.MuteHintText());
        Assert.False(breaker.ShouldPresent(item));

        // 同 key 重复忽略幂等，不重复累计。
        var repeat = breaker.Ignore(item);
        Assert.Equal(NudgeIgnoreOutcome.Recorded, repeat);
        Assert.Equal(1, breaker.ConsecutiveIgnores(NudgeCategory.ReminderDue));
        Assert.False(breaker.ShouldPresent(item));

        // 墓碑按 dedupeKey 永久阻断，即使换了类别。
        var otherCategory = Nudge("reminder_due:1", category: NudgeCategory.FilingCorrection);
        Assert.False(breaker.ShouldPresent(otherCategory));
    }

    [Fact]
    public void ThirdConsecutiveIgnoreMutesCategoryWithHint()
    {
        var breaker = new NudgeCircuitBreaker();
        var category = NudgeCategory.ReminderConflict;

        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(Nudge("conflict:1", category)));
        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(Nudge("conflict:2", category)));
        Assert.Empty(breaker.MutedCategories);
        Assert.Equal(2, breaker.ConsecutiveIgnores(category));

        var third = breaker.Ignore(Nudge("conflict:3", category));
        Assert.Equal(NudgeIgnoreOutcome.MutedCategory, third);
        Assert.True(third.ShouldShowMuteHint());
        Assert.Equal("已为您自动静音此类提醒（可在设置恢复）", third.MuteHintText());
        Assert.Equal(NudgeCircuitBreaker.MuteHintText, third.MuteHintText());
        Assert.Contains(category.RawValue, breaker.MutedCategories);
        Assert.Equal(0, breaker.ConsecutiveIgnores(category));

        // 已静音类别的新 Nudge 不再展示；再忽略只记幂等结果、不弹静音提示。
        var next = Nudge("conflict:4", category);
        Assert.False(breaker.ShouldPresent(next));
        var mutedIgnore = breaker.Ignore(next);
        Assert.Equal(NudgeIgnoreOutcome.Recorded, mutedIgnore);
        Assert.False(mutedIgnore.ShouldShowMuteHint());
        Assert.Null(mutedIgnore.MuteHintText());
        Assert.False(breaker.ShouldPresent(next));
    }

    [Fact]
    public void AcceptResetsConsecutiveIgnoreCount()
    {
        var breaker = new NudgeCircuitBreaker();
        var category = NudgeCategory.ReminderDue;

        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(Nudge("due:1", category)));
        Assert.Equal(1, breaker.ConsecutiveIgnores(category));

        breaker.Accept(Nudge("due:accept", category));
        Assert.Equal(0, breaker.ConsecutiveIgnores(category));

        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(Nudge("due:2", category)));
        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(Nudge("due:3", category)));
        Assert.Equal(2, breaker.ConsecutiveIgnores(category));
        Assert.Empty(breaker.MutedCategories);

        var fourth = Nudge("due:4", category);
        Assert.True(breaker.ShouldPresent(fourth));
        Assert.Equal(NudgeIgnoreOutcome.MutedCategory, breaker.Ignore(fourth));
    }

    [Fact]
    public void RestoreClearsMuteAndCountButKeepsTombstones()
    {
        var breaker = new NudgeCircuitBreaker();
        var category = NudgeCategory.FilingCorrection;
        var ignored = Enumerable.Range(1, 3).Select(i => Nudge($"filing:{i}", category)).ToList();
        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(ignored[0]));
        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(ignored[1]));
        Assert.Equal(NudgeIgnoreOutcome.MutedCategory, breaker.Ignore(ignored[2]));
        Assert.Contains(category.RawValue, breaker.MutedCategories);

        breaker.Restore(category);
        Assert.Empty(breaker.MutedCategories);
        Assert.Equal(0, breaker.ConsecutiveIgnores(category));

        Assert.True(breaker.ShouldPresent(Nudge("filing:4", category)));
        Assert.False(breaker.ShouldPresent(ignored[0]));

        Assert.Equal(NudgeIgnoreOutcome.Tombstoned, breaker.Ignore(Nudge("filing:5", category)));
        Assert.Empty(breaker.MutedCategories);
    }

    [Fact]
    public void UnknownCategoryIsPreservedRawForTombstoneAndMute()
    {
        var unknown = new NudgeCategory(" future_rule ");
        Assert.Equal("future_rule", unknown.RawValue);
        Assert.False(unknown.IsKnown);
        Assert.Equal("future_rule", unknown.Title);
        Assert.Equal(4, NudgeCategory.Known.Count);
        Assert.Equal(
            new[] { "filing_correction", "reminder_conflict", "reminder_due", "repeated_action" },
            NudgeCategory.Known.Select(c => c.RawValue).ToArray());

        var breaker = new NudgeCircuitBreaker();
        for (var i = 1; i <= 3; i++)
        {
            breaker.Ignore(Nudge($"future:{i}", unknown));
        }
        Assert.Contains("future_rule", breaker.MutedCategories);
        Assert.False(breaker.ShouldPresent(Nudge("future:9", unknown)));

        // 未知严重度收敛为 low（不夸大成高优提醒）；空类别标题回落中性文案。
        Assert.Equal(NudgeSeverity.Low, new NudgeSeverity("urgent"));
        Assert.Equal(NudgeSeverity.High, new NudgeSeverity(" HIGH "));
        Assert.Equal(3, NudgeSeverity.High.Rank);
        Assert.Equal("低", new NudgeSeverity("urgent").Title);
        Assert.Equal("其他提醒", new NudgeCategory("   ").Title);
    }

    [Fact]
    public void PrivacyShieldNeverPresentsNudge()
    {
        var item = Nudge("privacy:1");

        var shielded = new NudgeCircuitBreaker { IsPrivacyShielded = true };
        Assert.False(shielded.ShouldPresent(item));

        var breaker = new NudgeCircuitBreaker();
        Assert.True(breaker.ShouldPresent(item));
        breaker.IsPrivacyShielded = true;
        Assert.False(breaker.ShouldPresent(item));
        breaker.IsPrivacyShielded = false;
        Assert.True(breaker.ShouldPresent(item));

        // 隐私锁期间不得把 Nudge 正文 / 案号写进可落盘状态（不泄露）。
        var stateJson = shielded.ToJson();
        Assert.DoesNotContain("示例甲公司", stateJson);
        Assert.DoesNotContain("合同纠纷", stateJson);
        Assert.DoesNotContain("42", stateJson);
        Assert.Contains("\"tombstoned_keys\"", stateJson);
    }

    [Fact]
    public void StateJsonRoundTripPreservesBreakerButNotPrivacyShield()
    {
        var breaker = new NudgeCircuitBreaker { IsPrivacyShielded = true };
        breaker.Ignore(Nudge("tomb:1", NudgeCategory.ReminderDue));
        for (var i = 1; i <= 3; i++)
        {
            breaker.Ignore(Nudge($"mute:{i}", NudgeCategory.ReminderConflict));
        }
        breaker.Ignore(Nudge("tomb:2", NudgeCategory.RepeatedAction));

        var json = breaker.ToJson();
        Assert.Contains("reminder_due", json);
        Assert.Contains("tomb:1", json);
        Assert.Contains("\"muted_categories\"", json);
        Assert.Contains("\"consecutive_ignore_counts\"", json);

        var decoded = NudgeCircuitBreaker.FromJson(json);
        Assert.False(decoded.IsPrivacyShielded);
        Assert.Equal(breaker.TombstonedKeys.OrderBy(k => k), decoded.TombstonedKeys.OrderBy(k => k));
        Assert.Equal(
            breaker.MutedCategories.OrderBy(k => k, StringComparer.Ordinal),
            decoded.MutedCategories.OrderBy(k => k, StringComparer.Ordinal));
        Assert.Equal(1, decoded.ConsecutiveIgnores(NudgeCategory.ReminderDue));
        Assert.Equal(1, decoded.ConsecutiveIgnores(NudgeCategory.RepeatedAction));
        Assert.Equal(0, decoded.ConsecutiveIgnores(NudgeCategory.ReminderConflict));
        Assert.False(decoded.ShouldPresent(Nudge("tomb:1", NudgeCategory.ReminderDue)));
        Assert.False(decoded.ShouldPresent(Nudge("new:1", NudgeCategory.ReminderConflict)));
        Assert.True(decoded.ShouldPresent(Nudge("new:1", NudgeCategory.ReminderDue)));

        // 空状态 / 损坏 JSON / 脏存档一律退回可信默认，不抛异常。
        var empty = NudgeCircuitBreaker.FromJson("{}");
        Assert.Empty(empty.TombstonedKeys);
        Assert.Empty(empty.MutedCategories);
        Assert.True(empty.ShouldPresent(Nudge("fresh:1")));
        Assert.Empty(NudgeCircuitBreaker.FromJson("").TombstonedKeys);
        Assert.Empty(NudgeCircuitBreaker.FromJson("not-json").TombstonedKeys);
        Assert.Empty(NudgeCircuitBreaker.FromJson(null).TombstonedKeys);

        var dirty = NudgeCircuitBreaker.FromJson(
            "{\"tombstoned_keys\":[\"\",\"  \",\"ok:1\"],\"muted_categories\":[null],\"consecutive_ignore_counts\":{\"\":5,\"reminder_due\":-3}}");
        Assert.Equal(new[] { "ok:1" }, dirty.TombstonedKeys.ToArray());
        Assert.Empty(dirty.MutedCategories);
        Assert.Equal(0, dirty.ConsecutiveIgnores(NudgeCategory.ReminderDue));
    }

    [Fact]
    public void StorageKeyIsAccountScopedAndCallerSupplied()
    {
        Assert.Equal("fachuan.nudgeBreaker.v1.account-a", NudgeCircuitBreaker.StorageKey("account-a"));
        Assert.Equal("fachuan.nudgeBreaker.v1.account-b", NudgeCircuitBreaker.StorageKey("  account-b  "));
        Assert.Equal("fachuan.nudgeBreaker.v1.anonymous", NudgeCircuitBreaker.StorageKey(null));
        Assert.Equal("fachuan.nudgeBreaker.v1.anonymous", NudgeCircuitBreaker.StorageKey("   "));
        Assert.StartsWith(NudgeCircuitBreaker.StorageKeyPrefix, NudgeCircuitBreaker.StorageKey("account-a"));
        // 账号隔离靠调用方传入的 key 命名空间，状态 JSON 本身不含账号标识（不泄露）。
        Assert.DoesNotContain("account-a", new NudgeCircuitBreaker().ToJson());
        Assert.NotEqual(NudgeCircuitBreaker.StorageKey("account-a"), NudgeCircuitBreaker.StorageKey("account-b"));
    }

    [Fact]
    public void ProactiveNudgeDecodesNudgeOutSnakeCaseJson()
    {
        const string json = """
        {"nudge_dedupe_key":"reminder_conflict:2026-12-30","category":"reminder_conflict","severity":"high","title":"12月30日有 2 场开庭时间撞期","body":"当日安排：09:00 示例甲公司开庭；10:30 示例乙公司开庭。","action_label":"查看日程","case_id":42,"created_at":"2026-12-30T09:00:00+08:00"}
        """;
        var wire = JsonSerializer.Deserialize<ProactiveNudge>(json, FachuanJson.Options);
        Assert.NotNull(wire);
        var parsed = wire!;
        Assert.Equal("reminder_conflict:2026-12-30", parsed.NudgeDedupeKey);
        Assert.Equal(NudgeCategory.ReminderConflict, parsed.Category);
        Assert.True(parsed.Category.IsKnown);
        Assert.Equal(NudgeSeverity.High, parsed.Severity);
        Assert.Equal("查看日程", parsed.ActionLabel);
        Assert.Equal(42L, parsed.CaseId);
        Assert.Equal("2026-12-30T09:00:00+08:00", parsed.CreatedAt);
        Assert.Equal("reminder_conflict:2026-12-30", parsed.Id);

        // 未知 category 原样保留；未知 severity 收敛 low。
        var unknown = JsonSerializer.Deserialize<ProactiveNudge>(
            """{"nudge_dedupe_key":"k-unknown","category":"future_rule","severity":"urgent","title":"新规则","body":"示例正文","action_label":"查看"}""",
            FachuanJson.Options);
        Assert.NotNull(unknown);
        Assert.Equal("future_rule", unknown!.Category.RawValue);
        Assert.False(unknown.Category.IsKnown);
        Assert.Equal(NudgeSeverity.Low, unknown.Severity);
        Assert.Null(unknown.CaseId);
        Assert.Equal("", unknown.CreatedAt);

        // 编码回去仍是后端 snake_case，且不含 camelCase 键。
        var encoded = JsonSerializer.Serialize(parsed, FachuanJson.Options);
        Assert.Contains("\"nudge_dedupe_key\"", encoded);
        Assert.Contains("\"action_label\"", encoded);
        Assert.DoesNotContain("\"nudgeDedupeKey\"", encoded);
        Assert.DoesNotContain("\"actionLabel\"", encoded);
        Assert.Equal(parsed, JsonSerializer.Deserialize<ProactiveNudge>(encoded, FachuanJson.Options));
    }

    // MARK: - fachuan:// 深链

    [Fact]
    public void ParsesKnownRoutesAndNormalizesHostCase()
    {
        Assert.Equal(DeepLinkKind.TaskCenter, DeepLinkParser.Parse("fachuan://task-center").Target?.Kind);
        Assert.Equal(DeepLinkKind.TaskCenter, DeepLinkParser.Parse("fachuan://tasks").Target?.Kind);
        Assert.Equal(DeepLinkKind.TaskCenter, DeepLinkParser.Parse("fachuan://TASK-CENTER").Target?.Kind);
        Assert.Equal(DeepLinkKind.TaskCenter, DeepLinkParser.Parse("  fachuan://Task-Center  ").Target?.Kind);

        var session = DeepLinkParser.Parse($"fachuan://session/{SessionA}");
        Assert.Equal(DeepLinkKind.Session, session.Target?.Kind);
        Assert.Equal(SessionA, session.Target?.SessionId);

        var caseTarget = DeepLinkParser.Parse("fachuan://case/2");
        Assert.Equal(DeepLinkKind.CaseDetail, caseTarget.Target?.Kind);
        Assert.Equal(2L, caseTarget.Target?.RefId);

        var contractTarget = DeepLinkParser.Parse("fachuan://contract/7");
        Assert.Equal(DeepLinkKind.ContractDetail, contractTarget.Target?.Kind);
        Assert.Equal(7L, contractTarget.Target?.RefId);

        var web = DeepLinkParser.Parse("fachuan://web/cases/2");
        Assert.Equal(DeepLinkKind.Web, web.Target?.Kind);
        Assert.Equal("/cases/2", web.Target?.WebPath);
        Assert.Equal("/", DeepLinkParser.Parse("fachuan://web").Target?.WebPath);
        Assert.Equal("/", DeepLinkParser.Parse("fachuan://web/").Target?.WebPath);

        Assert.Equal(DeepLinkKind.WechatIntake, DeepLinkParser.Parse("fachuan://wechat-intake").Target?.Kind);
        Assert.Equal(DeepLinkKind.NewChat, DeepLinkParser.Parse("fachuan://new-chat").Target?.Kind);
        Assert.Equal(DeepLinkKind.NewChat, DeepLinkParser.Parse("fachuan://new-chat?q=").Target?.Kind);
        Assert.All(
            new[] { "cases", "projects", "clients", "settings", "bot", "material-prep", "inbox", "assistant", "demo" },
            root => Assert.Equal(DeepLinkKind.Web, DeepLinkParser.Parse($"fachuan://web/{root}").Target?.Kind));
        Assert.True(DeepLinkParser.TryParse("fachuan://tasks", out var target, out var rejection));
        Assert.Equal(DeepLinkKind.TaskCenter, target?.Kind);
        Assert.Equal(DeepLinkRejection.None, rejection);
    }

    [Fact]
    public void RejectsMaliciousAndMalformedDeepLinks()
    {
        var rejected = new (string Raw, DeepLinkRejection Reason)[]
        {
            ("", DeepLinkRejection.Empty),
            ("   ", DeepLinkRejection.Empty),
            ("fachuan://web/..%2F..%2Fadmin", DeepLinkRejection.EncodedSeparator),
            ("fachuan://web/%2e%2e/%2e%2e/admin", DeepLinkRejection.EncodedSeparator),
            ("fachuan://web/..%2f..%2fadmin", DeepLinkRejection.EncodedSeparator),
            ("fachuan://web/a%5Cb", DeepLinkRejection.EncodedSeparator),
            ("fachuan://session/..%2F", DeepLinkRejection.EncodedSeparator),
            ("fachuan://web/cases/2%3Fa=1", DeepLinkRejection.InvalidSegment),
            ("fachuan://web/cases/2%23frag", DeepLinkRejection.InvalidSegment),
            ("fachuan://web/cases/..", DeepLinkRejection.InvalidSegment),
            ("fachuan://web/cases/.", DeepLinkRejection.InvalidSegment),
            ("fachuan://web/cases/a%FFb", DeepLinkRejection.InvalidPercentEncoding),
            ("fachuan://web/cases/a%2", DeepLinkRejection.InvalidPercentEncoding),
            ("fachuan://web/evil/1", DeepLinkRejection.UnknownWebRoot),
            ("fachuan://web/TASK-CENTER", DeepLinkRejection.UnknownWebRoot),
            ("fachuan://web/CASES/2", DeepLinkRejection.UnknownWebRoot),
            ("fachuan://web/cases/2?x=1", DeepLinkRejection.QueryNotAllowed),
            ("fachuan://web/" + new string('a', 300), DeepLinkRejection.PathTooLong),
            ("fachuan://web/cases/2#frag", DeepLinkRejection.FragmentNotAllowed),
            ("fachuan://case/0", DeepLinkRejection.InvalidNumericId),
            ("fachuan://case/-1", DeepLinkRejection.InvalidNumericId),
            ("fachuan://case/2%2Fextra", DeepLinkRejection.EncodedSeparator),
            ("fachuan://case/99999999999999999999999", DeepLinkRejection.InvalidNumericId),
            ("fachuan://case/2/extra", DeepLinkRejection.UnexpectedPath),
            ("fachuan://session/a/b", DeepLinkRejection.UnexpectedPath),
            ("fachuan://session/sess-01", DeepLinkRejection.InvalidSessionId),
            ("fachuan://session/3f2c1d4e%2F5a6b", DeepLinkRejection.EncodedSeparator),
            ("fachuan://task-center/extra", DeepLinkRejection.UnexpectedPath),
            ("fachuan://share-intake/batch-01", DeepLinkRejection.UnknownHost),
            ("fachuan://unknown/1", DeepLinkRejection.UnknownHost),
            ("fachuan:///session/" + SessionA, DeepLinkRejection.InvalidHost),
            ("fachuan://user@session/" + SessionA, DeepLinkRejection.InvalidHost),
            ("fachuan://session:443/" + SessionA, DeepLinkRejection.InvalidHost),
            ("https://example.test/cases/2", DeepLinkRejection.WrongScheme),
            ("file:///tmp/sample.pdf", DeepLinkRejection.WrongScheme),
            ("fachuan://session/" + SessionA + "\u0007", DeepLinkRejection.ControlCharacter),
            ("fachuan://web/\u0000cases", DeepLinkRejection.ControlCharacter),
            ("fachuan://web/" + string.Join('/', Enumerable.Repeat("cases", 9)), DeepLinkRejection.TooManyComponents),
        };

        foreach (var (raw, reason) in rejected)
        {
            var result = DeepLinkParser.Parse(raw);
            Assert.False(result.IsAccepted, $"应当拒绝：{raw}");
            Assert.Null(result.Target);
            Assert.Equal(reason, result.Rejection);
            Assert.False(DeepLinkParser.TryParse(raw, out var target, out var rejection), raw);
            Assert.Null(target);
            Assert.Equal(reason, rejection);
        }
    }

    [Fact]
    public void SessionIdMustBeStrictUuid()
    {
        // 与 LaunchArguments 同口径：仅规范 UUID / 32 位 hex 通过。
        Assert.True(LaunchArguments.IsValidSessionId(SessionA));
        Assert.True(DeepLinkParser.Parse($"fachuan://session/{SessionA}").IsAccepted);
        Assert.True(DeepLinkParser.Parse("fachuan://session/9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d").IsAccepted);
        Assert.Equal(DeepLinkRejection.InvalidSessionId, DeepLinkParser.Parse("fachuan://session/sess-01").Rejection);
        Assert.Equal(DeepLinkRejection.InvalidSessionId, DeepLinkParser.Parse("fachuan://session/....").Rejection);
        Assert.Equal(DeepLinkRejection.InvalidSegment, DeepLinkParser.Parse("fachuan://session/../../etc/passwd").Rejection);
    }

    [Fact]
    public void NewChatPrefillIsBoundedAndNeverAutoSent()
    {
        var prefill = DeepLinkParser.Parse("fachuan://new-chat?q=%E7%A4%BA%E4%BE%8B%E7%94%B2%E5%85%AC%E5%8F%B8%E5%90%88%E5%90%8C%E7%BA%A0%E7%BA%B7");
        Assert.Equal(DeepLinkKind.NewChatPrefill, prefill.Target?.Kind);
        Assert.Equal("示例甲公司合同纠纷", prefill.Target?.Prefill);
        Assert.Null(prefill.Target?.SessionId);
        Assert.Null(prefill.Target?.WebPath);

        var raw = DeepLinkParser.Parse("fachuan://new-chat?q=示例乙公司还款争议");
        Assert.Equal("示例乙公司还款争议", raw.Target?.Prefill);

        // `?q=` 空串等同普通 new-chat；`?q`（缺等号）与非 q 参数拒绝。
        Assert.Equal(DeepLinkKind.NewChat, DeepLinkParser.Parse("fachuan://new-chat?q=").Target?.Kind);
        Assert.Equal(DeepLinkRejection.QueryNotAllowed, DeepLinkParser.Parse("fachuan://new-chat?q").Rejection);
        Assert.Equal(DeepLinkRejection.QueryNotAllowed, DeepLinkParser.Parse("fachuan://new-chat?message=hi").Rejection);
        Assert.Equal(DeepLinkRejection.QueryNotAllowed, DeepLinkParser.Parse("fachuan://new-chat?q=a&q=b").Rejection);
        Assert.Equal(DeepLinkRejection.QueryNotAllowed, DeepLinkParser.Parse("fachuan://new-chat?q=a&x=1").Rejection);
        Assert.Equal(DeepLinkRejection.QueryNotAllowed, DeepLinkParser.Parse("fachuan://task-center?q=a").Rejection);
        Assert.Equal(DeepLinkRejection.InvalidPercentEncoding, DeepLinkParser.Parse("fachuan://new-chat?q=%ZZ").Rejection);

        // q 长度上限 14000（UTF-16 码元）：恰好 14000 通过，14001 整条拒绝（不静默截断）。
        var atLimit = new string('a', DeepLinkParser.MaxPrefillLength);
        Assert.Equal(atLimit, DeepLinkParser.Parse("fachuan://new-chat?q=" + atLimit).Target?.Prefill);
        var overLimit = DeepLinkParser.Parse("fachuan://new-chat?q=" + new string('a', DeepLinkParser.MaxPrefillLength + 1));
        Assert.False(overLimit.IsAccepted);
        Assert.Equal(DeepLinkRejection.PrefillTooLong, overLimit.Rejection);
        // 编码态 query 硬上限：远小于解码前挡住的输入直接 QueryTooLong。
        Assert.Equal(
            DeepLinkRejection.QueryTooLong,
            DeepLinkParser.Parse("fachuan://new-chat?q=" + new string('a', DeepLinkParser.MaxEncodedQueryLength + 1)).Rejection);
    }

    // MARK: - 捕获保护 / 通知抑制

    [Fact]
    public void StealthConditionsMatrixDrivesVisibilityRestoreAndBanners()
    {
        var enabled = new CaptureProtectionConditions(IsEnabled: true);
        Assert.True(CaptureProtectionPlan.IsActive(enabled));
        Assert.Equal(CaptureWindowVisibility.Hidden, CaptureProtectionPlan.WindowVisibility(enabled));
        Assert.False(CaptureProtectionPlan.RequiresRestore(enabled));
        Assert.Equal(CaptureBannerPolicy.Suppress, CaptureProtectionPlan.BannerPolicy(enabled));
        Assert.True(CaptureProtectionPlan.ShouldSuppressOwnNotification(enabled));

        var disabled = new CaptureProtectionConditions(IsEnabled: false);
        Assert.False(CaptureProtectionPlan.IsActive(disabled));
        Assert.Equal(CaptureWindowVisibility.Visible, CaptureProtectionPlan.WindowVisibility(disabled));
        Assert.True(CaptureProtectionPlan.RequiresRestore(disabled));
        Assert.Equal(CaptureBannerPolicy.Allow, CaptureProtectionPlan.BannerPolicy(disabled));
        Assert.False(CaptureProtectionPlan.ShouldSuppressOwnNotification(disabled));

        // 隐私锁：窗口必须还原（不留隐身窗），但横幅继续抑制，避免锁屏态通知正文泄露。
        var shielded = new CaptureProtectionConditions(IsEnabled: true, IsPrivacyShielded: true);
        Assert.False(CaptureProtectionPlan.IsActive(shielded));
        Assert.Equal(CaptureWindowVisibility.Visible, CaptureProtectionPlan.WindowVisibility(shielded));
        Assert.True(CaptureProtectionPlan.RequiresRestore(shielded));
        Assert.Equal(CaptureBannerPolicy.Suppress, CaptureProtectionPlan.BannerPolicy(shielded));

        // 退登：隐身态不带进登录页，横幅仍抑制。
        var signedOut = new CaptureProtectionConditions(IsEnabled: true, IsSignedOut: true);
        Assert.False(CaptureProtectionPlan.IsActive(signedOut));
        Assert.True(CaptureProtectionPlan.RequiresRestore(signedOut));
        Assert.Equal(CaptureBannerPolicy.Suppress, CaptureProtectionPlan.BannerPolicy(signedOut));

        // 退出 / 关机：还原且恢复横幅（退出路径绝不留隐身窗口）。
        var terminating = new CaptureProtectionConditions(IsEnabled: true, IsTerminating: true);
        Assert.False(CaptureProtectionPlan.IsActive(terminating));
        Assert.Equal(CaptureWindowVisibility.Visible, CaptureProtectionPlan.WindowVisibility(terminating));
        Assert.True(CaptureProtectionPlan.RequiresRestore(terminating));
        Assert.Equal(CaptureBannerPolicy.Allow, CaptureProtectionPlan.BannerPolicy(terminating));
        Assert.False(CaptureProtectionPlan.ShouldSuppressOwnNotification(terminating));

        // default(CaptureProtectionConditions) 必须是「全部关闭」的安全默认。
        Assert.False(CaptureProtectionPlan.IsActive(default));
        Assert.Equal(CaptureBannerPolicy.Allow, CaptureProtectionPlan.BannerPolicy(default));
        Assert.Equal(0x0u, CaptureProtectionPlan.DisplayAffinityNone);
        Assert.Equal(0x11u, CaptureProtectionPlan.DisplayAffinityExcludeFromCapture);
    }

    [Fact]
    public void PrivacyShieldSuppressesNudgeMenuAndStealthTogether()
    {
        var conditions = new CaptureProtectionConditions(IsEnabled: true, IsPrivacyShielded: true);
        var nudge = Nudge("privacy:menu:1");
        var breaker = new NudgeCircuitBreaker { IsPrivacyShielded = conditions.IsPrivacyShielded };

        // 三处门禁必须同源：Nudge 不展示、托盘菜单不列最近项、窗口不留隐身态。
        Assert.False(breaker.ShouldPresent(nudge));
        var dock = DockMenuVisibility.Resolve(conditions.IsPrivacyShielded, isLoggedIn: true);
        Assert.False(dock.ShowsSummary);
        Assert.Equal(0, dock.MaxRecentItems);
        Assert.Equal(CaptureWindowVisibility.Visible, CaptureProtectionPlan.WindowVisibility(conditions));
        Assert.True(CaptureProtectionPlan.RequiresRestore(conditions));

        // 右键菜单在隐私锁下全空（复用 Wave1 的规划器，确保同一门禁口径）。
        var capabilities = new ContextMenuCapabilities { IsLoggedIn = true, IsPrivacyShielded = conditions.IsPrivacyShielded };
        Assert.Empty(ContextMenuPlanner.UserBubble(hasText: true, hasAttachments: true, hasRefs: true, hasQuote: true, capabilities));

        // 解锁态三者恢复，证明上面的 false 来自门禁而不是恒定空实现。
        var unlocked = new NudgeCircuitBreaker { IsPrivacyShielded = false };
        Assert.True(unlocked.ShouldPresent(nudge));
        var unlockedDock = DockMenuVisibility.Resolve(isPrivacyShielded: false, isLoggedIn: true);
        Assert.True(unlockedDock.ShowsSummary);
        Assert.Equal(3, unlockedDock.MaxRecentItems);
    }

    // MARK: - 高敏剪贴板 60s 自动清空

    [Fact]
    public void ClipboardWritePlanMatrixAndAutoClearOnUnchangedSequence()
    {
        // 敏感度 × 免记入历史开关矩阵。
        Assert.False(new ClipboardWritePlan(ClipboardSensitivity.Standard, RespectHistoryOptOut: false).WritesConcealedMarkers);
        Assert.True(new ClipboardWritePlan(ClipboardSensitivity.Standard).WritesConcealedMarkers);
        Assert.True(new ClipboardWritePlan(ClipboardSensitivity.Sensitive, RespectHistoryOptOut: false).WritesConcealedMarkers);
        Assert.False(new ClipboardWritePlan(ClipboardSensitivity.Standard).SchedulesAutoClear);
        Assert.False(new ClipboardWritePlan(ClipboardSensitivity.Sensitive).SchedulesAutoClear);
        Assert.True(new ClipboardWritePlan(ClipboardSensitivity.HighlySensitive).SchedulesAutoClear);

        var plan = new ClipboardAutoClearPlan(sequenceNumber: 7001);
        Assert.Equal(60, plan.LifetimeSeconds);
        Assert.Equal(60, ClipboardAutoClearPlan.DefaultLifetimeSeconds);
        Assert.Equal(7001, plan.SequenceNumber);

        // 未到 60 秒：即使序列号未变也不清空。
        Assert.False(plan.IsExpired(TimeSpan.FromSeconds(59)));
        Assert.False(plan.ShouldClear(7001, TimeSpan.FromSeconds(59)));
        // 到 60 秒且序列号未变 → 清空。
        Assert.True(plan.IsExpired(TimeSpan.FromSeconds(60)));
        Assert.True(plan.ShouldClear(7001, TimeSpan.FromSeconds(60)));
        Assert.True(plan.ShouldClear(7001, TimeSpan.FromSeconds(61)));
        // 到点但用户已复制别的内容（序列号变化）→ 绝不误清。
        Assert.False(plan.IsSequenceUnchanged(7002));
        Assert.False(plan.ShouldClear(7002, TimeSpan.FromSeconds(60)));
        Assert.False(plan.ShouldClear(0, TimeSpan.FromSeconds(120)));

        // 自定义存活时长；非正值回落默认 60 秒。
        var shortLived = new ClipboardAutoClearPlan(7001, lifetimeSeconds: 5);
        Assert.Equal(5, shortLived.LifetimeSeconds);
        Assert.False(shortLived.ShouldClear(7001, TimeSpan.FromSeconds(4)));
        Assert.True(shortLived.ShouldClear(7001, TimeSpan.FromSeconds(5)));
        Assert.Equal(60, new ClipboardAutoClearPlan(7001, lifetimeSeconds: 0).LifetimeSeconds);
        Assert.Equal(60, new ClipboardAutoClearPlan(7001, lifetimeSeconds: -1).LifetimeSeconds);
    }

    // MARK: - 窗口置顶

    [Fact]
    public void WindowPinStateTogglesTitlesAndLevels()
    {
        var unpinned = new WindowPinState();
        Assert.False(unpinned.IsPinned);
        Assert.Equal(WindowPinLevel.Normal, unpinned.Level);
        Assert.Equal("置顶当前窗口", unpinned.ActionTitle);
        Assert.Equal("未置顶", unpinned.StatusText);

        var pinned = unpinned.Toggled;
        Assert.True(pinned.IsPinned);
        Assert.Equal(WindowPinLevel.Floating, pinned.Level);
        Assert.Equal("取消置顶窗口", pinned.ActionTitle);
        Assert.Equal("已置顶", pinned.StatusText);

        Assert.Equal(new WindowPinState(WindowPinLevel.Floating), pinned);
        Assert.Equal(new WindowPinState(WindowPinLevel.Normal), unpinned);
        Assert.Equal(unpinned, pinned.Toggled);
        Assert.Equal(pinned, pinned.Toggled.Toggled);
    }
}
