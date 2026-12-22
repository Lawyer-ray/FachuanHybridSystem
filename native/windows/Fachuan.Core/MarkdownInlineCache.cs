namespace Fachuan.Core;

/// <summary>
/// Bounded cache of <see cref="MarkdownInline.Parse"/> results keyed by (text, known citation
/// set). Streaming patches rebuild the trailing table/list blocks on every tick; unchanged cells
/// and items keep hitting this cache. Pure data (InlineSpan records are immutable) and UI-free.
/// </summary>
public sealed class MarkdownInlineCache
{
    public const int MaxEntries = 512;
    public const int MaxTotalChars = 64 * 1024;
    public const int MaxSingleChars = 4096;

    private readonly Dictionary<(string Text, string Known), IReadOnlyList<InlineSpan>> _map = new();
    private IReadOnlySet<int>? _lastKnown;
    private string _lastKnownKey = "";
    private int _chars;

    public int Count => _map.Count;

    public IReadOnlyList<InlineSpan> GetOrParse(string source, IReadOnlySet<int>? known)
    {
        if (source.Length > MaxSingleChars) return MarkdownInline.Parse(source, known);
        var key = (source, KnownKey(known));
        if (_map.TryGetValue(key, out var cached)) return cached;
        if (_map.Count >= MaxEntries || _chars + source.Length > MaxTotalChars)
        {
            // Simple bounded reset: cache is an accelerator only, never required for correctness.
            _map.Clear();
            _chars = 0;
        }
        var spans = MarkdownInline.Parse(source, known);
        _map[key] = spans;
        _chars += source.Length;
        return spans;
    }

    public void Clear()
    {
        _map.Clear();
        _chars = 0;
    }

    // One Patch shares the same known HashSet instance across blocks; memo its fingerprint by
    // reference. Callers must not mutate the set after passing it in.
    private string KnownKey(IReadOnlySet<int>? known)
    {
        if (known == null || known.Count == 0)
        {
            _lastKnown = known;
            _lastKnownKey = "";
            return "";
        }
        if (ReferenceEquals(known, _lastKnown)) return _lastKnownKey;
        _lastKnown = known;
        _lastKnownKey = string.Join(",", known.Order());
        return _lastKnownKey;
    }
}
