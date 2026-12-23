using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MessageSearchTests
{
    private static CopilotMessage M(string id, MessageRole role, string content) => new()
    {
        Id = id,
        Role = role,
        Content = content,
    };

    [Fact]
    public void Search_EmptyQuery_ReturnsEmptyWithoutThrowing()
    {
        var messages = new[] { M("u1", MessageRole.User, "合同审查") };
        foreach (var query in new[] { null, "", "   ", "\t\n" })
        {
            var result = MessageSearch.Search(messages, query);
            Assert.False(result.HasQuery);
            Assert.Empty(result.Tokens);
            Assert.Empty(result.Hits);
            Assert.Equal(1, result.LoadedCount);
            Assert.Equal(0, result.SearchedCount);
        }
    }

    [Fact]
    public void Search_NullOrEmptyMessages_ReturnsEmpty()
    {
        var nullResult = MessageSearch.Search(null, "合同");
        Assert.Empty(nullResult.Hits);
        Assert.Equal(0, nullResult.LoadedCount);
        Assert.True(nullResult.HasQuery);

        var emptyResult = MessageSearch.Search(Array.Empty<CopilotMessage>(), "合同");
        Assert.Empty(emptyResult.Hits);
        Assert.Equal(0, emptyResult.LoadedCount);
    }

    [Fact]
    public void Search_CaseInsensitiveByDefault_CaseSensitiveOptIn()
    {
        var messages = new[] { M("a1", MessageRole.Assistant, "Contract Breach Clause") };

        var insensitive = MessageSearch.Search(messages, "contract");
        Assert.Single(insensitive.Hits);

        var sensitiveMiss = MessageSearch.Search(messages, "contract", caseSensitive: true);
        Assert.Empty(sensitiveMiss.Hits);

        var sensitiveHit = MessageSearch.Search(messages, "Contract", caseSensitive: true);
        Assert.Single(sensitiveHit.Hits);
    }

    [Fact]
    public void Search_MultiToken_RequiresAllTokensInSameMessage()
    {
        var messages = new[]
        {
            M("both", MessageRole.Assistant, "合同约定的违约金过高时可以请求调整"),
            M("one", MessageRole.Assistant, "合同起草要点"),
        };
        var result = MessageSearch.Search(messages, "合同 违约金");
        Assert.Equal(new[] { "合同", "违约金" }, result.Tokens);
        Assert.All(result.Hits, h => Assert.Equal("both", h.MessageId));
        Assert.Equal(2, result.Hits.Count); // one occurrence per token, in document order
        Assert.True(result.Hits[0].Start < result.Hits[1].Start);
        Assert.Equal(new[] { 0, 1 }, result.Hits.Select(h => h.OccurrenceIndex).ToArray());
        Assert.All(result.Hits, h => Assert.Equal(2, h.OccurrenceTotal));
    }

    [Fact]
    public void Search_AssistantMarkdownStripped_UserTextVerbatim()
    {
        var messages = new[]
        {
            M("a1", MessageRole.Assistant, "**民法典**第[合同](https://example.com)编 `违约` 责任"),
            M("u1", MessageRole.User, "**原样输入**的合同"),
        };

        var stripped = MessageSearch.Search(messages, "民法典 违约");
        Assert.Equal(new[] { "a1", "a1" }, stripped.Hits.Select(h => h.MessageId).ToArray());
        Assert.DoesNotContain("**", stripped.Hits[0].Snippet);
        Assert.DoesNotContain("https://", stripped.Hits[0].Snippet);

        // Markdown markers typed literally do not match assistant text after stripping…
        var literalAssistant = MessageSearch.Search(messages, "**民法典**");
        Assert.Empty(literalAssistant.Hits);
        // …but user text is rendered verbatim, so the same query matches the user bubble.
        var literalUser = MessageSearch.Search(messages, "**原样输入**");
        Assert.Single(literalUser.Hits);
        Assert.Equal("u1", literalUser.Hits[0].MessageId);
    }

    [Fact]
    public void Search_OccurrenceOrderAndTotal()
    {
        var messages = new[] { M("a1", MessageRole.Assistant, "aXaXa") };
        var result = MessageSearch.Search(messages, "a");
        Assert.Equal(3, result.Hits.Count);
        Assert.Equal(new[] { 0, 2, 4 }, result.Hits.Select(h => h.Start).ToArray());
        Assert.Equal(new[] { 0, 1, 2 }, result.Hits.Select(h => h.OccurrenceIndex).ToArray());
        Assert.All(result.Hits, h => Assert.Equal(3, h.OccurrenceTotal));
    }

    [Fact]
    public void Search_OccurrenceIndexIsGlobalAcrossMessages()
    {
        var messages = new[]
        {
            M("m1", MessageRole.User, "合同 合同"),
            M("m2", MessageRole.Assistant, "无关"),
            M("m3", MessageRole.Assistant, "合同"),
        };
        var result = MessageSearch.Search(messages, "合同");
        Assert.Equal(new[] { "m1", "m1", "m3" }, result.Hits.Select(h => h.MessageId).ToArray());
        Assert.Equal(new[] { 0, 1, 2 }, result.Hits.Select(h => h.OccurrenceIndex).ToArray());
        Assert.Equal(new[] { 0, 0, 2 }, result.Hits.Select(h => h.MessageIndex).ToArray());
        Assert.All(result.Hits, h => Assert.Equal(3, h.OccurrenceTotal));
    }

    [Fact]
    public void Search_OverlappingTokens_KeepSingleNonOverlappingOccurrence()
    {
        var messages = new[] { M("a1", MessageRole.Assistant, "合同法") };
        var result = MessageSearch.Search(messages, "合同 合同法");
        var hit = Assert.Single(result.Hits);
        Assert.Equal(0, hit.Start);
        Assert.Equal(3, hit.Length); // longer token wins at the same start
        Assert.Equal("合同法", hit.Snippet.Substring(hit.SnippetStart, hit.SnippetLength));
    }

    [Fact]
    public void Search_RepeatedToken_CapsHitsPerMessageAndFlagsTruncated()
    {
        var content = string.Concat(System.Linq.Enumerable.Repeat("合同 ", 80));
        var result = MessageSearch.Search(new[] { M("a1", MessageRole.Assistant, content) }, "合同");
        Assert.Equal(MessageSearch.MaxHitsPerMessage, result.Hits.Count);
        Assert.True(result.Truncated);
        Assert.All(result.Hits, h => Assert.Equal(MessageSearch.MaxHitsPerMessage, h.OccurrenceTotal));
        Assert.Equal(MessageSearch.MaxHitsPerMessage - 1, result.Hits[^1].OccurrenceIndex);
    }

    [Fact]
    public void Search_LongText_ScansOnlyUpToMaxTextChars()
    {
        var before = new string('x', MessageSearch.MaxTextChars + 10);
        var messages = new[]
        {
            M("long", MessageRole.Assistant, before + "needle"),
            M("short", MessageRole.User, "needle"),
        };

        var result = MessageSearch.Search(messages, "needle");
        var hit = Assert.Single(result.Hits);
        Assert.Equal("short", hit.MessageId); // tail past the cap is not scanned
        Assert.True(result.Truncated);
        Assert.Equal(2, result.SearchedCount);
        Assert.Equal(2, result.LoadedCount);
    }

    [Fact]
    public void Search_SkipsToolMessages_ButCountsLoadedMessages()
    {
        var messages = new[]
        {
            M("u1", MessageRole.User, "请检索法条"),
            M("t1", MessageRole.Tool, "检索结果：民法典第五百七十七条"),
            M("a1", MessageRole.Assistant, "根据民法典第五百七十七条…"),
        };

        var toolOnly = MessageSearch.Search(messages, "五百七十七");
        Assert.Single(toolOnly.Hits); // only the assistant row (tool rows are collapsed/truncated)
        Assert.Equal("a1", toolOnly.Hits[0].MessageId);
        Assert.Equal(3, toolOnly.LoadedCount);
        Assert.Equal(2, toolOnly.SearchedCount);

        var toolName = MessageSearch.Search(messages, "检索结果");
        Assert.Empty(toolName.Hits);
    }

    [Fact]
    public void Search_Snippet_IsSingleLineAndOffsetsPointAtMatch()
    {
        var filler = string.Concat(System.Linq.Enumerable.Repeat("前文内容 ", 30));
        var content = filler + "**关键条款**\n\n" + filler;
        var result = MessageSearch.Search(new[] { M("a1", MessageRole.Assistant, content) }, "关键条款");
        var hit = Assert.Single(result.Hits);
        Assert.DoesNotContain("\n", hit.Snippet);
        Assert.StartsWith("…", hit.Snippet);
        Assert.EndsWith("…", hit.Snippet);
        Assert.InRange(hit.SnippetStart, 0, hit.Snippet.Length - hit.SnippetLength);
        Assert.Equal("关键条款", hit.Snippet.Substring(hit.SnippetStart, hit.SnippetLength));
        Assert.Equal("关键条款", MessageSearch.NormalizeSearchText(M("x", MessageRole.Assistant, content))
            .Substring(hit.Start, hit.Length));
    }

    [Fact]
    public void Search_NoMatch_KeepsLoadedCountForEmptyHint()
    {
        var messages = new[]
        {
            M("u1", MessageRole.User, "你好"),
            M("a1", MessageRole.Assistant, "您好，有什么可以帮您"),
        };
        var result = MessageSearch.Search(messages, "不存在的关键词");
        Assert.Empty(result.Hits);
        Assert.Equal(2, result.LoadedCount);
        Assert.Equal(2, result.SearchedCount);
        Assert.Equal("仅搜索已加载的 2 条消息", MessageSearch.EmptyHint(result.LoadedCount));
    }

    [Fact]
    public void Search_EmptyMessagesAfterNormalization_AreNotSearched()
    {
        var messages = new[]
        {
            M("blank", MessageRole.Assistant, "   \n\n  "),
            M("u1", MessageRole.User, "合同"),
        };
        var result = MessageSearch.Search(messages, "合同");
        Assert.Single(result.Hits);
        Assert.Equal(2, result.LoadedCount);
        Assert.Equal(1, result.SearchedCount);
    }

    [Fact]
    public void NormalizeSearchText_CollapsesWhitespaceAndKeepsCjkPunctuation()
    {
        var text = MessageSearch.NormalizeSearchText(
            M("a1", MessageRole.Assistant, "  第一行\n\n第二行\t**加粗**  结尾 "));
        Assert.Equal("第一行 第二行 加粗 结尾", text);
    }

    [Fact]
    public void Search_DeduplicatesTokensAndCapsAtMaxTokens()
    {
        var messages = new[] { M("u1", MessageRole.User, "合同 合同 付款") };
        var repeated = MessageSearch.Search(messages, "合同 合同 合同 付款");
        Assert.Equal(new[] { "合同", "付款" }, repeated.Tokens);
        // Dedupe must not double-count occurrences: 2x 合同 + 1x 付款 = 3 hits (same as a
        // single-token query for each word).
        Assert.Equal(3, repeated.Hits.Count);
        Assert.All(repeated.Hits, h => Assert.Equal("u1", h.MessageId));
        Assert.False(repeated.Truncated);

        // Case folding follows the caseSensitive flag for dedupe as well.
        var insensitive = MessageSearch.Search(messages, "合同 合同", caseSensitive: false);
        Assert.Single(insensitive.Tokens);
        var sensitiveUpper = MessageSearch.Search(new[] { M("u2", MessageRole.User, "Contract contract") }, "Contract contract", caseSensitive: true);
        Assert.Equal(2, sensitiveUpper.Tokens.Count);
        var sensitiveLower = MessageSearch.Search(new[] { M("u2", MessageRole.User, "Contract contract") }, "contract contract", caseSensitive: true);
        Assert.Single(sensitiveLower.Tokens);

        // Case-insensitive dedupe truly folds case (distinct spellings collapse to one token).
        var folded = MessageSearch.Search(new[] { M("u2", MessageRole.User, "Contract contract") }, "Contract contract", caseSensitive: false);
        Assert.Single(folded.Tokens);
        Assert.False(folded.Truncated);

        // Exactly MaxTokens distinct tokens is not truncated; the next distinct one is.
        var exactly = string.Join(' ', Enumerable.Range(0, MessageSearch.MaxTokens).Select(i => $"t{i}"));
        var atLimit = MessageSearch.Search(messages, exactly);
        Assert.Equal(MessageSearch.MaxTokens, atLimit.Tokens.Count);
        Assert.False(atLimit.Truncated);
        var query = string.Join(' ', Enumerable.Range(0, MessageSearch.MaxTokens + 1).Select(i => $"t{i}"));
        var capped = MessageSearch.Search(messages, query);
        Assert.Equal(MessageSearch.MaxTokens, capped.Tokens.Count);
        Assert.True(capped.Truncated);
        // Repetition after the cap must not flip the flag either way.
        Assert.True(MessageSearch.Search(messages, query + " t0 t0").Truncated);
        Assert.False(MessageSearch.Search(messages, exactly + " t0").Truncated);
    }

    [Fact]
    public void Search_RawIsCappedBeforeMarkdownStripping()
    {
        // "**a** " x 33000 = 198k raw chars but only ~66k normalized chars. If normalization ran
        // first the tail would survive (< MaxTextChars) and be found; capping the raw text first
        // cuts it at 100k so the unique tail is outside the window and Truncated is set.
        var head = string.Concat(Enumerable.Repeat("**a** ", 33000));
        var tail = "尾部唯一词";
        var messages = new[] { M("a1", MessageRole.Assistant, head + tail) };
        var result = MessageSearch.Search(messages, tail);
        Assert.Empty(result.Hits);
        Assert.True(result.Truncated);
        Assert.Equal(1, result.SearchedCount);
        // Control: the same tail inside the raw window is still searched after markdown stripping.
        var shortMsg = new[] { M("a2", MessageRole.Assistant, "**a** " + tail) };
        Assert.Single(MessageSearch.Search(shortMsg, tail).Hits);
    }

    [Fact]
    public void EmptyHint_FormatsLoadedCount()
    {
        Assert.Equal("仅搜索已加载的 0 条消息", MessageSearch.EmptyHint(0));
        Assert.Equal("仅搜索已加载的 12 条消息", MessageSearch.EmptyHint(12));
    }

    private static void AssertSameResult(MessageSearchResult expected, MessageSearchResult actual)
    {
        Assert.Equal(expected.Tokens, actual.Tokens);
        Assert.Equal(expected.LoadedCount, actual.LoadedCount);
        Assert.Equal(expected.SearchedCount, actual.SearchedCount);
        Assert.Equal(expected.Truncated, actual.Truncated);
        Assert.Equal(expected.HasQuery, actual.HasQuery);
        Assert.Equal(expected.Hits.Count, actual.Hits.Count);
        for (var i = 0; i < expected.Hits.Count; i++)
        {
            var e = expected.Hits[i];
            var a = actual.Hits[i];
            Assert.Equal(
                (e.MessageId, e.Role, e.MessageIndex, e.OccurrenceIndex, e.OccurrenceTotal,
                    e.Start, e.Length, e.Snippet, e.SnippetStart, e.SnippetLength),
                (a.MessageId, a.Role, a.MessageIndex, a.OccurrenceIndex, a.OccurrenceTotal,
                    a.Start, a.Length, a.Snippet, a.SnippetStart, a.SnippetLength));
        }
    }

    [Fact]
    public void SearchCached_MatchesUncachedResult_AndFillsCacheOncePerMessage()
    {
        var messages = new[]
        {
            M("a1", MessageRole.Assistant, "**合同** 第一条\n\n第二条 `违约金` 与 [链接](https://example.com)"),
            M("u1", MessageRole.User, " 合同   原样输入 "),
            M("t1", MessageRole.Tool, "合同 工具行"),
        };
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>();
        foreach (var query in new[] { "合同", "违约金", "条 合同", "不存在的词", "合同 合同" })
        {
            var expected = MessageSearch.Search(messages, query);
            var first = MessageSearch.SearchCached(messages, query, cache);
            var second = MessageSearch.SearchCached(messages, query, cache);
            AssertSameResult(expected, first);
            AssertSameResult(expected, second);
        }
        // Only user/assistant rows with a non-empty id enter the cache; tool rows are skipped.
        Assert.Equal(new[] { "a1", "u1" }, cache.Keys.OrderBy(k => k).ToArray());
    }

    [Fact]
    public void SearchCached_HitReusesEntryWhenContentReferenceAndRoleMatch()
    {
        var content = "**合同**";
        var message = M("a1", MessageRole.Assistant, content);
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>
        {
            ["a1"] = new MessageSearchTextCacheEntry(content, MessageRole.Assistant, "缓存代替文本", false),
        };

        var hit = Assert.Single(MessageSearch.SearchCached(new[] { message }, "缓存代替", cache).Hits);
        Assert.Equal("缓存代替文本", hit.Snippet);
        Assert.Single(cache);
        Assert.Same(content, cache["a1"].Content);
    }

    [Fact]
    public void SearchCached_InvalidatesWhenContentReplacedOrAppended()
    {
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>();
        var message = M("a1", MessageRole.Assistant, "旧合同");
        Assert.Single(MessageSearch.SearchCached(new[] { message }, "旧合同", cache).Hits);

        message.Content = "新合同";
        Assert.Empty(MessageSearch.SearchCached(new[] { message }, "旧合同", cache).Hits);
        Assert.Single(MessageSearch.SearchCached(new[] { message }, "新合同", cache).Hits);

        var streamed = M("a2", MessageRole.Assistant, "开头");
        Assert.Single(MessageSearch.SearchCached(new[] { streamed }, "开头", cache).Hits);
        streamed.AppendContent("合同");
        var appended = Assert.Single(MessageSearch.SearchCached(new[] { streamed }, "开头合同", cache).Hits);
        Assert.Equal("开头合同", appended.Snippet);
    }

    [Fact]
    public void SearchCached_InvalidatesWhenRoleChangesWithSameContentReference()
    {
        var content = "**原样**";
        var message = M("x", MessageRole.User, content);
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>();
        Assert.Single(MessageSearch.SearchCached(new[] { message }, "**原样**", cache).Hits); // user is verbatim

        message.Role = MessageRole.Assistant; // same Content instance, different normalization
        Assert.Empty(MessageSearch.SearchCached(new[] { message }, "**原样**", cache).Hits);
        Assert.Single(MessageSearch.SearchCached(new[] { message }, "原样", cache).Hits);
    }

    [Fact]
    public void SearchCached_SkipsNullOrEmptyMessageIds()
    {
        var messages = new[]
        {
            M("", MessageRole.User, "合同"),
            M(null!, MessageRole.Assistant, "**合同**"),
        };
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>();
        var result = MessageSearch.SearchCached(messages, "合同", cache);
        Assert.Equal(2, result.Hits.Count);
        Assert.Empty(cache);
    }

    [Fact]
    public void SearchCached_MatchesUncachedForCappedLongMessage()
    {
        var head = string.Concat(Enumerable.Repeat("**a** ", 33000));
        var messages = new[] { M("long", MessageRole.Assistant, head + "尾部唯一词") };
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>();
        foreach (var query in new[] { "尾部唯一词", "a" })
        {
            var expected = MessageSearch.Search(messages, query);
            var first = MessageSearch.SearchCached(messages, query, cache);
            var second = MessageSearch.SearchCached(messages, query, cache);
            AssertSameResult(expected, first);
            AssertSameResult(expected, second);
            Assert.True(expected.Truncated);
        }
    }

    [Fact]
    public void SearchCached_NullCacheFallsBackToUncachedBehavior()
    {
        var messages = new[] { M("u1", MessageRole.User, "合同") };
        AssertSameResult(
            MessageSearch.Search(messages, "合同"),
            MessageSearch.SearchCached(messages, "合同", null));
        AssertSameResult(
            MessageSearch.Search(messages, "合同", caseSensitive: true),
            MessageSearch.SearchCached(messages, "合同", null, caseSensitive: true));
    }
}
