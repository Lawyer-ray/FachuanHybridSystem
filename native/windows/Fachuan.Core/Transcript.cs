using System.Text;
using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// User message reference blocks / anchors &lt;-&gt; <see cref="CopilotMessage"/> mapping.
/// Mirrors the Rust `Transcript` (which mirrors Swift `Transcript` and the Web
/// `domain/transcript.ts` wire format).
/// </summary>
public static class Transcript
{
    private static readonly string[] CitationKinds = { "case", "contract", "statute", "judgment", "file" };

    // MARK: - Parsing

    public static (List<SentRefMeta> Refs, string Body) SplitRefBlocks(string content)
    {
        var refs = new List<SentRefMeta>();
        var kept = new List<string>();
        foreach (var line in content.Split('\n'))
        {
            var trimmed = line.Trim();
            var meta = ParseSentRef(trimmed);
            if (meta != null) refs.Add(meta);
            else kept.Add(line);
        }
        if (refs.Count == 0) return (new List<SentRefMeta>(), content);
        return (refs, TrimNewlines(string.Join("\n", kept)));
    }

    public static (SelectionQuote? Quote, string Body) SplitQuoteBlock(string content)
    {
        SelectionQuote? quote = null;
        var kept = new List<string>();
        foreach (var line in content.Split('\n'))
        {
            if (quote == null)
            {
                var trimmed = line.Trim();
                var parsed = ParseSentQuote(trimmed);
                if (parsed != null)
                {
                    quote = parsed;
                    continue;
                }
            }
            kept.Add(line);
        }
        if (quote == null) return (null, content);
        return (quote, TrimNewlines(string.Join("\n", kept)));
    }

    public static (string? Hint, string Body) SplitPageHintLine(string content)
    {
        var lines = content.Split('\n');
        var first = lines.Length > 0 ? lines[0].Trim() : "";
        var hint = ParsePageHint(first);
        if (hint == null) return (null, content);
        var rest = lines.Length > 1 ? string.Join("\n", lines[1..]) : "";
        return (hint, TrimLeadingNewlines(rest));
    }

    public static (BizHint? Hint, string Body) SplitBizHintLine(string content)
    {
        var lines = content.Split('\n');
        var first = lines.Length > 0 ? lines[0].Trim() : "";
        var hint = ParseBizHint(first);
        if (hint == null) return (null, content);
        var rest = lines.Length > 1 ? string.Join("\n", lines[1..]) : "";
        return (hint, TrimLeadingNewlines(rest));
    }

    // MARK: - Outbound / bubbles

    public static string AppendAttachmentBlock(string message, string filename, string attachmentId)
    {
        var name = SanitizeAttachmentName(filename);
        var block = $"[已上传附件：{name} (attachment_id={attachmentId})]";
        if (string.IsNullOrWhiteSpace(message)) return block;
        var separator = EndsWithAttachmentBlock(message) ? "\n" : "\n\n";
        return message + separator + block;
    }

    public static CopilotMessage UserBubble(string id, string content)
    {
        var (quote, body) = SplitQuoteBlock(content);
        var (pageHint, body2) = SplitPageHintLine(body);
        var (bizHint, body3) = SplitBizHintLine(body2);
        var (refs, body4) = SplitRefBlocks(body3);

        var message = new CopilotMessage
        {
            Id = id,
            Role = MessageRole.User,
            Content = body4,
            CreatedAt = DateTime.Now,
            Refs = refs,
            Quote = quote,
            PageHint = pageHint,
            BizHint = bizHint,
        };

        if (message.Content.Contains("[已上传附件："))
        {
            var kept = new List<string>();
            foreach (var line in message.Content.Split('\n'))
            {
                var name = ParseAttachmentLine(line.Trim());
                if (name != null) message.AttachmentNames.Add(name);
                else kept.Add(line);
            }
            message.Content = TrimNewlines(string.Join("\n", kept));
        }
        return message;
    }

    public static List<CopilotMessage> HistoryToMessages(IEnumerable<AgentHistoryMessage> rows)
    {
        var result = new List<CopilotMessage>();
        foreach (var row in rows)
        {
            var role = MapRole(row.Role);
            var user = role == MessageRole.User ? UserBubble($"db-{row.MessageId}", row.Content) : null;
            var toolTruncated = role == MessageRole.Tool && CountChars(row.Content) > 2000;
            var content = role == MessageRole.Tool
                ? TakeChars(row.Content, 2000)
                : user != null ? user.Content : row.Content;

            var metadata = row.Metadata;
            var fallbackToolName = MetaNonEmpty(metadata, "tool_name") ?? MetaNonEmpty(metadata, "name") ?? "";
            var toolName = string.IsNullOrEmpty(row.ToolName) ? fallbackToolName : row.ToolName;

            var citations = role == MessageRole.Assistant ? DecodeCitations(MetaGet(metadata, "citations")) : new List<Citation>();
            var model = role == MessageRole.Assistant ? MetaNonEmpty(metadata, "model") : null;
            var truncated = toolTruncated || MetaBool(metadata, "truncated");
            var metaRating = MetaNonEmpty(metadata, "rating");
            var rating = ValidRating(row.Rating) ?? ValidRating(metaRating);
            var finishReason = MetaNonEmpty(metadata, "finish_reason");
            var agentKind = role == MessageRole.User
                ? null
                : string.IsNullOrEmpty(row.AgentKind) ? null : row.AgentKind;
            var toolState = role == MessageRole.Tool
                ? (MetaBool(metadata, "is_error") ? ToolState.Error : ToolState.Ok)
                : (ToolState?)null;
            var toolArgs = MetaGet(metadata, "tool_args");

            result.Add(new CopilotMessage
            {
                Id = $"db-{row.MessageId}",
                ServerId = row.MessageId,
                Role = role,
                Content = content,
                CreatedAt = TimeText.ParseIso(row.CreatedAt),
                Streaming = false,
                Failed = false,
                Truncated = truncated,
                Thinking = "",
                ThinkingDone = false,
                AgentKind = agentKind,
                Model = model,
                ToolName = string.IsNullOrEmpty(toolName) ? null : toolName,
                ToolCallId = ToolCallIdFrom(metadata),
                ToolState = toolState,
                ToolArgs = toolArgs,
                Citations = citations,
                FinishReason = finishReason,
                Rating = rating,
                Refs = user?.Refs ?? new List<SentRefMeta>(),
                Quote = user?.Quote,
                PageHint = user?.PageHint,
                BizHint = user?.BizHint,
                AttachmentNames = user?.AttachmentNames ?? new List<string>(),
            });
        }
        return result;
    }

    // MARK: - Citations

    public static List<Citation> NarrowCitations(IEnumerable<Citation> raw)
    {
        var parsed = new List<Citation>();
        foreach (var item in raw)
        {
            if (item.CiteNo <= 0 || string.IsNullOrEmpty(item.Name)) continue;
            var keywords = item.Keywords?
                .Where(v => !string.IsNullOrEmpty(v))
                .ToList();
            if (keywords != null && keywords.Count == 0) keywords = null;
            parsed.Add(new Citation
            {
                CiteNo = item.CiteNo,
                Kind = CitationKinds.Contains(item.Kind) ? item.Kind : "file",
                RefId = item.RefId is > 0 ? item.RefId : null,
                Name = item.Name,
                Page = item.Page is > 0 ? item.Page : null,
                Clause = string.IsNullOrEmpty(item.Clause) ? null : item.Clause,
                ChunkId = item.ChunkId is > 0 ? item.ChunkId : null,
                Text = string.IsNullOrEmpty(item.Text) ? null : item.Text,
                Keywords = keywords,
            });
        }
        return MergeCitations(new List<Citation>(), parsed);
    }

    public static List<Citation> MergeCitations(IReadOnlyList<Citation> existing, IEnumerable<Citation> incoming)
    {
        var merged = new List<Citation>(existing);
        var indexByNo = new Dictionary<int, int>();
        for (var i = 0; i < merged.Count; i++) indexByNo[merged[i].CiteNo] = i;
        foreach (var citation in incoming)
        {
            if (indexByNo.TryGetValue(citation.CiteNo, out var index))
            {
                merged[index] = citation;
            }
            else
            {
                indexByNo[citation.CiteNo] = merged.Count;
                merged.Add(citation);
            }
        }
        return merged;
    }

    // MARK: - Sent ref parsing

    private static SentRefMeta? ParseSentRef(string line)
    {
        string rest;
        bool isFolder;
        if (line.StartsWith("[已引用文件："))
        {
            rest = line["[已引用文件：".Length..];
            isFolder = false;
        }
        else if (line.StartsWith("[已引用目录："))
        {
            rest = line["[已引用目录：".Length..];
            isFolder = true;
        }
        else
        {
            return null;
        }
        var search = 0;
        while (true)
        {
            var offset = rest.IndexOf(" (", search, StringComparison.Ordinal);
            if (offset < 0) break;
            var name = rest[..offset];
            if (!string.IsNullOrEmpty(name))
            {
                var tail = rest[(offset + 2)..];
                var meta = ParseRefTail(tail, name, isFolder);
                if (meta != null) return meta;
            }
            search = offset + 1;
        }
        return null;
    }

    private static SentRefMeta? ParseRefTail(string tail, string name, bool isFolder)
    {
        if (!tail.EndsWith(")]", StringComparison.Ordinal)) return null;
        tail = tail[..^2];
        if (tail.StartsWith("attachment_id=", StringComparison.Ordinal))
        {
            var rest = tail["attachment_id=".Length..];
            var comma = rest.IndexOf(", ", StringComparison.Ordinal);
            if (comma < 0) return null;
            var attachmentId = rest[..comma];
            if (!IsAttachmentId(attachmentId)) return null;
            tail = rest[(comma + 2)..];
        }

        string kind;
        string afterKey;
        if (tail.StartsWith("contract_id=", StringComparison.Ordinal))
        {
            kind = "contract";
            afterKey = tail["contract_id=".Length..];
        }
        else if (tail.StartsWith("case_id=", StringComparison.Ordinal))
        {
            kind = "case";
            afterKey = tail["case_id=".Length..];
        }
        else
        {
            return null;
        }

        var digitsEnd = 0;
        while (digitsEnd < afterKey.Length && afterKey[digitsEnd] is >= '0' and <= '9') digitsEnd++;
        if (digitsEnd == 0) return null;
        if (!long.TryParse(afterKey[..digitsEnd], out var ownerId)) return null;
        var rest2 = afterKey[digitsEnd..];
        if (!rest2.StartsWith(", subpath=\"", StringComparison.Ordinal)) return null;
        if (!rest2.EndsWith("\"", StringComparison.Ordinal)) return null;
        // A bare `, subpath="` tail (no value, no closing quote) would make [len..^1] an inverted
        // range; treat it as a malformed line exactly like Rust strip_prefix?.strip_suffix?.
        if (rest2.Length <= ", subpath=\"".Length) return null;
        var subpath = rest2[", subpath=\"".Length..^1];
        if (string.IsNullOrEmpty(subpath)) return null;

        return new SentRefMeta
        {
            Kind = kind,
            OwnerId = ownerId,
            Subpath = subpath,
            Name = name,
            IsFolder = isFolder,
        };
    }

    private static SelectionQuote? ParseSentQuote(string line)
    {
        const string prefix = "[已引用选段：\"";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return null;
        var rest = line[prefix.Length..];
        if (!rest.EndsWith(")]", StringComparison.Ordinal)) return null;
        rest = rest[..^2];

        var search = 0;
        while (true)
        {
            var offset = rest.IndexOf("\" (", search, StringComparison.Ordinal);
            if (offset < 0) break;
            var text = rest[..offset];
            if (!string.IsNullOrEmpty(text))
            {
                var tail = rest[(offset + 3)..];
                var quote = ParseQuoteTail(tail, text);
                if (quote != null) return quote;
            }
            search = offset + 1;
        }
        return null;
    }

    private static SelectionQuote? ParseQuoteTail(string tail, string text)
    {
        string kind;
        string afterKey;
        if (tail.StartsWith("contract_id=", StringComparison.Ordinal))
        {
            kind = "contract";
            afterKey = tail["contract_id=".Length..];
        }
        else if (tail.StartsWith("case_id=", StringComparison.Ordinal))
        {
            kind = "case";
            afterKey = tail["case_id=".Length..];
        }
        else
        {
            return null;
        }

        var digitsEnd = 0;
        while (digitsEnd < afterKey.Length && afterKey[digitsEnd] is >= '0' and <= '9') digitsEnd++;
        if (digitsEnd == 0) return null;
        if (!long.TryParse(afterKey[..digitsEnd], out var ownerId)) return null;
        var rest = afterKey[digitsEnd..];
        if (!rest.StartsWith(", subpath=\"", StringComparison.Ordinal)) return null;
        if (!rest.EndsWith("\"", StringComparison.Ordinal)) return null;
        if (rest.Length <= ", subpath=\"".Length) return null; // bare `, subpath="`: inverted range
        var subpath = rest[", subpath=\"".Length..^1];
        if (string.IsNullOrEmpty(subpath)) return null;

        var lastSegment = subpath.Split('/').Last();
        var name = string.IsNullOrEmpty(lastSegment) ? subpath : lastSegment;
        return new SelectionQuote
        {
            Kind = kind,
            OwnerId = ownerId,
            Subpath = subpath,
            Name = name,
            Text = text,
        };
    }

    private static string? ParsePageHint(string line)
    {
        const string prefix = "[当前页面：";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return null;
        if (!line.EndsWith("]", StringComparison.Ordinal)) return null;
        var inner = line[prefix.Length..^1];
        return inner.Length == 0 ? null : inner;
    }

    private static BizHint? ParseBizHint(string line)
    {
        const string prefix = "[当前业务：";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return null;
        if (!line.EndsWith("]", StringComparison.Ordinal)) return null;
        var inner = line[prefix.Length..^1];
        string rest;
        if (inner.StartsWith("本委托“", StringComparison.Ordinal)) rest = inner["本委托“".Length..];
        else if (inner.StartsWith("本案“", StringComparison.Ordinal)) rest = inner["本案“".Length..];
        else return null;

        var search = 0;
        while (true)
        {
            var offset = rest.IndexOf("” ", search, StringComparison.Ordinal);
            if (offset < 0) break;
            var title = rest[..offset];
            if (!string.IsNullOrEmpty(title))
            {
                var tail = rest[(offset + "” ".Length)..];
                string? kind = null;
                string? digits = null;
                if (tail.StartsWith("contract_id=", StringComparison.Ordinal))
                {
                    kind = "contract";
                    digits = tail["contract_id=".Length..];
                }
                else if (tail.StartsWith("case_id=", StringComparison.Ordinal))
                {
                    kind = "case";
                    digits = tail["case_id=".Length..];
                }
                if (kind != null && !string.IsNullOrEmpty(digits) && digits.All(char.IsAsciiDigit)
                    && long.TryParse(digits, out var refId))
                {
                    return new BizHint { Kind = kind, Title = title, RefId = refId };
                }
            }
            search = offset + 1;
        }
        return null;
    }

    private static string? ParseAttachmentLine(string line)
    {
        const string prefix = "[已上传附件：";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return null;
        if (!line.EndsWith(")]", StringComparison.Ordinal)) return null;
        var rest = line[prefix.Length..^2];
        var search = 0;
        while (true)
        {
            var offset = rest.IndexOf(" (attachment_id=", search, StringComparison.Ordinal);
            if (offset < 0) break;
            var name = rest[..offset];
            var attachmentId = rest[(offset + " (attachment_id=".Length)..];
            // Sanitize on the inbound path too: names written by older builds or echoed back by
            // the server must not smuggle bidi/control characters into the chip or message block.
            if (!string.IsNullOrEmpty(name) && IsAttachmentId(attachmentId)) return SanitizeAttachmentName(name);
            search = offset + 1;
        }
        return null;
    }

    private static bool IsAttachmentId(string value) =>
        value.Length > 0 && value.All(c => char.IsAsciiLetterOrDigit(c) || c == '_' || c == '-');

    private static string SanitizeAttachmentName(string raw)
    {
        var stepOne = new StringBuilder();
        var inBreakRun = false;
        foreach (var ch in raw)
        {
            if (ch is '\r' or '\n' or '[' or ']')
            {
                if (!inBreakRun)
                {
                    stepOne.Append(' ');
                    inBreakRun = true;
                }
            }
            // Drop control/format (bidi override, zero-width) chars so an attachment name cannot
            // visually disguise its extension in the chat bubble or the side chip.
            else if (char.IsControl(ch) || System.Globalization.CharUnicodeInfo.GetUnicodeCategory(ch) == System.Globalization.UnicodeCategory.Format)
            {
                continue;
            }
            else
            {
                stepOne.Append(ch);
                inBreakRun = false;
            }
        }
        var collapsed = new StringBuilder();
        var inSpace = false;
        foreach (var ch in stepOne.ToString())
        {
            if (char.IsWhiteSpace(ch))
            {
                if (!inSpace)
                {
                    collapsed.Append(' ');
                    inSpace = true;
                }
            }
            else
            {
                collapsed.Append(ch);
                inSpace = false;
            }
        }
        var trimmed = collapsed.ToString().Trim();
        return trimmed.Length == 0 ? "attachment" : trimmed;
    }

    private static bool EndsWithAttachmentBlock(string message)
    {
        var lastLine = message.Split('\n').Last();
        var trimmed = lastLine.Trim();
        return trimmed.StartsWith("[已上传附件：", StringComparison.Ordinal) && trimmed.EndsWith(']');
    }

    private static string TrimNewlines(string value)
    {
        var start = 0;
        while (start < value.Length && value[start] is '\n' or '\r') start++;
        var end = value.Length;
        while (end > start && value[end - 1] is '\n' or '\r') end--;
        return value[start..end];
    }

    private static string TrimLeadingNewlines(string value)
    {
        var start = 0;
        while (start < value.Length && value[start] is '\n' or '\r') start++;
        return value[start..];
    }

    private static MessageRole MapRole(string raw) => raw switch
    {
        "user" => MessageRole.User,
        "tool" => MessageRole.Tool,
        _ => MessageRole.Assistant,
    };

    private static string? ValidRating(string? raw) =>
        raw is "up" or "down" ? raw : null;

    private static JsonElement? MetaGet(JsonElement? metadata, string key)
    {
        if (metadata is not { } m || m.ValueKind != JsonValueKind.Object) return null;
        if (!m.TryGetProperty(key, out var v)) return null;
        return v.Clone();
    }

    private static string? MetaNonEmpty(JsonElement? metadata, string key)
    {
        var value = MetaGet(metadata, key);
        if (value is not { } v || v.ValueKind != JsonValueKind.String) return null;
        var s = v.GetString();
        return string.IsNullOrEmpty(s) ? null : s;
    }

    private static bool MetaBool(JsonElement? metadata, string key)
    {
        var value = MetaGet(metadata, key);
        return value is { } v && v.ValueKind == JsonValueKind.True;
    }

    private static string? ToolCallIdFrom(JsonElement? metadata)
    {
        var value = MetaGet(metadata, "tool_call_id");
        if (value is not { } v) return null;
        if (v.ValueKind == JsonValueKind.String)
        {
            var s = v.GetString();
            return string.IsNullOrEmpty(s) ? null : s;
        }
        if (v.ValueKind == JsonValueKind.Number && v.TryGetInt64(out var n)) return n.ToString();
        return null;
    }

    private static List<Citation> DecodeCitations(JsonElement? value)
    {
        if (value is not { } v || v.ValueKind != JsonValueKind.Array) return new List<Citation>();
        var parsed = new List<Citation>();
        foreach (var item in v.EnumerateArray())
        {
            try
            {
                var citation = JsonSerializer.Deserialize<Citation>(item.GetRawText(), FachuanJson.Options);
                if (citation != null) parsed.Add(citation);
            }
            catch (JsonException)
            {
                // skip malformed entries
            }
        }
        return NarrowCitations(parsed);
    }

    private static int CountChars(string value)
    {
        var count = 0;
        for (var i = 0; i < value.Length; i++)
        {
            if (char.IsHighSurrogate(value[i]) && i + 1 < value.Length && char.IsLowSurrogate(value[i + 1])) i++;
            count++;
        }
        return count;
    }

    private static string TakeChars(string value, int max)
    {
        if (value.Length <= max) return value;
        var count = 0;
        var i = 0;
        while (i < value.Length && count < max)
        {
            i += char.IsHighSurrogate(value[i]) && i + 1 < value.Length && char.IsLowSurrogate(value[i + 1]) ? 2 : 1;
            count++;
        }
        return value[..i];
    }
}
