using System.Globalization;
using System.IO.Compression;
using System.Text;

namespace Fachuan.Core;

/// <summary>Number/display format of a column, driving the cell <c>numFmt</c> and the total-row style.</summary>
public enum XlsxColumnFormat
{
    General,
    Text,
    Number,
    Currency,
    Percent,
}

/// <summary>Column metadata (width + number format). <see cref="XlsxSheet.Rows"/> carries its own header rows.</summary>
public sealed record XlsxColumn(double Width = 18, XlsxColumnFormat Format = XlsxColumnFormat.General);

/// <summary>
/// Cell value: amounts/numbers are written as real <c>t="n"</c> numbers and totals as a
/// <c>&lt;f&gt;</c> formula (optionally with a cached result) instead of dead text.
/// </summary>
public abstract record XlsxCell
{
    public sealed record Text(string Value) : XlsxCell;

    public sealed record Number(double Value) : XlsxCell;

    public sealed record Currency(double Value) : XlsxCell;

    public sealed record Formula(string Expression, double? Cached = null) : XlsxCell;
}

/// <summary>A worksheet. The first <see cref="HeaderRowCount"/> rows are rendered bold (0 = no header).</summary>
public sealed record XlsxSheet
{
    public required string Name { get; init; }

    public IReadOnlyList<XlsxColumn>? Columns { get; init; }

    public required IReadOnlyList<IReadOnlyList<XlsxCell>> Rows { get; init; }

    public int HeaderRowCount { get; init; } = 1;
}

public enum XlsxColumnKind
{
    Text,
    Number,
    Currency,
    Percent,
}

public sealed record XlsxColumnInfo(XlsxColumnKind Kind, bool IsSummable);

/// <summary>
/// Column type inference and numeric parsing for Markdown tables
/// (mirrors Apple <c>XLSXTableParsing</c>).
/// </summary>
public static class XlsxTableParsing
{
    private static readonly HashSet<string> PlaceholderTokens = new(StringComparer.Ordinal)
    {
        "", "-", "—", "–", "n/a", "na", "无", "/",
    };

    private static readonly string[] AmountHeaderHints =
    {
        "金额", "本金", "利息", "费用", "价款", "合计", "余额", "单价", "应收", "应付",
        "税", "赔偿", "违约金", "总额", "成本", "小计", "元",
    };

    private static readonly string[] OrdinalHeaders = { "序号", "编号", "序", "no", "no.", "id", "#" };

    private static readonly string[] AmountNoise = { "¥", "￥", "$", ",", "，", " ", "\u00A0", "元", "人民币" };

    /// <summary>
    /// Parses an amount: tolerates <c>¥</c>/<c>￥</c>/<c>$</c>, thousands separators <c>,</c>/<c>，</c>,
    /// <c>元</c>, parenthesised negatives and a leading plus; anything ending in <c>%</c> returns null.
    /// </summary>
    public static double? ParseAmount(string raw)
    {
        var text = raw.Trim();
        if (text.Length == 0 || text.EndsWith('%')) return null;
        var wrappedNegative = text.StartsWith('(') && text.EndsWith(')');
        if (wrappedNegative) text = text[1..^1];
        foreach (var token in AmountNoise) text = text.Replace(token, "");
        if (text.StartsWith('+')) text = text[1..];
        text = text.Trim();
        if (text.Length == 0) return null;
        if (!double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var value)) return null;
        if (!double.IsFinite(value)) return null;
        return wrappedNegative ? -value : value;
    }

    /// <summary>Whether the text carries an amount marker (currency sign, thousands separator or「元」).</summary>
    public static bool HasAmountMarker(string raw) =>
        raw.Contains('¥') || raw.Contains('￥') || raw.Contains('元') || raw.Contains(',') || raw.Contains('，');

    /// <summary>Parses a percentage: <c>8.5%</c> → 0.085 (the same scale Excel stores percentages at).</summary>
    public static double? ParsePercent(string raw)
    {
        var text = raw.Trim();
        if (!text.EndsWith('%')) return null;
        var value = ParseAmount(text[..^1]);
        return value / 100;
    }

    /// <summary>Infers <c>percent</c>/<c>currency</c>/<c>number</c>/<c>text</c> per column and whether it may be auto-SUMed.</summary>
    public static IReadOnlyList<XlsxColumnInfo> InferColumns(
        IReadOnlyList<string> header, IReadOnlyList<IReadOnlyList<string>> rows)
    {
        var columnCount = Math.Max(header.Count, rows.Count == 0 ? 0 : rows.Max(row => row.Count));
        if (columnCount <= 0) return Array.Empty<XlsxColumnInfo>();
        var result = new List<XlsxColumnInfo>(columnCount);
        for (var column = 0; column < columnCount; column++)
        {
            var title = column < header.Count ? header[column] : "";
            var values = new List<string>();
            foreach (var row in rows)
            {
                if (column >= row.Count) continue;
                var trimmed = row[column].Trim();
                if (PlaceholderTokens.Contains(trimmed.ToLowerInvariant())) continue;
                values.Add(trimmed);
            }
            if (values.Count == 0)
            {
                result.Add(new XlsxColumnInfo(HeaderHintsAmount(title) ? XlsxColumnKind.Currency : XlsxColumnKind.Text, false));
                continue;
            }
            var percentCount = values.Count(value => ParsePercent(value) is not null);
            var amountCount = values.Count(value => ParseAmount(value) is not null);
            var markedCount = values.Count(value => ParseAmount(value) is not null && HasAmountMarker(value));
            var ordinal = HeaderHintsOrdinal(title) || IsSequentialNumbers(values);
            if (percentCount == values.Count)
            {
                result.Add(new XlsxColumnInfo(XlsxColumnKind.Percent, false));
            }
            else if (amountCount == values.Count)
            {
                var currency = markedCount > 0 || HeaderHintsAmount(title);
                result.Add(new XlsxColumnInfo(currency ? XlsxColumnKind.Currency : XlsxColumnKind.Number, !ordinal));
            }
            else
            {
                result.Add(new XlsxColumnInfo(XlsxColumnKind.Text, false));
            }
        }
        return result;
    }

    private static bool HeaderHintsAmount(string title)
    {
        var normalized = title.Trim().ToLowerInvariant();
        return AmountHeaderHints.Any(normalized.Contains);
    }

    private static bool HeaderHintsOrdinal(string title)
    {
        var normalized = title.Trim().ToLowerInvariant();
        if (OrdinalHeaders.Contains(normalized)) return true;
        return normalized.Contains("序号") || normalized.Contains("编号");
    }

    private static bool IsSequentialNumbers(IReadOnlyList<string> values)
    {
        if (values.Count <= 1) return false;
        for (var index = 0; index < values.Count; index++)
        {
            var value = ParseAmount(values[index]);
            if (value is null) return false;
            if (Math.Abs(value.Value - (index + 1)) >= 0.000001) return false;
        }
        return true;
    }
}

/// <summary>
/// Zero-dependency OpenXML (<c>.xlsx</c>) exporter mirroring Apple <c>XLSXExporter</c>:
/// five fixed package parts plus one worksheet part per sheet, all packed by
/// <see cref="ZipArchive"/>. Output bytes are reproducible (fixed entry timestamp).
/// </summary>
public static class XlsxExporter
{
    public const string SpreadsheetNamespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
    private const string RelationshipsNamespace = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    private const string PackageRelsNamespace = "http://schemas.openxmlformats.org/package/2006/relationships";
    private const string ContentTypesNamespace = "http://schemas.openxmlformats.org/package/2006/content-types";
    private const string XmlHeader = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n";

    // Fixed DOS timestamp (2025-01-01 00:00) so the exported bytes are reproducible.
    private static readonly DateTimeOffset FixedEntryTimestamp = new(2025, 1, 1, 0, 0, 0, TimeSpan.Zero);

    /// <summary>
    /// Exports every sheet; an empty <paramref name="sheets"/> still yields a valid workbook with an
    /// empty <c>Sheet1</c>.
    /// </summary>
    public static byte[] Export(IReadOnlyList<XlsxSheet> sheets)
    {
        var source = sheets.Count == 0
            ? new[] { new XlsxSheet { Name = "Sheet1", Rows = Array.Empty<IReadOnlyList<XlsxCell>>() } }
            : sheets;
        var entries = new List<(string Name, string Text)>
        {
            ("[Content_Types].xml", ContentTypesXml(source.Count)),
            ("_rels/.rels", RootRelsXml()),
            ("xl/workbook.xml", WorkbookXml(UniqueSheetNames(source))),
            ("xl/_rels/workbook.xml.rels", WorkbookRelsXml(source.Count)),
            ("xl/styles.xml", StylesXml()),
        };
        for (var index = 0; index < source.Count; index++)
        {
            entries.Add(($"xl/worksheets/sheet{index + 1}.xml", SheetXml(source[index])));
        }
        return Zip(entries);
    }

    /// <summary>
    /// Markdown table → numeric <c>.xlsx</c>: infers amount/number/percent columns and appends a
    /// <c>SUM</c> total row (the ordinal column is never summed).
    /// </summary>
    public static byte[] FromMarkdownTable(
        IReadOnlyList<string> header, IReadOnlyList<IReadOnlyList<string>> rows, string sheetName = "表格")
    {
        var columnCount = Math.Max(header.Count, rows.Count == 0 ? 0 : rows.Max(row => row.Count));
        var infos = XlsxTableParsing.InferColumns(header, rows);
        var columns = new List<XlsxColumn>(columnCount);
        for (var column = 0; column < columnCount; column++)
        {
            var kind = column < infos.Count ? infos[column].Kind : XlsxColumnKind.Text;
            var maxLength = MaxDisplayWidth(header, rows, column);
            var width = Math.Min(Math.Max(maxLength * 1.15 + 4, 10), 48);
            columns.Add(new XlsxColumn(
                Math.Round(width * 10, MidpointRounding.AwayFromZero) / 10, FormatFor(kind)));
        }
        var sheetRows = new List<IReadOnlyList<XlsxCell>>
        {
            Padded(header.Select(cell => (XlsxCell)new XlsxCell.Text(cell)).ToList(), columnCount),
        };
        foreach (var row in rows)
        {
            var cells = new List<XlsxCell>(columnCount);
            for (var column = 0; column < columnCount; column++)
            {
                var raw = column < row.Count ? row[column] : "";
                cells.Add(MarkdownCell(raw, column < infos.Count ? infos[column].Kind : XlsxColumnKind.Text));
            }
            sheetRows.Add(cells);
        }
        var summable = new List<int>();
        for (var column = 0; column < Math.Min(infos.Count, columnCount); column++)
        {
            if (infos[column].IsSummable) summable.Add(column);
        }
        if (rows.Count > 0 && summable.Count > 0)
        {
            var dataEndRow = rows.Count + 1;
            var totalCells = new List<XlsxCell>(columnCount);
            for (var column = 0; column < columnCount; column++) totalCells.Add(new XlsxCell.Text(""));
            if (!summable.Contains(0)) totalCells[0] = new XlsxCell.Text("合计");
            foreach (var column in summable)
            {
                var letter = ColumnName(column);
                var cached = SumColumn(sheetRows.Skip(1).ToList(), column);
                totalCells[column] = new XlsxCell.Formula($"SUM({letter}2:{letter}{dataEndRow})", cached);
            }
            sheetRows.Add(totalCells);
        }
        return Export(new[]
        {
            new XlsxSheet
            {
                Name = sheetName,
                Columns = columns,
                Rows = sheetRows,
                HeaderRowCount = 1,
            },
        });
    }

    /// <summary>0 → "A", 25 → "Z", 26 → "AA", 701 → "ZZ", 702 → "AAA".</summary>
    public static string ColumnName(int index)
    {
        if (index < 0) return "A";
        var letters = new StringBuilder();
        var remaining = index;
        do
        {
            letters.Insert(0, (char)('A' + remaining % 26));
            remaining = remaining / 26 - 1;
        }
        while (remaining >= 0);
        return letters.ToString();
    }

    /// <summary>
    /// Escapes the five XML entities and drops characters that are illegal in XML 1.0
    /// (control characters other than tab/LF/CR, lone surrogates, U+FFFE/U+FFFF).
    /// </summary>
    public static string EscapeXml(string text)
    {
        var builder = new StringBuilder(text.Length + 16);
        for (var index = 0; index < text.Length; index++)
        {
            var value = text[index];
            if (char.IsHighSurrogate(value) && index + 1 < text.Length && char.IsLowSurrogate(text[index + 1]))
            {
                builder.Append(value).Append(text[index + 1]);
                index++;
                continue;
            }
            if (char.IsSurrogate(value)) continue;
            if (!IsLegalXmlChar(value)) continue;
            switch (value)
            {
                case '&': builder.Append("&amp;"); break;
                case '<': builder.Append("&lt;"); break;
                case '>': builder.Append("&gt;"); break;
                case '"': builder.Append("&quot;"); break;
                case '\'': builder.Append("&apos;"); break;
                default: builder.Append(value); break;
            }
        }
        return builder.ToString();
    }

    private static bool IsLegalXmlChar(char value) =>
        value is '\t' or '\n' or '\r'
        || (value >= 0x20 && value <= 0xD7FF)
        || (value >= 0xE000 && value <= 0xFFFD);

    // MARK: Markdown cell conversion

    private static XlsxCell MarkdownCell(string raw, XlsxColumnKind kind)
    {
        switch (kind)
        {
            case XlsxColumnKind.Currency:
                if (XlsxTableParsing.ParseAmount(raw) is { } amount) return new XlsxCell.Currency(amount);
                break;
            case XlsxColumnKind.Number:
                if (XlsxTableParsing.ParseAmount(raw) is { } number) return new XlsxCell.Number(number);
                break;
            case XlsxColumnKind.Percent:
                var fraction = XlsxTableParsing.ParsePercent(raw)
                    ?? (XlsxTableParsing.ParseAmount(raw) is { } plain ? plain / 100 : null);
                if (fraction is { } percent) return new XlsxCell.Number(percent);
                break;
            case XlsxColumnKind.Text:
            default:
                break;
        }
        return new XlsxCell.Text(raw);
    }

    private static XlsxColumnFormat FormatFor(XlsxColumnKind kind) => kind switch
    {
        XlsxColumnKind.Text => XlsxColumnFormat.Text,
        XlsxColumnKind.Number => XlsxColumnFormat.Number,
        XlsxColumnKind.Currency => XlsxColumnFormat.Currency,
        XlsxColumnKind.Percent => XlsxColumnFormat.Percent,
        _ => XlsxColumnFormat.General,
    };

    private static IReadOnlyList<XlsxCell> Padded(IReadOnlyList<XlsxCell> cells, int count)
    {
        if (cells.Count >= count) return cells.Take(count).ToList();
        var result = new List<XlsxCell>(cells);
        while (result.Count < count) result.Add(new XlsxCell.Text(""));
        return result;
    }

    /// <summary>
    /// Sums the numeric cells of a column, rounded to cents. Returns null when the column holds no
    /// numeric cell at all — the total formula then carries no cached <c>&lt;v&gt;</c> and Excel
    /// recomputes it on open.
    /// </summary>
    private static double? SumColumn(IReadOnlyList<IReadOnlyList<XlsxCell>> rows, int column)
    {
        var total = 0.0;
        var hasValue = false;
        foreach (var row in rows)
        {
            if (column >= row.Count) continue;
            switch (row[column])
            {
                case XlsxCell.Currency currency:
                    total += currency.Value;
                    hasValue = true;
                    break;
                case XlsxCell.Number number:
                    total += number.Value;
                    hasValue = true;
                    break;
                default:
                    break;
            }
        }
        if (!hasValue) return null;
        return Math.Round(total * 100, MidpointRounding.AwayFromZero) / 100;
    }

    private static int MaxDisplayWidth(IReadOnlyList<string> header, IReadOnlyList<IReadOnlyList<string>> rows, int column)
    {
        var widest = column < header.Count ? DisplayWidth(header[column]) : 0;
        foreach (var row in rows)
        {
            if (column < row.Count) widest = Math.Max(widest, DisplayWidth(row[column]));
        }
        return widest;
    }

    /// <summary>Display width where CJK/full-width characters count as two columns.</summary>
    private static int DisplayWidth(string text)
    {
        var width = 0;
        foreach (var value in text.EnumerateRunes())
        {
            var scalar = value.Value;
            var wide = (scalar >= 0x1100 && scalar <= 0x115F) || (scalar >= 0x2E80 && scalar <= 0xA4CF)
                || (scalar >= 0xAC00 && scalar <= 0xD7A3) || (scalar >= 0xF900 && scalar <= 0xFAFF)
                || (scalar >= 0xFE30 && scalar <= 0xFE4F) || (scalar >= 0xFF00 && scalar <= 0xFF60)
                || (scalar >= 0xFFE0 && scalar <= 0xFFE6);
            width += wide ? 2 : 1;
        }
        return width;
    }

    // MARK: OpenXML parts

    private static string ContentTypesXml(int sheetCount)
    {
        var xml = new StringBuilder(XmlHeader);
        xml.Append($"<Types xmlns=\"{ContentTypesNamespace}\">");
        xml.Append("<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>");
        xml.Append("<Default Extension=\"xml\" ContentType=\"application/xml\"/>");
        xml.Append("<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>");
        xml.Append("<Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/>");
        for (var index = 1; index <= Math.Max(sheetCount, 1); index++)
        {
            xml.Append($"<Override PartName=\"/xl/worksheets/sheet{index}.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>");
        }
        return xml.Append("</Types>").ToString();
    }

    private static string RootRelsXml() =>
        XmlHeader + $"<Relationships xmlns=\"{PackageRelsNamespace}\">"
        + $"<Relationship Id=\"rId1\" Type=\"{RelationshipsNamespace}/officeDocument\" Target=\"xl/workbook.xml\"/>"
        + "</Relationships>";

    private static string WorkbookXml(IReadOnlyList<string> names)
    {
        var xml = new StringBuilder(XmlHeader);
        xml.Append($"<workbook xmlns=\"{SpreadsheetNamespace}\" xmlns:r=\"{RelationshipsNamespace}\"><sheets>");
        for (var index = 0; index < names.Count; index++)
        {
            xml.Append($"<sheet name=\"{EscapeXml(names[index])}\" sheetId=\"{index + 1}\" r:id=\"rId{index + 1}\"/>");
        }
        return xml.Append("</sheets></workbook>").ToString();
    }

    private static string WorkbookRelsXml(int sheetCount)
    {
        var xml = new StringBuilder(XmlHeader);
        xml.Append($"<Relationships xmlns=\"{PackageRelsNamespace}\">");
        for (var index = 1; index <= Math.Max(sheetCount, 1); index++)
        {
            xml.Append($"<Relationship Id=\"rId{index}\" Type=\"{RelationshipsNamespace}/worksheet\" Target=\"worksheets/sheet{index}.xml\"/>");
        }
        xml.Append($"<Relationship Id=\"rId{sheetCount + 1}\" Type=\"{RelationshipsNamespace}/styles\" Target=\"styles.xml\"/>");
        return xml.Append("</Relationships>").ToString();
    }

    private static string StylesXml()
    {
        var xml = new StringBuilder(XmlHeader);
        xml.Append($"<styleSheet xmlns=\"{SpreadsheetNamespace}\">");
        xml.Append("<numFmts count=\"2\"><numFmt numFmtId=\"164\" formatCode=\"&quot;¥&quot;#,##0.00\"/><numFmt numFmtId=\"165\" formatCode=\"#,##0.00\"/></numFmts>");
        xml.Append("<fonts count=\"2\"><font><sz val=\"11\"/><name val=\"Calibri\"/></font><font><b/><sz val=\"11\"/><name val=\"Calibri\"/></font></fonts>");
        xml.Append("<fills count=\"2\"><fill><patternFill patternType=\"none\"/></fill><fill><patternFill patternType=\"gray125\"/></fill></fills>");
        xml.Append("<borders count=\"1\"><border><left/><right/><top/><bottom/><diagonal/></border></borders>");
        xml.Append("<cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\"/></cellStyleXfs>");
        // 0 default / 1 bold header / 2 currency / 3 number / 4 percent / 5 bold currency total / 6 bold number total
        xml.Append("<cellXfs count=\"7\">");
        xml.Append("<xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\"/>");
        xml.Append("<xf numFmtId=\"0\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\"/>");
        xml.Append("<xf numFmtId=\"164\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>");
        xml.Append("<xf numFmtId=\"165\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>");
        xml.Append("<xf numFmtId=\"10\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>");
        xml.Append("<xf numFmtId=\"164\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\" applyNumberFormat=\"1\"/>");
        xml.Append("<xf numFmtId=\"165\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\" applyNumberFormat=\"1\"/>");
        xml.Append("</cellXfs>");
        xml.Append("<cellStyles count=\"1\"><cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles>");
        return xml.Append("</styleSheet>").ToString();
    }

    private static string SheetXml(XlsxSheet sheet)
    {
        var xml = new StringBuilder(XmlHeader);
        xml.Append($"<worksheet xmlns=\"{SpreadsheetNamespace}\">");
        if (sheet.Columns is { Count: > 0 } columns)
        {
            xml.Append("<cols>");
            for (var index = 0; index < columns.Count; index++)
            {
                var width = columns[index].Width.ToString("F1", CultureInfo.InvariantCulture);
                xml.Append($"<col min=\"{index + 1}\" max=\"{index + 1}\" width=\"{width}\" customWidth=\"1\"/>");
            }
            xml.Append("</cols>");
        }
        xml.Append("<sheetData>");
        for (var rowIndex = 0; rowIndex < sheet.Rows.Count; rowIndex++)
        {
            var rowNumber = rowIndex + 1;
            var row = sheet.Rows[rowIndex];
            xml.Append($"<row r=\"{rowNumber}\">");
            for (var columnIndex = 0; columnIndex < row.Count; columnIndex++)
            {
                var reference = $"{ColumnName(columnIndex)}{rowNumber}";
                var style = StyleIndex(row[columnIndex], columnIndex, rowIndex, sheet.HeaderRowCount, sheet.Columns);
                CellXml(xml, row[columnIndex], reference, style);
            }
            xml.Append("</row>");
        }
        return xml.Append("</sheetData></worksheet>").ToString();
    }

    private static void CellXml(StringBuilder xml, XlsxCell cell, string reference, int style)
    {
        switch (cell)
        {
            case XlsxCell.Text text:
                if (text.Value.Length == 0)
                {
                    xml.Append($"<c r=\"{reference}\" s=\"{style}\"/>");
                    return;
                }
                xml.Append($"<c r=\"{reference}\" t=\"inlineStr\" s=\"{style}\"><is><t xml:space=\"preserve\">{EscapeXml(text.Value)}</t></is></c>");
                return;
            case XlsxCell.Number number:
                xml.Append($"<c r=\"{reference}\" t=\"n\" s=\"{style}\"><v>{NumberText(number.Value)}</v></c>");
                return;
            case XlsxCell.Currency currency:
                xml.Append($"<c r=\"{reference}\" t=\"n\" s=\"{style}\"><v>{NumberText(currency.Value)}</v></c>");
                return;
            case XlsxCell.Formula formula:
                var expression = formula.Expression.StartsWith('=') ? formula.Expression[1..] : formula.Expression;
                xml.Append($"<c r=\"{reference}\" t=\"n\" s=\"{style}\"><f>{EscapeXml(expression)}</f>");
                if (formula.Cached is { } cached) xml.Append($"<v>{NumberText(cached)}</v>");
                xml.Append("</c>");
                return;
        }
    }

    private static int StyleIndex(XlsxCell cell, int column, int rowIndex, int headerRowCount, IReadOnlyList<XlsxColumn>? columns)
    {
        if (rowIndex < headerRowCount) return 1;
        var format = columns is not null && column < columns.Count ? columns[column].Format : XlsxColumnFormat.General;
        return cell switch
        {
            XlsxCell.Text => 0,
            XlsxCell.Currency => 2,
            XlsxCell.Number => format switch
            {
                XlsxColumnFormat.Currency => 2,
                XlsxColumnFormat.Percent => 4,
                _ => 3,
            },
            XlsxCell.Formula => format switch
            {
                XlsxColumnFormat.Currency => 5,
                XlsxColumnFormat.Percent => 4,
                _ => 6,
            },
            _ => 0,
        };
    }

    private static string NumberText(double value)
    {
        if (!double.IsFinite(value)) return "0";
        if (value == Math.Round(value) && Math.Abs(value) < 1e15)
        {
            return ((long)value).ToString(CultureInfo.InvariantCulture);
        }
        var scaled = Math.Round(value * 1_000_000, MidpointRounding.AwayFromZero) / 1_000_000;
        var text = scaled.ToString(CultureInfo.InvariantCulture);
        if (text.Contains('e') || text.Contains('E'))
        {
            text = scaled.ToString("F10", CultureInfo.InvariantCulture).TrimEnd('0').TrimEnd('.');
        }
        return text;
    }

    private static string SanitizedSheetName(string raw, int fallbackIndex)
    {
        var cleaned = new string(raw.Where(c => c is not (':' or '\\' or '/' or '?' or '*' or '[' or ']')).ToArray()).Trim();
        var limited = cleaned.Length > 31 ? cleaned[..31] : cleaned;
        return limited.Length == 0 ? $"Sheet{fallbackIndex + 1}" : limited;
    }

    private static IReadOnlyList<string> UniqueSheetNames(IReadOnlyList<XlsxSheet> sheets)
    {
        var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var names = new List<string>(sheets.Count);
        for (var index = 0; index < sheets.Count; index++)
        {
            var baseName = SanitizedSheetName(sheets[index].Name, index);
            var candidate = baseName;
            var suffix = 2;
            while (!used.Add(candidate))
            {
                var tail = $" ({suffix})";
                candidate = baseName[..Math.Min(baseName.Length, 31 - tail.Length)] + tail;
                suffix++;
            }
            names.Add(candidate);
        }
        return names;
    }

    // MARK: Minimal ZIP packaging (reproducible entry order and timestamp)

    private static byte[] Zip(IReadOnlyList<(string Name, string Text)> entries)
    {
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
        {
            foreach (var (name, text) in entries)
            {
                var entry = archive.CreateEntry(name, CompressionLevel.Optimal);
                entry.LastWriteTime = FixedEntryTimestamp;
                using var stream = entry.Open();
                var bytes = Encoding.UTF8.GetBytes(text);
                stream.Write(bytes, 0, bytes.Length);
            }
        }
        return buffer.ToArray();
    }
}
