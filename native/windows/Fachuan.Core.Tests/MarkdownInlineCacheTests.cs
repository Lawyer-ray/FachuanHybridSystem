using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MarkdownInlineCacheTests
{
    [Fact]
    public void SameTextAndKnown_ReturnsCachedInstance()
    {
        var cache = new MarkdownInlineCache();
        var known = new HashSet<int> { 1 };
        var a = cache.GetOrParse("你好 **世界**", known);
        var b = cache.GetOrParse("你好 **世界**", known);
        Assert.Same(a, b);
        Assert.Equal(1, cache.Count);
    }

    [Fact]
    public void KnownSetChange_FlipsUnknownCitationToCitation()
    {
        var cache = new MarkdownInlineCache();
        var without = cache.GetOrParse("见[K9]", new HashSet<int>());
        Assert.DoesNotContain(without, s => s.Style == InlineStyle.Citation);

        var with = cache.GetOrParse("见[K9]", new HashSet<int> { 9 });
        Assert.Contains(with, s => s.Style == InlineStyle.Citation && s.CiteNo == 9);
    }

    [Fact]
    public void KnownKey_IsOrderIndependent()
    {
        var cache = new MarkdownInlineCache();
        var first = cache.GetOrParse("见[K1][K2]", new HashSet<int> { 1, 2 });
        var second = cache.GetOrParse("见[K1][K2]", new HashSet<int> { 2, 1 });
        Assert.Same(first, second);
        Assert.Equal(1, cache.Count);
    }

    [Fact]
    public void EntryAndCharBounds_ClearCache()
    {
        var cache = new MarkdownInlineCache();
        for (var i = 0; i < MarkdownInlineCache.MaxEntries + 100; i++)
        {
            cache.GetOrParse($"text-{i}", null);
        }
        Assert.True(cache.Count <= MarkdownInlineCache.MaxEntries);

        var big = new string('a', 4000);
        for (var i = 0; i < 20; i++)
        {
            cache.GetOrParse(big + i, null);
        }
        Assert.True(cache.Count * 4000 <= MarkdownInlineCache.MaxTotalChars + 4000);
    }

    [Fact]
    public void OversizedSource_BypassesCache()
    {
        var cache = new MarkdownInlineCache();
        var source = new string('a', MarkdownInlineCache.MaxSingleChars + 1);
        var spans = cache.GetOrParse(source, null);
        Assert.Equal(0, cache.Count);
        Assert.Equal(source.Length, spans[0].Text.Length);
    }

    [Fact]
    public void Clear_ResetsCount()
    {
        var cache = new MarkdownInlineCache();
        cache.GetOrParse("abc", null);
        Assert.Equal(1, cache.Count);
        cache.Clear();
        Assert.Equal(0, cache.Count);
    }
}
