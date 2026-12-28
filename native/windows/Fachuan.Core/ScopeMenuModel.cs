namespace Fachuan.Core;

/// <summary>One selectable entry in a scope menu group (already validated: numeric id parsed).</summary>
public sealed record ScopeMenuItem(long RefId, string Name)
{
    /// <summary>The <see cref="SessionScope"/> this item creates.</summary>
    public SessionScope ToScope(ScopeKind kind) => new() { Kind = kind, RefId = RefId, Title = Name };
}

/// <summary>A "按案件新建…" / "按合同新建…" submenu group with its truncation state.</summary>
public sealed record ScopeMenuGroup(
    ScopeKind Kind,
    string Label,
    IReadOnlyList<ScopeMenuItem> Items,
    int TotalCount)
{
    /// <summary>Number of valid options dropped by the per-group limit (0 when everything fits).</summary>
    public int HiddenCount => Math.Max(0, TotalCount - Items.Count);
    public bool IsTruncated => HiddenCount > 0;
    /// <summary>Trailing hint row text, empty when the group is not truncated.</summary>
    public string TruncateHint => ScopeMenuModel.FormatTruncateHint(HiddenCount);
}

/// <summary>
/// Pure model for <c>SessionSidebarView.UpdateScopeOptions</c> (audit R1 T13): groups scope options
/// by kind, applies a per-group cap instead of silently dropping everything past 15, and reports
/// how many entries were hidden so the Shell can append a "还有 N 个…" hint row. No WinUI types so
/// it is unit-testable on Linux.
/// </summary>
public sealed class ScopeMenuModel
{
    /// <summary>Per-group cap matching the Shell's previous <c>.Take(15)</c>.</summary>
    public const int DefaultLimit = 15;

    public const string CasesLabel = "按案件新建…";
    public const string ContractsLabel = "按合同新建…";

    private ScopeMenuModel(IReadOnlyList<ScopeMenuGroup> groups, int totalCount, int hiddenCount)
    {
        Groups = groups;
        TotalCount = totalCount;
        HiddenCount = hiddenCount;
    }

    /// <summary>Case group first, then contract group (same order the Shell built its flyout in).</summary>
    public IReadOnlyList<ScopeMenuGroup> Groups { get; }

    /// <summary>Total valid options across all groups, before the per-group cap.</summary>
    public int TotalCount { get; }

    /// <summary>Total valid options hidden by the cap.</summary>
    public int HiddenCount { get; }

    /// <summary>True when any group dropped entries.</summary>
    public bool IsTruncated => HiddenCount > 0;

    /// <summary>True when there is nothing to show (the Shell collapses the scoped button).</summary>
    public bool IsEmpty => Groups.Count == 0;

    /// <summary>Overall hint row text, empty when nothing was hidden.</summary>
    public string TruncateHint => FormatTruncateHint(HiddenCount);

    /// <summary>Truncation hint text for a hidden count; empty for 0 or negative.</summary>
    public static string FormatTruncateHint(int hiddenCount) =>
        hiddenCount <= 0 ? "" : $"还有 {hiddenCount} 个，请用 Ctrl+K 搜索或缩小范围";

    /// <summary>
    /// Builds the menu model. Options whose <c>Id</c> has no numeric part are skipped (the Shell's
    /// old loop skipped them too, but counted them against the cap — now the cap counts real rows
    /// only). Unknown kinds are ignored. A non-positive limit means "no cap".
    /// </summary>
    public static ScopeMenuModel Build(IReadOnlyList<ScopeOption>? options, int limit = DefaultLimit)
    {
        var source = options ?? Array.Empty<ScopeOption>();
        var cap = limit <= 0 ? int.MaxValue : limit;
        var groups = new List<ScopeMenuGroup>(2);
        var total = 0;
        var hidden = 0;

        AddGroup(ScopeKind.Case, CasesLabel);
        AddGroup(ScopeKind.Contract, ContractsLabel);

        return new ScopeMenuModel(groups, total, hidden);

        void AddGroup(ScopeKind kind, string label)
        {
            var kindText = kind == ScopeKind.Case ? "case" : "contract";
            var items = new List<ScopeMenuItem>();
            var totalForKind = 0;
            foreach (var option in source)
            {
                if (option == null) continue;
                if (!string.Equals(option.Kind, kindText, StringComparison.Ordinal)) continue;
                if (!SessionText.TryParseOptionId(option.Id, out var id)) continue;
                totalForKind++;
                if (items.Count < cap)
                {
                    items.Add(new ScopeMenuItem(id, option.Name ?? ""));
                }
            }
            if (totalForKind == 0) return;
            total += totalForKind;
            var group = new ScopeMenuGroup(kind, label, items, totalForKind);
            hidden += group.HiddenCount;
            groups.Add(group);
        }
    }
}
