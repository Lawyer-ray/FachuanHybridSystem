// 发送快照的组装与发前校验（纯函数）。
//
// 端口自 native/apple/FachuanKit/Sources/FachuanKit/OutgoingBuilder.swift 的 validate / base /
// message / attachmentBlock。固定顺序：**选段 → 业务提示与正文 → @ 引用 → 附件块**，与
// Transcript.UserBubble 的解析顺序（quote → pageHint → bizHint → refs → attachments）严格互逆：
// 回想一下 UserBubble 逐层剥离的顺序，就知道这里为什么不能让业务提示排在选段前面。
//
// 两条不可让步的约束：
// 1. 正文里的协议标记永远不是授权。用户粘贴的 `[已引用文件：…]` / `[已上传附件：…]` 必须被拦下，
//    材料只能来自本轮选择器（MentionCandidate / SelectionQuote）与本轮上传回执（attachment_id）。
// 2. 附件块里的 id 只取本轮上传回执；缺回执 = 阻断，不能凭文件名猜一个 id 发出去。

using System.Text;

namespace Fachuan.Core;

/// <summary>本轮发送的一件附件：只有上传/文件夹引用回执的字段，没有第二个 id 来源。</summary>
public sealed record OutgoingAttachment
{
    public string Filename { get; init; } = "";

    /// <summary>本轮上传回执的 <c>attachment_id</c>（普通上传）。</summary>
    public string AttachmentId { get; init; } = "";

    /// <summary>
    /// 文件夹引用回执的归属三项。**三项全部非空**才算引用型：后端回执可能带
    /// <c>ref_owner_kind="contract"</c> / <c>ref_contract_id=null</c> / <c>ref_subpath=""</c>
    /// 这类默认值残迹，只看其中一项会把普通上传误判成引用型（<see cref="AttachmentReceipt.IsFolderReference"/>
    /// 的「任一非空」口径不能用作这里的判据）。
    /// </summary>
    public string? RefOwnerKind { get; init; }
    public long? RefContractId { get; init; }
    public string? RefSubpath { get; init; }

    /// <summary>三项齐全的文件夹引用回执。</summary>
    public bool HasRefTrio =>
        !string.IsNullOrEmpty(RefOwnerKind) && RefContractId is not null && !string.IsNullOrEmpty(RefSubpath);
}

/// <summary>一次发送的全部输入（构造后不可变）；网络进度不写回这里。</summary>
public sealed record OutgoingSnapshot
{
    public SessionScope Scope { get; init; } = SessionScope.Chat();

    public string Text { get; init; } = "";

    public SelectionQuote? Quote { get; init; }

    public IReadOnlyList<MentionCandidate> Mentions { get; init; } = Array.Empty<MentionCandidate>();

    public IReadOnlyList<OutgoingAttachment> Attachments { get; init; } = Array.Empty<OutgoingAttachment>();

    /// <summary>本轮参与的后端（多栏回答）；空 = 会话默认单答。</summary>
    public IReadOnlyList<MultiLaneParticipant> Lanes { get; init; } = Array.Empty<MultiLaneParticipant>();

    /// <summary>带材料的判据：选段 / @ 引用 / 附件任一非空。</summary>
    public bool HasMaterials => Quote is not null || Mentions.Count > 0 || Attachments.Count > 0;

    /// <summary>去掉正文首尾空白后的正文（协议块只认正文，不认空白）。</summary>
    public string TrimmedText => Text.Trim();

    /// <summary>
    /// 多栏且有材料时的外发提示。文案由 <see cref="MultiLanePlan.MaterialsNotice"/> 独占，
    /// 这里只是让调用方在发前拿到同一句提示，不另写一份措辞。
    /// </summary>
    public string? MaterialsNotice => Lanes.Count > 1 && HasMaterials
        ? new MultiLanePlan(Lanes, true).MaterialsNotice
        : null;
}

public enum OutgoingIssueKind
{
    /// <summary>既没有正文也没有附件（与 <see cref="CopilotStore.SendAsync"/> 的发送闸门同口径）。</summary>
    EmptyMessage,
    /// <summary>正文里夹带了出站协议标记。</summary>
    ProtocolMarkerInBody,
    /// <summary>选段来自其他案件/合同，或目标会话是通用对话。</summary>
    CrossOwnerMaterial,
    /// <summary>引用 / 选段缺少有效来源（路径或名称不成立）。</summary>
    MaterialWithoutValidSource,
    /// <summary>附件没有本轮上传回执。</summary>
    AttachmentMissingReceipt,
    /// <summary>拿到的是空 / 带非法字符的附件 id。</summary>
    AttachmentIdInvalid,
}

/// <summary>一条发前阻断：有任何一条就不发送，且只把原因说出来。</summary>
public sealed record OutgoingIssue(OutgoingIssueKind Kind, string Reason);

/// <summary>校验 + 组装的唯一出口。<see cref="Message"/> 仅在 <see cref="IsValid"/> 时有内容。</summary>
public sealed class OutgoingMessage
{
    public OutgoingMessage(IReadOnlyList<OutgoingIssue> issues, string message)
    {
        Issues = issues;
        Message = message;
    }

    public IReadOnlyList<OutgoingIssue> Issues { get; }

    public bool IsValid => Issues.Count == 0;

    /// <summary>可发送的线缆正文；有阻断项时为空串。</summary>
    public string Message { get; }
}

public static class OutgoingBuilder
{
    /// <summary>选段正文的出站上限（UTF-16 code unit，与 <see cref="Transcript"/> 解析端的 400 同口径）。</summary>
    public const int MaxQuoteTextUtf16 = 400;

    private const string EmptyMessageReason = "请输入消息";
    private const string ProtocolMarkerReason = "正文中含引用或归属标记，请移除标记并从当前会话重新选择材料。";
    private const string QuoteSourceReason = "选段缺少有效来源，请重新选择。";
    private const string RefSourceReason = "引用缺少有效来源，请重新选择。";
    private const string AttachmentIdReason = "未收到有效的附件回执，草稿已保留。";

    /// <summary>发前校验 + 组装。阻断项为空时才给出可发送的正文。</summary>
    public static OutgoingMessage Build(OutgoingSnapshot snapshot)
    {
        var issues = Validate(snapshot);
        return new OutgoingMessage(issues, issues.Count == 0 ? Message(snapshot) : "");
    }

    /// <summary>
    /// 发前阻断清单。顺序固定（正文 → 选段 → 引用 → 附件），方便界面把第一条原因直接显示出来。
    /// 「多栏 + 有材料」不是阻断项而是外发提示（<see cref="OutgoingSnapshot.MaterialsNotice"/>）。
    /// </summary>
    public static IReadOnlyList<OutgoingIssue> Validate(OutgoingSnapshot snapshot)
    {
        var issues = new List<OutgoingIssue>();
        var text = snapshot.TrimmedText;
        // Windows 允许「只发附件」（SendAsync 的闸门是 正文与附件同时为空才拦），所以这里也只在
        // 正文与附件都为空时判空。
        if (text.Length == 0 && snapshot.Attachments.Count == 0)
        {
            issues.Add(new OutgoingIssue(OutgoingIssueKind.EmptyMessage, EmptyMessageReason));
        }
        if (MessageContentActions.ContainsProtocolMarker(snapshot.Text))
        {
            issues.Add(new OutgoingIssue(OutgoingIssueKind.ProtocolMarkerInBody, ProtocolMarkerReason));
        }
        if (snapshot.Quote is { } quote) issues.AddRange(ValidateQuote(quote, snapshot.Scope));
        foreach (var candidate in snapshot.Mentions) issues.AddRange(ValidateMention(candidate, snapshot.Scope));
        foreach (var attachment in snapshot.Attachments) issues.AddRange(ValidateAttachment(attachment, snapshot.Scope));
        return issues;
    }

    /// <summary>
    /// 选段 → 业务提示与正文 → @ 引用。未上传（或要画本地气泡）时先用这一段，
    /// 附件块由 <see cref="Message"/> 追加。
    /// </summary>
    public static string Base(OutgoingSnapshot snapshot)
    {
        var body = BizHintBlock(snapshot.Scope, snapshot.Scope.Title, snapshot.TrimmedText);
        if (snapshot.Quote is { } quote) body = SelectionQuoteBlock(quote) + "\n" + body;
        foreach (var candidate in snapshot.Mentions) body = AppendBlock(body, Mention.RefBlock(candidate));
        return body;
    }

    /// <summary>可发送正文：<see cref="Base"/> + 每件附件的块（调用前须 <see cref="Validate"/> 通过）。</summary>
    public static string Message(OutgoingSnapshot snapshot)
    {
        var body = Base(snapshot);
        foreach (var attachment in snapshot.Attachments)
        {
            var block = AttachmentBlock(attachment, snapshot.Scope);
            if (block.Length > 0) body = AppendBlock(body, block);
        }
        return body;
    }

    /// <summary>
    /// 业务归属锚点行（发送侧；与 <see cref="Transcript.SplitBizHintLine"/> 互逆）。
    /// 通用对话或缺少归属 id 时原样返回正文。
    /// </summary>
    public static string BizHintBlock(SessionScope? scope, string? title, string? text)
    {
        var body = text ?? "";
        if (scope is null || scope.Kind == ScopeKind.Chat || scope.RefId is not { } refId) return body;
        var unit = scope.Kind == ScopeKind.Case ? "本案" : "本委托";
        var idKey = scope.Kind == ScopeKind.Case ? "case_id" : "contract_id";
        return $"[当前业务：{unit}“{NormalizeBizHintTitle(title)}” {idKey}={refId}]\n{body}";
    }

    /// <summary>框选引用块（发送侧；与 <see cref="Transcript.SplitQuoteBlock"/> 互逆）。</summary>
    public static string SelectionQuoteBlock(SelectionQuote quote)
    {
        var idKey = quote.Kind == "case" ? "case_id" : "contract_id";
        return $"[已引用选段：\"{OutgoingQuoteText(quote)}\" ({idKey}={quote.OwnerId}, subpath=\"{quote.Subpath}\")]";
    }

    /// <summary>
    /// 选段正文的出站文本：和协议块共用折行、转义与上限——预览与发送必须同一份文本，
    /// 否则预览会让用户以为选段会全文发出去。
    /// 1. 换行（含两侧空白）压成单空格，去首尾空白；2. `"` → `”`（保住协议块的引号结构）；
    /// 3. UTF-16 长度超过 400 才截断，截在完整码点上并追加 `……`。
    /// </summary>
    public static string OutgoingQuoteText(SelectionQuote? quote)
    {
        var oneLine = CollapseQuoteLine(quote?.Text);
        if (oneLine.Length <= MaxQuoteTextUtf16) return oneLine;
        var end = 0;
        while (end < oneLine.Length)
        {
            var step = char.IsHighSurrogate(oneLine[end]) && end + 1 < oneLine.Length && char.IsLowSurrogate(oneLine[end + 1])
                ? 2
                : 1;
            if (end + step > MaxQuoteTextUtf16) break;
            end += step;
        }
        return oneLine[..end] + "……";
    }

    /// <summary>
    /// 一件附件的出站块（空串 = 缺回执/回执无效，由 <see cref="Validate"/> 先行拦下）。
    /// 三项齐全的文件夹引用回执走 <see cref="Mention.RefBlock"/> 的 <c>attachment_id</c> 形态，
    /// 普通上传走 <see cref="Transcript.AppendAttachmentBlock"/>；两条路的解析端都在 Transcript。
    /// </summary>
    public static string AttachmentBlock(OutgoingAttachment? attachment, SessionScope scope)
    {
        if (attachment is null) return "";
        if (!IsAttachmentId(attachment.AttachmentId)) return "";
        if (RefCandidate(attachment) is { } candidate)
        {
            if (ValidateMention(candidate, scope).Count > 0) return "";
            return Mention.RefBlock(candidate, attachment.AttachmentId);
        }
        return Transcript.AppendAttachmentBlock("", attachment.Filename, attachment.AttachmentId);
    }

    /// <summary>三项齐全的文件夹引用回执算出的引用候选；普通上传返回 <c>null</c>。</summary>
    private static MentionCandidate? RefCandidate(OutgoingAttachment attachment) => attachment.HasRefTrio
        ? new MentionCandidate
        {
            Kind = "document",
            Label = attachment.Filename,
            Subpath = attachment.RefSubpath,
            OwnerKind = attachment.RefOwnerKind ?? "",
            OwnerId = attachment.RefContractId ?? 0,
        }
        : null;

    // MARK: - 校验细节

    private static List<OutgoingIssue> ValidateQuote(SelectionQuote quote, SessionScope scope)
    {
        var issues = new List<OutgoingIssue>();
        var owner = CheckOwner(quote.Kind, quote.OwnerId, scope);
        if (owner is not null) issues.Add(owner);
        if (!ValidPath(quote.Subpath) || quote.Subpath == "."
            || quote.Text.Trim().Length == 0)
        {
            issues.Add(new OutgoingIssue(OutgoingIssueKind.MaterialWithoutValidSource, QuoteSourceReason));
        }
        return issues;
    }

    private static List<OutgoingIssue> ValidateMention(MentionCandidate candidate, SessionScope scope)
    {
        var issues = new List<OutgoingIssue>();
        var owner = CheckOwner(candidate.OwnerKind, candidate.OwnerId, scope);
        if (owner is not null) issues.Add(owner);
        var root = candidate.Kind is "case" or "contract";
        var rootOk = root
            && candidate.Kind == candidate.OwnerKind
            && candidate.RefId == candidate.OwnerId
            && candidate.Subpath == ".";
        var leafOk = !root
            && candidate.Kind is "document" or "folder"
            && ValidPath(candidate.Subpath);
        if (!rootOk && !leafOk || Mention.RefBlock(candidate).Length == 0)
        {
            issues.Add(new OutgoingIssue(OutgoingIssueKind.MaterialWithoutValidSource, RefSourceReason));
        }
        return issues;
    }

    private static List<OutgoingIssue> ValidateAttachment(OutgoingAttachment attachment, SessionScope scope)
    {
        var issues = new List<OutgoingIssue>();
        if (RefCandidate(attachment) is { } candidate)
        {
            // 引用型回执同样不许跨归属：否则「上传」按钮就能把材料塞进别的案件。
            issues.AddRange(ValidateMention(candidate, scope));
            if (!IsAttachmentId(attachment.AttachmentId))
            {
                issues.Add(new OutgoingIssue(OutgoingIssueKind.AttachmentIdInvalid, AttachmentIdReason));
            }
            return issues;
        }
        if (attachment.AttachmentId.Length == 0)
        {
            var name = attachment.Filename.Trim();
            issues.Add(new OutgoingIssue(
                OutgoingIssueKind.AttachmentMissingReceipt,
                name.Length == 0 ? "缺少上传回执，请重新选择文件。" : $"缺少 {name} 的上传回执，请重新选择文件。"));
        }
        else if (!IsAttachmentId(attachment.AttachmentId))
        {
            issues.Add(new OutgoingIssue(OutgoingIssueKind.AttachmentIdInvalid, AttachmentIdReason));
        }
        return issues;
    }

    /// <summary>跨业务引用一律拦下：目标会话的 origin / id 必须与材料归属完全一致。</summary>
    private static OutgoingIssue? CheckOwner(string kind, long id, SessionScope scope)
    {
        if (id > 0 && kind == scope.Origin && id == scope.RefId && scope.Kind != ScopeKind.Chat) return null;
        var source = kind == "case" ? "案件" : "合同";
        var target = scope.Kind == ScopeKind.Chat
            ? "通用对话"
            : $"{(scope.Kind == ScopeKind.Case ? "案件" : "合同")} #{scope.RefId ?? 0}";
        return new OutgoingIssue(
            OutgoingIssueKind.CrossOwnerMaterial,
            $"材料来自{source} #{id}，目标为{target}。暂不支持跨业务引用，请回到来源会话或移除该项。");
    }

    /// <summary>
    /// 路径必须是相对路径、无 `..` 段、无控制字符与 `\"[]`：这些字符会打穿协议块的结构，
    /// 让解析端把路径读成别的东西。
    /// </summary>
    private static bool ValidPath(string? value)
    {
        var path = value ?? "";
        if (path.Trim().Length == 0) return false;
        if (path.StartsWith('/')) return false;
        if (path.Split('/').Any(segment => segment == "..")) return false;
        foreach (var ch in path)
        {
            if (char.IsControl(ch) || ch is '\\' or '"' or '[' or ']') return false;
        }
        return true;
    }

    /// <summary>与 <see cref="Transcript"/> 的 <c>IsAttachmentId</c> 同口径（字母数字 / `_` / `-`）。</summary>
    private static bool IsAttachmentId(string? value)
    {
        var id = value ?? "";
        return id.Length > 0 && id.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
    }

    /// <summary>`\s*\R\s*` → 单空格、去首尾空白、`"` → `”`（与 Mac outgoingQuoteText 逐步同义）。</summary>
    private static string CollapseQuoteLine(string? raw)
    {
        var text = raw ?? "";
        var sb = new StringBuilder(text.Length);
        var i = 0;
        while (i < text.Length)
        {
            if (!IsLineBreak(text[i]))
            {
                sb.Append(text[i]);
                i++;
                continue;
            }
            while (sb.Length > 0 && char.IsWhiteSpace(sb[^1])) sb.Length--;
            if (sb.Length > 0) sb.Append(' ');
            i++;
            while (i < text.Length && char.IsWhiteSpace(text[i])) i++;
        }
        return sb.ToString().Trim().Replace('"', '”');
    }

    private static bool IsLineBreak(char ch) =>
        ch is '\n' or '\r' or '\u000B' or '\u000C' or '\u0085' or '\u2028' or '\u2029';

    /// <summary>标题进锚点前的整形：换行归一成空格，直角引号归一成「“”」。</summary>
    private static string NormalizeBizHintTitle(string? raw)
    {
        var text = raw ?? "";
        var sb = new StringBuilder(text.Length);
        var i = 0;
        while (i < text.Length)
        {
            if (text[i] != '\n')
            {
                sb.Append(text[i]);
                i++;
                continue;
            }
            while (sb.Length > 0 && char.IsWhiteSpace(sb[^1])) sb.Length--;
            if (sb.Length > 0) sb.Append(' ');
            i++;
            while (i < text.Length && char.IsWhiteSpace(text[i])) i++;
        }
        return sb.ToString().Trim().Replace('「', '“').Replace('」', '”');
    }

    /// <summary>
    /// 接上一个协议块：上一行已经是块（`[...]`）就用单换行贴着排，否则空一行。
    /// 连续的引用/附件块因此排成一列，而正文与第一个块之间留一个空行。
    /// </summary>
    private static string AppendBlock(string body, string block)
    {
        if (block.Length == 0) return body;
        // 只发附件（正文为空）时不能先铺一个空行：块直接成为第一行。
        if (body.Trim().Length == 0) return block;
        var lastLine = body.Split('\n')[^1].Trim();
        var separator = lastLine.StartsWith('[') && lastLine.EndsWith(']') ? "\n" : "\n\n";
        return body + separator + block;
    }
}
