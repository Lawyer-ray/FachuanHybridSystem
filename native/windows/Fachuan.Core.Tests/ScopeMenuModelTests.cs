using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class ScopeMenuModelTests
{
    private static ScopeOption Case(long id, string? name = null) => new()
    {
        Id = $"case:{id}",
        Kind = "case",
        Name = name ?? $"示例案件{id}",
    };

    private static ScopeOption Contract(long id, string? name = null) => new()
    {
        Id = $"contract:{id}",
        Kind = "contract",
        Name = name ?? $"示例合同{id}",
    };

    [Fact]
    public void Build_EmptyAndNull_IsEmptyWithNoHint()
    {
        var empty = ScopeMenuModel.Build(Array.Empty<ScopeOption>());
        Assert.True(empty.IsEmpty);
        Assert.False(empty.IsTruncated);
        Assert.Empty(empty.Groups);
        Assert.Equal(0, empty.TotalCount);
        Assert.Equal(0, empty.HiddenCount);
        Assert.Equal("", empty.TruncateHint);

        var nullModel = ScopeMenuModel.Build(null);
        Assert.True(nullModel.IsEmpty);
        Assert.Equal("", nullModel.TruncateHint);
    }

    [Fact]
    public void Build_GroupsCasesThenContractsWithLabels()
    {
        var model = ScopeMenuModel.Build(new[]
        {
            Contract(2, "示例合同二"),
            Case(1, "示例案件一"),
            Contract(3, "示例合同三"),
        });

        Assert.Equal(2, model.Groups.Count);
        Assert.Equal(ScopeKind.Case, model.Groups[0].Kind);
        Assert.Equal(ScopeMenuModel.CasesLabel, model.Groups[0].Label);
        Assert.Equal("按案件新建…", model.Groups[0].Label);
        Assert.Single(model.Groups[0].Items);
        Assert.Equal(1, model.Groups[0].Items[0].RefId);
        Assert.Equal("示例案件一", model.Groups[0].Items[0].Name);

        Assert.Equal(ScopeKind.Contract, model.Groups[1].Kind);
        Assert.Equal("按合同新建…", model.Groups[1].Label);
        Assert.Equal(new long[] { 2, 3 }, model.Groups[1].Items.Select(i => i.RefId).ToArray());
        Assert.Equal(3, model.TotalCount);
        Assert.False(model.IsTruncated);
    }

    [Fact]
    public void Build_ExactlyAtLimit_IsNotTruncated()
    {
        var options = Enumerable.Range(1, 15).Select(i => Case(i)).ToList();

        var model = ScopeMenuModel.Build(options);

        Assert.Single(model.Groups);
        Assert.Equal(15, model.Groups[0].Items.Count);
        Assert.Equal(15, model.Groups[0].TotalCount);
        Assert.Equal(0, model.Groups[0].HiddenCount);
        Assert.False(model.Groups[0].IsTruncated);
        Assert.Equal("", model.Groups[0].TruncateHint);
        Assert.False(model.IsTruncated);
        Assert.Equal("", model.TruncateHint);
    }

    [Fact]
    public void Build_OverLimit_TruncatesPerGroupAndEmitsHint()
    {
        var options = Enumerable.Range(1, 20).Select(i => Case(i))
            .Concat(Enumerable.Range(1, 17).Select(i => Contract(i)))
            .ToList();

        var model = ScopeMenuModel.Build(options);

        Assert.Equal(2, model.Groups.Count);
        Assert.Equal(15, model.Groups[0].Items.Count);
        Assert.Equal(20, model.Groups[0].TotalCount);
        Assert.Equal(5, model.Groups[0].HiddenCount);
        Assert.True(model.Groups[0].IsTruncated);
        Assert.Equal("还有 5 个，请用 Ctrl+K 搜索或缩小范围", model.Groups[0].TruncateHint);

        Assert.Equal(15, model.Groups[1].Items.Count);
        Assert.Equal(17, model.Groups[1].TotalCount);
        Assert.Equal(2, model.Groups[1].HiddenCount);
        Assert.Equal("还有 2 个，请用 Ctrl+K 搜索或缩小范围", model.Groups[1].TruncateHint);

        Assert.Equal(37, model.TotalCount);
        Assert.Equal(7, model.HiddenCount);
        Assert.True(model.IsTruncated);
        Assert.Equal("还有 7 个，请用 Ctrl+K 搜索或缩小范围", model.TruncateHint);
    }

    [Fact]
    public void Build_OverLimitKeepsFirstItemsInOrder()
    {
        var options = Enumerable.Range(1, 18).Select(i => Case(i)).ToList();

        var model = ScopeMenuModel.Build(options);

        Assert.Equal(Enumerable.Range(1, 15).Select(i => (long)i).ToArray(),
            model.Groups[0].Items.Select(i => i.RefId).ToArray());
        Assert.Equal("还有 3 个，请用 Ctrl+K 搜索或缩小范围", model.TruncateHint);
    }

    [Fact]
    public void Build_InvalidIdsAreSkippedAndDoNotConsumeCapacity()
    {
        var options = new List<ScopeOption>();
        for (var i = 0; i < 15; i++) options.Add(new ScopeOption { Id = "case:abc", Kind = "case", Name = $"坏{i}" });
        for (var i = 1; i <= 16; i++) options.Add(Case(i));

        var model = ScopeMenuModel.Build(options);

        Assert.Single(model.Groups);
        Assert.Equal(15, model.Groups[0].Items.Count);
        Assert.Equal(16, model.Groups[0].TotalCount);
        Assert.Equal(1, model.Groups[0].HiddenCount);
        Assert.Equal(1, model.Groups[0].Items[0].RefId);
        Assert.Equal(15, model.Groups[0].Items[^1].RefId);
        Assert.Equal("还有 1 个，请用 Ctrl+K 搜索或缩小范围", model.TruncateHint);
    }

    [Fact]
    public void Build_IgnoresUnknownKindsAndMissingIds()
    {
        var options = new List<ScopeOption>
        {
            new() { Id = "matter:9", Kind = "matter", Name = "未知类型" },
            new() { Id = "case:5", Kind = "case", Name = "示例案件五" },
            new() { Id = "", Kind = "case", Name = "无编号" },
        };

        var model = ScopeMenuModel.Build(options);

        Assert.Single(model.Groups);
        Assert.Equal(ScopeKind.Case, model.Groups[0].Kind);
        Assert.Single(model.Groups[0].Items);
        Assert.Equal("示例案件五", model.Groups[0].Items[0].Name);
        Assert.Equal(1, model.TotalCount);
        Assert.False(model.IsTruncated);
    }

    [Fact]
    public void Build_CustomLimitAndNonPositiveLimitDisablesCap()
    {
        var options = Enumerable.Range(1, 5).Select(i => Contract(i)).ToList();

        var capped = ScopeMenuModel.Build(options, limit: 2);
        Assert.Equal(2, capped.Groups[0].Items.Count);
        Assert.Equal(3, capped.Groups[0].HiddenCount);
        Assert.Equal("还有 3 个，请用 Ctrl+K 搜索或缩小范围", capped.TruncateHint);

        var uncapped = ScopeMenuModel.Build(options, limit: 0);
        Assert.Equal(5, uncapped.Groups[0].Items.Count);
        Assert.False(uncapped.IsTruncated);
        Assert.Equal("", uncapped.TruncateHint);
    }

    [Fact]
    public void FormatTruncateHint_NonPositiveIsEmpty()
    {
        Assert.Equal("", ScopeMenuModel.FormatTruncateHint(0));
        Assert.Equal("", ScopeMenuModel.FormatTruncateHint(-3));
        Assert.Equal("还有 1 个，请用 Ctrl+K 搜索或缩小范围", ScopeMenuModel.FormatTruncateHint(1));
    }

    [Fact]
    public void ScopeMenuItem_ToScope_CarriesKindIdAndTitle()
    {
        var model = ScopeMenuModel.Build(new[] { Case(7, "示例案件七") });
        var scope = model.Groups[0].Items[0].ToScope(model.Groups[0].Kind);

        Assert.Equal(ScopeKind.Case, scope.Kind);
        Assert.Equal(7, scope.RefId);
        Assert.Equal("示例案件七", scope.Title);
        Assert.Equal("case", scope.Origin);
    }
}
