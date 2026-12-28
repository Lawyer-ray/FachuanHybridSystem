//! Zero-dependency OpenXML `.xlsx` exporter.
//!
//! Port of Apple's `XLSXExporter.swift`: a minimal STORE ZIP writer with its own
//! CRC-32, an inline-string/formula worksheet with SUM totals, and currency /
//! percent number styles. Markdown tables can be converted into numeric cells
//! with automatic column type inference.

// MARK: - Workbook value model

/// Column format: decides the cell `numFmt` and the formula total row style.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum XlsxColumnFormat {
    General,
    Text,
    Number,
    Currency,
    Percent,
}

/// Column metadata (width + number format). `rows` includes the header row(s).
#[derive(Debug, Clone, PartialEq)]
pub struct XlsxColumn {
    pub width: f64,
    pub format: XlsxColumnFormat,
}

impl XlsxColumn {
    pub fn new(width: f64, format: XlsxColumnFormat) -> Self {
        Self { width, format }
    }
}

/// Cell kind: amounts/numbers write `t="n"` real numbers; formulas write `<f>…</f>`.
#[derive(Debug, Clone, PartialEq)]
pub enum XlsxCell {
    Text(String),
    Number(f64),
    Formula { expression: String, cached: Option<f64> },
    Currency(f64),
}

#[derive(Debug, Clone, PartialEq)]
pub struct XlsxSheet {
    pub name: String,
    pub columns: Option<Vec<XlsxColumn>>,
    pub rows: Vec<Vec<XlsxCell>>,
    /// Leading rows rendered bold (0 = no header).
    pub header_row_count: usize,
}

impl XlsxSheet {
    pub fn new(
        name: &str,
        columns: Option<Vec<XlsxColumn>>,
        rows: Vec<Vec<XlsxCell>>,
        header_row_count: usize,
    ) -> Self {
        Self {
            name: name.to_string(),
            columns,
            rows,
            header_row_count,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum XlsxColumnKind {
    Text,
    Number,
    Currency,
    Percent,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct XlsxColumnInfo {
    pub kind: XlsxColumnKind,
    pub is_summable: bool,
}

// MARK: - Column inference and numeric parsing

pub struct XlsxTableParsing;

impl XlsxTableParsing {
    const PLACEHOLDER_TOKENS: [&'static str; 8] = ["", "-", "—", "–", "n/a", "na", "无", "/"];
    const AMOUNT_HEADER_HINTS: [&'static str; 18] = [
        "金额", "本金", "利息", "费用", "价款", "合计", "余额", "单价", "应收", "应付", "税", "赔偿",
        "违约金", "总额", "成本", "小计", "元", "人民币",
    ];

    /// Parse an amount: strips `¥`/`￥`/`$`, thousands separators, `元`, parentheses negatives
    /// and a leading `+`; values ending in `%` return `None`.
    pub fn parse_amount(raw: &str) -> Option<f64> {
        let mut text = raw.trim();
        if text.is_empty() || text.ends_with('%') {
            return None;
        }
        let wrapped_negative = text.starts_with('(') && text.ends_with(')');
        if wrapped_negative && text.chars().count() >= 2 {
            text = &text[1..text.len() - 1];
        }
        let mut cleaned = text.to_string();
        for token in ["¥", "￥", "$", ",", "，", " ", "\u{00A0}", "元", "人民币"] {
            cleaned = cleaned.replace(token, "");
        }
        if let Some(stripped) = cleaned.strip_prefix('+') {
            cleaned = stripped.to_string();
        }
        if cleaned.is_empty() {
            return None;
        }
        let value: f64 = cleaned.parse().ok()?;
        if !value.is_finite() {
            return None;
        }
        Some(if wrapped_negative { -value } else { value })
    }

    /// Whether the raw text carries an amount marker (currency sign, thousands separator, `元`).
    pub fn has_amount_marker(raw: &str) -> bool {
        raw.contains('¥')
            || raw.contains('￥')
            || raw.contains('元')
            || raw.contains(',')
            || raw.contains('，')
    }

    /// Parse a percentage: `8.5%` → `0.085` (matching Excel percentage storage).
    pub fn parse_percent(raw: &str) -> Option<f64> {
        let text = raw.trim();
        let body = text.strip_suffix('%')?;
        Self::parse_amount(body).map(|value| value / 100.0)
    }

    /// Infer per column: `percent` / `currency` / `number` / `text` plus whether SUM is suitable.
    pub fn infer_columns(header: &[String], rows: &[Vec<String>]) -> Vec<XlsxColumnInfo> {
        let column_count = header
            .len()
            .max(rows.iter().map(Vec::len).max().unwrap_or(0));
        if column_count == 0 {
            return Vec::new();
        }
        let mut result = Vec::with_capacity(column_count);
        for column in 0..column_count {
            let title = header.get(column).map(String::as_str).unwrap_or("");
            let values: Vec<&str> = rows
                .iter()
                .filter_map(|row| row.get(column))
                .map(|value| value.trim())
                .filter(|trimmed| {
                    !Self::PLACEHOLDER_TOKENS
                        .contains(&trimmed.to_lowercase().as_str())
                })
                .collect();
            if values.is_empty() {
                result.push(XlsxColumnInfo {
                    kind: if Self::header_hints_amount(title) {
                        XlsxColumnKind::Currency
                    } else {
                        XlsxColumnKind::Text
                    },
                    is_summable: false,
                });
                continue;
            }
            let percent_count = values
                .iter()
                .filter(|value| Self::parse_percent(value).is_some())
                .count();
            let amount_count = values
                .iter()
                .filter(|value| Self::parse_amount(value).is_some())
                .count();
            let marked_count = values
                .iter()
                .filter(|value| Self::parse_amount(value).is_some() && Self::has_amount_marker(value))
                .count();
            let ordinal = Self::header_hints_ordinal(title) || Self::is_sequential_numbers(&values);
            if percent_count == values.len() {
                result.push(XlsxColumnInfo {
                    kind: XlsxColumnKind::Percent,
                    is_summable: false,
                });
            } else if amount_count == values.len() {
                let currency = marked_count > 0 || Self::header_hints_amount(title);
                result.push(XlsxColumnInfo {
                    kind: if currency {
                        XlsxColumnKind::Currency
                    } else {
                        XlsxColumnKind::Number
                    },
                    is_summable: !ordinal,
                });
            } else {
                result.push(XlsxColumnInfo {
                    kind: XlsxColumnKind::Text,
                    is_summable: false,
                });
            }
        }
        result
    }

    fn header_hints_amount(title: &str) -> bool {
        let normalized = title.trim().to_lowercase();
        Self::AMOUNT_HEADER_HINTS
            .iter()
            .any(|hint| normalized.contains(hint))
    }

    fn header_hints_ordinal(title: &str) -> bool {
        let normalized = title.trim().to_lowercase();
        if ["序号", "编号", "序", "no", "no.", "id", "#"].contains(&normalized.as_str()) {
            return true;
        }
        normalized.contains("序号") || normalized.contains("编号")
    }

    fn is_sequential_numbers(values: &[&str]) -> bool {
        let parsed: Vec<f64> = values
            .iter()
            .filter_map(|value| Self::parse_amount(value))
            .collect();
        if parsed.len() != values.len() || parsed.len() <= 1 {
            return false;
        }
        parsed
            .iter()
            .enumerate()
            .all(|(index, value)| (*value - (index + 1) as f64).abs() < 0.000001)
    }
}

// MARK: - Exporter

pub struct XlsxExporter;

impl XlsxExporter {
    pub const SPREADSHEET_NAMESPACE: &'static str =
        "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
    const RELATIONSHIPS_NAMESPACE: &'static str =
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    const PACKAGE_RELS_NAMESPACE: &'static str =
        "http://schemas.openxmlformats.org/package/2006/relationships";
    const CONTENT_TYPES_NAMESPACE: &'static str =
        "http://schemas.openxmlformats.org/package/2006/content-types";
    const XML_HEADER: &'static str =
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n";

    /// Multi-sheet export; an empty list still produces a valid workbook with one empty `Sheet1`.
    pub fn export(sheets: &[XlsxSheet]) -> Vec<u8> {
        let fallback = [XlsxSheet::new("Sheet1", None, Vec::new(), 1)];
        let source: &[XlsxSheet] = if sheets.is_empty() { &fallback } else { sheets };
        let mut entries: Vec<ZipEntry> = vec![
            ZipEntry::text("[Content_Types].xml", &Self::content_types_xml(source.len())),
            ZipEntry::text("_rels/.rels", &Self::root_rels_xml()),
            ZipEntry::text("xl/workbook.xml", &Self::workbook_xml(&Self::unique_sheet_names(source))),
            ZipEntry::text("xl/_rels/workbook.xml.rels", &Self::workbook_rels_xml(source.len())),
            ZipEntry::text("xl/styles.xml", &Self::styles_xml()),
        ];
        for (index, sheet) in source.iter().enumerate() {
            entries.push(ZipEntry::text(
                &format!("xl/worksheets/sheet{}.xml", index + 1),
                &Self::sheet_xml(sheet),
            ));
        }
        Self::zip(&entries)
    }

    /// Markdown table → numeric `.xlsx`: infers amount/number/percent columns and appends a SUM row.
    pub fn from_markdown_table(header: &[String], rows: &[Vec<String>], sheet_name: &str) -> Vec<u8> {
        let column_count = header
            .len()
            .max(rows.iter().map(Vec::len).max().unwrap_or(0));
        let infos = XlsxTableParsing::infer_columns(header, rows);
        let columns: Vec<XlsxColumn> = (0..column_count)
            .map(|column| {
                let kind = infos
                    .get(column)
                    .map(|info| info.kind)
                    .unwrap_or(XlsxColumnKind::Text);
                let max_length = Self::max_display_width(header, rows, column);
                let width = (max_length as f64 * 1.15 + 4.0).clamp(10.0, 48.0);
                XlsxColumn::new((width * 10.0).round() / 10.0, Self::format_for(kind))
            })
            .collect();
        let mut sheet_rows: Vec<Vec<XlsxCell>> = vec![Self::padded(
            header.iter().map(|title| XlsxCell::Text(title.clone())).collect(),
            column_count,
        )];
        for row in rows {
            sheet_rows.push(
                (0..column_count)
                    .map(|column| {
                        let raw = row.get(column).map(String::as_str).unwrap_or("");
                        let kind = infos
                            .get(column)
                            .map(|info| info.kind)
                            .unwrap_or(XlsxColumnKind::Text);
                        Self::markdown_cell(raw, kind)
                    })
                    .collect(),
            );
        }
        let summable: Vec<usize> = (0..infos.len().min(column_count))
            .filter(|column| infos[*column].is_summable)
            .collect();
        if !rows.is_empty() && !summable.is_empty() {
            let data_end_row = rows.len() + 1;
            let mut total_cells = vec![XlsxCell::Text(String::new()); column_count];
            if !summable.contains(&0) {
                total_cells[0] = XlsxCell::Text("合计".to_string());
            }
            for column in summable {
                let letter = Self::column_name(column as i32);
                let cached = Self::sum_column(&sheet_rows[1..], column);
                total_cells[column] = XlsxCell::Formula {
                    expression: format!("SUM({letter}2:{letter}{data_end_row})"),
                    cached,
                };
            }
            sheet_rows.push(total_cells);
        }
        Self::export(&[XlsxSheet::new(sheet_name, Some(columns), sheet_rows, 1)])
    }

    // MARK: Pure helpers

    /// 0 → "A", 25 → "Z", 26 → "AA", 701 → "ZZ", 702 → "AAA".
    pub fn column_name(index: i32) -> String {
        if index < 0 {
            return "A".to_string();
        }
        let mut remaining = index;
        let mut name = String::new();
        loop {
            let letter = (b'A' + (remaining % 26) as u8) as char;
            name.insert(0, letter);
            remaining = remaining / 26 - 1;
            if remaining < 0 {
                break;
            }
        }
        name
    }

    /// XML text/attribute escaping (`& < > " '`) dropping illegal XML 1.0 control characters.
    pub fn escape_xml(text: &str) -> String {
        let mut output = String::with_capacity(text.len() + 16);
        for scalar in text.chars() {
            let value = scalar as u32;
            let legal = value == 0x09
                || value == 0x0A
                || value == 0x0D
                || (0x20..=0xD7FF).contains(&value)
                || (0xE000..=0xFFFD).contains(&value)
                || value >= 0x10000;
            if !legal {
                continue;
            }
            match value {
                38 => output.push_str("&amp;"),
                60 => output.push_str("&lt;"),
                62 => output.push_str("&gt;"),
                34 => output.push_str("&quot;"),
                39 => output.push_str("&apos;"),
                _ => output.push(scalar),
            }
        }
        output
    }

    // MARK: Markdown cell conversion

    fn markdown_cell(raw: &str, kind: XlsxColumnKind) -> XlsxCell {
        match kind {
            XlsxColumnKind::Currency => {
                if let Some(value) = XlsxTableParsing::parse_amount(raw) {
                    return XlsxCell::Currency(value);
                }
            }
            XlsxColumnKind::Number => {
                if let Some(value) = XlsxTableParsing::parse_amount(raw) {
                    return XlsxCell::Number(value);
                }
            }
            XlsxColumnKind::Percent => {
                let parsed = XlsxTableParsing::parse_percent(raw)
                    .or_else(|| XlsxTableParsing::parse_amount(raw).map(|value| value / 100.0));
                if let Some(fraction) = parsed {
                    return XlsxCell::Number(fraction);
                }
            }
            XlsxColumnKind::Text => {}
        }
        XlsxCell::Text(raw.to_string())
    }

    fn format_for(kind: XlsxColumnKind) -> XlsxColumnFormat {
        match kind {
            XlsxColumnKind::Text => XlsxColumnFormat::Text,
            XlsxColumnKind::Number => XlsxColumnFormat::Number,
            XlsxColumnKind::Currency => XlsxColumnFormat::Currency,
            XlsxColumnKind::Percent => XlsxColumnFormat::Percent,
        }
    }

    fn padded(cells: Vec<XlsxCell>, to: usize) -> Vec<XlsxCell> {
        let mut cells = cells;
        if cells.len() < to {
            cells.resize(to, XlsxCell::Text(String::new()));
        } else {
            cells.truncate(to);
        }
        cells
    }

    fn sum_column(rows: &[Vec<XlsxCell>], column: usize) -> Option<f64> {
        let mut total = 0.0;
        let mut has_value = false;
        for row in rows {
            match row.get(column) {
                Some(XlsxCell::Currency(value)) | Some(XlsxCell::Number(value)) => {
                    total += value;
                    has_value = true;
                }
                _ => {}
            }
        }
        if !has_value {
            return None;
        }
        Some((total * 100.0).round() / 100.0)
    }

    fn max_display_width(header: &[String], rows: &[Vec<String>], column: usize) -> usize {
        let mut widest = header
            .get(column)
            .map(|title| Self::display_width(title))
            .unwrap_or(0);
        for row in rows {
            if let Some(value) = row.get(column) {
                widest = widest.max(Self::display_width(value));
            }
        }
        widest
    }

    fn display_width(text: &str) -> usize {
        text.chars()
            .map(|scalar| {
                let value = scalar as u32;
                let wide = (0x1100..=0x115F).contains(&value)
                    || (0x2E80..=0xA4CF).contains(&value)
                    || (0xAC00..=0xD7A3).contains(&value)
                    || (0xF900..=0xFAFF).contains(&value)
                    || (0xFE30..=0xFE4F).contains(&value)
                    || (0xFF00..=0xFF60).contains(&value)
                    || (0xFFE0..=0xFFE6).contains(&value);
                if wide {
                    2
                } else {
                    1
                }
            })
            .sum()
    }

    // MARK: OpenXML parts

    fn content_types_xml(sheet_count: usize) -> String {
        let mut xml = format!("{}<Types xmlns=\"{}\">", Self::XML_HEADER, Self::CONTENT_TYPES_NAMESPACE);
        xml.push_str("<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>");
        xml.push_str("<Default Extension=\"xml\" ContentType=\"application/xml\"/>");
        xml.push_str("<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>");
        xml.push_str("<Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/>");
        for index in 1..=sheet_count.max(1) {
            xml.push_str(&format!(
                "<Override PartName=\"/xl/worksheets/sheet{index}.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
            ));
        }
        xml.push_str("</Types>");
        xml
    }

    fn root_rels_xml() -> String {
        format!(
            "{}<Relationships xmlns=\"{}\"><Relationship Id=\"rId1\" Type=\"{}/officeDocument\" Target=\"xl/workbook.xml\"/></Relationships>",
            Self::XML_HEADER,
            Self::PACKAGE_RELS_NAMESPACE,
            Self::RELATIONSHIPS_NAMESPACE
        )
    }

    fn workbook_xml(names: &[String]) -> String {
        let mut xml = format!(
            "{}<workbook xmlns=\"{}\" xmlns:r=\"{}\"><sheets>",
            Self::XML_HEADER,
            Self::SPREADSHEET_NAMESPACE,
            Self::RELATIONSHIPS_NAMESPACE
        );
        for (index, name) in names.iter().enumerate() {
            xml.push_str(&format!(
                "<sheet name=\"{}\" sheetId=\"{}\" r:id=\"rId{}\"/>",
                Self::escape_xml(name),
                index + 1,
                index + 1
            ));
        }
        xml.push_str("</sheets></workbook>");
        xml
    }

    fn workbook_rels_xml(sheet_count: usize) -> String {
        let mut xml = format!(
            "{}<Relationships xmlns=\"{}\">",
            Self::XML_HEADER,
            Self::PACKAGE_RELS_NAMESPACE
        );
        for index in 1..=sheet_count.max(1) {
            xml.push_str(&format!(
                "<Relationship Id=\"rId{index}\" Type=\"{}/worksheet\" Target=\"worksheets/sheet{index}.xml\"/>",
                Self::RELATIONSHIPS_NAMESPACE
            ));
        }
        xml.push_str(&format!(
            "<Relationship Id=\"rId{}\" Type=\"{}/styles\" Target=\"styles.xml\"/>",
            sheet_count + 1,
            Self::RELATIONSHIPS_NAMESPACE
        ));
        xml.push_str("</Relationships>");
        xml
    }

    fn styles_xml() -> String {
        let mut xml = format!(
            "{}<styleSheet xmlns=\"{}\">",
            Self::XML_HEADER,
            Self::SPREADSHEET_NAMESPACE
        );
        xml.push_str("<numFmts count=\"2\"><numFmt numFmtId=\"164\" formatCode=\"&quot;¥&quot;#,##0.00\"/><numFmt numFmtId=\"165\" formatCode=\"#,##0.00\"/></numFmts>");
        xml.push_str("<fonts count=\"2\"><font><sz val=\"11\"/><name val=\"Calibri\"/></font><font><b/><sz val=\"11\"/><name val=\"Calibri\"/></font></fonts>");
        xml.push_str("<fills count=\"2\"><fill><patternFill patternType=\"none\"/></fill><fill><patternFill patternType=\"gray125\"/></fill></fills>");
        xml.push_str("<borders count=\"1\"><border><left/><right/><top/><bottom/><diagonal/></border></borders>");
        xml.push_str("<cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\"/></cellStyleXfs>");
        // 0 default / 1 bold header / 2 currency / 3 number / 4 percent / 5 total currency / 6 total number
        xml.push_str("<cellXfs count=\"7\">");
        xml.push_str("<xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\"/>");
        xml.push_str("<xf numFmtId=\"0\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\"/>");
        xml.push_str("<xf numFmtId=\"164\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>");
        xml.push_str("<xf numFmtId=\"165\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>");
        xml.push_str("<xf numFmtId=\"10\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>");
        xml.push_str("<xf numFmtId=\"164\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\" applyNumberFormat=\"1\"/>");
        xml.push_str("<xf numFmtId=\"165\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\" applyNumberFormat=\"1\"/>");
        xml.push_str("</cellXfs>");
        xml.push_str("<cellStyles count=\"1\"><cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles>");
        xml.push_str("</styleSheet>");
        xml
    }

    fn sheet_xml(sheet: &XlsxSheet) -> String {
        let mut xml = format!(
            "{}<worksheet xmlns=\"{}\">",
            Self::XML_HEADER,
            Self::SPREADSHEET_NAMESPACE
        );
        if let Some(columns) = &sheet.columns {
            if !columns.is_empty() {
                xml.push_str("<cols>");
                for (index, column) in columns.iter().enumerate() {
                    xml.push_str(&format!(
                        "<col min=\"{0}\" max=\"{0}\" width=\"{1:.1}\" customWidth=\"1\"/>",
                        index + 1,
                        column.width
                    ));
                }
                xml.push_str("</cols>");
            }
        }
        xml.push_str("<sheetData>");
        for (row_index, row) in sheet.rows.iter().enumerate() {
            let row_number = row_index + 1;
            xml.push_str(&format!("<row r=\"{row_number}\">"));
            for (column_index, cell) in row.iter().enumerate() {
                let reference = format!("{}{}", Self::column_name(column_index as i32), row_number);
                let style = Self::style_index(
                    cell,
                    column_index,
                    row_index,
                    sheet.header_row_count,
                    sheet.columns.as_deref(),
                );
                xml.push_str(&Self::cell_xml(cell, &reference, style));
            }
            xml.push_str("</row>");
        }
        xml.push_str("</sheetData></worksheet>");
        xml
    }

    fn cell_xml(cell: &XlsxCell, reference: &str, style: usize) -> String {
        match cell {
            XlsxCell::Text(text) => {
                if text.is_empty() {
                    format!("<c r=\"{reference}\" s=\"{style}\"/>")
                } else {
                    format!(
                        "<c r=\"{reference}\" t=\"inlineStr\" s=\"{style}\"><is><t xml:space=\"preserve\">{}</t></is></c>",
                        Self::escape_xml(text)
                    )
                }
            }
            XlsxCell::Number(value) | XlsxCell::Currency(value) => format!(
                "<c r=\"{reference}\" t=\"n\" s=\"{style}\"><v>{}</v></c>",
                Self::number_text(*value)
            ),
            XlsxCell::Formula { expression, cached } => {
                let body = expression.strip_prefix('=').unwrap_or(expression);
                let mut xml = format!(
                    "<c r=\"{reference}\" t=\"n\" s=\"{style}\"><f>{}</f>",
                    Self::escape_xml(body)
                );
                if let Some(cached) = cached {
                    xml.push_str(&format!("<v>{}</v>", Self::number_text(*cached)));
                }
                xml.push_str("</c>");
                xml
            }
        }
    }

    fn style_index(
        cell: &XlsxCell,
        column: usize,
        row_index: usize,
        header_row_count: usize,
        columns: Option<&[XlsxColumn]>,
    ) -> usize {
        if row_index < header_row_count {
            return 1;
        }
        let format = columns
            .and_then(|columns| columns.get(column))
            .map(|column| column.format)
            .unwrap_or(XlsxColumnFormat::General);
        match cell {
            XlsxCell::Text(_) => 0,
            XlsxCell::Currency(_) => 2,
            XlsxCell::Number(_) => match format {
                XlsxColumnFormat::Currency => 2,
                XlsxColumnFormat::Percent => 4,
                _ => 3,
            },
            XlsxCell::Formula { .. } => match format {
                XlsxColumnFormat::Currency => 5,
                XlsxColumnFormat::Percent => 4,
                _ => 6,
            },
        }
    }

    fn number_text(value: f64) -> String {
        if !value.is_finite() {
            return "0".to_string();
        }
        if value == value.round() && value.abs() < 1e15 {
            return format!("{}", value as i64);
        }
        let scaled = (value * 1_000_000.0).round() / 1_000_000.0;
        let mut text = format!("{scaled}");
        if text.contains('e') || text.contains('E') {
            text = format!("{scaled:.10}");
            while text.ends_with('0') {
                text.pop();
            }
            if text.ends_with('.') {
                text.pop();
            }
        }
        text
    }

    fn sanitized_sheet_name(raw: &str, fallback_index: usize) -> String {
        let cleaned: String = raw
            .chars()
            .filter(|ch| !matches!(ch, ':' | '\\' | '/' | '?' | '*' | '[' | ']'))
            .collect();
        let cleaned = cleaned.trim();
        let limited: String = cleaned.chars().take(31).collect();
        if limited.is_empty() {
            format!("Sheet{}", fallback_index + 1)
        } else {
            limited
        }
    }

    fn unique_sheet_names(sheets: &[XlsxSheet]) -> Vec<String> {
        let mut used: Vec<String> = Vec::new();
        let mut names = Vec::with_capacity(sheets.len());
        for (index, sheet) in sheets.iter().enumerate() {
            let base = Self::sanitized_sheet_name(&sheet.name, index);
            let mut candidate = base.clone();
            let mut suffix = 2;
            while used.iter().any(|name| name == &candidate.to_lowercase()) {
                let tail = format!(" ({suffix})");
                let prefix: String = base.chars().take(31 - tail.chars().count()).collect();
                candidate = format!("{prefix}{tail}");
                suffix += 1;
            }
            used.push(candidate.to_lowercase());
            names.push(candidate);
        }
        names
    }

    // MARK: Minimal ZIP (STORE + CRC-32, UTF-8 names)

    fn crc32(bytes: &[u8]) -> u32 {
        let mut crc: u32 = 0xFFFF_FFFF;
        for byte in bytes {
            let mut value = crc ^ u32::from(*byte);
            for _ in 0..8 {
                value = if value & 1 == 1 {
                    0xEDB8_8320 ^ (value >> 1)
                } else {
                    value >> 1
                };
            }
            crc = value;
        }
        crc ^ 0xFFFF_FFFF
    }

    fn zip(entries: &[ZipEntry]) -> Vec<u8> {
        // Fixed DOS timestamp 2025-01-01 00:00 keeps exported bytes reproducible.
        let dos_time: u16 = 0;
        let dos_date: u16 = 0x5A21;
        let mut output: Vec<u8> = Vec::new();
        let mut central: Vec<u8> = Vec::new();
        for entry in entries {
            let name_bytes = entry.name.as_bytes();
            let payload = &entry.data;
            let checksum = Self::crc32(payload);
            let size = payload.len() as u32;
            let local_offset = output.len() as u32;

            push_le32(&mut output, 0x0403_4B50);
            push_le16(&mut output, 20);
            push_le16(&mut output, 0x0800);
            push_le16(&mut output, 0);
            push_le16(&mut output, dos_time);
            push_le16(&mut output, dos_date);
            push_le32(&mut output, checksum);
            push_le32(&mut output, size);
            push_le32(&mut output, size);
            push_le16(&mut output, name_bytes.len() as u16);
            push_le16(&mut output, 0);
            output.extend_from_slice(name_bytes);
            output.extend_from_slice(payload);

            push_le32(&mut central, 0x0201_4B50);
            push_le16(&mut central, 20);
            push_le16(&mut central, 20);
            push_le16(&mut central, 0x0800);
            push_le16(&mut central, 0);
            push_le16(&mut central, dos_time);
            push_le16(&mut central, dos_date);
            push_le32(&mut central, checksum);
            push_le32(&mut central, size);
            push_le32(&mut central, size);
            push_le16(&mut central, name_bytes.len() as u16);
            push_le16(&mut central, 0);
            push_le16(&mut central, 0);
            push_le16(&mut central, 0);
            push_le16(&mut central, 0);
            push_le32(&mut central, 0);
            push_le32(&mut central, local_offset);
            central.extend_from_slice(name_bytes);
        }
        let central_offset = output.len() as u32;
        output.extend_from_slice(&central);

        push_le32(&mut output, 0x0605_4B50);
        push_le16(&mut output, 0);
        push_le16(&mut output, 0);
        push_le16(&mut output, entries.len() as u16);
        push_le16(&mut output, entries.len() as u16);
        push_le32(&mut output, central.len() as u32);
        push_le32(&mut output, central_offset);
        push_le16(&mut output, 0);
        output
    }
}

struct ZipEntry {
    name: String,
    data: Vec<u8>,
}

impl ZipEntry {
    fn text(name: &str, text: &str) -> Self {
        Self {
            name: name.to_string(),
            data: text.as_bytes().to_vec(),
        }
    }
}

fn push_le16(out: &mut Vec<u8>, value: u16) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn push_le32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn le16(bytes: &[u8], offset: usize) -> u16 {
        u16::from_le_bytes([bytes[offset], bytes[offset + 1]])
    }

    fn le32(bytes: &[u8], offset: usize) -> u32 {
        u32::from_le_bytes([
            bytes[offset],
            bytes[offset + 1],
            bytes[offset + 2],
            bytes[offset + 3],
        ])
    }

    /// Independent STORE-ZIP reader validating the central directory and CRC of every entry.
    fn read_zip(data: &[u8]) -> HashMap<String, Vec<u8>> {
        let eocd = (0..=data.len() - 22)
            .rev()
            .find(|offset| le32(data, *offset) == 0x0605_4B50)
            .expect("EOCD");
        let total = le16(data, eocd + 10) as usize;
        let mut cursor = le32(data, eocd + 16) as usize;
        let mut entries = HashMap::new();
        for _ in 0..total {
            assert_eq!(le32(data, cursor), 0x0201_4B50, "central header");
            let method = le16(data, cursor + 10);
            let checksum = le32(data, cursor + 16);
            let size = le32(data, cursor + 20) as usize;
            let name_len = le16(data, cursor + 28) as usize;
            let extra_len = le16(data, cursor + 30) as usize;
            let comment_len = le16(data, cursor + 32) as usize;
            let local_offset = le32(data, cursor + 42) as usize;
            let name = String::from_utf8(data[cursor + 46..cursor + 46 + name_len].to_vec()).unwrap();
            cursor += 46 + name_len + extra_len + comment_len;
            assert_eq!(method, 0, "STORE only");
            assert_eq!(le32(data, local_offset), 0x0403_4B50, "local header");
            let data_start =
                local_offset + 30 + le16(data, local_offset + 26) as usize + le16(data, local_offset + 28) as usize;
            let payload = data[data_start..data_start + size].to_vec();
            assert_eq!(XlsxExporter::crc32(&payload), checksum, "CRC mismatch for {name}");
            entries.insert(name, payload);
        }
        entries
    }

    fn text_of(entries: &HashMap<String, Vec<u8>>, name: &str) -> String {
        String::from_utf8(entries[name].clone()).expect("utf8")
    }

    #[test]
    fn markdown_table_archive_has_formula_cells_and_number_styles() {
        let header: Vec<String> = ["项目", "金额（元）", "占比"].iter().map(|s| s.to_string()).collect();
        let rows: Vec<Vec<String>> = vec![
            vec!["本金".into(), "100,000.00".into(), "50%".into()],
            vec!["利息".into(), "¥2,345.67".into(), "25%".into()],
        ];
        let data = XlsxExporter::from_markdown_table(&header, &rows, "利息明细");
        assert_eq!(&data[..4], &[0x50, 0x4B, 0x03, 0x04], "PK\\x03\\x04 local header");
        let entries = read_zip(&data);
        for name in [
            "[Content_Types].xml",
            "_rels/.rels",
            "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels",
            "xl/styles.xml",
            "xl/worksheets/sheet1.xml",
        ] {
            assert!(entries.contains_key(name), "missing part {name}");
        }

        let sheet = text_of(&entries, "xl/worksheets/sheet1.xml");
        assert!(sheet.contains("t=\"n\""));
        assert!(sheet.contains("<c r=\"B2\" t=\"n\" s=\"2\"><v>100000</v></c>"));
        assert!(sheet.contains("<c r=\"B3\" t=\"n\" s=\"2\"><v>2345.67</v></c>"));
        assert!(sheet.contains("<c r=\"C2\" t=\"n\" s=\"4\"><v>0.5</v></c>"));
        assert!(sheet.contains("<c r=\"C3\" t=\"n\" s=\"4\"><v>0.25</v></c>"));
        assert!(sheet.contains("<c r=\"B4\" t=\"n\" s=\"5\"><f>SUM(B2:B3)</f><v>102345.67</v></c>"));
        assert!(sheet.contains("t=\"inlineStr\""));
        assert!(sheet.contains(">本金<"));

        let styles = text_of(&entries, "xl/styles.xml");
        assert!(styles.contains("numFmtId=\"164\""));
        assert!(styles.contains("&quot;¥&quot;#,##0.00"));
        assert!(styles.contains("numFmtId=\"10\""));
        assert!(text_of(&entries, "xl/workbook.xml").contains("name=\"利息明细\""));
        let rels = text_of(&entries, "xl/_rels/workbook.xml.rels");
        assert!(rels.contains("worksheets/sheet1.xml") && rels.contains("styles.xml"));
        let content_types = text_of(&entries, "[Content_Types].xml");
        assert!(content_types.contains("/xl/worksheets/sheet1.xml"));
        assert!(content_types.contains("spreadsheetml.sheet.main+xml"));
    }

    #[test]
    fn xml_escaping_and_column_names_match_spec() {
        assert_eq!(
            XlsxExporter::escape_xml("A&B<C>\"D\"'E'"),
            "A&amp;B&lt;C&gt;&quot;D&quot;&apos;E&apos;"
        );
        assert_eq!(XlsxExporter::escape_xml("a\u{0}b\nc"), "ab\nc");
        assert_eq!(XlsxExporter::column_name(0), "A");
        assert_eq!(XlsxExporter::column_name(25), "Z");
        assert_eq!(XlsxExporter::column_name(26), "AA");
        assert_eq!(XlsxExporter::column_name(27), "AB");
        assert_eq!(XlsxExporter::column_name(51), "AZ");
        assert_eq!(XlsxExporter::column_name(52), "BA");
        assert_eq!(XlsxExporter::column_name(701), "ZZ");
        assert_eq!(XlsxExporter::column_name(702), "AAA");

        let data = XlsxExporter::export(&[XlsxSheet::new(
            "转义",
            None,
            vec![vec![XlsxCell::Text("<tag>&\"'".to_string())]],
            0,
        )]);
        let entries = read_zip(&data);
        let sheet = text_of(&entries, "xl/worksheets/sheet1.xml");
        assert!(sheet.contains("&lt;tag&gt;&amp;&quot;&apos;"));
        assert!(!sheet.contains("<tag>"));
    }

    #[test]
    fn multi_sheet_sanitizes_names_preserves_formula_and_allows_empty_workbook() {
        let sheets = vec![
            XlsxSheet::new(
                "表一",
                Some(vec![
                    XlsxColumn::new(14.0, XlsxColumnFormat::Text),
                    XlsxColumn::new(16.0, XlsxColumnFormat::Currency),
                ]),
                vec![
                    vec![XlsxCell::Text("项目".into()), XlsxCell::Text("金额".into())],
                    vec![XlsxCell::Text("本金".into()), XlsxCell::Currency(100.0)],
                    vec![
                        XlsxCell::Text("合计".into()),
                        XlsxCell::Formula {
                            expression: "=SUM(B2:B2)".into(),
                            cached: Some(100.0),
                        },
                    ],
                ],
                1,
            ),
            XlsxSheet::new("表二/非法:名*", None, vec![vec![XlsxCell::Text("备注".into())]], 1),
        ];
        let entries = read_zip(&XlsxExporter::export(&sheets));
        assert!(entries.contains_key("xl/worksheets/sheet1.xml"));
        assert!(entries.contains_key("xl/worksheets/sheet2.xml"));
        let workbook = text_of(&entries, "xl/workbook.xml");
        assert!(workbook.contains("name=\"表一\""));
        assert!(workbook.contains("name=\"表二非法名\""));
        let rels = text_of(&entries, "xl/_rels/workbook.xml.rels");
        assert_eq!(rels.matches("<Relationship ").count(), 3);
        let sheet1 = text_of(&entries, "xl/worksheets/sheet1.xml");
        assert!(sheet1.contains("<c r=\"B3\" t=\"n\" s=\"5\"><f>SUM(B2:B2)</f><v>100</v></c>"));
        assert!(sheet1.contains("<col min=\"1\" max=\"1\" width=\"14.0\" customWidth=\"1\"/>"));
        let empty = XlsxExporter::export(&[]);
        assert!(read_zip(&empty).contains_key("xl/worksheets/sheet1.xml"));
    }

    #[test]
    fn table_parsing_amounts_percent_and_column_inference() {
        assert_eq!(XlsxTableParsing::parse_amount("¥1,234.50"), Some(1234.5));
        assert_eq!(XlsxTableParsing::parse_amount("￥-20"), Some(-20.0));
        assert_eq!(XlsxTableParsing::parse_amount("(1,200)"), Some(-1200.0));
        assert_eq!(XlsxTableParsing::parse_amount("1,000.00元"), Some(1000.0));
        assert_eq!(XlsxTableParsing::parse_amount("—"), None);
        assert_eq!(XlsxTableParsing::parse_amount("50%"), None);
        assert!((XlsxTableParsing::parse_percent("8.5%").unwrap() - 0.085).abs() < 1e-9);
        assert_eq!(XlsxTableParsing::parse_percent("50"), None);
        assert!(XlsxTableParsing::has_amount_marker("¥5"));
        assert!(!XlsxTableParsing::has_amount_marker("5"));

        let header: Vec<String> = ["序号", "项目", "金额（元）", "占比", "数量"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        let rows: Vec<Vec<String>> = vec![
            vec!["1".into(), "本金".into(), "100,000.00".into(), "50%".into(), "3".into()],
            vec!["2".into(), "利息".into(), "2,345.67".into(), "25%".into(), "4".into()],
            vec!["3".into(), "费用".into(), "1,000.00".into(), "25%".into(), "5".into()],
        ];
        let infos = XlsxTableParsing::infer_columns(&header, &rows);
        assert_eq!(
            infos.iter().map(|info| info.kind).collect::<Vec<_>>(),
            vec![
                XlsxColumnKind::Number,
                XlsxColumnKind::Text,
                XlsxColumnKind::Currency,
                XlsxColumnKind::Percent,
                XlsxColumnKind::Number
            ]
        );
        assert!(!infos[0].is_summable, "ordinal column is not summable");
        assert!(infos[2].is_summable);
        assert!(!infos[3].is_summable);
        assert!(infos[4].is_summable);

        let hinted = XlsxTableParsing::infer_columns(
            &["本金".to_string()],
            &[vec!["100000".to_string()], vec!["200000".to_string()]],
        );
        assert_eq!(hinted[0].kind, XlsxColumnKind::Currency);
        assert!(XlsxTableParsing::infer_columns(&[], &[]).is_empty());
    }

    #[test]
    fn sheet_names_are_unique_and_limited_to_31_chars() {
        let long_name = "表".repeat(40);
        let sheets = vec![
            XlsxSheet::new("重复", None, Vec::new(), 1),
            XlsxSheet::new("重复", None, Vec::new(), 1),
            XlsxSheet::new(&long_name, None, Vec::new(), 1),
            XlsxSheet::new("  ", None, Vec::new(), 1),
        ];
        let names = XlsxExporter::unique_sheet_names(&sheets);
        assert_eq!(names[0], "重复");
        assert_eq!(names[1], "重复 (2)");
        assert_eq!(names[2].chars().count(), 31);
        assert_eq!(names[3], "Sheet4");
    }

    #[test]
    fn number_text_preserves_integers_and_trims_fraction_noise() {
        assert_eq!(XlsxExporter::number_text(100000.0), "100000");
        assert_eq!(XlsxExporter::number_text(2345.67), "2345.67");
        assert_eq!(XlsxExporter::number_text(0.1 + 0.2), "0.3");
        assert_eq!(XlsxExporter::number_text(f64::NAN), "0");
        assert_eq!(XlsxExporter::number_text(f64::INFINITY), "0");
    }
}
