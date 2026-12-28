// WebBridge v2（MAC-06）双向业务语义桥的纯值协议模型：信封 `{ v: 2, type, payload }`、
// 上行 `contextSync` / `onlyOfficeDirty` / `uiActionAck` / `uiSnapshotReply` 与下行 type 常量。
//
// 端口自 native/apple/FachuanKit/Sources/FachuanKitUI/NativeBridgeProtocol.swift，与前端
// frontend/src/features/copilot/nativeBridge.ts 的 postV2 信封形状对齐。
//
// 分流契约（与 Mac `WebBridgeMessageRouter` 同口径）：
// - 非 v2 信封（缺 `v` / `v != 2` / 非 JSON 对象 / 解析失败）→ `Parse` 返回 null，调用方继续走
//   v1 `nativeAuth`（`refresh` / `tokenUpdate` / `logout`）路径，两条通道互不干扰；
// - 合法 v2 但 type 不认识 → `Unknown`（保留原始 type，由上层丢弃并记录）；
// - 已知 type 但 payload 不合规 → `Invalid`（整条丢弃，不接受“半条有效”的消息）；
// - 所有字段校验 fail-closed：宁丢消息也不接受路径穿越 / 协议相对 URL / 反斜杠 / 控制字符。
//
// 端口差异：本端只接 `{ v, type, payload }` 形态（Swift 额外兼容平铺字段，前端 postV2 只发
// payload 形态），已知 type 缺 payload 或 payload 非对象按 `Invalid` 处理；每条消息的 payload
// 字段同时接受 camelCase 与 snake_case 两种写法（服务端/脚本两侧命名不一致时的宽容解析）。

using System.Text;
using System.Text.Json;

namespace Fachuan.Core;

/// <summary>上行（Web → Native）v2 消息的分类。</summary>
public enum NativeBridgeMessageKind
{
    ContextSync,
    OnlyOfficeDirty,
    UiActionAck,
    UiSnapshotReply,
    /// <summary>合法 v2 信封但 type 不认识：保留原始 type，由上层丢弃并记录。</summary>
    Unknown,
    /// <summary>已知 type 但 payload 不合法（缺字段 / 路径穿越等）：整条丢弃。</summary>
    Invalid,
}

/// <summary>一条已解析的 v2 消息：`Kind` + 对应负载（其余负载为 null）。</summary>
public sealed record NativeBridgeMessage(
    NativeBridgeMessageKind Kind,
    string Type,
    WebBridgeActiveContext? Context = null,
    OnlyOfficeDirtyEvent? OnlyOfficeDirty = null,
    NativeUiActionAck? Ack = null,
    NativeUiSnapshotReply? Snapshot = null)
{
    public static NativeBridgeMessage ForContext(WebBridgeActiveContext context) =>
        new(NativeBridgeMessageKind.ContextSync, NativeBridgeProtocol.MessageType.ContextSync, Context: context);

    public static NativeBridgeMessage ForOnlyOfficeDirty(OnlyOfficeDirtyEvent dirty) =>
        new(NativeBridgeMessageKind.OnlyOfficeDirty, NativeBridgeProtocol.MessageType.OnlyOfficeDirty, OnlyOfficeDirty: dirty);

    public static NativeBridgeMessage ForAck(NativeUiActionAck ack) =>
        new(NativeBridgeMessageKind.UiActionAck, NativeBridgeProtocol.MessageType.UiActionAck, Ack: ack);

    public static NativeBridgeMessage ForSnapshot(NativeUiSnapshotReply snapshot) =>
        new(NativeBridgeMessageKind.UiSnapshotReply, NativeBridgeProtocol.MessageType.UiSnapshotReply, Snapshot: snapshot);

    public static NativeBridgeMessage Unknown(string type) => new(NativeBridgeMessageKind.Unknown, type);

    public static NativeBridgeMessage Invalid(string type) => new(NativeBridgeMessageKind.Invalid, type);
}

/// <summary>
/// v2 协议常量与信封解析入口。`dispatchUiAction` / `requestUiSnapshot` 是 native→web 方向的
/// type 常量：上行解析永不把它们当可接受消息（落进 `Unknown`）。
/// </summary>
public static class NativeBridgeProtocol
{
    public const int Version = 2;

    /// <summary>前端 `nativeBridge.ts` 读取的并排工作台标记（必须是合法 JS 标识符，按裸标识符内插）。</summary>
    public const string SplitLayoutFlag = "__FACHUAN_NATIVE_SPLIT__";

    /// <summary>v2 信封的消息 type 取值。</summary>
    public static class MessageType
    {
        public const string ContextSync = "contextSync";
        public const string OnlyOfficeDirty = "onlyOfficeDirty";
        public const string UiActionAck = "uiActionAck";
        public const string UiSnapshotReply = "uiSnapshotReply";
        /// <summary>下行（Native → Web）：让 Web 执行页面动作，Web 以 `uiActionAck` 回执。</summary>
        public const string DispatchUiAction = "dispatchUiAction";
        /// <summary>下行（Native → Web）：索取页面状态快照，Web 以 `uiSnapshotReply` 回执。</summary>
        public const string RequestUiSnapshot = "requestUiSnapshot";
    }

    /// <summary>
    /// 解析一条 WebView2 消息体。返回 null 表示「这不是 v2 信封」（缺 `v` / `v != 2` / 非对象 /
    /// JSON 不合法），调用方必须回落到 v1 路径；非 null 的 `Unknown` / `Invalid` 都是 v2 通道
    /// 自己的结果，不得再交给 v1。
    /// </summary>
    public static NativeBridgeMessage? Parse(string? raw)
    {
        if (string.IsNullOrEmpty(raw)) return null;
        try
        {
            using var doc = JsonDocument.Parse(raw);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return null;
            if (!root.TryGetProperty("v", out var versionEl) || versionEl.ValueKind != JsonValueKind.Number
                || !versionEl.TryGetInt32(out var version) || version != Version)
            {
                return null;
            }
            var type = root.TryGetProperty("type", out var typeEl) && typeEl.ValueKind == JsonValueKind.String
                ? typeEl.GetString()
                : null;
            if (string.IsNullOrEmpty(type)) return NativeBridgeMessage.Invalid("");
            var known = type is MessageType.ContextSync or MessageType.OnlyOfficeDirty
                or MessageType.UiActionAck or MessageType.UiSnapshotReply;
            if (!known) return NativeBridgeMessage.Unknown(type);
            if (!root.TryGetProperty("payload", out var payload) || payload.ValueKind != JsonValueKind.Object)
            {
                return NativeBridgeMessage.Invalid(type);
            }
            try
            {
                return type switch
                {
                    MessageType.ContextSync => WebBridgeActiveContext.TryParse(payload) is { } context
                        ? NativeBridgeMessage.ForContext(context)
                        : NativeBridgeMessage.Invalid(type),
                    MessageType.OnlyOfficeDirty => OnlyOfficeDirtyEvent.TryParse(payload) is { } dirty
                        ? NativeBridgeMessage.ForOnlyOfficeDirty(dirty)
                        : NativeBridgeMessage.Invalid(type),
                    MessageType.UiActionAck => NativeUiActionAck.TryParse(payload) is { } ack
                        ? NativeBridgeMessage.ForAck(ack)
                        : NativeBridgeMessage.Invalid(type),
                    _ => NativeUiSnapshotReply.TryParse(payload) is { } snapshot
                        ? NativeBridgeMessage.ForSnapshot(snapshot)
                        : NativeBridgeMessage.Invalid(type),
                };
            }
            catch (InvalidOperationException)
            {
                // 已知 v2 type 但 payload 里有孤立代理项：`GetString()` 会抛（同 WebBridgeProtocol 的护栏）。
                return NativeBridgeMessage.Invalid(type);
            }
        }
        catch (JsonException)
        {
            return null;
        }
        catch (ArgumentException)
        {
            return null;
        }
        catch (InvalidOperationException)
        {
            // JsonDocument 接受 JSON 里的孤立代理项，GetString() 会抛（同 WebBridgeProtocol 的护栏）。
            return null;
        }
    }
}

// MARK: - Web → Native：contextSync

/// <summary>
/// Web 当前正在查看的业务上下文（案件 / 合同 / 页面），供原生「吸附当前网页案件」使用。
/// 构造即校验：任何一项不合规都返回 null（fail-closed），不接受半条上下文。
/// </summary>
public sealed record WebBridgeActiveContext
{
    public const int MaxRouteLength = 512;
    public const int MaxSubpathLength = 512;
    public const int MaxTitleLength = 120;
    public const int MaxQuoteLength = 500;

    /// <summary>允许的业务范围种类；`global` 表示不绑定具体案件/合同。</summary>
    public static readonly IReadOnlySet<string> AllowedScopeKinds =
        new HashSet<string>(StringComparer.Ordinal) { "case", "contract", "global" };

    private WebBridgeActiveContext(string route, string scopeKind, long? refId, string title,
        string? subpath, string? selectionQuote)
    {
        Route = route;
        ScopeKind = scopeKind;
        RefId = refId;
        Title = title;
        Subpath = subpath;
        SelectionQuote = selectionQuote;
    }

    /// <summary>站内路由（单斜杠开头的相对路径，含 query）。</summary>
    public string Route { get; }

    /// <summary>`case` / `contract` / `global`（已归一为小写）。</summary>
    public string ScopeKind { get; }

    /// <summary>案件 / 合同 id；`global` 时必为 null。</summary>
    public long? RefId { get; }

    /// <summary>页面标题（已 trim，≤ <see cref="MaxTitleLength"/> 个 Unicode scalar）。</summary>
    public string Title { get; }

    /// <summary>业务文件夹内的相对子路径；缺省或空串归一为 null。</summary>
    public string? Subpath { get; }

    /// <summary>选中文本摘录（CR/CRLF 归一为 LF，已 trim，≤ <see cref="MaxQuoteLength"/> 个 scalar）。</summary>
    public string? SelectionQuote { get; }

    /// <summary>校验并构造上下文；任何一项不合规返回 null。</summary>
    public static WebBridgeActiveContext? Create(string? route, string? scopeKind, long? refId,
        string? title = null, string? subpath = null, string? selectionQuote = null)
    {
        var safeRoute = SanitizeRoute(route);
        if (safeRoute == null) return null;
        var kind = (scopeKind ?? "").Trim().ToLowerInvariant();
        if (!AllowedScopeKinds.Contains(kind)) return null;
        if (kind == "global")
        {
            // global 不绑定业务对象：带 refId 说明页面数据自相矛盾，整条拒收。
            if (refId != null) return null;
        }
        else if (refId is not { } id || id <= 0)
        {
            return null;
        }
        string? safeSubpath = null;
        var trimmedSubpath = subpath?.Trim() ?? "";
        if (trimmedSubpath.Length > 0)
        {
            safeSubpath = SanitizeRelativePath(trimmedSubpath);
            if (safeSubpath == null) return null;
        }
        return new WebBridgeActiveContext(safeRoute, kind, refId,
            Clip((title ?? "").Trim(), MaxTitleLength), safeSubpath, SanitizeQuote(selectionQuote));
    }

    internal static WebBridgeActiveContext? TryParse(JsonElement payload)
    {
        if (!NativeBridgeJson.RequiredString(payload, "route", "route", out var route)) return null;
        if (!NativeBridgeJson.RequiredString(payload, "scopeKind", "scope_kind", out var scopeKind)) return null;
        if (!NativeBridgeJson.OptionalInt64(payload, "refId", "ref_id", out var refId)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "title", "title", out var title)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "subpath", "subpath", out var subpath)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "selectionQuote", "selection_quote", out var quote)) return null;
        return Create(route, scopeKind, refId, title, subpath, quote);
    }

    /// <summary>
    /// 单斜杠开头的站内相对路径；拒协议相对 URL（`//`）、反斜杠、控制字符。
    /// 控制字符在裁剪之前先判：否则 `"\n/evil"` 裁掉换行就能蒙混过关。
    /// </summary>
    public static string? SanitizeRoute(string? raw)
    {
        if (raw == null || HasControlChar(raw)) return null;
        var trimmed = raw.Trim();
        if (trimmed.Length == 0 || ScalarLength(trimmed) > MaxRouteLength) return null;
        if (!trimmed.StartsWith('/') || trimmed.StartsWith("//", StringComparison.Ordinal)) return null;
        if (trimmed.Contains('\\')) return null;
        return trimmed;
    }

    /// <summary>
    /// 业务文件夹子路径：必须是相对路径，逐段拒绝 `.` / `..` / 空段 / 反斜杠 / 控制字符。
    /// 绝对路径（前导 `/`）与尾随 `/`（最后一段为空）都被拒。
    /// </summary>
    public static string? SanitizeRelativePath(string? raw)
    {
        if (raw == null || HasControlChar(raw)) return null;
        var trimmed = raw.Trim();
        if (trimmed.Length == 0 || ScalarLength(trimmed) > MaxSubpathLength) return null;
        if (trimmed.StartsWith('/') || trimmed.Contains('\\')) return null;
        foreach (var segment in trimmed.Split('/'))
        {
            if (segment.Length == 0 || segment == "." || segment == "..") return null;
        }
        return trimmed;
    }

    /// <summary>
    /// 选中文本摘录：`\r\n` / `\r` 归一为 `\n` 后 trim，空串归一为 null，按 scalar 截到 500。
    /// 与 Mac 端口一致：这里只归一换行，不拒其他字符（摘录只用于展示，不进任何路径/脚本）。
    /// </summary>
    public static string? SanitizeQuote(string? raw)
    {
        if (raw == null) return null;
        var normalized = raw.Replace("\r\n", "\n", StringComparison.Ordinal).Replace('\r', '\n').Trim();
        if (normalized.Length == 0) return null;
        return Clip(normalized, MaxQuoteLength);
    }

    /// <summary>按 Unicode scalar 截断：不会把代理对剪成半个（C# 默认按 UTF-16 单元截断会）。</summary>
    public static string Clip(string value, int limit)
    {
        if (ScalarLength(value) <= limit) return value;
        var builder = new StringBuilder();
        var count = 0;
        foreach (var rune in value.EnumerateRunes())
        {
            if (count++ == limit) break;
            builder.Append(rune.ToString());
        }
        return builder.ToString();
    }

    private static bool HasControlChar(string value)
    {
        foreach (var c in value)
        {
            if (c < 0x20 || c == 0x7F) return true;
        }
        return false;
    }

    private static int ScalarLength(string value)
    {
        var count = 0;
        foreach (var _ in value.EnumerateRunes()) count++;
        return count;
    }
}

// MARK: - Web ↔ Native：onlyOfficeDirty

/// <summary>
/// 并排态下 OnlyOffice 画布与磁盘的脏/新关系：`Dirty == true` 表示磁盘已领先画布
/// （Bot 写回成功），画布应刷新或提示合并，避免旧缓存覆盖新稿。
/// </summary>
public sealed record OnlyOfficeDirtyEvent
{
    /// <summary>允许的业务对象种类（global 无画布，不在其中）。</summary>
    public static readonly IReadOnlySet<string> AllowedOwnerKinds =
        new HashSet<string>(StringComparer.Ordinal) { "case", "contract" };

    private OnlyOfficeDirtyEvent(string ownerKind, long ownerId, string subpath, bool dirty)
    {
        OwnerKind = ownerKind;
        OwnerId = ownerId;
        Subpath = subpath;
        Dirty = dirty;
    }

    /// <summary>`case` / `contract`（已归一为小写）。</summary>
    public string OwnerKind { get; }

    /// <summary>案件 / 合同 id，必为正数。</summary>
    public long OwnerId { get; }

    /// <summary>业务文件夹内的相对子路径（与 <see cref="WebBridgeActiveContext.SanitizeRelativePath"/> 同规则）。</summary>
    public string Subpath { get; }

    public bool Dirty { get; }

    /// <summary>同一条画布的幂等键（同一 owner + 子路径只有最新一条脏态有效）。</summary>
    public string DedupeKey => $"{OwnerKind}:{OwnerId}:{Subpath}";

    /// <summary>校验并构造；任何一项不合规返回 null。</summary>
    public static OnlyOfficeDirtyEvent? Create(string? ownerKind, long? ownerId, string? subpath, bool dirty)
    {
        var kind = (ownerKind ?? "").Trim().ToLowerInvariant();
        if (!AllowedOwnerKinds.Contains(kind)) return null;
        if (ownerId is not { } id || id <= 0) return null;
        var safeSubpath = WebBridgeActiveContext.SanitizeRelativePath(subpath);
        if (safeSubpath == null) return null;
        return new OnlyOfficeDirtyEvent(kind, id, safeSubpath, dirty);
    }

    internal static OnlyOfficeDirtyEvent? TryParse(JsonElement payload)
    {
        if (!NativeBridgeJson.RequiredString(payload, "ownerKind", "owner_kind", out var ownerKind)) return null;
        if (!NativeBridgeJson.OptionalInt64(payload, "ownerId", "owner_id", out var ownerId)) return null;
        if (!NativeBridgeJson.RequiredString(payload, "subpath", "subpath", out var subpath)) return null;
        if (!NativeBridgeJson.RequiredBool(payload, "dirty", "dirty", out var dirty)) return null;
        return Create(ownerKind, ownerId, subpath, dirty);
    }
}

// MARK: - Web → Native：uiActionAck

/// <summary>Web 对下行 `dispatchUiAction` 的回执；`Status` 取值对齐后端 `UiActionResultIn`。</summary>
public sealed record NativeUiActionAck
{
    public const int MaxCallIdLength = 128;
    public const int MaxDetailLength = 200;
    public const int MaxCodeLength = 64;

    /// <summary>允许的回执状态。</summary>
    public static readonly IReadOnlySet<string> AllowedStatuses =
        new HashSet<string>(StringComparer.Ordinal) { "ok", "error", "aborted" };

    private NativeUiActionAck(string callId, string status, string detail, string? code, string? observedLocation)
    {
        CallId = callId;
        Status = status;
        Detail = detail;
        Code = code;
        ObservedLocation = observedLocation;
    }

    public string CallId { get; }

    /// <summary>`ok` / `error` / `aborted`（已归一为小写）。</summary>
    public string Status { get; }

    public string Detail { get; }

    public string? Code { get; }

    /// <summary>Web 执行动作后所在的路由；不合规时按缺省丢弃（不影响回执本体）。</summary>
    public string? ObservedLocation { get; }

    /// <summary>与后端 `UiActionResultIn.outcome` 同口径的状态字段。</summary>
    public string Outcome => Status;

    /// <summary>只有 `error` 才带 code，其余状态一律清空（与后端 `UiActionResultIn` 同口径）。</summary>
    public string NormalizedCode => Status == "error" ? Code ?? "" : "";

    /// <summary>校验并构造；callId / status 不合规返回 null。</summary>
    public static NativeUiActionAck? Create(string? callId, string? status, string? detail = null,
        string? code = null, string? observedLocation = null)
    {
        var id = (callId ?? "").Trim();
        var normalizedStatus = (status ?? "").Trim().ToLowerInvariant();
        if (id.Length == 0 || WebBridgeActiveContext.Clip(id, MaxCallIdLength) != id) return null;
        if (!AllowedStatuses.Contains(normalizedStatus)) return null;
        var trimmedCode = (code ?? "").Trim();
        return new NativeUiActionAck(id, normalizedStatus,
            WebBridgeActiveContext.Clip((detail ?? "").Trim(), MaxDetailLength),
            trimmedCode.Length == 0 ? null : WebBridgeActiveContext.Clip(trimmedCode, MaxCodeLength),
            WebBridgeActiveContext.SanitizeRoute(observedLocation));
    }

    internal static NativeUiActionAck? TryParse(JsonElement payload)
    {
        if (!NativeBridgeJson.RequiredString(payload, "callId", "call_id", out var callId)) return null;
        if (!NativeBridgeJson.RequiredString(payload, "status", "status", out var status)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "detail", "detail", out var detail)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "code", "code", out var code)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "observedLocation", "observed_location", out var location)) return null;
        return Create(callId, status, detail, code, location);
    }
}

// MARK: - Web → Native：uiSnapshotReply

/// <summary>
/// Web 页面状态快照回执（脱敏摘要；字段与前端 `UiPageSnapshotReply` 对齐）。
/// 集合再发给服务端 `POST /agent/ui-snapshot/{request_id}`，所以 `State` / `PrivateState` 直接
/// 保留为未清洗的 JSON 对象，由接线方原样透传。
/// </summary>
public sealed class NativeUiSnapshotReply
{
    public const int MaxRequestIdLength = 128;
    public const int MaxNoteLength = 200;
    public const int MaxActionNameLength = 64;
    public const int MaxActions = 10;

    private NativeUiSnapshotReply(string requestId, JsonElement state, string route, string? note,
        IReadOnlyList<string> availableActions, IReadOnlyList<UiBlockedAction> blockedActions, JsonElement privateState)
    {
        RequestId = requestId;
        State = state;
        Route = route;
        Note = note;
        AvailableActions = availableActions;
        BlockedActions = blockedActions;
        PrivateState = privateState;
    }

    public string RequestId { get; }

    /// <summary>页面声明的可观察状态（已克隆，脱离 JsonDocument 生命周期）。</summary>
    public JsonElement State { get; }

    /// <summary>快照对应路由；Web 未上报时为空串。</summary>
    public string Route { get; }

    public string? Note { get; }

    /// <summary>去重后的可用动作名（≤ <see cref="MaxActions"/> 个）。</summary>
    public IReadOnlyList<string> AvailableActions { get; }

    /// <summary>存在但当前不可执行的动作 + 原因（≤ <see cref="MaxActions"/> 条）。</summary>
    public IReadOnlyList<UiBlockedAction> BlockedActions { get; }

    public JsonElement PrivateState { get; }

    /// <summary>现有 <c>SubmitUiSnapshotAsync</c> 只收动作名数组，这里给出无信息损失的投影。</summary>
    public IReadOnlyList<string> BlockedActionNames => BlockedActions.Select(a => a.Name).ToList();

    /// <summary>校验并构造；requestId 不合规、route 非法或动作条目缺字段返回 null。</summary>
    public static NativeUiSnapshotReply? Create(string? requestId, JsonElement? state = null, string? route = null,
        string? note = null, IReadOnlyList<string>? availableActions = null,
        IReadOnlyList<UiBlockedAction>? blockedActions = null, JsonElement? privateState = null)
    {
        var id = (requestId ?? "").Trim();
        if (id.Length == 0 || WebBridgeActiveContext.Clip(id, MaxRequestIdLength) != id) return null;
        var rawRoute = route ?? "";
        string safeRoute;
        if (rawRoute.Length == 0)
        {
            safeRoute = "";
        }
        else
        {
            var sanitized = WebBridgeActiveContext.SanitizeRoute(rawRoute);
            if (sanitized == null) return null;
            safeRoute = sanitized;
        }
        var trimmedNote = (note ?? "").Trim();
        return new NativeUiSnapshotReply(
            id,
            state is { } s && s.ValueKind == JsonValueKind.Object ? s.Clone() : NativeBridgeJson.EmptyObject,
            safeRoute,
            trimmedNote.Length == 0 ? null : WebBridgeActiveContext.Clip(trimmedNote, MaxNoteLength),
            NormalizeActions(availableActions),
            TakeBlockedActions(blockedActions),
            privateState is { } p && p.ValueKind == JsonValueKind.Object ? p.Clone() : NativeBridgeJson.EmptyObject);
    }

    internal static NativeUiSnapshotReply? TryParse(JsonElement payload)
    {
        if (!NativeBridgeJson.RequiredString(payload, "requestId", "request_id", out var requestId)) return null;
        if (!NativeBridgeJson.OptionalObject(payload, "state", "state", out var state)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "route", "route", out var route)) return null;
        if (!NativeBridgeJson.OptionalString(payload, "note", "note", out var note)) return null;
        if (!NativeBridgeJson.OptionalStringArray(payload, "availableActions", "available_actions", out var available)) return null;
        if (!NativeBridgeJson.OptionalBlockedActions(payload, "blockedActions", "blocked_actions", out var blocked)) return null;
        if (!NativeBridgeJson.OptionalObject(payload, "privateState", "private_state", out var privateState)) return null;
        return Create(requestId, state, route, note, available, blocked, privateState);
    }

    private static IReadOnlyList<string> NormalizeActions(IReadOnlyList<string>? raw)
    {
        if (raw == null || raw.Count == 0) return Array.Empty<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var result = new List<string>();
        foreach (var item in raw)
        {
            var trimmed = (item ?? "").Trim();
            if (trimmed.Length == 0 || !seen.Add(trimmed)) continue;
            result.Add(WebBridgeActiveContext.Clip(trimmed, MaxActionNameLength));
            if (result.Count == MaxActions) break;
        }
        return result;
    }

    private static IReadOnlyList<UiBlockedAction> TakeBlockedActions(IReadOnlyList<UiBlockedAction>? raw)
    {
        if (raw == null || raw.Count == 0) return Array.Empty<UiBlockedAction>();
        return raw.Take(MaxActions).Select(a => new UiBlockedAction
        {
            Name = WebBridgeActiveContext.Clip(a.Name, MaxActionNameLength),
            Reason = WebBridgeActiveContext.Clip(a.Reason, MaxNoteLength),
        }).ToList();
    }
}

// MARK: - payload 取键辅助（camelCase / snake_case 宽容，类型不符一律 fail-closed）

/// <summary>
/// payload 是页面可控 JSON：取键同时接受 camelCase 与 snake_case；「存在但类型不对」算解析失败，
/// 不静默当缺省（否则 `refId: "5"` 这类脏数据会被当成「没带 refId」放行）。
/// 孤立代理项会在 <c>GetString()</c> 抛 <see cref="InvalidOperationException"/>，由
/// <see cref="NativeBridgeProtocol.Parse"/> 统一吞掉。
/// </summary>
internal static class NativeBridgeJson
{
    /// <summary>共享的空 JSON 对象（克隆后的独立文档，可安全并发读取）。</summary>
    public static readonly JsonElement EmptyObject = NewEmptyObject();

    private static JsonElement NewEmptyObject()
    {
        using var doc = JsonDocument.Parse("{}");
        return doc.RootElement.Clone();
    }

    private static bool TryGet(JsonElement payload, string camel, string snake, out JsonElement value)
    {
        if (payload.TryGetProperty(camel, out value)) return true;
        if (!string.Equals(camel, snake, StringComparison.Ordinal) && payload.TryGetProperty(snake, out value)) return true;
        value = default;
        return false;
    }

    /// <summary>必填字符串：缺失 / null / 非字符串都算失败。</summary>
    public static bool RequiredString(JsonElement payload, string camel, string snake, out string value)
    {
        value = "";
        if (!TryGet(payload, camel, snake, out var element)) return false;
        if (element.ValueKind != JsonValueKind.String) return false;
        var text = element.GetString();
        if (text == null) return false;
        value = text;
        return true;
    }

    /// <summary>可选字符串：缺失或 null → out null；存在但不是字符串 → 失败。</summary>
    public static bool OptionalString(JsonElement payload, string camel, string snake, out string? value)
    {
        value = null;
        if (!TryGet(payload, camel, snake, out var element)) return true;
        if (element.ValueKind == JsonValueKind.Null) return true;
        if (element.ValueKind != JsonValueKind.String) return false;
        value = element.GetString();
        return true;
    }

    /// <summary>可选整数：缺失或 null → out null；非整数 / 越界 / 小数 → 失败。</summary>
    public static bool OptionalInt64(JsonElement payload, string camel, string snake, out long? value)
    {
        value = null;
        if (!TryGet(payload, camel, snake, out var element)) return true;
        if (element.ValueKind == JsonValueKind.Null) return true;
        if (element.ValueKind != JsonValueKind.Number || !element.TryGetInt64(out var number)) return false;
        value = number;
        return true;
    }

    /// <summary>必填布尔：缺失 / null / 非布尔都算失败。</summary>
    public static bool RequiredBool(JsonElement payload, string camel, string snake, out bool value)
    {
        value = false;
        if (!TryGet(payload, camel, snake, out var element)) return false;
        if (element.ValueKind is not (JsonValueKind.True or JsonValueKind.False)) return false;
        value = element.GetBoolean();
        return true;
    }

    /// <summary>可选对象：缺失或 null → <see cref="EmptyObject"/>；存在但不是对象 → 失败。返回克隆。</summary>
    public static bool OptionalObject(JsonElement payload, string camel, string snake, out JsonElement value)
    {
        value = EmptyObject;
        if (!TryGet(payload, camel, snake, out var element)) return true;
        if (element.ValueKind == JsonValueKind.Null) return true;
        if (element.ValueKind != JsonValueKind.Object) return false;
        value = element.Clone();
        return true;
    }

    /// <summary>可选字符串数组：缺失或 null → 空数组；存在但不是「纯字符串数组」→ 失败。</summary>
    public static bool OptionalStringArray(JsonElement payload, string camel, string snake, out IReadOnlyList<string> value)
    {
        value = Array.Empty<string>();
        if (!TryGet(payload, camel, snake, out var element)) return true;
        if (element.ValueKind == JsonValueKind.Null) return true;
        if (element.ValueKind != JsonValueKind.Array) return false;
        var items = new List<string>();
        foreach (var item in element.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String) return false;
            items.Add(item.GetString() ?? "");
        }
        value = items;
        return true;
    }

    /// <summary>可选 <c>{name, reason}</c> 数组：缺失或 null → 空数组；任一条缺字段 → 整条失败。</summary>
    public static bool OptionalBlockedActions(JsonElement payload, string camel, string snake, out IReadOnlyList<UiBlockedAction> value)
    {
        value = Array.Empty<UiBlockedAction>();
        if (!TryGet(payload, camel, snake, out var element)) return true;
        if (element.ValueKind == JsonValueKind.Null) return true;
        if (element.ValueKind != JsonValueKind.Array) return false;
        var items = new List<UiBlockedAction>();
        foreach (var item in element.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object) return false;
            if (!RequiredString(item, "name", "name", out var name)) return false;
            if (!RequiredString(item, "reason", "reason", out var reason)) return false;
            var trimmedName = name.Trim();
            var trimmedReason = reason.Trim();
            // 没有原因的 blocked 条目在模型侧读起来是「永久禁用」，宁可整条丢弃（同 Mac 端口）。
            if (trimmedName.Length == 0 || trimmedReason.Length == 0) return false;
            items.Add(new UiBlockedAction { Name = trimmedName, Reason = trimmedReason });
        }
        value = items;
        return true;
    }
}
