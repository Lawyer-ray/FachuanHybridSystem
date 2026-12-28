using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// 轮次大纲：移植 Mac <c>TurnOutlineTests.swift</c>（源自 Web <c>outline.test.ts</c>）的语义断言，
/// 覆盖轮次归属、preview 的 Unicode scalar 截断、综合结论排除、failed 空回答跳过与 HH:mm 时段注入。
/// </summary>
public class TurnOutlineTests
{
    private static CopilotMessage Message(
        string id,
        MessageRole role,
        string content = "",
        string? agentKind = null,
        bool failed = false,
        bool streaming = false,
        DateTime? createdAt = null) => new()
        {
            Id = id,
            Role = role,
            Content = content,
            AgentKind = agentKind,
            Failed = failed,
            Streaming = streaming,
            CreatedAt = createdAt,
        };

    private static int RuneCount(string text)
    {
        var count = 0;
        foreach (var _ in text.EnumerateRunes()) count++;
        return count;
    }

    // MARK: - 轮次归属

    [Fact]
    public void Build_MultipleAnswersShareOneTurn()
    {
        var at = new DateTime(2026, 3, 15, 9, 5, 42, DateTimeKind.Utc);
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问题一", createdAt: at),
            Message("a1", MessageRole.Assistant, "回答一", agentKind: "pi"),
            Message("t1", MessageRole.Tool, "工具结果", agentKind: "dsh"),
            Message("a2", MessageRole.Assistant, "回答二", agentKind: "dsh"),
        });

        var item = Assert.Single(outline);
        Assert.Equal(1, item.Turn);
        Assert.Equal("u1", item.PromptId);
        Assert.Equal("a1", item.AnswerId);
        Assert.Equal("问题一", item.Preview);
        Assert.Equal(new[] { "pi", "dsh" }, item.Agents);
        Assert.Equal(new DateTimeOffset(2026, 3, 15, 9, 5, 42, TimeSpan.Zero), item.At);
        Assert.Equal("u1", item.Id);
    }

    [Fact]
    public void Build_EachUserStartsATurnAndAnswerIdPointsToFirstAnswer()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问题一"),
            Message("a1", MessageRole.Assistant, "回答一", agentKind: "pi"),
            Message("t1", MessageRole.Tool, "工具"),
            Message("u2", MessageRole.User, "问题二"),
            Message("a2", MessageRole.Assistant, "回答二", agentKind: "dsh"),
        });

        Assert.Equal(new[] { 1, 2 }, outline.Select(t => t.Turn));
        Assert.Equal(new[] { "u1", "u2" }, outline.Select(t => t.PromptId));
        Assert.Equal(new[] { "a1", "a2" }, outline.Select(t => t.AnswerId ?? ""));
    }

    [Fact]
    public void Build_FailedEmptyAnswerIsNotAnchorAndToolOnlyTurnHasNoAnswerId()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问题"),
            Message("a1", MessageRole.Assistant, "", agentKind: "dsh", failed: true),
            Message("a2", MessageRole.Assistant, "真回答", agentKind: "pi"),
            Message("u2", MessageRole.User, "再问"),
            Message("t1", MessageRole.Tool, "只有工具"),
        });

        Assert.Equal("a2", outline[0].AnswerId);
        Assert.Equal(new[] { "dsh", "pi" }, outline[0].Agents);
        Assert.Null(outline[1].AnswerId);
    }

    [Fact]
    public void Build_LeadingAssistantAndToolWithoutUserAreIgnored()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("a0", MessageRole.Assistant, "上一页的尾巴"),
            Message("t0", MessageRole.Tool, "上一页的工具"),
            Message("u1", MessageRole.User, "本页第一条提问"),
            Message("a1", MessageRole.Assistant, "回答"),
        });

        var item = Assert.Single(outline);
        Assert.Equal("u1", item.PromptId);
        Assert.Equal(1, item.Turn);
        // 缺 AgentKind 的旧消息按 pi 归
        Assert.Equal(new[] { "pi" }, item.Agents);
    }

    // MARK: - preview 截断

    [Fact]
    public void Build_PreviewCollapsesWhitespaceAndTrims()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "第一行\n  第二行\t第三行  "),
        });

        Assert.Equal("第一行 第二行 第三行", outline[0].Preview);
    }

    [Fact]
    public void Build_PreviewTruncatesAfter40CodePointsWithEllipsis()
    {
        var body = new string('问', 50);
        var outline = TurnOutline.Build(new[] { Message("u1", MessageRole.User, body) });

        Assert.Equal(new string('问', 40) + "…", outline[0].Preview);
        Assert.Equal(41, RuneCount(outline[0].Preview));
        // 反向断言：正文超过 40 字的部分不得出现在预览里
        Assert.DoesNotContain(new string('问', 41), outline[0].Preview);
    }

    [Fact]
    public void Build_PreviewAtExactly40HasNoEllipsis()
    {
        var body = new string('问', 40);
        var outline = TurnOutline.Build(new[] { Message("u1", MessageRole.User, body) });

        Assert.Equal(body, outline[0].Preview);
        Assert.DoesNotContain("…", outline[0].Preview);
    }

    [Fact]
    public void Preview_TruncatesByUnicodeScalarSoSurrogatePairIsNeverSplit()
    {
        // 39 个汉字 + 1 个 emoji（UTF-16 占 2 单元、Unicode scalar 占 1）+ 1 个汉字 = 41 scalar：
        // 截到 40 scalar 应保留整个 emoji，再补省略号。
        var body = new string('问', 39) + "😀" + "问";
        var preview = TurnOutline.Preview(body);

        Assert.Equal(new string('问', 39) + "😀…", preview);
        Assert.Equal(41, RuneCount(preview));
        // 不得出现孤立代理项（劈开的 emoji）
        for (var i = 0; i < preview.Length; i++)
        {
            if (char.IsHighSurrogate(preview[i]))
            {
                Assert.True(i + 1 < preview.Length && char.IsLowSurrogate(preview[i + 1]));
                i++;
            }
            else
            {
                Assert.False(char.IsLowSurrogate(preview[i]));
            }
        }
    }

    [Fact]
    public void Preview_MaxLengthBoundaries()
    {
        Assert.Equal("…", TurnOutline.Preview("abc", 0));
        Assert.Equal("abc", TurnOutline.Preview("abc", -1));
        Assert.Equal("ab…", TurnOutline.Preview("abc", 2));
        Assert.Equal("", TurnOutline.Preview(null));
        Assert.Equal("", TurnOutline.Preview("   \n\t "));
    }

    // MARK: - 综合结论不算一栏

    [Fact]
    public void Build_SynthesisIsNeitherAgentNorAnswerAnchor()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问题一"),
            Message("a1", MessageRole.Assistant, "回答一", agentKind: "pi"),
            Message("a2", MessageRole.Assistant, "回答二", agentKind: "dsh"),
            Message("u2", MessageRole.User, "问题二"),
            // 第 1 轮的综合结论在第 2 轮提问之后才生成：按落库顺序排在这里
            Message("s1", MessageRole.Assistant, "综合稿", agentKind: "synthesis"),
            Message("a3", MessageRole.Assistant, "回答三", agentKind: "pi"),
        });

        Assert.Equal(new[] { "a1", "a3" }, outline.Select(t => t.AnswerId ?? ""));
        Assert.Equal(new[] { "pi", "dsh" }, outline[0].Agents);
        Assert.Equal(new[] { "pi" }, outline[1].Agents);
        // 综合结论既没进 agents 也没当 answerId
        Assert.DoesNotContain(outline.SelectMany(t => t.Agents), kind => kind == TurnOutline.SynthesisAgentKind);
    }

    // MARK: - 原生补充边界

    [Fact]
    public void Build_EmptyMessagesProduceEmptyOutline()
    {
        Assert.Empty(TurnOutline.Build(Array.Empty<CopilotMessage>()));
    }

    [Fact]
    public void Build_AssistantOnlyWindowProducesEmptyOutline()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("a1", MessageRole.Assistant, "孤立回答"),
            Message("t1", MessageRole.Tool, "孤立工具"),
        });

        Assert.Empty(outline);
    }

    [Fact]
    public void Build_StreamingAnswerIsIncludedAsAnswerAnchor()
    {
        // Web 的 buildTurnOutline 只排除 failed 空回答，不排除 streaming。
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问"),
            Message("a1", MessageRole.Assistant, "", agentKind: "pi", streaming: true),
        });

        Assert.Equal("a1", outline[0].AnswerId);
        Assert.Equal(new[] { "pi" }, outline[0].Agents);
    }

    [Fact]
    public void Build_FailedNonEmptyAnswerStillCountsAsAnchor()
    {
        // failed 但正文非空：Web 的 `failed && !content.trim()` 为 false → 仍当锚点。
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问"),
            Message("a1", MessageRole.Assistant, "半截正文", failed: true),
        });

        Assert.Equal("a1", outline[0].AnswerId);
    }

    [Fact]
    public void Build_FailedWhitespaceOnlyAnswerDoesNotCountAsAnchorButStillRecordsAgent()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问"),
            Message("a1", MessageRole.Assistant, "  \n\t ", failed: true),
        });

        Assert.Null(outline[0].AnswerId);
        // agent 字段在 answerId 判断之后无条件记录（Web 同口径）
        Assert.Equal(new[] { "pi" }, outline[0].Agents);
    }

    [Fact]
    public void Build_EmptyAgentKindFallsBackToPi()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问"),
            Message("a1", MessageRole.Assistant, "答", agentKind: ""),
        });

        Assert.Equal(new[] { "pi" }, outline[0].Agents);
    }

    [Fact]
    public void Build_AgentsDeduplicateKeepingFirstAppearanceOrder()
    {
        var outline = TurnOutline.Build(new[]
        {
            Message("u1", MessageRole.User, "问"),
            Message("a1", MessageRole.Assistant, "1", agentKind: "dsh"),
            Message("a2", MessageRole.Assistant, "2", agentKind: "pi"),
            Message("a3", MessageRole.Assistant, "3", agentKind: "dsh"),
            Message("a4", MessageRole.Assistant, "4", agentKind: "pi"),
        });

        Assert.Equal(new[] { "dsh", "pi" }, outline[0].Agents);
    }

    [Fact]
    public void Build_UserWithoutCreatedAtHasNullAtAndItemIdIsPromptId()
    {
        var outline = TurnOutline.Build(new[] { Message("u1", MessageRole.User, "无时间戳") });

        Assert.Null(outline[0].At);
        Assert.Equal("u1", outline[0].Id);
    }

    [Fact]
    public void Build_TurnNumbersAreOneBasedAndContiguous()
    {
        var messages = new List<CopilotMessage>();
        for (var i = 1; i <= 5; i++)
        {
            messages.Add(Message($"u{i}", MessageRole.User, $"问{i}"));
            messages.Add(Message($"a{i}", MessageRole.Assistant, $"答{i}"));
        }

        var outline = TurnOutline.Build(messages);

        Assert.Equal(new[] { 1, 2, 3, 4, 5 }, outline.Select(t => t.Turn));
        Assert.Equal(new[] { "u1", "u2", "u3", "u4", "u5" }, outline.Select(t => t.PromptId));
    }

    // MARK: - 展示辅助：ClockText（对齐 Web formatClock）

    [Fact]
    public void ClockText_FormatsHHmmInInjectedTimeZone()
    {
        var at = new DateTimeOffset(2026, 3, 15, 9, 5, 42, TimeSpan.Zero);
        var plusEight = TimeZoneInfo.CreateCustomTimeZone("UTC+8", TimeSpan.FromHours(8), "UTC+8", "UTC+8");

        Assert.Equal("09:05", TurnOutline.ClockText(at, TimeZoneInfo.Utc));
        Assert.Equal("17:05", TurnOutline.ClockText(at, plusEight));
        Assert.Equal("00:00", TurnOutline.ClockText(
            new DateTimeOffset(2026, 3, 15, 16, 0, 0, TimeSpan.Zero), plusEight));
        Assert.Null(TurnOutline.ClockText(null, TimeZoneInfo.Utc));
    }
}

/// <summary>轮次大纲的显示门槛、当前轮选择与 +80pt 阅读线（对齐 Mac TurnOutlineScrollAndLaneStatsTests）。</summary>
public class TurnOutlineScrollSelectionTests
{
    [Fact]
    public void ShouldShow_RequiresScrolledUpAndAtLeastFourTurns()
    {
        // 未上翻不显示（Web scrollTop > 60）
        Assert.False(TurnOutlineVisibility.ShouldShow(4, scrolledUp: false));
        // 少于 4 轮不显示（Web turns.length >= 4）
        Assert.False(TurnOutlineVisibility.ShouldShow(3, scrolledUp: true));
        Assert.True(TurnOutlineVisibility.ShouldShow(4, scrolledUp: true));
        Assert.True(TurnOutlineVisibility.ShouldShow(12, scrolledUp: true));
    }

    [Fact]
    public void IsScrolledUp_ThresholdIsStrictlyGreaterThanSixty()
    {
        Assert.False(TurnOutlineVisibility.IsScrolledUp(0));
        Assert.False(TurnOutlineVisibility.IsScrolledUp(60));
        Assert.True(TurnOutlineVisibility.IsScrolledUp(60.5));
        Assert.False(TurnOutlineVisibility.IsScrolledUp(double.NaN));
        Assert.False(TurnOutlineVisibility.IsScrolledUp(double.NegativeInfinity));
    }

    [Fact]
    public void ActiveSelection_TakesLastReachedPromptInDocumentOrder()
    {
        // 可见集乱序传入，结果必须按文档顺序取最后一个到达阅读线的
        Assert.Equal(
            "u3",
            TurnOutlineActiveSelection.Resolve(new[] { "u3", "u1" }, new[] { "u1", "u2", "u3", "u4" }, "u4"));
    }

    [Fact]
    public void ActiveSelection_EmptyFallsBackToLastUserMessage()
    {
        Assert.Equal(
            "u2",
            TurnOutlineActiveSelection.Resolve(Array.Empty<string>(), new[] { "u1", "u2" }, "u2"));
        Assert.Null(TurnOutlineActiveSelection.Resolve(Array.Empty<string>(), Array.Empty<string>(), null));
    }

    [Fact]
    public void ActiveSelection_IgnoresUnknownPromptIdsAndFallsBackWhenNoneMatch()
    {
        Assert.Equal(
            "u2",
            TurnOutlineActiveSelection.Resolve(new[] { "ghost" }, new[] { "u1", "u2" }, "u2"));
        Assert.Equal(
            "u2",
            TurnOutlineActiveSelection.Resolve(new[] { "u1", "u2" }, new[] { "u1", "u2" }, null));
    }

    [Fact]
    public void Resolve_HidesBelowThresholdAndReportsNoActivePrompt()
    {
        var state = TurnOutlineScrollSelection.Resolve(
            60,
            new Dictionary<string, double> { ["u1"] = -500, ["u2"] = 20 },
            new[] { "u1", "u2", "u3", "u4" },
            "u4");

        Assert.False(state.Visible);
        Assert.Null(state.ActivePromptId);
    }

    [Fact]
    public void Resolve_MovesActiveForwardWithScrollAndUsesReadingLine()
    {
        var ordered = new[] { "u1", "u2", "u3", "u4" };

        // 已上翻：u1/u2 都在阅读线（<= 80）之上 → 当前轮是 u2
        var first = TurnOutlineScrollSelection.Resolve(
            300,
            new Dictionary<string, double> { ["u1"] = -700, ["u2"] = 60, ["u3"] = 480, ["u4"] = 900 },
            ordered,
            "u4");
        Assert.True(first.Visible);
        Assert.Equal("u2", first.ActivePromptId);

        // 继续上翻到第 3 轮越过阅读线 → 当前轮前移到 u3
        var second = TurnOutlineScrollSelection.Resolve(
            900,
            new Dictionary<string, double> { ["u1"] = -1300, ["u2"] = -540, ["u3"] = 79, ["u4"] = 600 },
            ordered,
            "u4");
        Assert.Equal("u3", second.ActivePromptId);

        // 回到顶部附近（u1 顶到 100，还没越过 80）→ 空集回退 fallback（最后一条 user）
        var third = TurnOutlineScrollSelection.Resolve(
            100,
            new Dictionary<string, double> { ["u1"] = 100, ["u2"] = 800, ["u3"] = 1500, ["u4"] = 2200 },
            ordered,
            "u4");
        Assert.True(third.Visible);
        Assert.Equal("u4", third.ActivePromptId);
    }

    [Fact]
    public void Resolve_BoundaryAtExactlyEightyCountsAsReached()
    {
        var state = TurnOutlineScrollSelection.Resolve(
            200,
            new Dictionary<string, double> { ["u1"] = -300, ["u2"] = 80, ["u3"] = 200, ["u4"] = 400 },
            new[] { "u1", "u2", "u3", "u4" },
            "u4");

        // Web 判据是 top <= containerTop + 80（含边界）
        Assert.Equal("u2", state.ActivePromptId);
    }

    [Fact]
    public void Resolve_FallsBackWhenAnchorsNotYetMeasuredOrOutOfTurns()
    {
        var notMeasured = TurnOutlineScrollSelection.Resolve(
            300,
            new Dictionary<string, double>(),
            new[] { "u1", "u2", "u3", "u4" },
            "u4");
        Assert.True(notMeasured.Visible);
        Assert.Equal("u4", notMeasured.ActivePromptId);

        // NaN（未测量）与不在大纲里的 id 一律忽略，不参与阅读线判定
        var filtered = TurnOutlineScrollSelection.Resolve(
            300,
            new Dictionary<string, double> { ["u1"] = double.NaN, ["u2"] = 400, ["ghost"] = -100 },
            new[] { "u1", "u2", "u3", "u4" },
            "u4");
        Assert.Equal("u4", filtered.ActivePromptId);

        // 缩短到 2 轮：入口隐藏
        var shortened = TurnOutlineScrollSelection.Resolve(
            300,
            new Dictionary<string, double> { ["u1"] = -500 },
            new[] { "u1", "u2" },
            "u2");
        Assert.False(shortened.Visible);
        Assert.Null(shortened.ActivePromptId);
    }
}

/// <summary>
/// 本轮输出统计格式化：移植 Mac <c>TurnStatsFormattingTests.swift</c>（源自 Web
/// <c>tokens.test.ts</c> / <c>usage.test.ts</c> / <c>TurnStatsView.dom.test.tsx</c>）。
/// </summary>
public class TurnStatsFormattingTests
{
    // MARK: - EstimateTokens（对齐 tokens.test.ts）

    [Fact]
    public void EstimateTokens_CjkAround07PerCharAndAsciiFourPerToken()
    {
        Assert.Equal(1, TurnStatsFormatting.EstimateTokens("你好"));
        Assert.Equal(2, TurnStatsFormatting.EstimateTokens("abcdefgh"));
        Assert.Equal(3, TurnStatsFormatting.EstimateTokens("你好abcdefgh"));
        Assert.Equal(0, TurnStatsFormatting.EstimateTokens(""));
        Assert.Equal(0, TurnStatsFormatting.EstimateTokens(null));
    }

    [Fact]
    public void EstimateTokens_CoversCjkAndFullWidthPunctuationRanges()
    {
        // U+3000–303F（CJK 标点）与 U+FF00–FFEF（全角）与汉字同按 0.7 计。
        Assert.Equal(1, TurnStatsFormatting.EstimateTokens("，。")); // 2 × 0.7 = 1.4 → 1
        Assert.Equal(1, TurnStatsFormatting.EstimateTokens("（）"));
        Assert.Equal(4, TurnStatsFormatting.EstimateTokens("，。！？（）")); // 6 × 0.7 = 4.2 → 4
        // 0.5 的半值远离零（Swift .rounded() / JS Math.round；不是银行家舍入的 0）
        Assert.Equal(1, TurnStatsFormatting.EstimateTokens("ab"));
    }

    // MARK: - TokensPerSecond（对齐 tokens.test.ts）

    [Fact]
    public void TokensPerSecond_IsSlopeInSlidingWindow()
    {
        const double now = 10_000;
        var samples = new[]
        {
            new TurnStatsSample(now - 3000, 0),
            new TurnStatsSample(now - 2000, 10),
            new TurnStatsSample(now - 1000, 20),
            new TurnStatsSample(now, 30),
        };

        // 窗口起点取第一个 >= now-2000 的采样（10 tokens），2 秒 +20 → 10 tok/s
        Assert.Equal(10.0, TurnStatsFormatting.TokensPerSecond(samples, now), 5);
    }

    [Fact]
    public void TokensPerSecond_ReturnsZeroWhenSamplesInsufficientOrClockRewound()
    {
        Assert.Equal(0.0, TurnStatsFormatting.TokensPerSecond(Array.Empty<TurnStatsSample>(), 10_000));
        Assert.Equal(0.0, TurnStatsFormatting.TokensPerSecond(new[] { new TurnStatsSample(1000, 5) }, 10_000));
        // now 早于最后一个采样（时钟回拨）时不出负数
        Assert.Equal(0.0, TurnStatsFormatting.TokensPerSecond(
            new[] { new TurnStatsSample(1000, 5), new TurnStatsSample(2000, 10) }, 500));
    }

    [Fact]
    public void TokensPerSecond_ZeroWhenOnlyLastSampleInsideWindow()
    {
        var samples = new[] { new TurnStatsSample(1000, 1), new TurnStatsSample(5000, 9) };

        // now=6000，窗口起点 4000 → 只剩最后一个采样（5000）→ 0
        Assert.Equal(0.0, TurnStatsFormatting.TokensPerSecond(samples, 6000));
    }

    // MARK: - 4 秒采样窗口（对齐 lane-stats.test.ts · withDeltaSample）

    [Fact]
    public void TrimmedSamples_DropsOutsideWindowAndKeepsBoundary()
    {
        var before = new[]
        {
            new TurnStatsSample(1000, 10),
            new TurnStatsSample(1999, 10),
            new TurnStatsSample(2000, 20),
            new TurnStatsSample(6000, 25),
        };

        var next = TurnStatsFormatting.TrimmedSamples(before, 6000);

        Assert.Equal(new[] { new TurnStatsSample(2000, 20), new TurnStatsSample(6000, 25) }, next);
    }

    [Fact]
    public void TrimmedSamples_KeepsAllWhenAllInsideWindowOrAllOutside()
    {
        var inside = TurnStatsFormatting.TrimmedSamples(
            new[] { new TurnStatsSample(4000, 4), new TurnStatsSample(5000, 5) }, 5000);
        Assert.Equal(2, inside.Count);

        // 全部早于窗口起点（时钟异常）：原样返回，不丢样本
        var outside = new[]
        {
            new TurnStatsSample(1000, 4),
            new TurnStatsSample(1500, 5),
        };
        Assert.Equal(outside, TurnStatsFormatting.TrimmedSamples(outside, 100_000));
    }

    // MARK: - 耗时与速度口径（对齐 usage.test.ts）

    [Fact]
    public void ElapsedMs_FromFirstDeltaToEndWithStreamingFallback()
    {
        Assert.Equal(3000.0, TurnStatsFormatting.ElapsedMs(1000, 4000, null));
        Assert.Equal(4000.0, TurnStatsFormatting.ElapsedMs(1000, 4000, 5000));
        Assert.Equal(0.0, TurnStatsFormatting.ElapsedMs(null, 4000, 5000));
        // 时钟回拨不吐负数
        Assert.Equal(0.0, TurnStatsFormatting.ElapsedMs(5000, 4000, 4000));
    }

    [Fact]
    public void LaneUsageSpeed_RequiresOutputAndDurationAndAtLeastTenthOfSecond()
    {
        Assert.Null(TurnStatsFormatting.LaneUsageSpeed(null, 1000));
        Assert.Null(TurnStatsFormatting.LaneUsageSpeed(40, null));
        // 不足 0.1s 不除，避免 3 个 token 算出 3000 tok/s
        Assert.Null(TurnStatsFormatting.LaneUsageSpeed(40, 50));
        Assert.Equal(50.0, TurnStatsFormatting.LaneUsageSpeed(200, 4000) ?? -1, 4);
    }

    // MARK: - 人读格式（对齐 usage.test.ts）

    [Fact]
    public void FormatTokenCount_Tiers()
    {
        Assert.Equal("0", TurnStatsFormatting.FormatTokenCount(0));
        Assert.Equal("998", TurnStatsFormatting.FormatTokenCount(998));
        Assert.Equal("1.2k", TurnStatsFormatting.FormatTokenCount(1234));
        Assert.Equal("12k", TurnStatsFormatting.FormatTokenCount(12_345));
        Assert.Equal("1.2M", TurnStatsFormatting.FormatTokenCount(1_234_567));
        Assert.Equal("0", TurnStatsFormatting.FormatTokenCount(-5));
        Assert.Equal("0", TurnStatsFormatting.FormatTokenCount(double.NaN));
        Assert.Equal("0", TurnStatsFormatting.FormatTokenCount(double.PositiveInfinity));
    }

    [Fact]
    public void FormatSpeed_Tiers()
    {
        Assert.Equal("0", TurnStatsFormatting.FormatSpeed(0));
        Assert.Equal("0", TurnStatsFormatting.FormatSpeed(-1));
        Assert.Equal("0", TurnStatsFormatting.FormatSpeed(double.NaN));
        Assert.Equal("3.46", TurnStatsFormatting.FormatSpeed(3.456));
        Assert.Equal("12.3", TurnStatsFormatting.FormatSpeed(12.34));
        Assert.Equal("123", TurnStatsFormatting.FormatSpeed(123.4));
    }

    [Theory]
    [InlineData(12.25, 1, "12.3")]
    [InlineData(12.345, 1, "12.3")] // 12.345 在二进制里是 12.344999…
    [InlineData(100.5, 0, "101")] // 100.5 在 IEEE-754 里恰是 100.5，half-up → 101
    [InlineData(2.5, 0, "3")]
    [InlineData(1.25, 2, "1.25")]
    [InlineData(9.999, 2, "10.00")]
    [InlineData(9.95, 1, "9.9")] // 9.95 在二进制里是 9.949999…，JS 也给 9.9
    [InlineData(1.05, 1, "1.1")]
    [InlineData(-0.001, 2, "0.00")] // 负零归零
    [InlineData(10, 1, "10.0")] // 位数不足要补零
    public void Fixed_MatchesJavaScriptToFixedOnBinaryBoundaries(double value, int digits, string expected)
    {
        Assert.Equal(expected, TurnStatsFormatting.Fixed(value, digits));
    }

    [Fact]
    public void FormatDuration_Tiers()
    {
        Assert.Equal("820ms", TurnStatsFormatting.FormatDuration(820));
        Assert.Equal("3.4s", TurnStatsFormatting.FormatDuration(3400));
        Assert.Equal("59s", TurnStatsFormatting.FormatDuration(59_000));
        Assert.Equal("1m12s", TurnStatsFormatting.FormatDuration(72_000));
        Assert.Equal("0s", TurnStatsFormatting.FormatDuration(0));
        Assert.Equal("0s", TurnStatsFormatting.FormatDuration(-10));
    }

    [Fact]
    public void FormatShortSeconds_NeverCrossesMinutes()
    {
        Assert.Equal("0.8s", TurnStatsFormatting.FormatShortSeconds(820));
        Assert.Equal("3.0s", TurnStatsFormatting.FormatShortSeconds(3000));
        Assert.Equal("59.0s", TurnStatsFormatting.FormatShortSeconds(59_000));
        // 200s 不能变成 3m20s：输入框脚下那行的口径
        Assert.Equal("200s", TurnStatsFormatting.FormatShortSeconds(200_000));
        // 0ms 不能显示「0.0s」那样的假精度，下限 0.1s
        Assert.Equal("0.1s", TurnStatsFormatting.FormatShortSeconds(0));
        Assert.Equal("0.1s", TurnStatsFormatting.FormatShortSeconds(double.NaN));
    }

    // MARK: - TurnStatsView 两态文案（对齐 TurnStatsView.dom.test.tsx）

    [Fact]
    public void StreamingText_ShowsApproxRateOrHidesWhenNoData()
    {
        Assert.Null(TurnStatsFormatting.StreamingText(0, 0));
        Assert.Equal("≈ 10.0 tok/s", TurnStatsFormatting.StreamingText(10, 50));
        // Web 的 `rate <= 0 && estTokens === 0` 才隐藏；有估算就渲染
        Assert.Equal("≈ 0 tok/s", TurnStatsFormatting.StreamingText(0, 50));
    }

    [Fact]
    public void CompletedText_ExactTokensAndAverageSpeedAndDuration()
    {
        Assert.Equal(
            "150 tokens · 平均 50.0 tok/s · 3.0s",
            TurnStatsFormatting.CompletedText(150, estimated: false, durationMs: 3000));
    }

    [Fact]
    public void CompletedText_EstimatedCarriesSingleApproxPrefix()
    {
        var text = TurnStatsFormatting.CompletedText(80, estimated: true, durationMs: 2000);

        Assert.Equal("≈ 80 tokens · 平均 40.0 tok/s · 2.0s", text);
        Assert.Equal(1, text.Count(c => c == '≈'));
    }

    [Fact]
    public void CompletedText_UsesWholeSecondsPastHundredSeconds()
    {
        var text = TurnStatsFormatting.CompletedText(10, estimated: false, durationMs: 200_000);

        Assert.Contains("200s", text);
        Assert.DoesNotContain("m", text);
    }

    [Fact]
    public void CompletedText_ZeroSpeedWhenDurationBelowTenthSecond()
    {
        var text = TurnStatsFormatting.CompletedText(40, estimated: false, durationMs: 50);

        // 不足 0.1s 不算速度：LaneUsageSpeed 为 null → 0（不虚构 800 tok/s）
        Assert.Contains("平均 0 tok/s", text);
        Assert.Contains("0.1s", text);
    }

    // MARK: - TurnRunStats 两态（按 stats 取值）

    [Fact]
    public void RunStatsStreamingText_NeedsFirstDeltaAndFallsBackToEstimate()
    {
        var now = DateTimeOffset.FromUnixTimeSeconds(100);
        Assert.Null(TurnStatsFormatting.StreamingText(new TurnRunStats(), now));

        var stats = new TurnRunStats
        {
            FirstDeltaAt = now.AddSeconds(-2),
            LastDeltaAt = now,
            EstimatedTokens = 40,
            Samples = new[] { new TurnStatsSample(99_000, 40) },
        };

        // 采样不足 2 个：退回 estimatedTokens / elapsed = 40 / 2s = 20 tok/s
        Assert.Equal("≈ 20.0 tok/s", TurnStatsFormatting.StreamingText(stats, now));
    }

    [Fact]
    public void RunStatsStreamingText_PrefersExactOutputTokensOverEstimate()
    {
        var now = DateTimeOffset.FromUnixTimeSeconds(100);
        var stats = new TurnRunStats
        {
            FirstDeltaAt = now.AddSeconds(-2),
            LastDeltaAt = now,
            EstimatedTokens = 40,
            ExactOutputTokens = 120,
            Samples = new[] { new TurnStatsSample(99_000, 40) },
        };

        // outputTokens/elapsed = 120 / 2s = 60 tok/s（压过估算 20）
        Assert.Equal("≈ 60.0 tok/s", TurnStatsFormatting.StreamingText(stats, now));
    }

    [Fact]
    public void RunStatsCompletedText_NeedsDoneAtAndPrefersExactTokens()
    {
        var start = DateTimeOffset.FromUnixTimeSeconds(10);
        var stats = new TurnRunStats
        {
            FirstDeltaAt = start,
            LastDeltaAt = start.AddSeconds(3),
            EstimatedTokens = 120,
        };
        Assert.Null(TurnStatsFormatting.CompletedText(stats));

        stats.DoneAt = start.AddSeconds(4);
        // 耗时 4s（DoneAt - FirstDeltaAt）；估算 120 / 4 = 30.0 tok/s
        Assert.Equal("≈ 120 tokens · 平均 30.0 tok/s · 4.0s", TurnStatsFormatting.CompletedText(stats));

        stats.ExactOutputTokens = 150;
        Assert.Equal("150 tokens · 平均 37.5 tok/s · 4.0s", TurnStatsFormatting.CompletedText(stats));
        Assert.False(stats.IsEstimated);
        Assert.Equal(150, stats.OutputTokens);
    }

    // MARK: - 分栏用量格式化（对齐 Web usage.ts / usage.test.ts）

    [Fact]
    public void FormatPercent_ClampsAndRounds()
    {
        Assert.Equal("62%", TurnStatsFormatting.FormatPercent(0.6234));
        Assert.Equal("0%", TurnStatsFormatting.FormatPercent(-1));
        Assert.Equal("100%", TurnStatsFormatting.FormatPercent(2));
        Assert.Equal("0%", TurnStatsFormatting.FormatPercent(double.NaN));
    }

    [Fact]
    public void LaneUsageFromStats_PrefersExactOutputAndKeepsNoTtft()
    {
        var stats = new TurnLaneStats
        {
            FirstDeltaAt = DateTimeOffset.FromUnixTimeSeconds(1),
            LastDeltaAt = DateTimeOffset.FromUnixTimeSeconds(4),
            DoneAt = DateTimeOffset.FromUnixTimeSeconds(5),
            EstimatedTokens = 999,
            ExactOutputTokens = 200,
            InputTokens = 50,
            CacheReadTokens = 950,
        };

        var usage = TurnStatsFormatting.LaneUsageFromStats(stats);

        Assert.Equal(200, usage.OutputTokens); // 精确值优先于字符估算
        Assert.False(usage.Estimated);
        Assert.Null(usage.TtftMs); // 实时路径拿不到首字耗时，不编 0
        Assert.Equal(4000.0, usage.DurationMs); // 首字 → done
        Assert.Equal(1200, TurnStatsFormatting.LaneUsageTotal(usage));
        Assert.Equal(50.0, TurnStatsFormatting.LaneUsageSpeed(usage) ?? -1, 4);
        Assert.Equal(950.0 / 1000.0, TurnStatsFormatting.LaneUsageCacheHitRate(usage) ?? -1, 5);

        var estimatedOnly = TurnStatsFormatting.LaneUsageFromStats(new TurnLaneStats
        {
            FirstDeltaAt = DateTimeOffset.FromUnixTimeSeconds(0),
            DoneAt = DateTimeOffset.FromUnixTimeSeconds(2),
            EstimatedTokens = 80,
        });
        Assert.True(estimatedOnly.Estimated);
        Assert.Equal(80, estimatedOnly.OutputTokens);
        // 全空：没有可除的数时不编命中率
        Assert.Null(TurnStatsFormatting.LaneUsageCacheHitRate(new LaneUsage()));
    }

    [Fact]
    public void LaneUsageSpeed_OnLaneUsage_MissingOrBelowTenthSecond()
    {
        Assert.Null(TurnStatsFormatting.LaneUsageSpeed(new LaneUsage { OutputTokens = null, DurationMs = 1000 }));
        Assert.Null(TurnStatsFormatting.LaneUsageSpeed(new LaneUsage { OutputTokens = 40, DurationMs = null }));
        Assert.Null(TurnStatsFormatting.LaneUsageSpeed(new LaneUsage { OutputTokens = 40, DurationMs = 50 }));
    }

    [Fact]
    public void LaneUsageBadge_MatchesWebFormatWithAllSegments()
    {
        // 240 tok / 5s = 48.0 tok/s；总量 1250 → 1.3k；命中 900/(100+900+10) = 89%
        var usage = new LaneUsage
        {
            OutputTokens = 240,
            InputTokens = 100,
            CacheReadTokens = 900,
            CacheWriteTokens = 10,
            DurationMs = 5000,
            Estimated = false,
        };

        Assert.Equal("48.0 tok/s · 1.3k tok · 缓存 89%", TurnStatsFormatting.LaneUsageBadge(usage));
    }

    [Fact]
    public void LaneUsageBadge_OmitsMissingSegmentsAndPrefixesApproxOnce()
    {
        Assert.Equal(
            "7 tok",
            TurnStatsFormatting.LaneUsageBadge(new LaneUsage { OutputTokens = 7 }));

        // 估算值：只加一个 ≈ 盖住整行
        var estimated = new LaneUsage { OutputTokens = 1200, DurationMs = 4000, Estimated = true };
        var badge = TurnStatsFormatting.LaneUsageBadge(estimated);
        Assert.Equal("≈300 tok/s · 1.2k tok", badge);
        Assert.Equal(1, badge.Count(c => c == '≈'));

        Assert.Equal("", TurnStatsFormatting.LaneUsageBadge(new LaneUsage()));
    }

    [Fact]
    public void LaneUsageDetail_MatchesWebWithBucketsAndDurationsAndNoMoney()
    {
        var full = new LaneUsage
        {
            OutputTokens = 240,
            InputTokens = 100,
            CacheReadTokens = 900,
            CacheWriteTokens = 10,
            DurationMs = 5000,
            Estimated = false,
        };

        Assert.Equal(
            "模型 claude-sonnet · 输入 100 tok · 输出 240 tok · 缓存读 900 tok · 缓存写 10 tok · 总耗时 5.0s",
            TurnStatsFormatting.LaneUsageDetail(full, "claude-sonnet"));

        // 缓存写 = 0（provider 上报的真 0）→ 省略该段；没有首字就不写「首字」
        var zeroWrite = new LaneUsage
        {
            OutputTokens = 320,
            InputTokens = 1200,
            CacheReadTokens = 4800,
            CacheWriteTokens = 0,
            TtftMs = 640,
            DurationMs = 8000,
        };
        var detail = TurnStatsFormatting.LaneUsageDetail(zeroWrite);
        Assert.DoesNotContain("缓存写", detail);
        Assert.Contains("首字 640ms", detail);
        Assert.Contains("总耗时 8.0s", detail);
        Assert.DoesNotContain("模型", detail);
        // 反向断言：明细不出现金额
        Assert.DoesNotContain("¥", detail);
        Assert.DoesNotContain("元", detail);
        Assert.Equal("输出 7 tok", TurnStatsFormatting.LaneUsageDetail(new LaneUsage { OutputTokens = 7 }));
    }

    [Fact]
    public void LaneUsageChip_RequiresDoneAndPositiveTotal()
    {
        var running = new TurnLaneStats { EstimatedTokens = 100 };
        // 默认只展示完成态静态数字（流式期间由底部 TurnStatsFooterView 承担）
        Assert.Null(TurnStatsFormatting.LaneUsageChip(running));
        Assert.NotNull(TurnStatsFormatting.LaneUsageChip(running, requireDone: false));

        var doneEmpty = new TurnLaneStats { DoneAt = DateTimeOffset.UtcNow };
        Assert.Null(TurnStatsFormatting.LaneUsageChip(doneEmpty)); // 一个数都没有时整块不渲染

        var done = new TurnLaneStats
        {
            FirstDeltaAt = DateTimeOffset.FromUnixTimeSeconds(0),
            DoneAt = DateTimeOffset.FromUnixTimeSeconds(4),
            EstimatedTokens = 1200,
        };
        var presentation = TurnStatsFormatting.LaneUsageChip(done, "m1");

        Assert.NotNull(presentation);
        Assert.Equal("≈300 tok/s · 1.2k tok", presentation!.Badge);
        Assert.Equal("模型 m1 · 输出 ≈1.2k tok · 总耗时 4.0s", presentation.Detail);
    }
}

/// <summary>内存账 <see cref="TurnStatsLedger"/>：移植 Mac 账本用例（查表、容量溢出、分栏账）。</summary>
public class TurnStatsLedgerTests
{
    [Fact]
    public void Ledger_RecordsDeltaUsageAndDoneAndLooksUpByBubbleUserAndDraftKey()
    {
        var ledger = new TurnStatsLedger();
        var turnId = Guid.NewGuid();
        var start = DateTimeOffset.FromUnixTimeSeconds(1_000);
        ledger.Register(turnId, "u1", new[] { "b1", "b2" }, "s1");

        Assert.Null(ledger.StatsForBubble("b1")!.FirstDeltaAt);
        Assert.Same(ledger.StatsForBubble("b1"), ledger.StatsForBubble("b2"));
        Assert.Same(ledger.StatsForUser("u1"), ledger.StatsForBubble("b1"));

        ledger.RecordDelta(turnId, null, new[] { "你好", "abcdefgh" }, start);
        ledger.RecordDelta(turnId, null, new[] { "你好" }, start.AddSeconds(1));
        var afterDeltas = ledger.StatsForBubble("b1")!;
        Assert.Equal(start, afterDeltas.FirstDeltaAt); // 首字时间只落一次
        Assert.Equal(start.AddSeconds(1), afterDeltas.LastDeltaAt);
        Assert.Equal(3 + 1, afterDeltas.EstimatedTokens); // 第一次 1+2=3，第二次 1
        Assert.Equal(2, afterDeltas.Samples.Count);
        Assert.Null(afterDeltas.DoneAt);
        Assert.True(afterDeltas.IsEstimated);

        ledger.RecordUsage(turnId, null, 20);
        ledger.RecordUsage(turnId, null, 5);
        Assert.Equal(25, ledger.StatsForBubble("b1")!.ExactOutputTokens);
        Assert.Equal(25, ledger.StatsForBubble("b1")!.OutputTokens); // 精确值优先

        ledger.RecordDone(turnId, at: start.AddSeconds(2));
        ledger.RecordDone(turnId, at: start.AddSeconds(9));
        Assert.Equal(start.AddSeconds(2), ledger.StatsForBubble("b1")!.DoneAt); // DoneAt 只落第一次

        Assert.Equal(start.AddSeconds(2), ledger.LatestStats("s1")!.DoneAt);
        Assert.Null(ledger.LatestStats("other"));
    }

    [Fact]
    public void Ledger_IgnoresEmptyChunksAndUnknownTurns()
    {
        var ledger = new TurnStatsLedger();
        var turnId = Guid.NewGuid();
        ledger.Register(turnId, "u1", new[] { "b1" }, "s1");

        ledger.RecordDelta(turnId, null, Array.Empty<string>());
        ledger.RecordDelta(Guid.NewGuid(), null, new[] { "你好" });
        ledger.RecordLaneDelta(Guid.NewGuid(), "pi", new[] { "你好" });
        ledger.RecordUsage(Guid.NewGuid(), null, 10);
        ledger.RecordDone(Guid.NewGuid());

        var stats = ledger.StatsForBubble("b1")!;
        Assert.Null(stats.FirstDeltaAt);
        Assert.Equal(0, stats.EstimatedTokens);
        Assert.Empty(stats.Samples);
        Assert.Null(stats.ExactOutputTokens);
        Assert.Null(stats.DoneAt);
    }

    [Fact]
    public void Ledger_CapsCapacityAndFiltersMappingsOnOverflow()
    {
        var ledger = new TurnStatsLedger();
        var count = TurnStatsLedger.Capacity + 3;
        for (var index = 0; index < count; index++)
        {
            ledger.Register(Guid.NewGuid(), $"u{index}", new[] { $"b{index}" }, "s1");
        }

        // 最旧一轮的映射应随淘汰清掉
        Assert.Null(ledger.StatsForBubble("b0"));
        Assert.Null(ledger.StatsForUser("u0"));
        Assert.NotNull(ledger.StatsForBubble($"b{count - 1}"));
        Assert.Null(ledger.StatsForBubble($"b{count - TurnStatsLedger.Capacity - 1}"));
    }

    [Fact]
    public void Ledger_UpdateDraftKeyMovesLocalDraftStatsToBoundSessionKey()
    {
        var ledger = new TurnStatsLedger();
        var turnId = Guid.NewGuid();
        ledger.Register(turnId, "u", new[] { "b" }, "local-draft");
        Assert.NotNull(ledger.LatestStats("local-draft"));
        Assert.Null(ledger.LatestStats("created-1"));

        ledger.UpdateDraftKey(turnId, "created-1");

        Assert.Null(ledger.LatestStats("local-draft"));
        Assert.NotNull(ledger.LatestStats("created-1"));
        // 未知轮次 / null 轮次是空操作
        ledger.UpdateDraftKey(Guid.NewGuid(), "created-2");
        ledger.UpdateDraftKey(null, "created-3");
        Assert.Null(ledger.LatestStats("created-2"));
        Assert.Null(ledger.LatestStats("created-3"));
    }

    [Fact]
    public void Ledger_RecordsPerLaneDeltaUsageDoneAndLooksUpByBubbleAndUser()
    {
        var ledger = new TurnStatsLedger();
        var turnId = Guid.NewGuid();
        var start = DateTimeOffset.FromUnixTimeSeconds(1_000);
        ledger.Register(turnId, "u1", new[] { "b-pi", "b-dsh" }, null);

        // 整轮 delta 写一次 + 分栏 delta 各写各的
        ledger.RecordDelta(turnId, null, new[] { "你好" }, start);
        ledger.RecordLaneDelta(turnId, "pi", new[] { "你好" }, start);
        ledger.RecordLaneDelta(turnId, "dsh", new[] { "abcdefgh" }, start.AddSeconds(1));

        // 整轮账只收整轮写入的那一份，不被分栏写入重复累加
        Assert.Equal(1, ledger.StatsForBubble("b-pi")!.EstimatedTokens);
        Assert.Equal(1, ledger.LaneStatsForBubble("b-pi", "pi")!.EstimatedTokens);
        Assert.Equal(2, ledger.LaneStatsForBubble("b-dsh", "dsh")!.EstimatedTokens);
        Assert.Equal(start, ledger.LaneStatsForUser("u1", "pi")!.FirstDeltaAt);
        Assert.Equal(start.AddSeconds(1), ledger.LaneStatsForUser("u1", "dsh")!.FirstDeltaAt);
        Assert.Null(ledger.LaneStatsForBubble("b-pi", "unknown")); // 没记录过的栏返回 null
        Assert.Equal(1, ledger.LaneStats(turnId, "pi")!.EstimatedTokens);

        ledger.RecordLaneUsage(turnId, "pi", 120, 300, 900, 30);
        ledger.RecordLaneUsage(turnId, "pi", 10, null, null, 0);
        var pi = ledger.LaneStatsForBubble("b-pi", "pi")!;
        Assert.Equal(130, pi.ExactOutputTokens);
        Assert.Equal(300, pi.InputTokens); // null 桶不写 0，已有值不被 null 覆盖
        Assert.Equal(900, pi.CacheReadTokens);
        Assert.Equal(30, pi.CacheWriteTokens); // 显式 0 不把已有值冲掉（+ max(0, 0)）
        Assert.Equal(130, pi.OutputTokens); // 精确值优先
        Assert.False(pi.IsEstimated);
        // 整轮账未被分栏 usage 重复累加
        Assert.Null(ledger.StatsForBubble("b-pi")!.ExactOutputTokens);
        // 负值不加进去
        ledger.RecordLaneUsage(turnId, "pi", -5, -1, -2, -3);
        Assert.Equal(130, pi.ExactOutputTokens);
        Assert.Equal(300, pi.InputTokens);

        ledger.RecordDone(turnId, "pi", start.AddSeconds(4));
        ledger.RecordDone(turnId, "pi", start.AddSeconds(9));
        Assert.Equal(start.AddSeconds(4), ledger.LaneStatsForBubble("b-pi", "pi")!.DoneAt); // 单栏 done 只落第一次
        Assert.Null(ledger.StatsForBubble("b-pi")!.DoneAt); // 单栏 done 不落整轮 DoneAt
        Assert.Equal(4000.0, ledger.LaneStatsForBubble("b-pi", "pi")!.DurationMs);

        // 整轮 done 仍按旧语义落整轮账
        ledger.RecordDone(turnId, at: start.AddSeconds(5));
        Assert.Equal(start.AddSeconds(5), ledger.StatsForBubble("b-pi")!.DoneAt);
    }

    [Fact]
    public void Ledger_RecordDeltaAndUsageWithLaneWriteBothWholeTurnAndLane()
    {
        var ledger = new TurnStatsLedger();
        var turnId = Guid.NewGuid();
        ledger.Register(turnId, null, new[] { "b" }, null);

        ledger.RecordDelta(turnId, "pi", new[] { "你好", "abcdefgh" });
        Assert.Equal(3, ledger.StatsForBubble("b")!.EstimatedTokens);
        Assert.Equal(3, ledger.LaneStats(turnId, "pi")!.EstimatedTokens);

        ledger.RecordUsage(turnId, "dsh", 80, 10, 5, 0);
        ledger.RecordUsage(turnId, "dsh", 20);
        Assert.Equal(100, ledger.StatsForUser("u")?.ExactOutputTokens ?? ledger.StatsForBubble("b")!.ExactOutputTokens);
        Assert.Equal(100, ledger.LaneStatsForBubble("b", "dsh")!.ExactOutputTokens);
        Assert.Equal(10, ledger.LaneStatsForBubble("b", "dsh")!.InputTokens);
    }

    [Fact]
    public void Ledger_ForgetAndOverflowDropLaneStats()
    {
        var ledger = new TurnStatsLedger();
        var turnId = Guid.NewGuid();
        ledger.Register(turnId, "u1", new[] { "b1" }, null);
        ledger.RecordLaneDelta(turnId, "pi", new[] { "你好" });
        Assert.NotNull(ledger.LaneStatsForBubble("b1", "pi"));

        ledger.Forget(turnId);
        Assert.Null(ledger.LaneStatsForBubble("b1", "pi"));
        Assert.Null(ledger.LaneStats(turnId, "pi"));
        Assert.Null(ledger.StatsForBubble("b1"));

        var firstTurn = Guid.Empty;
        for (var index = 0; index < TurnStatsLedger.Capacity + 2; index++)
        {
            var id = Guid.NewGuid();
            if (index == 0) firstTurn = id;
            ledger.Register(id, $"u{index}", new[] { $"b{index}" }, null);
            ledger.RecordLaneDelta(id, "pi", new[] { "你好" });
        }

        // 最旧一轮的分栏账随淘汰清掉
        Assert.Null(ledger.LaneStats(firstTurn, "pi"));
    }
}
