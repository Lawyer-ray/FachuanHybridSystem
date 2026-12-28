using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace Fachuan.Core;

/// <summary>
/// On-device pseudonymization categories. <see cref="PseudonymCategoryExtensions.Label"/> is part
/// of the placeholder protocol (not UI copy): the cloud only ever sees stable tokens such as
/// <c>[公司_甲]</c> / <c>[证件号_01]</c>, and the local session map restores the real value.
/// </summary>
public enum PseudonymCategory
{
    Organization,
    Person,
    IdNumber,
    CreditCode,
    BankCard,
    Phone,
    Custom,
}

/// <summary>Placeholder protocol helpers (label, ordinal, parsing) shared by the map and pipeline.</summary>
public static class PseudonymCategoryExtensions
{
    private static readonly char[] ChineseOrdinals = { '甲', '乙', '丙', '丁', '戊', '己', '庚', '辛', '壬', '癸' };

    public static string Label(this PseudonymCategory category) => category switch
    {
        PseudonymCategory.Organization => "公司",
        PseudonymCategory.Person => "自然人",
        PseudonymCategory.IdNumber => "证件号",
        PseudonymCategory.CreditCode => "信用代码",
        PseudonymCategory.BankCard => "银行卡",
        PseudonymCategory.Phone => "手机号",
        PseudonymCategory.Custom => "保护词",
        _ => throw new ArgumentOutOfRangeException(nameof(category), category, "unknown pseudonym category"),
    };

    /// <summary>Organizations and people use 天干 ordinals (甲/乙/…); everything else uses 01/02/….</summary>
    public static bool UsesChineseOrdinal(this PseudonymCategory category) =>
        category is PseudonymCategory.Organization or PseudonymCategory.Person;

    public static string Placeholder(this PseudonymCategory category, int index)
    {
        string suffix;
        if (category.UsesChineseOrdinal() && index >= 1 && index <= ChineseOrdinals.Length)
        {
            suffix = ChineseOrdinals[index - 1].ToString();
        }
        else if (category.UsesChineseOrdinal())
        {
            suffix = index.ToString(CultureInfo.InvariantCulture);
        }
        else
        {
            suffix = index.ToString("00", CultureInfo.InvariantCulture);
        }
        return $"[{category.Label()}_{suffix}]";
    }

    /// <summary>Parses the ordinal of a placeholder belonging to this category, or null if it is not one.</summary>
    public static int? OrdinalIndex(this PseudonymCategory category, string placeholder)
    {
        var head = $"[{category.Label()}_";
        if (!placeholder.StartsWith(head, StringComparison.Ordinal) || !placeholder.EndsWith(']')) return null;
        var suffix = placeholder[head.Length..^1];
        if (int.TryParse(suffix, NumberStyles.Integer, CultureInfo.InvariantCulture, out var number)) return number;
        if (suffix.Length == 1)
        {
            var position = Array.IndexOf(ChineseOrdinals, suffix[0]);
            if (position >= 0) return position + 1;
        }
        return null;
    }
}

/// <summary>Caller-injected entity (from NLP tagging or case context) so detection is environment-free.</summary>
public sealed record PseudonymEntity(string Name, PseudonymCategory Category);

/// <summary>One applied substitution: original value, issued placeholder and its category.</summary>
public sealed record PseudonymReplacement(string Original, string Placeholder, PseudonymCategory Category);

/// <summary>Outgoing text plus the session map that can restore it and the substitutions applied.</summary>
public sealed record PseudonymizeResult(
    string OutgoingText,
    PseudonymSessionMap UpdatedMap,
    IReadOnlyList<PseudonymReplacement> Replacements);

public enum PseudonymizerErrorKind
{
    InvalidSchema,
    SealFailed,
    UnsealFailed,
}

/// <summary>Schema/encryption failure for the pseudonym session map (fail-closed).</summary>
public sealed class PseudonymizerError : Exception
{
    public PseudonymizerError(PseudonymizerErrorKind kind, string message) : base(message) => Kind = kind;

    public PseudonymizerErrorKind Kind { get; }

    public static PseudonymizerError InvalidSchema(string message) =>
        new(PseudonymizerErrorKind.InvalidSchema, message);

    public static PseudonymizerError SealFailed() =>
        new(PseudonymizerErrorKind.SealFailed, "pseudonym session map seal failed");

    public static PseudonymizerError UnsealFailed() =>
        new(PseudonymizerErrorKind.UnsealFailed, "pseudonym session map unseal failed");
}

/// <summary>
/// Session-scoped bijection between original values and placeholders: follow-up turns reuse the
/// same token, and persisted maps are sealed with AES-256-GCM (12-byte nonce + ciphertext +
/// 16-byte tag, AAD authenticated). Schema failures are rejected fail-closed.
/// </summary>
public sealed class PseudonymSessionMap
{
    public const int CurrentSchemaVersion = 1;
    private const int NonceSize = 12;
    private const int TagSize = 16;

    private readonly Dictionary<string, string> _forward;
    private readonly Dictionary<string, string> _reverse;

    public PseudonymSessionMap()
        : this(CurrentSchemaVersion, NewMap(), NewMap())
    {
    }

    public PseudonymSessionMap(
        Dictionary<string, string> forward,
        Dictionary<string, string> reverse)
        : this(
            CurrentSchemaVersion,
            new Dictionary<string, string>(forward, StringComparer.Ordinal),
            new Dictionary<string, string>(reverse, StringComparer.Ordinal))
    {
    }

    private PseudonymSessionMap(
        int schemaVersion,
        Dictionary<string, string> forward,
        Dictionary<string, string> reverse)
    {
        SchemaVersion = schemaVersion;
        _forward = forward;
        _reverse = reverse;
    }

    public int SchemaVersion { get; }

    public IReadOnlyDictionary<string, string> Forward => _forward;

    public IReadOnlyDictionary<string, string> Reverse => _reverse;

    private static Dictionary<string, string> NewMap() => new(StringComparer.Ordinal);

    public PseudonymSessionMap Clone() => new(
        SchemaVersion,
        new Dictionary<string, string>(_forward, StringComparer.Ordinal),
        new Dictionary<string, string>(_reverse, StringComparer.Ordinal));

    /// <summary>
    /// Reuses the existing placeholder for a known entity; otherwise issues the next deterministic
    /// ordinal for the category (甲、乙… / 01、02…).
    /// </summary>
    public string Register(string entity, PseudonymCategory category)
    {
        if (entity.Length == 0) return entity;
        if (_forward.TryGetValue(entity, out var existing)) return existing;
        var maxIndex = 0;
        foreach (var placeholder in _reverse.Keys)
        {
            if (category.OrdinalIndex(placeholder) is int index && index > maxIndex) maxIndex = index;
        }
        var created = category.Placeholder(maxIndex + 1);
        _forward[entity] = created;
        _reverse[created] = entity;
        return created;
    }

    /// <summary>Single-pass token replacement so restored originals are never rescanned as tokens.</summary>
    public string Restore(string text)
    {
        if (_reverse.Count == 0 || text.Length == 0) return text;
        var tokens = SortedTokens();
        var builder = new StringBuilder(text.Length);
        var cursor = 0;
        var segmentStart = 0;
        while (cursor < text.Length)
        {
            var character = text[cursor];
            if (character == '[' || character == '〖')
            {
                var matched = false;
                foreach (var (placeholder, entity) in tokens)
                {
                    if (!MatchesAt(text, cursor, placeholder)) continue;
                    if (segmentStart < cursor) builder.Append(text, segmentStart, cursor - segmentStart);
                    builder.Append(entity);
                    cursor += placeholder.Length;
                    segmentStart = cursor;
                    matched = true;
                    break;
                }
                if (matched) continue;
            }
            cursor++;
        }
        if (segmentStart < text.Length) builder.Append(text, segmentStart, text.Length - segmentStart);
        return builder.ToString();
    }

    /// <summary>An empty map is valid; any non-bijection, empty value, malformed or overlong token is rejected.</summary>
    public void Validate()
    {
        if (SchemaVersion != CurrentSchemaVersion)
        {
            throw PseudonymizerError.InvalidSchema($"unsupported schemaVersion {SchemaVersion}");
        }
        if (_forward.Count != _reverse.Count)
        {
            throw PseudonymizerError.InvalidSchema("forward/reverse count mismatch");
        }
        foreach (var (entity, placeholder) in _forward)
        {
            if (entity.Length == 0 || !IsWellFormedPlaceholder(placeholder)
                || !_reverse.TryGetValue(placeholder, out var reverseEntity) || reverseEntity != entity)
            {
                throw PseudonymizerError.InvalidSchema("forward entry is not a valid bijection");
            }
        }
        foreach (var (placeholder, entity) in _reverse)
        {
            if (entity.Length == 0 || !IsWellFormedPlaceholder(placeholder)
                || !_forward.TryGetValue(entity, out var forwardPlaceholder) || forwardPlaceholder != placeholder)
            {
                throw PseudonymizerError.InvalidSchema("reverse entry is not a valid bijection");
            }
        }
    }

    public string ToJson()
    {
        return JsonSerializer.Serialize(new WireFormat
        {
            SchemaVersion = SchemaVersion,
            Forward = _forward,
            Reverse = _reverse,
        });
    }

    /// <summary>A missing <c>schemaVersion</c> decodes as 0 so <see cref="Validate"/> rejects it.</summary>
    public static PseudonymSessionMap FromJson(string json)
    {
        var wire = JsonSerializer.Deserialize<WireFormat>(json)
            ?? throw new JsonException("pseudonym session map payload is null");
        if (wire.Forward is null || wire.Reverse is null)
        {
            throw new JsonException("pseudonym session map payload is missing forward/reverse");
        }
        return new PseudonymSessionMap(
            wire.SchemaVersion ?? 0,
            new Dictionary<string, string>(wire.Forward, StringComparer.Ordinal),
            new Dictionary<string, string>(wire.Reverse, StringComparer.Ordinal));
    }

    public byte[] Seal(byte[] key, string aad)
    {
        try
        {
            Validate();
            var plaintext = Encoding.UTF8.GetBytes(ToJson());
            var nonce = RandomNumberGenerator.GetBytes(NonceSize);
            var ciphertext = new byte[plaintext.Length];
            var tag = new byte[TagSize];
            using var aes = new AesGcm(key, TagSize);
            aes.Encrypt(nonce, plaintext, ciphertext, tag, Encoding.UTF8.GetBytes(aad));
            var sealedData = new byte[NonceSize + ciphertext.Length + TagSize];
            nonce.CopyTo(sealedData, 0);
            ciphertext.CopyTo(sealedData, NonceSize);
            tag.CopyTo(sealedData, NonceSize + ciphertext.Length);
            return sealedData;
        }
        catch (PseudonymizerError)
        {
            throw;
        }
        catch (Exception)
        {
            throw PseudonymizerError.SealFailed();
        }
    }

    public static PseudonymSessionMap Unseal(byte[] sealedData, byte[] key, string aad)
    {
        if (sealedData.Length < NonceSize + TagSize) throw PseudonymizerError.UnsealFailed();
        try
        {
            var nonce = sealedData.AsSpan(0, NonceSize);
            var ciphertext = sealedData.AsSpan(NonceSize, sealedData.Length - NonceSize - TagSize);
            var tag = sealedData.AsSpan(sealedData.Length - TagSize, TagSize);
            var plaintext = new byte[ciphertext.Length];
            using var aes = new AesGcm(key, TagSize);
            aes.Decrypt(nonce, ciphertext, tag, plaintext, Encoding.UTF8.GetBytes(aad));
            var decoded = FromJson(Encoding.UTF8.GetString(plaintext));
            decoded.Validate();
            return decoded;
        }
        catch (PseudonymizerError)
        {
            throw;
        }
        catch (Exception)
        {
            throw PseudonymizerError.UnsealFailed();
        }
    }

    internal static bool IsWellFormedPlaceholder(string value)
    {
        if (value.Length < 3) return false;
        if (Encoding.UTF8.GetByteCount(value) > StreamingDePseudonymizer.MaxTokenLength) return false;
        var expectedClose = value[0] switch
        {
            '[' => ']',
            '〖' => '〗',
            _ => '\0',
        };
        if (expectedClose == '\0' || value[^1] != expectedClose) return false;
        var inner = value.AsSpan(1, value.Length - 2);
        if (inner.IsEmpty) return false;
        foreach (var character in inner)
        {
            if (character is '[' or ']' or '〖' or '〗') return false;
        }
        return true;
    }

    private List<(string Placeholder, string Entity)> SortedTokens()
    {
        var tokens = new List<(string Placeholder, string Entity)>(_reverse.Count);
        foreach (var (placeholder, entity) in _reverse) tokens.Add((placeholder, entity));
        tokens.Sort(static (lhs, rhs) =>
        {
            var lhsBytes = Encoding.UTF8.GetByteCount(lhs.Placeholder);
            var rhsBytes = Encoding.UTF8.GetByteCount(rhs.Placeholder);
            if (lhsBytes != rhsBytes) return rhsBytes.CompareTo(lhsBytes);
            return string.CompareOrdinal(lhs.Placeholder, rhs.Placeholder);
        });
        return tokens;
    }

    private static bool MatchesAt(string text, int index, string token)
    {
        if (index + token.Length > text.Length) return false;
        return string.CompareOrdinal(text, index, token, 0, token.Length) == 0;
    }

    private sealed class WireFormat
    {
        [JsonPropertyName("schemaVersion")]
        public int? SchemaVersion { get; set; }

        [JsonPropertyName("forward")]
        public Dictionary<string, string>? Forward { get; set; }

        [JsonPropertyName("reverse")]
        public Dictionary<string, string>? Reverse { get; set; }
    }
}

/// <summary>
/// Pure on-device outgoing pipeline: manual terms (longest, highest priority) → deterministic
/// regex validators with real check digits → injected entities. Offsets are UTF-16 string indices.
/// </summary>
public static partial class LocalPseudonymizer
{
    private static readonly int[] IdWeights = { 7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2 };
    private const string IdCheckMap = "10X98765432";
    private const string CreditAlphabet = "0123456789ABCDEFGHJKLMNPQRTUWXY";
    private static readonly int[] CreditWeights = { 1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28 };

    private readonly record struct Candidate(int Start, int Length, PseudonymCategory Category, int Priority);

    public static PseudonymizeResult Pseudonymize(
        string text,
        IReadOnlyList<string>? manualTerms = null,
        PseudonymSessionMap? map = null,
        IReadOnlyList<PseudonymEntity>? entities = null)
    {
        var sessionMap = map ?? new PseudonymSessionMap();
        var terms = manualTerms ?? Array.Empty<string>();
        var injected = entities ?? Array.Empty<PseudonymEntity>();
        if (text.Length == 0)
        {
            return new PseudonymizeResult(text, sessionMap.Clone(), Array.Empty<PseudonymReplacement>());
        }

        var candidates = new List<Candidate>();
        foreach (var term in terms)
        {
            if (term.Length == 0) continue;
            foreach (var range in LiteralRanges(term, text))
            {
                candidates.Add(new Candidate(range.Start, range.Length, PseudonymCategory.Custom, 0));
            }
        }
        candidates.AddRange(RegexCandidates(text));
        foreach (var entity in injected)
        {
            if (entity.Name.Length == 0) continue;
            foreach (var range in LiteralRanges(entity.Name, text))
            {
                candidates.Add(new Candidate(range.Start, range.Length, entity.Category, 5));
            }
        }

        candidates.Sort(static (lhs, rhs) =>
        {
            if (lhs.Priority != rhs.Priority) return lhs.Priority.CompareTo(rhs.Priority);
            if (lhs.Length != rhs.Length) return rhs.Length.CompareTo(lhs.Length);
            return lhs.Start.CompareTo(rhs.Start);
        });

        var selected = new List<Candidate>();
        foreach (var candidate in candidates)
        {
            var overlaps = false;
            foreach (var kept in selected)
            {
                if (kept.Start < candidate.Start + candidate.Length && candidate.Start < kept.Start + kept.Length)
                {
                    overlaps = true;
                    break;
                }
            }
            if (!overlaps) selected.Add(candidate);
        }
        selected.Sort(static (lhs, rhs) => lhs.Start.CompareTo(rhs.Start));

        var updatedMap = sessionMap.Clone();
        var outgoing = new StringBuilder(text.Length);
        var replacements = new List<PseudonymReplacement>();
        var cursor = 0;
        foreach (var candidate in selected)
        {
            if (candidate.Start > cursor) outgoing.Append(text, cursor, candidate.Start - cursor);
            var original = text.Substring(candidate.Start, candidate.Length);
            var placeholder = updatedMap.Register(original, candidate.Category);
            outgoing.Append(placeholder);
            replacements.Add(new PseudonymReplacement(original, placeholder, candidate.Category));
            cursor = candidate.Start + candidate.Length;
        }
        if (cursor < text.Length) outgoing.Append(text, cursor, text.Length - cursor);
        return new PseudonymizeResult(outgoing.ToString(), updatedMap, replacements);
    }

    /// <summary>18-digit resident ID: GB 11643 MOD 11-2 check digit (X for 10).</summary>
    public static bool IsValidIdNumber(string value)
    {
        if (value.Length != 18) return false;
        var sum = 0;
        for (var index = 0; index < 17; index++)
        {
            var character = value[index];
            if (!char.IsAsciiDigit(character)) return false;
            sum += (character - '0') * IdWeights[index];
        }
        return char.ToUpperInvariant(value[17]) == IdCheckMap[sum % 11];
    }

    /// <summary>18-digit unified social credit code: GB 32100 mod-31 check over weighted alphabet.</summary>
    public static bool IsValidCreditCode(string value)
    {
        if (value.Length != 18) return false;
        var sum = 0;
        for (var index = 0; index < 17; index++)
        {
            var position = CreditAlphabet.IndexOf(char.ToUpperInvariant(value[index]));
            if (position < 0) return false;
            sum += position * CreditWeights[index];
        }
        var checkIndex = (31 - (sum % 31)) % 31;
        return char.ToUpperInvariant(value[17]) == CreditAlphabet[checkIndex];
    }

    /// <summary>13–19 digit bank card number: Luhn check.</summary>
    public static bool IsValidBankCard(string value)
    {
        if (value.Length < 13 || value.Length > 19) return false;
        var sum = 0;
        var offset = 0;
        for (var index = value.Length - 1; index >= 0; index--)
        {
            var character = value[index];
            if (!char.IsAsciiDigit(character)) return false;
            var digit = character - '0';
            if (offset % 2 == 1)
            {
                var doubled = digit * 2;
                sum += doubled > 9 ? doubled - 9 : doubled;
            }
            else
            {
                sum += digit;
            }
            offset++;
        }
        return sum % 10 == 0;
    }

    [GeneratedRegex(@"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])", RegexOptions.None, 100)]
    private static partial Regex IdNumberRegex();

    [GeneratedRegex(@"(?<![0-9A-Za-z])[0-9A-HJ-NP-RTUWXY]{18}(?![0-9A-Za-z])", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, 100)]
    private static partial Regex CreditCodeRegex();

    [GeneratedRegex(@"(?<!\d)\d{13,19}(?!\d)", RegexOptions.None, 100)]
    private static partial Regex BankCardRegex();

    [GeneratedRegex(@"(?<!\d)1[3-9]\d{9}(?!\d)", RegexOptions.None, 100)]
    private static partial Regex PhoneRegex();

    private static List<Candidate> RegexCandidates(string text)
    {
        var candidates = new List<Candidate>();
        foreach (Match match in IdNumberRegex().Matches(text))
        {
            if (IsValidIdNumber(match.Value))
            {
                candidates.Add(new Candidate(match.Index, match.Length, PseudonymCategory.IdNumber, 1));
            }
        }
        foreach (Match match in CreditCodeRegex().Matches(text))
        {
            if (IsValidCreditCode(match.Value))
            {
                candidates.Add(new Candidate(match.Index, match.Length, PseudonymCategory.CreditCode, 2));
            }
        }
        foreach (Match match in BankCardRegex().Matches(text))
        {
            if (IsValidBankCard(match.Value))
            {
                candidates.Add(new Candidate(match.Index, match.Length, PseudonymCategory.BankCard, 3));
            }
        }
        foreach (Match match in PhoneRegex().Matches(text))
        {
            candidates.Add(new Candidate(match.Index, match.Length, PseudonymCategory.Phone, 4));
        }
        return candidates;
    }

    private static List<(int Start, int Length)> LiteralRanges(string term, string text)
    {
        var ranges = new List<(int Start, int Length)>();
        var cursor = 0;
        while (cursor < text.Length)
        {
            var found = text.IndexOf(term, cursor, StringComparison.Ordinal);
            if (found < 0) break;
            ranges.Add((found, term.Length));
            cursor = found + term.Length;
        }
        return ranges;
    }
}

/// <summary>
/// Inbound streaming boundary holdback: an SSE delta can split a placeholder in the middle, so a
/// trailing unclosed left delimiter within <see cref="MaxTokenLength"/> bytes is retained; the rest
/// is restored immediately. <see cref="Finish"/> (or an overlong tail) flushes verbatim so nothing
/// is swallowed and half a placeholder never flashes.
/// </summary>
public sealed class StreamingDePseudonymizer
{
    public const int MaxTokenLength = 24;

    private PseudonymSessionMap _map;
    private string _holdbackBuffer = string.Empty;

    public StreamingDePseudonymizer(PseudonymSessionMap? map = null) => _map = map ?? new PseudonymSessionMap();

    public string Consume(string delta)
    {
        if (delta.Length == 0) return string.Empty;
        _holdbackBuffer += delta;
        var (emitted, retained) = SplitHoldback(_holdbackBuffer);
        _holdbackBuffer = retained;
        return emitted.Length == 0 ? string.Empty : _map.Restore(emitted);
    }

    public string Finish()
    {
        if (_holdbackBuffer.Length == 0) return string.Empty;
        var pending = _holdbackBuffer;
        _holdbackBuffer = string.Empty;
        return _map.Restore(pending);
    }

    /// <summary>Screen lock / session switch / end: drops both the retained tail and the reverse map.</summary>
    public void ClearSensitiveState()
    {
        _holdbackBuffer = string.Empty;
        _map = new PseudonymSessionMap();
    }

    private static (string Emitted, string Retained) SplitHoldback(string buffer)
    {
        var openIndex = buffer.AsSpan().LastIndexOfAny('[', '〖');
        if (openIndex < 0) return (buffer, string.Empty);
        var closer = buffer[openIndex] == '〖' ? '〗' : ']';
        if (buffer.AsSpan(openIndex + 1).IndexOf(closer) >= 0) return (buffer, string.Empty);
        if (Encoding.UTF8.GetByteCount(buffer.AsSpan(openIndex)) >= MaxTokenLength)
        {
            return (buffer, string.Empty);
        }
        return (buffer.Substring(0, openIndex), buffer.Substring(openIndex));
    }
}
