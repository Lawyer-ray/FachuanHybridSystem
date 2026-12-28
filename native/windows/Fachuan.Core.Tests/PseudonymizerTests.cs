using System.Security.Cryptography;
using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Parity coverage for the Mac LocalPseudonymizer port: placeholder protocol, outbound priority
/// and real check-digit validation, AES-GCM seal/unseal, schema fail-closed validation and the
/// streaming holdback de-pseudonymizer. Every sample below is obviously fabricated (test-only
/// 000/900001 prefixes) and must never be replaced with real data.
/// </summary>
public class PseudonymizerTests
{
    private const string ValidId = "000101" + "19900101" + "001X";
    private const string InvalidId = "000101" + "19900101" + "0010";
    private const string ValidCreditCode = "90000100" + "M000100Y" + "4D";
    private const string InvalidCreditCode = "90000100" + "M000100Y" + "4E";
    private const string ValidBankCard = "0000" + "0000" + "0000" + "0000";
    private const string InvalidBankCard = "0000" + "0000" + "0000" + "0001";
    private const string ValidPhone = "130" + "0000" + "0000";

    private static string FeedRuneByRune(string text, StreamingDePseudonymizer de)
    {
        var output = new StringBuilder();
        foreach (var rune in text.EnumerateRunes()) output.Append(de.Consume(rune.ToString()));
        output.Append(de.Finish());
        return output.ToString();
    }

    private static void AssertInvalidSchema(Action action)
    {
        var error = Assert.Throws<PseudonymizerError>(action);
        Assert.Equal(PseudonymizerErrorKind.InvalidSchema, error.Kind);
    }

    private static void AssertSameMap(PseudonymSessionMap expected, PseudonymSessionMap actual)
    {
        Assert.Equal(expected.SchemaVersion, actual.SchemaVersion);
        Assert.Equal(expected.Forward.Count, actual.Forward.Count);
        Assert.Equal(expected.Reverse.Count, actual.Reverse.Count);
        foreach (var (entity, placeholder) in expected.Forward)
        {
            Assert.Equal(placeholder, actual.Forward[entity]);
        }
        foreach (var (placeholder, entity) in expected.Reverse)
        {
            Assert.Equal(entity, actual.Reverse[placeholder]);
        }
    }

    // MARK: - Outbound

    [Fact]
    public void PlaceholderFormatAndDeterministicOrdinalsPerCategory()
    {
        var map = new PseudonymSessionMap();
        Assert.Equal("[公司_甲]", map.Register("示例甲公司", PseudonymCategory.Organization));
        Assert.Equal("[公司_乙]", map.Register("示例乙公司", PseudonymCategory.Organization));
        Assert.Equal("[自然人_甲]", map.Register("示例自然人甲", PseudonymCategory.Person));
        Assert.Equal("[自然人_乙]", map.Register("示例自然人乙", PseudonymCategory.Person));
        Assert.Equal("[证件号_01]", map.Register(ValidId, PseudonymCategory.IdNumber));
        Assert.Equal("[信用代码_01]", map.Register(ValidCreditCode, PseudonymCategory.CreditCode));
        Assert.Equal("[银行卡_01]", map.Register(ValidBankCard, PseudonymCategory.BankCard));
        Assert.Equal("[手机号_01]", map.Register(ValidPhone, PseudonymCategory.Phone));
        Assert.Equal("[保护词_01]", map.Register("手动保护对象", PseudonymCategory.Custom));
        // Same entity reuses its placeholder: no new ordinal, no table growth.
        Assert.Equal("[公司_甲]", map.Register("示例甲公司", PseudonymCategory.Organization));
        Assert.Equal(9, map.Reverse.Count);
        Assert.Equal("由示例甲公司与示例自然人乙承担", map.Restore("由[公司_甲]与[自然人_乙]承担"));
    }

    [Fact]
    public void PseudonymizeDetectsIdCreditPhoneBankAndRejectsBadChecksums()
    {
        var text = $"证件 {ValidId}，信用代码 {ValidCreditCode}，手机 {ValidPhone}，账户 {ValidBankCard}。"
            + $"错误证件 {InvalidId}、错误代码 {InvalidCreditCode} 与错误账户 {InvalidBankCard} 不替换。";
        var result = LocalPseudonymizer.Pseudonymize(text);
        Assert.Equal(
            "证件 [证件号_01]，信用代码 [信用代码_01]，手机 [手机号_01]，账户 [银行卡_01]。"
                + $"错误证件 {InvalidId}、错误代码 {InvalidCreditCode} 与错误账户 {InvalidBankCard} 不替换。",
            result.OutgoingText);
        Assert.Equal(
            new[]
            {
                PseudonymCategory.IdNumber,
                PseudonymCategory.CreditCode,
                PseudonymCategory.Phone,
                PseudonymCategory.BankCard,
            },
            result.Replacements.Select(r => r.Category).ToArray());
        Assert.Equal(
            new[] { "[证件号_01]", "[信用代码_01]", "[手机号_01]", "[银行卡_01]" },
            result.Replacements.Select(r => r.Placeholder).ToArray());
        Assert.Equal(text, result.UpdatedMap.Restore(result.OutgoingText));
        Assert.Equal("[证件号_01]", result.UpdatedMap.Forward[ValidId]);
        Assert.DoesNotContain(ValidId, result.OutgoingText, StringComparison.Ordinal);
        Assert.DoesNotContain(ValidCreditCode, result.OutgoingText, StringComparison.Ordinal);
        Assert.DoesNotContain(ValidPhone, result.OutgoingText, StringComparison.Ordinal);
        Assert.DoesNotContain(ValidBankCard, result.OutgoingText, StringComparison.Ordinal);
    }

    [Fact]
    public void ManualTermsUseLongestPrefixAndOutrankValidators()
    {
        var text = $"示例甲公司与示例乙公司约定联系 {ValidPhone}。";
        var result = LocalPseudonymizer.Pseudonymize(
            text,
            manualTerms: new[] { "示例甲", "示例甲公司", "示例乙公司", ValidPhone });
        Assert.Equal("[保护词_01]与[保护词_02]约定联系 [保护词_03]。", result.OutgoingText);
        Assert.Equal(
            new[] { PseudonymCategory.Custom, PseudonymCategory.Custom, PseudonymCategory.Custom },
            result.Replacements.Select(r => r.Category).ToArray());
        Assert.False(result.UpdatedMap.Forward.ContainsKey("示例甲"));
        Assert.Equal("[保护词_01]", result.UpdatedMap.Forward["示例甲公司"]);
        Assert.Equal("[保护词_03]", result.UpdatedMap.Forward[ValidPhone]);
    }

    [Fact]
    public void InjectedEntitiesReusePlaceholderAcrossTurns()
    {
        var entities = new[]
        {
            new PseudonymEntity("示例甲公司", PseudonymCategory.Organization),
            new PseudonymEntity("示例自然人甲", PseudonymCategory.Person),
        };
        var first = LocalPseudonymizer.Pseudonymize(
            "示例甲公司与示例自然人甲通话。", map: null, entities: entities);
        Assert.Equal("[公司_甲]与[自然人_甲]通话。", first.OutgoingText);
        var second = LocalPseudonymizer.Pseudonymize(
            "再次确认示例自然人甲及示例甲公司的意见。", map: first.UpdatedMap, entities: entities);
        Assert.Equal("再次确认[自然人_甲]及[公司_甲]的意见。", second.OutgoingText);
        Assert.Equal(2, second.UpdatedMap.Reverse.Count);
        Assert.Equal(2, second.UpdatedMap.Forward.Count);
        var third = LocalPseudonymizer.Pseudonymize(
            "示例乙公司",
            map: second.UpdatedMap,
            entities: entities.Append(new PseudonymEntity("示例乙公司", PseudonymCategory.Organization)).ToArray());
        Assert.Equal("[公司_乙]", third.OutgoingText);
        Assert.Equal(3, third.UpdatedMap.Reverse.Count);
    }

    [Fact]
    public void RegexValidatorsOutrankInjectedEntities()
    {
        var entities = new[]
        {
            new PseudonymEntity(ValidPhone, PseudonymCategory.Person),
            new PseudonymEntity(ValidId, PseudonymCategory.Organization),
        };
        var result = LocalPseudonymizer.Pseudonymize(
            $"{ValidPhone} / {ValidId}", entities: entities);
        Assert.Equal("[手机号_01] / [证件号_01]", result.OutgoingText);
        Assert.Equal(
            new[] { PseudonymCategory.Phone, PseudonymCategory.IdNumber },
            result.Replacements.Select(r => r.Category).ToArray());
    }

    [Fact]
    public void PlainTextDatesCaseNumbersAndAmountsAreNotPseudonymized()
    {
        var text = "2026年12月27日，案号（20XX）粤01民初某某号，金额 1000000000000 元。";
        var result = LocalPseudonymizer.Pseudonymize(text);
        Assert.Equal(text, result.OutgoingText);
        Assert.Empty(result.Replacements);
        Assert.Empty(result.UpdatedMap.Forward);
    }

    [Fact]
    public void EmptyInputAndCallerMapAreLeftUntouched()
    {
        var empty = LocalPseudonymizer.Pseudonymize(string.Empty);
        Assert.Equal(string.Empty, empty.OutgoingText);
        Assert.Empty(empty.Replacements);
        Assert.Empty(empty.UpdatedMap.Forward);

        var callerMap = new PseudonymSessionMap();
        var result = LocalPseudonymizer.Pseudonymize(ValidPhone, map: callerMap);
        Assert.Equal("[手机号_01]", result.OutgoingText);
        Assert.Empty(callerMap.Forward);
        Assert.Single(result.UpdatedMap.Forward);
    }

    [Fact]
    public void CjkAndEmojiOffsetsSurvivePseudonymizeAndRestore()
    {
        var text = $"😀前置😀 {ValidPhone} 中间🎉 {ValidId} 尾😀";
        var result = LocalPseudonymizer.Pseudonymize(text);
        Assert.Equal("😀前置😀 [手机号_01] 中间🎉 [证件号_01] 尾😀", result.OutgoingText);
        Assert.Equal(new[] { ValidPhone, ValidId }, result.Replacements.Select(r => r.Original).ToArray());
        var restored = result.UpdatedMap.Restore(result.OutgoingText);
        Assert.Equal(text, restored);
        Assert.Equal(Encoding.UTF8.GetBytes(text), Encoding.UTF8.GetBytes(restored));
    }

    [Fact]
    public void RestoreReplacesOnlyKnownTokensAndKeepsUnknownOrDoubleBrackets()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        // Only the inner token matches; unknown brackets stay verbatim.
        Assert.Equal(
            "[示例甲公司] 与 [未登记标签] 保持原样",
            map.Restore("[[公司_甲]] 与 [未登记标签] 保持原样"));

        // The alternative 〖〗 delimiter is a valid token shape once round-tripped through validate().
        var alternate = new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = "〖公司_甲〗" },
            new Dictionary<string, string> { ["〖公司_甲〗"] = "示例" });
        alternate.Validate();
        Assert.Equal("见示例。", alternate.Restore("见〖公司_甲〗。"));
    }

    // MARK: - Placeholder protocol

    [Theory]
    [InlineData(PseudonymCategory.Organization, 1, "[公司_甲]")]
    [InlineData(PseudonymCategory.Organization, 10, "[公司_癸]")]
    [InlineData(PseudonymCategory.Person, 11, "[自然人_11]")]
    [InlineData(PseudonymCategory.IdNumber, 1, "[证件号_01]")]
    [InlineData(PseudonymCategory.Phone, 12, "[手机号_12]")]
    [InlineData(PseudonymCategory.Custom, 3, "[保护词_03]")]
    public void PlaceholderRoundTripsThroughOrdinalIndex(PseudonymCategory category, int index, string expected)
    {
        var placeholder = category.Placeholder(index);
        Assert.Equal(expected, placeholder);
        Assert.Equal(index, category.OrdinalIndex(placeholder)!.Value);
        Assert.Null(category.OrdinalIndex("[别类_01]"));
    }

    // MARK: - Check digits

    [Theory]
    [InlineData("00010119900101001X", true)]
    [InlineData("00010119900101001x", true)]
    [InlineData("000101199001010010", false)]
    [InlineData("0001011990010100", false)]
    [InlineData("00010119900101001A", false)]
    public void IdNumberValidatorChecksMod11CheckDigit(string value, bool expected) =>
        Assert.Equal(expected, LocalPseudonymizer.IsValidIdNumber(value));

    [Theory]
    [InlineData("90000100M000100Y4D", true)]
    [InlineData("90000100M000100Y4d", true)]
    [InlineData("90000100M000100Y4E", false)]
    [InlineData("90000100M000100Y4", false)]
    [InlineData("90000100I000100Y4D", false)]
    public void CreditCodeValidatorChecksMod31CheckDigit(string value, bool expected) =>
        Assert.Equal(expected, LocalPseudonymizer.IsValidCreditCode(value));

    [Theory]
    [InlineData("0000000000000000", true)]
    [InlineData("0000000000000001", false)]
    [InlineData("000000000000", false)]
    [InlineData("4111111111111111", true)]
    [InlineData("4111111111111112", false)]
    [InlineData("0000000000000000000", true)]
    [InlineData("00000000000000000000", false)]
    public void BankCardValidatorChecksLuhnAndLength(string value, bool expected) =>
        Assert.Equal(expected, LocalPseudonymizer.IsValidBankCard(value));

    // MARK: - Streaming inbound

    [Fact]
    public void FifteenPlaceholdersStreamedRuneByRuneMatchRestoredTextByteForByte()
    {
        var entities = new[]
        {
            new PseudonymEntity("示例甲公司", PseudonymCategory.Organization),
            new PseudonymEntity("示例乙公司", PseudonymCategory.Organization),
            new PseudonymEntity("示例丙公司", PseudonymCategory.Organization),
            new PseudonymEntity("示例自然人甲", PseudonymCategory.Person),
            new PseudonymEntity("示例自然人乙", PseudonymCategory.Person),
        };
        var original = """
            # 并购意向备忘录
            示例甲公司拟与示例乙公司及示例丙公司签署框架协议，示例自然人甲代表示例甲公司出席，示例自然人乙为项目联系人。
            > 要点一：示例甲公司应在交割前向示例自然人甲提供清单；示例乙公司承担尽调费用。
            > 要点二：示例自然人乙须在期限内回复示例丙公司；示例甲公司保留解除权。
            > 要点三：由示例乙公司牵头与示例甲公司、示例丙公司核对 [附件](https://example.invalid/doc)。
            """;
        var result = LocalPseudonymizer.Pseudonymize(original, entities: entities);
        Assert.Equal(15, result.Replacements.Count);
        // 15 placeholders + 1 markdown link.
        Assert.Equal(16, result.OutgoingText.Count(c => c == '['));
        foreach (var entity in entities)
        {
            Assert.DoesNotContain(entity.Name, result.OutgoingText, StringComparison.Ordinal);
        }
        var de = new StreamingDePseudonymizer(result.UpdatedMap);
        var streamed = FeedRuneByRune(result.OutgoingText, de);
        Assert.Equal(Encoding.UTF8.GetBytes(original), Encoding.UTF8.GetBytes(streamed));
        Assert.Equal(original, streamed);
        Assert.Equal(string.Empty, de.Finish());
    }

    [Fact]
    public void StreamingRestoresPlaceholderSplitAcrossFramesWithoutLeak()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);

        var de = new StreamingDePseudonymizer(map);
        Assert.Equal("建议由", de.Consume("建议由[公"));
        Assert.Equal("示例甲公司", de.Consume("司_甲]"));
        Assert.Equal("承担", de.Consume("承担"));
        Assert.Equal(string.Empty, de.Finish());

        var instant = new StreamingDePseudonymizer(map);
        Assert.Equal("建议由示例甲公司承担", instant.Consume("建议由[公司_甲]承担"));

        var piecewise = new StreamingDePseudonymizer(map);
        var collected = new StringBuilder();
        foreach (var chunk in new[] { "建", "议", "[", "公", "司_", "甲", "]", "承担" })
        {
            var piece = piecewise.Consume(chunk);
            Assert.False(
                piece.Contains("公司_甲", StringComparison.Ordinal) || piece.Contains("[公", StringComparison.Ordinal),
                $"不得闪出半截占位符：{piece}");
            collected.Append(piece);
        }
        Assert.Equal("建议示例甲公司承担", collected.ToString());
        Assert.Equal(string.Empty, piecewise.Finish());
    }

    [Fact]
    public void StreamingLeavesMarkdownLinksAndUnknownBracketsUntouched()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        var de = new StreamingDePseudonymizer(map);
        var text = "详见 [示例协议文本](https://example.invalid/doc)、[未登记标签] 与 [公司_甲]。";
        var streamed = FeedRuneByRune(text, de);
        Assert.Equal("详见 [示例协议文本](https://example.invalid/doc)、[未登记标签] 与 示例甲公司。", streamed);

        var split = new StreamingDePseudonymizer(map);
        Assert.Equal("详见 ", split.Consume("详见 [示例"));
        Assert.Equal("[示例协议文本](url)", split.Consume("协议文本](url)"));
        Assert.Equal(string.Empty, split.Finish());
    }

    [Fact]
    public void StreamingHandlesAdjacentPlaceholdersAcrossChunkBoundaries()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        map.Register("示例自然人甲", PseudonymCategory.Person);

        var de = new StreamingDePseudonymizer(map);
        Assert.Equal("示例甲公司", de.Consume("[公司_甲][自然"));
        Assert.Equal("示例自然人甲，", de.Consume("人_甲]，["));
        Assert.Equal("示例甲公司", de.Consume("公司_甲]"));
        Assert.Equal(string.Empty, de.Finish());

        var sameFrame = new StreamingDePseudonymizer(map);
        Assert.Equal("示例甲公司示例自然人甲", sameFrame.Consume("[公司_甲][自然人_甲]"));
        Assert.Equal(string.Empty, sameFrame.Finish());
    }

    [Fact]
    public void StreamingFinishFlushesHoldbackAndLeavesNoResidue()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);

        var de = new StreamingDePseudonymizer(map);
        Assert.Equal("建议", de.Consume("建议[公"));
        Assert.Equal("[公", de.Finish());
        Assert.Equal(string.Empty, de.Finish());
        Assert.Equal("后续", de.Consume("后续"));

        var partial = new StreamingDePseudonymizer(map);
        Assert.Equal("尾", partial.Consume("尾[公司_甲"));
        Assert.Equal("[公司_甲", partial.Finish());
        Assert.Equal(string.Empty, partial.Finish());
    }

    [Fact]
    public void ClearSensitiveStateDropsHoldbackAndReverseMap()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        var de = new StreamingDePseudonymizer(map);
        Assert.Equal("建议", de.Consume("建议[公"));
        de.ClearSensitiveState();
        Assert.Equal(string.Empty, de.Finish());
        Assert.Equal("前缀[公司_甲]", de.Consume("前缀[公司_甲]"));
    }

    [Fact]
    public void AlternativeBracketDelimiterHoldsUntilClosedOrFinished()
    {
        var de = new StreamingDePseudonymizer();
        Assert.Equal("前", de.Consume("前〖未"));
        Assert.Equal("〖未闭合〗后", de.Consume("闭合〗后"));
        Assert.Equal(string.Empty, de.Finish());

        var unfinished = new StreamingDePseudonymizer();
        Assert.Equal("前", unfinished.Consume("前〖未"));
        Assert.Equal("〖未", unfinished.Finish());
        Assert.Equal(string.Empty, unfinished.Finish());
    }

    [Fact]
    public void OverlongOpenBracketFlushesWithoutUnboundedHoldback()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);

        var probe = new StreamingDePseudonymizer(map);
        // 22 UTF-8 bytes: still inside the 24-byte window, so it is retained.
        var underLimit = "[" + new string('说', 7);
        Assert.Equal(string.Empty, probe.Consume(underLimit));
        // 25 bytes: at or over the limit, flushed immediately.
        Assert.Equal(underLimit + "说", probe.Consume("说"));
        Assert.Equal(string.Empty, probe.Finish());

        var de = new StreamingDePseudonymizer(map);
        var noise = new string('说', 30);
        var input = "前文[" + noise + "[公司_甲]后文";
        var output = FeedRuneByRune(input, de);
        Assert.Equal("前文[" + noise + "示例甲公司后文", output);

        var link = new StreamingDePseudonymizer(map);
        var linkText = new string('链', 20);
        var linkOutput = FeedRuneByRune("[" + linkText + "](url)", link);
        Assert.Equal("[" + linkText + "](url)", linkOutput);
    }

    [Fact]
    public void StreamingWithEmptyMapPassesPlainTextThrough()
    {
        var de = new StreamingDePseudonymizer();
        Assert.Equal("[公司_甲] 普通文本", de.Consume("[公司_甲] 普通文本"));
        Assert.Equal(string.Empty, de.Finish());
    }

    [Fact]
    public void StreamingRestoresEmojiAndCjkChunksByteForByte()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        map.Register("示例自然人甲", PseudonymCategory.Person);
        var outgoing = "😀[公司_甲]🀄[自然人_甲]🎉";
        var de = new StreamingDePseudonymizer(map);
        var streamed = FeedRuneByRune(outgoing, de);
        var expected = "😀示例甲公司🀄示例自然人甲🎉";
        Assert.Equal(expected, streamed);
        Assert.Equal(Encoding.UTF8.GetBytes(expected), Encoding.UTF8.GetBytes(streamed));

        var split = new StreamingDePseudonymizer(map);
        var collected = split.Consume("😀[公司_") + split.Consume("甲]🀄[自然人") + split.Consume("_甲]🎉");
        Assert.Equal(expected, collected);
        Assert.Equal(string.Empty, split.Finish());
    }

    // MARK: - Map sealing and schema

    [Fact]
    public void SessionMapSealUnsealRoundTripAndRejectsWrongKeyOrAad()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        map.Register("示例自然人甲", PseudonymCategory.Person);
        map.Register(ValidId, PseudonymCategory.IdNumber);
        var key = RandomNumberGenerator.GetBytes(32);
        var sealedData = map.Seal(key, "acct-1:session-1");
        Assert.NotEmpty(sealedData);

        var unsealed = PseudonymSessionMap.Unseal(sealedData, key, "acct-1:session-1");
        AssertSameMap(map, unsealed);
        Assert.Equal("示例甲公司与示例自然人甲", unsealed.Restore("[公司_甲]与[自然人_甲]"));

        var wrongKey = RandomNumberGenerator.GetBytes(32);
        var wrongKeyError = Assert.Throws<PseudonymizerError>(
            () => PseudonymSessionMap.Unseal(sealedData, wrongKey, "acct-1:session-1"));
        Assert.Equal(PseudonymizerErrorKind.UnsealFailed, wrongKeyError.Kind);

        var wrongAadError = Assert.Throws<PseudonymizerError>(
            () => PseudonymSessionMap.Unseal(sealedData, key, "acct-1:session-2"));
        Assert.Equal(PseudonymizerErrorKind.UnsealFailed, wrongAadError.Kind);

        var tampered = (byte[])sealedData.Clone();
        tampered[^1] ^= 0xFF;
        var tamperedError = Assert.Throws<PseudonymizerError>(
            () => PseudonymSessionMap.Unseal(tampered, key, "acct-1:session-1"));
        Assert.Equal(PseudonymizerErrorKind.UnsealFailed, tamperedError.Kind);

        var shortError = Assert.Throws<PseudonymizerError>(
            () => PseudonymSessionMap.Unseal(new byte[4], key, "acct-1:session-1"));
        Assert.Equal(PseudonymizerErrorKind.UnsealFailed, shortError.Kind);

        // Fresh nonce per seal: the same map never yields identical ciphertext.
        Assert.NotEqual(sealedData, map.Seal(key, "acct-1:session-1"));
    }

    [Fact]
    public void SessionMapJsonRoundTripPreservesEntries()
    {
        var map = new PseudonymSessionMap();
        map.Register("示例甲公司", PseudonymCategory.Organization);
        map.Register(ValidPhone, PseudonymCategory.Phone);
        var decoded = PseudonymSessionMap.FromJson(map.ToJson());
        decoded.Validate();
        AssertSameMap(map, decoded);
        Assert.Equal("示例甲公司与" + ValidPhone, decoded.Restore("[公司_甲]与[手机号_01]"));
    }

    [Fact]
    public void SessionMapSchemaValidationAllowsEmptyAndRejectsMalformed()
    {
        var empty = new PseudonymSessionMap();
        empty.Validate();
        var key = RandomNumberGenerator.GetBytes(32);
        var sealedEmpty = empty.Seal(key, "acct:empty");
        AssertSameMap(empty, PseudonymSessionMap.Unseal(sealedEmpty, key, "acct:empty"));

        AssertInvalidSchema(() => new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = "[公司_甲]" },
            new Dictionary<string, string>()).Validate());
        AssertInvalidSchema(() => new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = "[公司_甲]" },
            new Dictionary<string, string> { ["[公司_甲]"] = "另一个示例" }).Validate());
        AssertInvalidSchema(() => new PseudonymSessionMap(
            new Dictionary<string, string> { [""] = "[公司_甲]" },
            new Dictionary<string, string> { ["[公司_甲]"] = "" }).Validate());
        AssertInvalidSchema(() => new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = "无括号" },
            new Dictionary<string, string> { ["无括号"] = "示例" }).Validate());
        var overlong = "[超长占位符_" + new string('甲', 10) + "]";
        AssertInvalidSchema(() => new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = overlong },
            new Dictionary<string, string> { [overlong] = "示例" }).Validate());

        var wrongVersion = PseudonymSessionMap.FromJson("{\"schemaVersion\":99,\"forward\":{},\"reverse\":{}}");
        AssertInvalidSchema(wrongVersion.Validate);
        var missingVersion = PseudonymSessionMap.FromJson("{\"forward\":{},\"reverse\":{}}");
        AssertInvalidSchema(missingVersion.Validate);

        var valid = new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = "[公司_甲]" },
            new Dictionary<string, string> { ["[公司_甲]"] = "示例" });
        valid.Validate();
    }

    [Fact]
    public void SessionMapSealRejectsInvalidSchemaBeforeEncrypting()
    {
        var broken = new PseudonymSessionMap(
            new Dictionary<string, string> { ["示例"] = "[公司_甲]" },
            new Dictionary<string, string>());
        AssertInvalidSchema(() => broken.Seal(RandomNumberGenerator.GetBytes(32), "acct:1"));
    }
}
