using System.IO.Compression;
using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Covers the zero-dependency OpenXML exporter against the Apple <c>XLSXExporter</c>/<c>XLSXTableParsing</c>
/// contract: package parts, numeric/formula cells, column-type inference, XML escaping, sheet-name
/// sanitising and Chinese column widths. Every fixture is synthetic.
/// </summary>
public class XlsxExporterTests
{
    private static readonly string[] RequiredParts =
    {
        "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels", "xl/styles.xml", "xl/worksheets/sheet1.xml",
    };

    private static Dictionary<string, string> ReadEntries(byte[] data)
    {
        using var stream = new MemoryStream(data);
        using var archive = new ZipArchive(stream, ZipArchiveMode.Read);
        var entries = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var entry in archive.Entries)
        {
            using var open = entry.Open();
            using var reader = new StreamReader(open, Encoding.UTF8);
            entries[entry.FullName] = reader.ReadToEnd();
        }
        return entries;
    }

    [Fact]
    public void FromMarkdownTable_PackagePartsAndNumericFormulaCells()
    {
        var data = XlsxExporter.FromMarkdownTable(
            header: new[] { "项目", "金额（元）", "占比" },
            rows: new[]
            {
                new[] { "本金", "100,000.00", "50%" },
                new[] { "利息", "¥2,345.67", "25%" },
            },
            sheetName: "利息明细");

        Assert.Equal(new byte[] { 0x50, 0x4B, 0x03, 0x04 }, data.Take(4).ToArray());
        var entries = ReadEntries(data);
        foreach (var part in RequiredParts) Assert.True(entries.ContainsKey(part), $"缺少部件：{part}");
        Assert.Equal(6, entries.Count);

        var sheet = entries["xl/worksheets/sheet1.xml"];
        Assert.Contains("t=\"n\"", sheet);
        Assert.Contains("<c r=\"B2\" t=\"n\" s=\"2\"><v>100000</v></c>", sheet);
        Assert.Contains("<c r=\"B3\" t=\"n\" s=\"2\"><v>2345.67</v></c>", sheet);
        Assert.Contains("<c r=\"C2\" t=\"n\" s=\"4\"><v>0.5</v></c>", sheet);
        Assert.Contains("<c r=\"C3\" t=\"n\" s=\"4\"><v>0.25</v></c>", sheet);
        Assert.Contains("<c r=\"B4\" t=\"n\" s=\"5\"><f>SUM(B2:B3)</f><v>102345.67</v></c>", sheet);
        Assert.Contains("t=\"inlineStr\"", sheet);
        Assert.Contains(">本金<", sheet);
        Assert.Contains("<c r=\"A4\" t=\"inlineStr\" s=\"0\"><is><t xml:space=\"preserve\">合计</t></is></c>", sheet);

        var styles = entries["xl/styles.xml"];
        Assert.Contains("numFmtId=\"164\"", styles);
        Assert.Contains("&quot;¥&quot;#,##0.00", styles);
        Assert.Contains("numFmtId=\"10\"", styles);

        Assert.Contains("name=\"利息明细\"", entries["xl/workbook.xml"]);
        var rels = entries["xl/_rels/workbook.xml.rels"];
        Assert.Contains("worksheets/sheet1.xml", rels);
        Assert.Contains("styles.xml", rels);
        var contentTypes = entries["[Content_Types].xml"];
        Assert.Contains("/xl/worksheets/sheet1.xml", contentTypes);
        Assert.Contains("spreadsheetml.sheet.main+xml", contentTypes);
    }

    [Fact]
    public void EscapeXml_And_ColumnName_Boundaries()
    {
        Assert.Equal("A&amp;B&lt;C&gt;&quot;D&quot;&apos;E&apos;", XlsxExporter.EscapeXml("A&B<C>\"D\"'E'"));
        Assert.Equal("ab\nc", XlsxExporter.EscapeXml("a\u0001b\nc"));

        Assert.Equal("A", XlsxExporter.ColumnName(0));
        Assert.Equal("Z", XlsxExporter.ColumnName(25));
        Assert.Equal("AA", XlsxExporter.ColumnName(26));
        Assert.Equal("AB", XlsxExporter.ColumnName(27));
        Assert.Equal("AZ", XlsxExporter.ColumnName(51));
        Assert.Equal("BA", XlsxExporter.ColumnName(52));
        Assert.Equal("ZZ", XlsxExporter.ColumnName(701));
        Assert.Equal("AAA", XlsxExporter.ColumnName(702));

        var entries = ReadEntries(XlsxExporter.Export(new[]
        {
            new XlsxSheet { Name = "转义", Rows = new[] { new[] { (XlsxCell)new XlsxCell.Text("<tag>&\"'\u0001") } } },
        }));
        var sheet = entries["xl/worksheets/sheet1.xml"];
        Assert.Contains("&lt;tag&gt;&amp;&quot;&apos;", sheet);
        Assert.DoesNotContain("<tag>", sheet);
        // Ordinal comparison: a culture-sensitive search treats the control char as ignorable.
        Assert.DoesNotContain("\u0001", sheet, StringComparison.Ordinal);
    }

    [Fact]
    public void Export_MultiSheet_SanitizesNames_AndKeepsFormula()
    {
        var sheets = new[]
        {
            new XlsxSheet
            {
                Name = "表一",
                Columns = new[] { new XlsxColumn(14, XlsxColumnFormat.Text), new XlsxColumn(16, XlsxColumnFormat.Currency) },
                Rows = new IReadOnlyList<XlsxCell>[]
                {
                    new XlsxCell[] { new XlsxCell.Text("项目"), new XlsxCell.Text("金额") },
                    new XlsxCell[] { new XlsxCell.Text("本金"), new XlsxCell.Currency(100) },
                    new XlsxCell[] { new XlsxCell.Text("合计"), new XlsxCell.Formula("=SUM(B2:B2)", 100) },
                },
            },
            new XlsxSheet { Name = "表二/非法:名*", Rows = new[] { new[] { (XlsxCell)new XlsxCell.Text("备注") } } },
        };

        var entries = ReadEntries(XlsxExporter.Export(sheets));
        Assert.True(entries.ContainsKey("xl/worksheets/sheet1.xml"));
        Assert.True(entries.ContainsKey("xl/worksheets/sheet2.xml"));
        var workbook = entries["xl/workbook.xml"];
        Assert.Contains("name=\"表一\"", workbook);
        Assert.Contains("name=\"表二非法名\"", workbook);
        var rels = entries["xl/_rels/workbook.xml.rels"];
        Assert.Equal(3, rels.Split("<Relationship ").Length - 1);
        var sheet1 = entries["xl/worksheets/sheet1.xml"];
        Assert.Contains("<c r=\"B3\" t=\"n\" s=\"5\"><f>SUM(B2:B2)</f><v>100</v></c>", sheet1);
        Assert.Contains("<col min=\"1\" max=\"1\" width=\"14.0\" customWidth=\"1\"/>", sheet1);
    }

    [Fact]
    public void Export_EmptySheets_YieldsValidWorkbookWithEmptySheet1()
    {
        var entries = ReadEntries(XlsxExporter.Export(Array.Empty<XlsxSheet>()));
        foreach (var part in RequiredParts) Assert.True(entries.ContainsKey(part), $"空表缺少部件：{part}");
        Assert.Contains("name=\"Sheet1\"", entries["xl/workbook.xml"]);
        Assert.Contains("<sheetData></sheetData>", entries["xl/worksheets/sheet1.xml"]);
    }

    [Fact]
    public void Export_DeduplicatesSheetNames_CaseInsensitive()
    {
        var sheets = new[]
        {
            new XlsxSheet { Name = "明细", Rows = new[] { new[] { (XlsxCell)new XlsxCell.Text("a") } } },
            new XlsxSheet { Name = "明细", Rows = new[] { new[] { (XlsxCell)new XlsxCell.Text("b") } } },
            new XlsxSheet { Name = "  ", Rows = new[] { new[] { (XlsxCell)new XlsxCell.Text("c") } } },
        };

        var workbook = ReadEntries(XlsxExporter.Export(sheets))["xl/workbook.xml"];
        Assert.Contains("name=\"明细\"", workbook);
        Assert.Contains("name=\"明细 (2)\"", workbook);
        Assert.Contains("name=\"Sheet3\"", workbook, StringComparison.Ordinal);
    }

    [Fact]
    public void Formula_WithoutCachedValue_OmitsValueElement()
    {
        // A summable column whose data rows hold no numeric cell has no cached total:
        // the formula is written bare so Excel recomputes it on open.
        var entries = ReadEntries(XlsxExporter.Export(new[]
        {
            new XlsxSheet
            {
                Name = "无缓存",
                Columns = new[] { new XlsxColumn(12, XlsxColumnFormat.Text), new XlsxColumn(16, XlsxColumnFormat.Currency) },
                Rows = new IReadOnlyList<XlsxCell>[]
                {
                    new XlsxCell[] { new XlsxCell.Text("项目"), new XlsxCell.Text("金额") },
                    new XlsxCell[] { new XlsxCell.Text("本金"), new XlsxCell.Text("待定") },
                    new XlsxCell[] { new XlsxCell.Text("合计"), new XlsxCell.Formula("SUM(B2:B2)") },
                },
            },
        }));
        var sheet = entries["xl/worksheets/sheet1.xml"];
        Assert.Contains("<c r=\"B3\" t=\"n\" s=\"5\"><f>SUM(B2:B2)</f></c>", sheet);
        Assert.DoesNotContain("<v>0</v>", sheet);
    }

    [Fact]
    public void TableParsing_AmountPercent_BoundaryMatrix()
    {
        Assert.Equal(1234.5, XlsxTableParsing.ParseAmount("¥1,234.50")!.Value, 4);
        Assert.Equal(-20, XlsxTableParsing.ParseAmount("￥-20")!.Value, 4);
        Assert.Equal(-1200, XlsxTableParsing.ParseAmount("(1,200)")!.Value, 4);
        Assert.Equal(-1234, XlsxTableParsing.ParseAmount("(1,234)")!.Value, 4);
        Assert.Equal(1000, XlsxTableParsing.ParseAmount("1,000.00元")!.Value, 4);
        Assert.Equal(12.5, XlsxTableParsing.ParseAmount("+12.5")!.Value, 4);
        Assert.Null(XlsxTableParsing.ParseAmount("—"));
        Assert.Null(XlsxTableParsing.ParseAmount("n/a"));
        Assert.Null(XlsxTableParsing.ParseAmount(""));
        Assert.Null(XlsxTableParsing.ParseAmount("50%"));
        Assert.True(XlsxTableParsing.HasAmountMarker("1,000.00元"));
        Assert.False(XlsxTableParsing.HasAmountMarker("1000"));
        Assert.Equal(0.085, XlsxTableParsing.ParsePercent("8.5%")!.Value, 6);
        Assert.Null(XlsxTableParsing.ParsePercent("50"));
        Assert.Null(XlsxTableParsing.ParsePercent("—"));
    }

    [Fact]
    public void InferColumns_DetectsKinds_AndSkipsOrdinalSum()
    {
        var infos = XlsxTableParsing.InferColumns(
            header: new[] { "序号", "项目", "金额（元）", "占比", "数量" },
            rows: new[]
            {
                new[] { "1", "本金", "100,000.00", "50%", "3" },
                new[] { "2", "利息", "2,345.67", "25%", "4" },
                new[] { "3", "费用", "—", "25%", "n/a" },
            });

        Assert.Equal(
            new[]
            {
                XlsxColumnKind.Number, XlsxColumnKind.Text, XlsxColumnKind.Currency,
                XlsxColumnKind.Percent, XlsxColumnKind.Number,
            },
            infos.Select(info => info.Kind).ToArray());
        Assert.False(infos[0].IsSummable);
        Assert.False(infos[1].IsSummable);
        Assert.True(infos[2].IsSummable);
        Assert.False(infos[3].IsSummable);
        Assert.True(infos[4].IsSummable);

        var hinted = XlsxTableParsing.InferColumns(
            header: new[] { "本金" }, rows: new[] { new[] { "100000" }, new[] { "200000" } });
        Assert.Equal(XlsxColumnKind.Currency, hinted[0].Kind);
        Assert.True(hinted[0].IsSummable);

        var placeholderOnly = XlsxTableParsing.InferColumns(
            header: new[] { "金额" }, rows: new[] { new[] { "—" }, new[] { "n/a" } });
        Assert.Equal(XlsxColumnKind.Currency, placeholderOnly[0].Kind);
        Assert.False(placeholderOnly[0].IsSummable);
    }

    [Fact]
    public void FromMarkdownTable_SkipsOrdinalSum_AndSumsOnlyNumericColumns()
    {
        var entries = ReadEntries(XlsxExporter.FromMarkdownTable(
            header: new[] { "序号", "项目", "金额" },
            rows: new[]
            {
                new[] { "1", "本金", "100.50" },
                new[] { "2", "利息", "0.50" },
            },
            sheetName: "明细"));
        var sheet = entries["xl/worksheets/sheet1.xml"];
        // Ordinal column (A) is not summed: the total row starts with the label instead.
        Assert.Contains("<f>SUM(C2:C3)</f><v>101</v>", sheet);
        Assert.DoesNotContain("<f>SUM(A2", sheet);
        Assert.DoesNotContain("<f>SUM(B2", sheet);
        Assert.Contains(">合计<", sheet);
        var columns = entries["xl/workbook.xml"];
        Assert.Contains("name=\"明细\"", columns);
    }

    [Fact]
    public void FromMarkdownTable_ClampsChineseColumnWidths()
    {
        var wide = new string('测', 40);
        var entries = ReadEntries(XlsxExporter.FromMarkdownTable(
            header: new[] { wide, "n" },
            rows: new[] { new[] { "值", "1" } },
            sheetName: "宽表"));
        var sheet = entries["xl/worksheets/sheet1.xml"];
        // 40 CJK chars = 80 display columns → 96.0 clamped to 48.0; single ASCII char → 10.0 floor.
        Assert.Contains("<col min=\"1\" max=\"1\" width=\"48.0\" customWidth=\"1\"/>", sheet);
        Assert.Contains("<col min=\"2\" max=\"2\" width=\"10.0\" customWidth=\"1\"/>", sheet);
    }

    [Fact]
    public void FromMarkdownTable_EmptyRows_EmitsHeaderOnlyWithoutTotal()
    {
        var entries = ReadEntries(XlsxExporter.FromMarkdownTable(
            header: new[] { "项目", "金额（元）" },
            rows: Array.Empty<string[]>(),
            sheetName: "空表"));
        var sheet = entries["xl/worksheets/sheet1.xml"];
        Assert.Contains(">项目<", sheet);
        Assert.DoesNotContain("<f>", sheet);
        Assert.DoesNotContain(">合计<", sheet);
        Assert.Contains("<row r=\"1\">", sheet);
        Assert.DoesNotContain("<row r=\"2\">", sheet);
    }

    [Fact]
    public void Export_EveryPartIsWellFormedXml_WithMatchingSheetCount()
    {
        var entries = ReadEntries(XlsxExporter.FromMarkdownTable(
            header: new[] { "项目", "金额（元）" },
            rows: new[] { new[] { "本金", "100,000.00" } },
            sheetName: "格式"));
        foreach (var (name, text) in entries)
        {
            var document = System.Xml.Linq.XDocument.Parse(text);
            Assert.NotNull(document.Root);
            Assert.True(name.EndsWith(".xml", StringComparison.Ordinal) || name.EndsWith(".rels", StringComparison.Ordinal));
        }
        Assert.Contains("<cols>", entries["xl/worksheets/sheet1.xml"]);
        Assert.Contains("customWidth=\"1\"", entries["xl/worksheets/sheet1.xml"]);
    }

    [Fact]
    public void Export_RoundsAmountsToCents_AndWritesPlainNumbers()
    {
        var entries = ReadEntries(XlsxExporter.FromMarkdownTable(
            header: new[] { "项目", "金额（元）" },
            rows: new[]
            {
                new[] { "本金", "0.005" },
                new[] { "利息", "0.005" },
            },
            sheetName: "舍入"));
        var sheet = entries["xl/worksheets/sheet1.xml"];
        Assert.Contains(">0.005<", sheet);
        // 0.005 + 0.005 = 0.01 after cent rounding.
        Assert.Contains("<f>SUM(B2:B3)</f><v>0.01</v>", sheet);
    }
}
