using System.Collections.ObjectModel;
using System.Collections.Specialized;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class SessionListSyncTests
{
    private static ObservableCollection<string> Shown(params string[] items) => new(items);

    private static List<string> Record(ObservableCollection<string> list)
    {
        var ops = new List<string>();
        list.CollectionChanged += (_, e) =>
        {
            ops.Add(e.Action switch
            {
                NotifyCollectionChangedAction.Add => $"Add {e.NewItems![0]}@{e.NewStartingIndex}",
                NotifyCollectionChangedAction.Remove => $"Remove {e.OldItems![0]}@{e.OldStartingIndex}",
                NotifyCollectionChangedAction.Move => $"Move {e.OldItems![0]} {e.OldStartingIndex}->{e.NewStartingIndex}",
                NotifyCollectionChangedAction.Replace => "Replace",
                NotifyCollectionChangedAction.Reset => "Reset",
                _ => e.Action.ToString(),
            });
        };
        return ops;
    }

    private static void Apply(ObservableCollection<string> shown, string[] wanted, List<string>? updates = null)
    {
        SessionListSync.Apply(shown, wanted, s => s, s => s, (a, b) => updates?.Add($"{a}->{b}"), w => w);
    }

    [Fact]
    public void OnlyWhatDiffers_IsRemovedMovedOrInserted_AndNoReset()
    {
        var shown = Shown("a", "b", "c", "d");
        var ops = Record(shown);
        Apply(shown, new[] { "d", "b", "e" });
        Assert.Equal(new[] { "d", "b", "e" }, shown);
        Assert.Equal(new[] { "Remove c@2", "Remove a@0", "Move d 1->0", "Add e@2" }, ops);
        Assert.DoesNotContain("Reset", ops);
    }

    [Fact]
    public void SameOrder_IsPureUpdate_WithNoCollectionChanges()
    {
        var shown = Shown("a", "b", "c");
        var ops = Record(shown);
        var updates = new List<string>();
        Apply(shown, new[] { "a", "b", "c" }, updates);
        Assert.Empty(ops);
        Assert.Equal(new[] { "a->a", "b->b", "c->c" }, updates);
    }

    [Fact]
    public void SameKey_KeepsShownInstance_AndUpdatesOnce()
    {
        var first = new object();
        var second = new object();
        var shown = new ObservableCollection<object> { first, second };
        object? updatedOld = null;
        object? updatedNew = null;
        var updates = 0;
        SessionListSync.Apply(shown, new[] { second, first },
            o => ReferenceEquals(o, first) ? "first" : "second",
            o => ReferenceEquals(o, first) ? "first" : "second",
            (oldItem, newItem) =>
            {
                updates++;
                updatedOld = oldItem;
                updatedNew = newItem;
            },
            w => w);
        Assert.Same(second, shown[0]);
        Assert.Same(first, shown[1]);
        Assert.Equal(2, updates);
        Assert.NotNull(updatedOld);
        Assert.NotNull(updatedNew);
    }

    [Fact]
    public void DuplicateKeys_AreMatchedInOrder_AndExtraTailRemoved()
    {
        var shown = Shown("x", "y", "x");
        Apply(shown, new[] { "y", "x", "x" });
        Assert.Equal(new[] { "y", "x", "x" }, shown);

        var dup = Shown("x", "x", "y");
        Apply(dup, new[] { "x", "y" });
        Assert.Equal(new[] { "x", "y" }, dup);
    }

    [Fact]
    public void EmptyToItems_AndItemsToEmpty()
    {
        var shown = Shown();
        Apply(shown, new[] { "a", "b" });
        Assert.Equal(new[] { "a", "b" }, shown);
        Apply(shown, Array.Empty<string>());
        Assert.Empty(shown);
    }
}
