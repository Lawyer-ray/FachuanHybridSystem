using System.Collections.ObjectModel;

namespace Fachuan.Core;

/// <summary>
/// In-place reconcile for the virtualized session list: turns <paramref name="shown"/> into
/// <paramref name="wanted"/> using only Remove/Move/Insert (never Reset), preserving existing
/// item instances (keeps SelectionItem identity, focus and scroll anchor stable). O(n) in the
/// common same-order case. Pattern inspired by FluentTaskScheduler's CollectionSync.
/// </summary>
public static class SessionListSync
{
    public static void Apply<TShown, TWanted>(
        ObservableCollection<TShown> shown,
        IReadOnlyList<TWanted> wanted,
        Func<TShown, string> keyOfShown,
        Func<TWanted, string> keyOf,
        Action<TShown, TWanted> update,
        Func<TWanted, TShown> create)
    {
        var desired = new HashSet<string>(wanted.Count, StringComparer.Ordinal);
        foreach (var item in wanted) desired.Add(keyOf(item));

        // 1) Drop rows that no longer match (tail first; Moving/Inserting later stays stable).
        for (var i = shown.Count - 1; i >= 0; i--)
        {
            if (!desired.Contains(keyOfShown(shown[i]))) shown.RemoveAt(i);
        }

        // 2) Align positions: same key -> update in place; found later -> update + Move; else Insert.
        for (var i = 0; i < wanted.Count; i++)
        {
            var want = wanted[i];
            var wantKey = keyOf(want);
            if (i < shown.Count && string.Equals(keyOfShown(shown[i]), wantKey, StringComparison.Ordinal))
            {
                update(shown[i], want);
                continue;
            }
            var existing = -1;
            for (var k = i + 1; k < shown.Count; k++)
            {
                if (string.Equals(keyOfShown(shown[k]), wantKey, StringComparison.Ordinal))
                {
                    existing = k;
                    break;
                }
            }
            if (existing >= 0)
            {
                update(shown[existing], want);
                shown.Move(existing, i);
            }
            else
            {
                shown.Insert(i, create(want));
            }
        }

        // 3) Trim any extra rows left at the tail.
        while (shown.Count > wanted.Count)
        {
            shown.RemoveAt(shown.Count - 1);
        }
    }
}
