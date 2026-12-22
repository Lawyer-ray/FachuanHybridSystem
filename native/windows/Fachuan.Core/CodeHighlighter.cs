namespace Fachuan.Core;

public enum CodeTokenKind
{
    Plain,
    Keyword,
    String,
    Comment,
    Number,
    TypeName,
}

public sealed record CodeToken(string Text, CodeTokenKind Kind);

/// <summary>
/// Lightweight, zero-dependency syntax tokenizer for common languages shown in AI answers
/// (C#, Python, JS/TS, JSON, SQL, Bash/PowerShell, Go, Rust, YAML).
/// Designed for streaming-friendly linear-time highlighting without backtracking regexes.
/// </summary>
public static class CodeHighlighter
{
    private static readonly HashSet<string> CommonKeywords = new(StringComparer.Ordinal)
    {
        // C# / Java / Go / Rust / JS / TS / Python
        "abstract", "as", "async", "await", "bool", "break", "byte", "case", "catch", "char",
        "class", "const", "continue", "decimal", "def", "default", "defer", "del", "do", "double",
        "elif", "else", "enum", "except", "export", "extends", "extern", "false", "False", "finally",
        "float", "fn", "for", "foreach", "from", "func", "function", "get", "global", "go", "goto",
        "if", "impl", "implements", "import", "in", "int", "interface", "internal", "is", "lambda",
        "let", "lock", "long", "loop", "match", "mod", "mut", "namespace", "new", "nil", "None",
        "nonlocal", "not", "null", "object", "or", "out", "override", "package", "params", "pass",
        "private", "protected", "pub", "public", "raise", "readonly", "record", "ref", "return",
        "sealed", "select", "self", "set", "short", "static", "string", "struct", "super", "switch",
        "this", "throw", "trait", "true", "True", "try", "type", "typeof", "uint", "ulong", "undefined",
        "unsafe", "use", "using", "var", "virtual", "void", "where", "while", "with", "yield",
    };

    private static readonly HashSet<string> SqlKeywords = new(StringComparer.OrdinalIgnoreCase)
    {
        "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE",
        "CREATE", "TABLE", "ALTER", "DROP", "INDEX", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER",
        "ON", "AS", "AND", "OR", "NOT", "NULL", "IS", "IN", "ORDER", "BY", "GROUP", "HAVING",
        "LIMIT", "OFFSET", "DISTINCT", "UNION", "ALL", "CASE", "WHEN", "THEN", "ELSE", "END",
        "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "DEFAULT", "BEGIN", "COMMIT", "ROLLBACK",
    };

    public static IReadOnlyList<CodeToken> Tokenize(string code, string? language)
    {
        var tokens = new List<CodeToken>();
        if (string.IsNullOrEmpty(code)) return tokens;

        var lang = (language ?? "").Trim().ToLowerInvariant();
        var isSql = lang is "sql" or "postgres" or "postgresql" or "mysql" or "sqlite";
        var isJson = lang is "json" or "jsonc";
        var hashComments = lang is "python" or "py" or "bash" or "sh" or "zsh" or "shell" or "ps1" or "powershell" or "yaml" or "yml" or "toml" or "ruby" or "rb";
        var dashComments = isSql;
        var slashComments = !hashComments && !isSql;

        var n = code.Length;
        var i = 0;

        // Buffer same-kind runs in a StringBuilder: the old record `with` concatenation was O(k^2)
        // per contiguous run (long comments/strings in streaming code blocks).
        var pending = new System.Text.StringBuilder();
        CodeTokenKind? pendingKind = null;
        void Flush()
        {
            if (pendingKind is { } k && pending.Length > 0)
            {
                tokens.Add(new CodeToken(pending.ToString(), k));
            }
            pending.Clear();
            pendingKind = null;
        }
        void Emit(string text, CodeTokenKind kind)
        {
            if (text.Length == 0) return;
            if (pendingKind == kind)
            {
                pending.Append(text);
                return;
            }
            Flush();
            pendingKind = kind;
            pending.Append(text);
        }

        while (i < n)
        {
            var c = code[i];

            // Line comment //
            if (slashComments && c == '/' && i + 1 < n && code[i + 1] == '/')
            {
                var end = code.IndexOf('\n', i);
                if (end < 0) end = n;
                Emit(code[i..end], CodeTokenKind.Comment);
                i = end;
                continue;
            }
            // Block comment /* ... */
            if (slashComments && c == '/' && i + 1 < n && code[i + 1] == '*')
            {
                var end = code.IndexOf("*/", i + 2, StringComparison.Ordinal);
                end = end < 0 ? n : end + 2;
                Emit(code[i..end], CodeTokenKind.Comment);
                i = end;
                continue;
            }
            // Hash comment #
            if (hashComments && c == '#')
            {
                var end = code.IndexOf('\n', i);
                if (end < 0) end = n;
                Emit(code[i..end], CodeTokenKind.Comment);
                i = end;
                continue;
            }
            // SQL line comment --
            if (dashComments && c == '-' && i + 1 < n && code[i + 1] == '-')
            {
                var end = code.IndexOf('\n', i);
                if (end < 0) end = n;
                Emit(code[i..end], CodeTokenKind.Comment);
                i = end;
                continue;
            }

            // String literal "...", '...', `...`
            if (c is '"' or '\'' or '`')
            {
                var quote = c;
                var j = i + 1;
                while (j < n)
                {
                    if (code[j] == '\\' && j + 1 < n)
                    {
                        j += 2;
                        continue;
                    }
                    if (code[j] == quote)
                    {
                        j++;
                        break;
                    }
                    if (code[j] == '\n' && quote != '`') break;
                    j++;
                }
                var lit = code[i..j];
                if (isJson)
                {
                    // Distinguish JSON property key vs string value.
                    var k = j;
                    while (k < n && (code[k] == ' ' || code[k] == '\t')) k++;
                    var isKey = k < n && code[k] == ':';
                    Emit(lit, isKey ? CodeTokenKind.TypeName : CodeTokenKind.String);
                }
                else
                {
                    Emit(lit, CodeTokenKind.String);
                }
                i = j;
                continue;
            }

            // Number literal
            if (char.IsAsciiDigit(c) && (i == 0 || !IsIdentPart(code[i - 1])))
            {
                var j = i + 1;
                while (j < n && (char.IsAsciiHexDigit(code[j]) || code[j] is '.' or '_' or 'x' or 'X')) j++;
                Emit(code[i..j], CodeTokenKind.Number);
                i = j;
                continue;
            }

            // Identifier / keyword
            if (IsIdentStart(c))
            {
                var j = i + 1;
                while (j < n && IsIdentPart(code[j])) j++;
                var word = code[i..j];
                if (isSql && SqlKeywords.Contains(word))
                {
                    Emit(word, CodeTokenKind.Keyword);
                }
                else if (isJson && word is "true" or "false" or "null")
                {
                    Emit(word, CodeTokenKind.Keyword);
                }
                else if (!isSql && !isJson && CommonKeywords.Contains(word))
                {
                    Emit(word, CodeTokenKind.Keyword);
                }
                else if (!isSql && !isJson && word.Length >= 2 && char.IsAsciiLetterUpper(word[0]) && word.Any(char.IsAsciiLetterLower))
                {
                    Emit(word, CodeTokenKind.TypeName);
                }
                else
                {
                    Emit(word, CodeTokenKind.Plain);
                }
                i = j;
                continue;
            }

            Emit(c.ToString(), CodeTokenKind.Plain);
            i++;
        }
        Flush();

        return tokens;
    }

    private static bool IsIdentStart(char c) => char.IsAsciiLetter(c) || c == '_';
    private static bool IsIdentPart(char c) => char.IsAsciiLetterOrDigit(c) || c == '_';
}
