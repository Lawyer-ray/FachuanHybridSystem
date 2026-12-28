import Foundation

// MARK: - 工作簿值模型（零第三方依赖的 OpenXML 导出）

/// 列格式：决定数字单元格的 `numFmt` 与公式合计行样式。
public enum XLSXColumnFormat: Equatable, Sendable { case general, text, number, currency, percent }

/// 列元数据（列宽 + 数字格式）。`XLSXSheet.rows` 自带表头行（前 `headerRowCount` 行加粗）。
public struct XLSXColumn: Equatable, Sendable {
    public var width: Double
    public var format: XLSXColumnFormat
    public init(width: Double = 18, format: XLSXColumnFormat = .general) { self.width = width; self.format = format }
}

/// 单元格类型：金额/数值写 `t="n"` 真数值，公式写 `<f>…</f>`（可带缓存值）而不是死文本。
public enum XLSXCell: Equatable, Sendable {
    case text(String)
    case number(Double)
    case formula(String, cached: Double?)
    case currency(Double)
}

public struct XLSXSheet: Equatable, Sendable {
    public var name: String
    public var columns: [XLSXColumn]?
    public var rows: [[XLSXCell]]
    /// 前若干行按表头加粗（0 = 无表头）。
    public var headerRowCount: Int

    public init(name: String, columns: [XLSXColumn]? = nil, rows: [[XLSXCell]], headerRowCount: Int = 1) {
        self.name = name; self.columns = columns; self.rows = rows; self.headerRowCount = headerRowCount
    }
}

public enum XLSXColumnKind: Equatable, Sendable { case text, number, currency, percent }

public struct XLSXColumnInfo: Equatable, Sendable {
    public let kind: XLSXColumnKind
    public let isSummable: Bool
    public init(kind: XLSXColumnKind, isSummable: Bool) { self.kind = kind; self.isSummable = isSummable }
}

// MARK: - 列类型推断与数值解析（Markdown 表格 → 数值型单元格）

public enum XLSXTableParsing {
    private static let placeholderTokens: Set<String> = ["", "-", "—", "–", "n/a", "na", "无", "/"]
    private static let amountHeaderHints = [
        "金额", "本金", "利息", "费用", "价款", "合计", "余额", "单价", "应收", "应付",
        "税", "赔偿", "违约金", "总额", "成本", "小计", "元",
    ]

    /// 解析金额：兼容 `¥`/`￥`/`$`、千分位 `,`/`，`、`元`、括号负数与正负号；带 `%` 的返回 nil。
    public static func parseAmount(_ raw: String) -> Double? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !text.hasSuffix("%") else { return nil }
        let wrappedNegative = text.hasPrefix("(") && text.hasSuffix(")")
        if wrappedNegative { text = String(text.dropFirst().dropLast()) }
        for token in ["¥", "￥", "$", ",", "，", " ", "\u{00A0}", "元", "人民币"] {
            text = text.replacingOccurrences(of: token, with: "")
        }
        if text.hasPrefix("+") { text.removeFirst() }
        guard !text.isEmpty, let value = Double(text), value.isFinite else { return nil }
        return wrappedNegative ? -value : value
    }

    /// 是否带金额书写标记（货币符号 / 千分位 / 「元」），用于区分纯数字列与金额列。
    public static func hasAmountMarker(_ raw: String) -> Bool {
        raw.contains("¥") || raw.contains("￥") || raw.contains("元") || raw.contains(",") || raw.contains("，")
    }

    /// 解析百分数：`8.5%` → `0.085`（与 Excel 百分比数值存储同口径）。
    public static func parsePercent(_ raw: String) -> Double? {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard text.hasSuffix("%"), let value = parseAmount(String(text.dropLast())) else { return nil }
        return value / 100
    }

    /// 逐列推断：`percent` / `currency` / `number` / `text`，并标记该列是否适合自动 `SUM` 合计。
    public static func inferColumns(header: [String], rows: [[String]]) -> [XLSXColumnInfo] {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        guard columnCount > 0 else { return [] }
        var result: [XLSXColumnInfo] = []
        for column in 0..<columnCount {
            let title = column < header.count ? header[column] : ""
            let values = rows.compactMap { row -> String? in
                guard column < row.count else { return nil }
                let trimmed = row[column].trimmingCharacters(in: .whitespacesAndNewlines)
                return placeholderTokens.contains(trimmed.lowercased()) ? nil : trimmed
            }
            guard !values.isEmpty else {
                result.append(XLSXColumnInfo(kind: headerHintsAmount(title) ? .currency : .text, isSummable: false))
                continue
            }
            let percentCount = values.filter { parsePercent($0) != nil }.count
            let amountCount = values.filter { parseAmount($0) != nil }.count
            let markedCount = values.filter { parseAmount($0) != nil && hasAmountMarker($0) }.count
            let ordinal = headerHintsOrdinal(title) || isSequentialNumbers(values)
            if percentCount == values.count {
                result.append(XLSXColumnInfo(kind: .percent, isSummable: false))
            } else if amountCount == values.count {
                let currency = markedCount > 0 || headerHintsAmount(title)
                result.append(XLSXColumnInfo(kind: currency ? .currency : .number, isSummable: !ordinal))
            } else {
                result.append(XLSXColumnInfo(kind: .text, isSummable: false))
            }
        }
        return result
    }
    private static func headerHintsAmount(_ title: String) -> Bool {
        let normalized = title.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return amountHeaderHints.contains { normalized.contains($0) }
    }
    private static func headerHintsOrdinal(_ title: String) -> Bool {
        let normalized = title.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if ["序号", "编号", "序", "no", "no.", "id", "#"].contains(normalized) { return true }
        return normalized.contains("序号") || normalized.contains("编号")
    }
    private static func isSequentialNumbers(_ values: [String]) -> Bool {
        let parsed = values.compactMap { parseAmount($0) }
        guard parsed.count == values.count, parsed.count > 1 else { return false }
        return parsed.enumerated().allSatisfy { index, value in abs(value - Double(index + 1)) < 0.000001 }
    }
}

// MARK: - 导出器

public enum XLSXExporter {
    public static let spreadsheetNamespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    private static let relationshipsNamespace = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    private static let packageRelsNamespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    private static let contentTypesNamespace = "http://schemas.openxmlformats.org/package/2006/content-types"
    private static let xmlHeader = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
    private static let posixLocale = Locale(identifier: "en_US_POSIX")
    private static let columnLetters = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    // MARK: 公共入口

    /// 多 sheet 导出；`sheets` 为空时写一个空 `Sheet1`，始终产出合法 `.xlsx`。
    public static func export(sheets: [XLSXSheet]) -> Data {
        let source = sheets.isEmpty ? [XLSXSheet(name: "Sheet1", rows: [])] : sheets
        var entries: [ZIPEntry] = [
            ZIPEntry(name: "[Content_Types].xml", text: contentTypesXML(sheetCount: source.count)),
            ZIPEntry(name: "_rels/.rels", text: rootRelsXML()),
            ZIPEntry(name: "xl/workbook.xml", text: workbookXML(names: uniqueSheetNames(source))),
            ZIPEntry(name: "xl/_rels/workbook.xml.rels", text: workbookRelsXML(sheetCount: source.count)),
            ZIPEntry(name: "xl/styles.xml", text: stylesXML()),
        ]
        for (index, sheet) in source.enumerated() {
            entries.append(ZIPEntry(name: "xl/worksheets/sheet\(index + 1).xml", text: sheetXML(sheet)))
        }
        return zip(entries)
    }

    /// Markdown 表格 → 数值型 `.xlsx`：自动识别金额/纯数字/百分比列，并追加 `SUM` 合计公式行。
    public static func fromMarkdownTable(header: [String], rows: [[String]], sheetName: String = "表格") -> Data {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        let infos = XLSXTableParsing.inferColumns(header: header, rows: rows)
        let columns: [XLSXColumn] = (0..<columnCount).map { column in
            let kind = column < infos.count ? infos[column].kind : .text
            let maxLength = maxDisplayWidth(header: header, rows: rows, column: column)
            let width = min(max(Double(maxLength) * 1.15 + 4, 10), 48)
            return XLSXColumn(width: (width * 10).rounded() / 10, format: format(for: kind))
        }
        var sheetRows: [[XLSXCell]] = [padded(header.map { XLSXCell.text($0) }, to: columnCount)]
        for row in rows {
            sheetRows.append((0..<columnCount).map { column in
                let raw = column < row.count ? row[column] : ""
                return markdownCell(raw, kind: column < infos.count ? infos[column].kind : .text)
            })
        }
        let summable = (0..<min(infos.count, columnCount)).filter { infos[$0].isSummable }
        if !rows.isEmpty, !summable.isEmpty {
            let dataEndRow = rows.count + 1
            var totalCells = [XLSXCell](repeating: .text(""), count: columnCount)
            if !summable.contains(0) { totalCells[0] = .text("合计") }
            for column in summable {
                let letter = columnName(for: column)
                let cached = sumColumn(in: Array(sheetRows.dropFirst()), column: column)
                totalCells[column] = .formula("SUM(\(letter)2:\(letter)\(dataEndRow))", cached: cached)
            }
            sheetRows.append(totalCells)
        }
        return export(sheets: [XLSXSheet(name: sheetName, columns: columns, rows: sheetRows, headerRowCount: 1)])
    }

    // MARK: 可单测纯函数

    /// 0 → "A"、25 → "Z"、26 → "AA"、701 → "ZZ"、702 → "AAA"。
    public static func columnName(for index: Int) -> String {
        guard index >= 0 else { return "A" }
        var remaining = index
        var name = ""
        repeat {
            name = String(columnLetters[remaining % 26]) + name
            remaining = remaining / 26 - 1
        } while remaining >= 0
        return name
    }

    /// XML 文本/属性转义（`& < > " '`）并剔除 XML 1.0 非法控制字符。
    public static func escapeXML(_ text: String) -> String {
        var output = ""
        output.reserveCapacity(text.utf8.count + 16)
        for scalar in text.unicodeScalars {
            let value = scalar.value
            let legal = value == 0x09 || value == 0x0A || value == 0x0D
                || (value >= 0x20 && value <= 0xD7FF) || (value >= 0xE000 && value <= 0xFFFD) || value >= 0x10000
            guard legal else { continue }
            switch value {
            case 38: output += "&amp;"
            case 60: output += "&lt;"
            case 62: output += "&gt;"
            case 34: output += "&quot;"
            case 39: output += "&apos;"
            default: output.unicodeScalars.append(scalar)
            }
        }
        return output
    }

    // MARK: Markdown 单元格转换

    private static func markdownCell(_ raw: String, kind: XLSXColumnKind) -> XLSXCell {
        switch kind {
        case .currency:
            if let value = XLSXTableParsing.parseAmount(raw) { return .currency(value) }
        case .number:
            if let value = XLSXTableParsing.parseAmount(raw) { return .number(value) }
        case .percent:
            if let fraction = XLSXTableParsing.parsePercent(raw) ?? XLSXTableParsing.parseAmount(raw).map({ $0 / 100 }) {
                return .number(fraction)
            }
        case .text: break
        }
        return .text(raw)
    }
    private static func format(for kind: XLSXColumnKind) -> XLSXColumnFormat {
        switch kind {
        case .text: return .text
        case .number: return .number
        case .currency: return .currency
        case .percent: return .percent
        }
    }
    private static func padded(_ cells: [XLSXCell], to count: Int) -> [XLSXCell] {
        guard cells.count < count else { return Array(cells.prefix(count)) }
        return cells + [XLSXCell](repeating: .text(""), count: count - cells.count)
    }
    private static func sumColumn(in rows: [[XLSXCell]], column: Int) -> Double? {
        var total = 0.0
        var hasValue = false
        for row in rows where column < row.count {
            switch row[column] {
            case .currency(let value), .number(let value):
                total += value
                hasValue = true
            default:
                break
            }
        }
        guard hasValue else { return nil }
        return (total * 100).rounded() / 100
    }
    private static func maxDisplayWidth(header: [String], rows: [[String]], column: Int) -> Int {
        var widest = column < header.count ? displayWidth(header[column]) : 0
        for row in rows where column < row.count { widest = max(widest, displayWidth(row[column])) }; return widest
    }
    private static func displayWidth(_ text: String) -> Int {
        text.unicodeScalars.reduce(0) { partial, scalar in
            let value = scalar.value
            let wide = (0x1100...0x115F).contains(value) || (0x2E80...0xA4CF).contains(value)
                || (0xAC00...0xD7A3).contains(value) || (0xF900...0xFAFF).contains(value)
                || (0xFE30...0xFE4F).contains(value) || (0xFF00...0xFF60).contains(value) || (0xFFE0...0xFFE6).contains(value)
            return partial + (wide ? 2 : 1)
        }
    }

    // MARK: OpenXML 部件

    private static func contentTypesXML(sheetCount: Int) -> String {
        var xml = xmlHeader + "<Types xmlns=\"\(contentTypesNamespace)\">"
        xml += "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        xml += "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        xml += "<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>"
        xml += "<Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/>"
        for index in 1...max(sheetCount, 1) { xml += "<Override PartName=\"/xl/worksheets/sheet\(index).xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>" }
        return xml + "</Types>"
    }
    private static func rootRelsXML() -> String {
        xmlHeader + "<Relationships xmlns=\"\(packageRelsNamespace)\">"
            + "<Relationship Id=\"rId1\" Type=\"\(relationshipsNamespace)/officeDocument\" Target=\"xl/workbook.xml\"/>"
            + "</Relationships>"
    }
    private static func workbookXML(names: [String]) -> String {
        var xml = xmlHeader + "<workbook xmlns=\"\(spreadsheetNamespace)\" xmlns:r=\"\(relationshipsNamespace)\"><sheets>"
        for (index, name) in names.enumerated() {
            xml += "<sheet name=\"\(escapeXML(name))\" sheetId=\"\(index + 1)\" r:id=\"rId\(index + 1)\"/>"
        }
        return xml + "</sheets></workbook>"
    }
    private static func workbookRelsXML(sheetCount: Int) -> String {
        var xml = xmlHeader + "<Relationships xmlns=\"\(packageRelsNamespace)\">"
        for index in 1...max(sheetCount, 1) { xml += "<Relationship Id=\"rId\(index)\" Type=\"\(relationshipsNamespace)/worksheet\" Target=\"worksheets/sheet\(index).xml\"/>" }
        xml += "<Relationship Id=\"rId\(sheetCount + 1)\" Type=\"\(relationshipsNamespace)/styles\" Target=\"styles.xml\"/>"
        return xml + "</Relationships>"
    }
    private static func stylesXML() -> String {
        var xml = xmlHeader + "<styleSheet xmlns=\"\(spreadsheetNamespace)\">"
        xml += "<numFmts count=\"2\"><numFmt numFmtId=\"164\" formatCode=\"&quot;¥&quot;#,##0.00\"/><numFmt numFmtId=\"165\" formatCode=\"#,##0.00\"/></numFmts>"
        xml += "<fonts count=\"2\"><font><sz val=\"11\"/><name val=\"Calibri\"/></font><font><b/><sz val=\"11\"/><name val=\"Calibri\"/></font></fonts>"
        xml += "<fills count=\"2\"><fill><patternFill patternType=\"none\"/></fill><fill><patternFill patternType=\"gray125\"/></fill></fills>"
        xml += "<borders count=\"1\"><border><left/><right/><top/><bottom/><diagonal/></border></borders>"
        xml += "<cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\"/></cellStyleXfs>"
        // 0 默认 / 1 表头加粗 / 2 货币 / 3 数值 / 4 百分比 / 5 合计货币 / 6 合计数值
        xml += "<cellXfs count=\"7\">"
        xml += "<xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\"/>"
        xml += "<xf numFmtId=\"0\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\"/>"
        xml += "<xf numFmtId=\"164\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>"
        xml += "<xf numFmtId=\"165\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>"
        xml += "<xf numFmtId=\"10\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/>"
        xml += "<xf numFmtId=\"164\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\" applyNumberFormat=\"1\"/>"
        xml += "<xf numFmtId=\"165\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\" applyNumberFormat=\"1\"/>"
        xml += "</cellXfs>"
        xml += "<cellStyles count=\"1\"><cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles>"
        return xml + "</styleSheet>"
    }
    private static func sheetXML(_ sheet: XLSXSheet) -> String {
        var xml = xmlHeader + "<worksheet xmlns=\"\(spreadsheetNamespace)\">"
        if let columns = sheet.columns, !columns.isEmpty {
            xml += "<cols>"
            for (index, column) in columns.enumerated() {
                let width = String(format: "%.1f", locale: posixLocale, column.width)
                xml += "<col min=\"\(index + 1)\" max=\"\(index + 1)\" width=\"\(width)\" customWidth=\"1\"/>"
            }
            xml += "</cols>"
        }
        xml += "<sheetData>"
        for (rowIndex, row) in sheet.rows.enumerated() {
            let rowNumber = rowIndex + 1
            xml += "<row r=\"\(rowNumber)\">"
            for (columnIndex, cell) in row.enumerated() {
                let reference = "\(columnName(for: columnIndex))\(rowNumber)"
                let style = styleIndex(cell: cell, column: columnIndex, rowIndex: rowIndex,
                                       headerRowCount: sheet.headerRowCount, columns: sheet.columns)
                xml += cellXML(cell, reference: reference, style: style)
            }
            xml += "</row>"
        }
        return xml + "</sheetData></worksheet>"
    }
    private static func cellXML(_ cell: XLSXCell, reference: String, style: Int) -> String {
        switch cell {
        case .text(let text):
            guard !text.isEmpty else { return "<c r=\"\(reference)\" s=\"\(style)\"/>" }
            return "<c r=\"\(reference)\" t=\"inlineStr\" s=\"\(style)\"><is><t xml:space=\"preserve\">\(escapeXML(text))</t></is></c>"
        case .number(let value):
            return "<c r=\"\(reference)\" t=\"n\" s=\"\(style)\"><v>\(numberText(value))</v></c>"
        case .currency(let value):
            return "<c r=\"\(reference)\" t=\"n\" s=\"\(style)\"><v>\(numberText(value))</v></c>"
        case .formula(let formula, let cached):
            let expression = formula.hasPrefix("=") ? String(formula.dropFirst()) : formula
            var xml = "<c r=\"\(reference)\" t=\"n\" s=\"\(style)\"><f>\(escapeXML(expression))</f>"
            if let cached { xml += "<v>\(numberText(cached))</v>" }
            return xml + "</c>"
        }
    }
    private static func styleIndex(
        cell: XLSXCell, column: Int, rowIndex: Int, headerRowCount: Int, columns: [XLSXColumn]?
    ) -> Int {
        if rowIndex < headerRowCount { return 1 }
        let format = columns.flatMap { column < $0.count ? $0[column].format : nil } ?? .general
        switch cell {
        case .text: return 0
        case .currency: return 2
        case .number:
            switch format {
            case .currency: return 2
            case .percent: return 4
            default: return 3
            }
        case .formula:
            switch format {
            case .currency: return 5
            case .percent: return 4
            default: return 6
            }
        }
    }
    private static func numberText(_ value: Double) -> String {
        guard value.isFinite else { return "0" }
        if value == value.rounded(), abs(value) < 1e15 { return String(Int64(value)) }
        let scaled = (value * 1_000_000).rounded() / 1_000_000
        var text = String(scaled)
        if text.contains("e") || text.contains("E") {
            text = String(format: "%.10f", locale: posixLocale, scaled)
            while text.hasSuffix("0") { text.removeLast() }
            if text.hasSuffix(".") { text.removeLast() }
        }
        return text
    }
    private static func sanitizedSheetName(_ raw: String, fallbackIndex: Int) -> String {
        let invalid = CharacterSet(charactersIn: ":\\/?*[]")
        let cleaned = raw.components(separatedBy: invalid).joined().trimmingCharacters(in: .whitespacesAndNewlines)
        let limited = String(cleaned.prefix(31))
        return limited.isEmpty ? "Sheet\(fallbackIndex + 1)" : limited
    }
    private static func uniqueSheetNames(_ sheets: [XLSXSheet]) -> [String] {
        var used: Set<String> = []
        var names: [String] = []
        for (index, sheet) in sheets.enumerated() {
            let base = sanitizedSheetName(sheet.name, fallbackIndex: index)
            var candidate = base
            var suffix = 2
            while used.contains(candidate.lowercased()) {
                let tail = " (\(suffix))"
                candidate = String(base.prefix(31 - tail.count)) + tail
                suffix += 1
            }
            used.insert(candidate.lowercased())
            names.append(candidate)
        }
        return names
    }

    // MARK: 最小 ZIP（STORE + CRC32，UTF-8 文件名）

    private struct ZIPEntry {
        let name: String
        let data: Data
        init(name: String, text: String) { self.name = name; self.data = Data(text.utf8) }
    }

    private static let crcTable: [UInt32] = {
        var table = [UInt32](repeating: 0, count: 256)
        for index in 0..<256 {
            var value = UInt32(index)
            for _ in 0..<8 { value = (value & 1) == 1 ? (0xEDB8_8320 ^ (value >> 1)) : (value >> 1) }
            table[index] = value
        }
        return table
    }()

    private static func crc32(_ bytes: [UInt8]) -> UInt32 {
        var crc: UInt32 = 0xFFFF_FFFF
        for byte in bytes { crc = crcTable[Int((crc ^ UInt32(byte)) & 0xFF)] ^ (crc >> 8) }
        return crc ^ 0xFFFF_FFFF
    }
    private static func appendLE16(_ values: [UInt16], to data: inout Data) {
        for value in values {
            var little = value.littleEndian
            withUnsafeBytes(of: &little) { data.append(contentsOf: $0) }
        }
    }
    private static func appendLE32(_ values: [UInt32], to data: inout Data) {
        for value in values {
            var little = value.littleEndian
            withUnsafeBytes(of: &little) { data.append(contentsOf: $0) }
        }
    }
    private static func zip(_ entries: [ZIPEntry]) -> Data {
        // 固定 DOS 时间戳 2025-01-01 00:00，保证导出字节可复现。
        let dosTime: UInt16 = 0
        let dosDate: UInt16 = 0x5A21
        var output = Data()
        var central = Data()
        for entry in entries {
            let nameBytes = Array(entry.name.utf8)
            let payload = [UInt8](entry.data)
            let checksum = crc32(payload)
            let size = UInt32(payload.count)
            let localOffset = UInt32(output.count)

            appendLE32([0x0403_4B50], to: &output)
            appendLE16([20, 0x0800, 0, dosTime, dosDate], to: &output)
            appendLE32([checksum, size, size], to: &output)
            appendLE16([UInt16(nameBytes.count), 0], to: &output)
            output.append(contentsOf: nameBytes)
            output.append(contentsOf: payload)

            appendLE32([0x0201_4B50], to: &central)
            appendLE16([20, 20, 0x0800, 0, dosTime, dosDate], to: &central)
            appendLE32([checksum, size, size], to: &central)
            appendLE16([UInt16(nameBytes.count), 0, 0, 0, 0], to: &central)
            appendLE32([0, localOffset], to: &central)
            central.append(contentsOf: nameBytes)
        }
        let centralOffset = UInt32(output.count)
        output.append(central)

        appendLE32([0x0605_4B50], to: &output)
        appendLE16([0, 0, UInt16(entries.count), UInt16(entries.count)], to: &output)
        appendLE32([UInt32(central.count), centralOffset], to: &output)
        appendLE16([0], to: &output)
        return output
    }
}
