import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-08 单元测试：零依赖 .xlsx 结构与公式、LPR 分段计息黄金用例（逐分对齐后端 Python）、
/// 时间轴/关系图 parser 空安全、宽表列类型推断与布局。
final class XLSXAndLPRCardTests: XCTestCase {
    private func dec(_ text: String) -> Decimal { Decimal(string: text)! }
    private func text(_ data: Data?) -> String { String(decoding: data ?? Data(), as: UTF8.self) }

    // MARK: - XLSXExporter

    func testXLSXArchiveStructureAndFormulaCells() throws {
        let data = XLSXExporter.fromMarkdownTable(
            header: ["项目", "金额（元）", "占比"],
            rows: [["本金", "100,000.00", "50%"], ["利息", "¥2,345.67", "25%"]],
            sheetName: "利息明细"
        )
        XCTAssertEqual(Array(data.prefix(4)), [0x50, 0x4B, 0x03, 0x04], "必须是 PK\\x03\\x04 本地文件头")
        let entries = try XCTUnwrap(TestZip.entries(data), "ZIP 中央目录/CRC 校验失败")
        let required: Set<String> = [
            "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels", "xl/styles.xml", "xl/worksheets/sheet1.xml",
        ]
        XCTAssertTrue(required.isSubset(of: Set(entries.keys)), "缺少部件：\(required.subtracting(entries.keys))")

        let sheet = text(entries["xl/worksheets/sheet1.xml"])
        XCTAssertTrue(sheet.contains("t=\"n\""), "金额格必须是数值类型 t=\"n\"")
        XCTAssertTrue(sheet.contains("<c r=\"B2\" t=\"n\" s=\"2\"><v>100000</v></c>"), "千分位金额应写数值+货币样式")
        XCTAssertTrue(sheet.contains("<c r=\"B3\" t=\"n\" s=\"2\"><v>2345.67</v></c>"), "¥ 金额应剥离货币符号写数值")
        XCTAssertTrue(sheet.contains("<c r=\"C2\" t=\"n\" s=\"4\"><v>0.5</v></c>"), "百分比写 0..1 小数并用百分比样式")
        XCTAssertTrue(sheet.contains("<c r=\"C3\" t=\"n\" s=\"4\"><v>0.25</v></c>"))
        XCTAssertTrue(sheet.contains("<c r=\"B4\" t=\"n\" s=\"5\"><f>SUM(B2:B3)</f><v>102345.67</v></c>"), "合计行应写 SUM 公式与缓存数值")
        XCTAssertTrue(sheet.contains("t=\"inlineStr\""), "文本格用 inlineStr")
        XCTAssertTrue(sheet.contains(">本金<"))

        let styles = text(entries["xl/styles.xml"])
        XCTAssertTrue(styles.contains("numFmtId=\"164\""))
        XCTAssertTrue(styles.contains("&quot;¥&quot;#,##0.00"), "currency numFmt 必须存在")
        XCTAssertTrue(styles.contains("numFmtId=\"10\""), "percentage 内置格式存在")
        let workbook = text(entries["xl/workbook.xml"])
        XCTAssertTrue(workbook.contains("name=\"利息明细\""))
        let rels = text(entries["xl/_rels/workbook.xml.rels"])
        XCTAssertTrue(rels.contains("worksheets/sheet1.xml") && rels.contains("styles.xml"))
        let contentTypes = text(entries["[Content_Types].xml"])
        XCTAssertTrue(contentTypes.contains("/xl/worksheets/sheet1.xml") && contentTypes.contains("spreadsheetml.sheet.main+xml"))
    }

    func testXLSXEscapesXMLAndColumnNames() throws {
        XCTAssertEqual(XLSXExporter.escapeXML("A&B<C>\"D\"'E'"), "A&amp;B&lt;C&gt;&quot;D&quot;&apos;E&apos;")
        XCTAssertEqual(XLSXExporter.escapeXML("a\u{0}b\nc"), "ab\nc", "非法 XML 控制字符应剔除")
        XCTAssertEqual(XLSXExporter.columnName(for: 0), "A")
        XCTAssertEqual(XLSXExporter.columnName(for: 25), "Z")
        XCTAssertEqual(XLSXExporter.columnName(for: 26), "AA")
        XCTAssertEqual(XLSXExporter.columnName(for: 27), "AB")
        XCTAssertEqual(XLSXExporter.columnName(for: 51), "AZ")
        XCTAssertEqual(XLSXExporter.columnName(for: 52), "BA")
        XCTAssertEqual(XLSXExporter.columnName(for: 701), "ZZ")
        XCTAssertEqual(XLSXExporter.columnName(for: 702), "AAA")

        let data = XLSXExporter.export(sheets: [XLSXSheet(name: "转义", rows: [[.text("<tag>&\"'")]])])
        let entries = try XCTUnwrap(TestZip.entries(data))
        let sheet = text(entries["xl/worksheets/sheet1.xml"])
        XCTAssertTrue(sheet.contains("&lt;tag&gt;&amp;&quot;&apos;"), "导出内容必须转义")
        XCTAssertFalse(sheet.contains("<tag>"), "不得出现未转义标签")
    }

    func testXLSXMultiSheetSanitizesNamesAndKeepsFormula() throws {
        let sheets = [
            XLSXSheet(name: "表一", columns: [XLSXColumn(width: 14, format: .text), XLSXColumn(width: 16, format: .currency)],
                      rows: [[.text("项目"), .text("金额")], [.text("本金"), .currency(100)], [.text("合计"), .formula("=SUM(B2:B2)", cached: 100)]]),
            XLSXSheet(name: "表二/非法:名*", rows: [[.text("备注")]]),
        ]
        let data = XLSXExporter.export(sheets: sheets)
        let entries = try XCTUnwrap(TestZip.entries(data))
        XCTAssertNotNil(entries["xl/worksheets/sheet1.xml"])
        XCTAssertNotNil(entries["xl/worksheets/sheet2.xml"])
        let workbook = text(entries["xl/workbook.xml"])
        XCTAssertTrue(workbook.contains("name=\"表一\""))
        XCTAssertTrue(workbook.contains("name=\"表二非法名\""), "Excel 非法字符必须剥离")
        let rels = text(entries["xl/_rels/workbook.xml.rels"])
        XCTAssertEqual(rels.components(separatedBy: "<Relationship ").count - 1, 3, "2 sheet + 1 styles")
        let sheet1 = text(entries["xl/worksheets/sheet1.xml"])
        XCTAssertTrue(sheet1.contains("<c r=\"B3\" t=\"n\" s=\"5\"><f>SUM(B2:B2)</f><v>100</v></c>"), "前导 = 应剥离并保留缓存值")
        let empty = XLSXExporter.export(sheets: [])
        XCTAssertNotNil(TestZip.entries(empty), "空 sheets 也应产出合法工作簿")
    }

    func testXLSXTableParsingAmountsPercentAndColumnInference() throws {
        XCTAssertEqual(try XCTUnwrap(XLSXTableParsing.parseAmount("¥1,234.50")), 1234.5, accuracy: 0.0001)
        XCTAssertEqual(try XCTUnwrap(XLSXTableParsing.parseAmount("￥-20")), -20, accuracy: 0.0001)
        XCTAssertEqual(try XCTUnwrap(XLSXTableParsing.parseAmount("(1,200)")), -1200, accuracy: 0.0001)
        XCTAssertEqual(try XCTUnwrap(XLSXTableParsing.parseAmount("1,000.00元")), 1000, accuracy: 0.0001)
        XCTAssertNil(XLSXTableParsing.parseAmount("—"))
        XCTAssertNil(XLSXTableParsing.parseAmount("50%"), "百分号交给 parsePercent")
        XCTAssertEqual(try XCTUnwrap(XLSXTableParsing.parsePercent("8.5%")), 0.085, accuracy: 0.000001)
        XCTAssertNil(XLSXTableParsing.parsePercent("50"))

        let infos = XLSXTableParsing.inferColumns(
            header: ["序号", "项目", "金额（元）", "占比", "数量"],
            rows: [
                ["1", "本金", "100,000.00", "50%", "3"],
                ["2", "利息", "2,345.67", "25%", "4"],
                ["3", "费用", "1,000.00", "25%", "5"],
            ]
        )
        XCTAssertEqual(infos.map(\.kind), [XLSXColumnKind.number, .text, .currency, .percent, .number])
        XCTAssertFalse(infos[0].isSummable, "序号列自动识别为不可求和")
        XCTAssertTrue(infos[2].isSummable, "金额列可 SUM")
        XCTAssertFalse(infos[3].isSummable, "百分比列不求和")
        XCTAssertTrue(infos[4].isSummable)
        let hinted = XLSXTableParsing.inferColumns(header: ["本金"], rows: [["100000"], ["200000"]])
        XCTAssertEqual(hinted.map(\.kind), [.currency], "表头含金额语义的纯数字列识别为金额")
    }

    // MARK: - LPREngine 黄金用例（与后端 InterestCalculator / Python Decimal 逐分一致）

    func testLPREngineGoldenSingleAndMultiplierSegments() throws {
        let rate = LPRRatePoint(effectiveDate: "2023-01-01", rate1y: dec("3.65"), rate5y: dec("4.30"))
        let single = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2023-01-01", endDate: "2023-01-10", principal: "100000", yearDays: 360),
            rates: [rate]
        )
        XCTAssertTrue(single.success)
        XCTAssertEqual(single.totalInterest, dec("101.39"))
        XCTAssertEqual(single.totalDays, 10)
        XCTAssertEqual(single.periods?.count, 1)
        XCTAssertEqual(single.periods?.first?.days, 10)
        XCTAssertEqual(single.periods?.first?.yearDays, 360)
        XCTAssertEqual(single.periods?.first?.rate, dec("3.65"))
        XCTAssertEqual(single.periods?.first?.interest, dec("101.39"))

        let rates = [
            LPRRatePoint(effectiveDate: "2023-01-01", rate1y: dec("3.65"), rate5y: dec("4.30")),
            LPRRatePoint(effectiveDate: "2023-06-20", rate1y: dec("3.55"), rate5y: dec("4.20")),
        ]
        let multi = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2023-01-01", endDate: "2023-12-31", principal: "100000", multiplier: "1.5", yearDays: 365),
            rates: rates
        )
        XCTAssertTrue(multi.success)
        XCTAssertEqual(multi.totalInterest, dec("5394.86"), "分段利息逐段四舍五入后求和")
        XCTAssertEqual(multi.totalDays, 365)
        XCTAssertEqual(multi.totalPrincipal, dec("100000.00"))
        XCTAssertEqual(multi.periods?.count, 2)
        XCTAssertEqual(multi.periods?[0].endDate, "2023-06-19")
        XCTAssertEqual(multi.periods?[0].days, 170)
        XCTAssertEqual(multi.periods?[0].rate, dec("5.475"))
        XCTAssertEqual(multi.periods?[0].interest, dec("2550.00"))
        XCTAssertEqual(multi.periods?[1].days, 195)
        XCTAssertEqual(multi.periods?[1].rate, dec("5.325"))
        XCTAssertEqual(multi.periods?[1].interest, dec("2844.86"))
    }

    func testLPREngineGoldenPrincipalChangesAndDateInclusion() throws {
        let rate = LPRRatePoint(effectiveDate: "2023-01-01", rate1y: dec("3.65"), rate5y: dec("4.30"))
        let changes = [
            LPRPrincipalChange(startDate: "2023-01-01", endDate: "2023-03-31", principal: "100000"),
            LPRPrincipalChange(startDate: "2023-04-01", endDate: "2023-06-30", principal: "80000"),
        ]
        let result = LPREngine.calculate(
            request: LPRCalculateRequest(yearDays: 365, principalChanges: changes), rates: [rate]
        )
        XCTAssertTrue(result.success)
        XCTAssertEqual(result.totalInterest, dec("1628.00"))
        XCTAssertEqual(result.totalDays, 181)
        XCTAssertEqual(result.totalPrincipal, dec("89944.75"), "加权平均本金")
        XCTAssertEqual(result.periods?.map(\.interest), [dec("900.00"), dec("728.00")])

        let neither = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2023-01-01", endDate: "2023-01-10", principal: "100000", yearDays: 365, dateInclusion: .neither),
            rates: [rate]
        )
        XCTAssertEqual(neither.totalInterest, dec("80.00"))
        XCTAssertEqual(neither.totalDays, 8)
        XCTAssertEqual(neither.periods?.first?.startDate, "2023-01-02")
        XCTAssertEqual(neither.periods?.first?.endDate, "2023-01-09")
    }

    func testLPREngineActualYearDaysFiveYearAndValidationErrors() throws {
        let leap = LPRRatePoint(effectiveDate: "2024-01-01", rate1y: dec("3.65"), rate5y: dec("4.30"))
        let leapResult = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2024-02-01", endDate: "2024-02-29", principal: "100000", yearDays: 0),
            rates: [leap]
        )
        XCTAssertEqual(leapResult.periods?.first?.yearDays, 366, "year_days=0 按起始年闰年取 366")
        XCTAssertEqual(leapResult.totalInterest, dec("289.21"))

        let fiveYear = LPRRatePoint(effectiveDate: "2026-01-01", rate1y: dec("3.00"), rate5y: dec("3.50"))
        let fiveResult = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2026-01-01", endDate: "2026-03-31", principal: "200000", rateType: .fiveYear, yearDays: 360),
            rates: [fiveYear]
        )
        XCTAssertEqual(fiveResult.totalInterest, dec("1750.00"))
        XCTAssertEqual(fiveResult.periods?.first?.rate, dec("3.50"))
        XCTAssertEqual(fiveResult.totalDays, 90)

        let early = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2022-12-01", endDate: "2023-01-10", principal: "100000"),
            rates: [LPRRatePoint(effectiveDate: "2023-01-01", rate1y: dec("3.65"), rate5y: dec("4.30"))]
        )
        XCTAssertFalse(early.success)
        XCTAssertEqual(early.code, "LPR_RATE_NOT_FOUND", "早于最早利率生效日必须显式拒绝")
        XCTAssertNotNil(early.message)

        let overlapChanges = [
            LPRPrincipalChange(startDate: "2026-01-01", endDate: "2026-01-31", principal: "100000"),
            LPRPrincipalChange(startDate: "2026-01-31", endDate: "2026-02-28", principal: "100000"),
        ]
        let overlap = LPREngine.calculate(
            request: LPRCalculateRequest(yearDays: 365, principalChanges: overlapChanges),
            rates: [LPRRatePoint(effectiveDate: "2026-01-01", rate1y: dec("3.00"), rate5y: dec("3.50"))]
        )
        XCTAssertFalse(overlap.success)
        XCTAssertEqual(overlap.code, "OVERLAPPING_PERIODS")

        let zeroPrincipal = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2026-01-01", endDate: "2026-03-31", principal: "0"),
            rates: [LPRRatePoint(effectiveDate: "2026-01-01", rate1y: dec("3.00"), rate5y: dec("3.50"))]
        )
        XCTAssertEqual(zeroPrincipal.code, "INVALID_PRINCIPAL")
        let reversed = LPREngine.calculate(
            request: LPRCalculateRequest(startDate: "2026-03-01", endDate: "2026-01-01", principal: "1000"),
            rates: [LPRRatePoint(effectiveDate: "2026-01-01", rate1y: dec("3.00"), rate5y: dec("3.50"))]
        )
        XCTAssertEqual(reversed.code, "INVALID_DATE_RANGE")
    }

    func testLPRContractJSONSeedAndRateListDecoding() throws {
        let request = LPRCalculateRequest(startDate: "2023-01-01", endDate: "2023-01-10", principal: "100000",
                                          rateType: .oneYear, multiplier: "1.5", yearDays: 360)
        let encoded = try JSONEncoder().encode(request)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        XCTAssertEqual(object["rate_type"] as? String, "1y")
        XCTAssertEqual(object["year_days"] as? Int, 360)
        XCTAssertEqual(object["principal"] as? String, "100000")
        XCTAssertNil(object["principal_changes"], "固定本金模式不发送 principal_changes")
        XCTAssertEqual(object["date_inclusion"] as? String, "both")

        let responseJSON = """
        {"success":true,"total_interest":"5394.86","total_principal":"100000.00","total_days":365,
         "start_date":"2023-01-01","end_date":"2023-12-31","sync_info":null,
         "periods":[{"start_date":"2023-01-01","end_date":"2023-06-19","principal":"100000","rate":"5.475","rate_unit":null,"days":170,"year_days":365,"interest":"2550.00"}]}
        """
        let response = try JSONDecoder().decode(LPRCalculateResponse.self, from: Data(responseJSON.utf8))
        XCTAssertTrue(response.success)
        XCTAssertEqual(response.totalInterest, dec("5394.86"))
        XCTAssertEqual(response.totalDays, 365)
        XCTAssertEqual(response.periods?.first?.days, 170)
        XCTAssertEqual(response.periods?.first?.yearDays, 365)
        XCTAssertEqual(response.periods?.first?.rate, dec("5.475"))
        XCTAssertEqual(response.periods?.first?.interest, dec("2550.00"))

        let seed = LPRCalculatorSeed.parse("""
        {"principal":100000,"start_date":"2023-01-01","end_date":"2023-12-31","rate_type":"5y","multiplier":1.5,"year_days":365,"date_inclusion":"neither"}
        """)
        XCTAssertEqual(seed.principal, "100000")
        XCTAssertEqual(seed.rateType, .fiveYear)
        XCTAssertEqual(seed.multiplier, "1.5")
        XCTAssertEqual(seed.yearDays, .days365)
        XCTAssertEqual(seed.dateInclusion, .neither)
        XCTAssertEqual(LPRCalculatorSeed.parse("not json").principal, "", "非法块回退默认种子")
        XCTAssertEqual(LPRCalculatorSeed.parse("").startDate, "")

        let ratesJSON = #"{"items":[{"effective_date":"2023-01-01","rate_1y":"3.65","rate_5y":"4.30"}],"total":1}"#
        let points = try XCTUnwrap(LPRRatePoint.decodeList(from: Data(ratesJSON.utf8)))
        XCTAssertEqual(points.count, 1)
        XCTAssertEqual(points.first?.rate1y, dec("3.65"))
        XCTAssertEqual(points.first?.rate5y, dec("4.30"))
    }

    // MARK: - LPR 模型在线/离线与附表导出

    @MainActor
    func testLPRModelUsesServerOnlineAndFallsBackToOfflineEstimate() async throws {
        let rate = LPRRatePoint(effectiveDate: "2023-01-01", rate1y: dec("3.65"), rate5y: dec("4.30"))
        let seed = LPRCalculatorSeed(principal: "100000", startDate: "2023-01-01", endDate: "2023-01-10",
                                     rateType: .oneYear, multiplier: "1", yearDays: .days360, dateInclusion: .both)
        let offline = LPRCalculatorModel(seed: seed, cachedRates: [rate])
        await offline.calculate()
        XCTAssertEqual(offline.source, LPRCalculationSource.localEstimate)
        XCTAssertEqual(offline.result?.totalInterest, dec("101.39"))
        XCTAssertNil(offline.errorMessage)
        XCTAssertEqual(LPREngine.offlineNotice, "离线本地预估，联网后以服务端复核为准")

        var captured: LPRCalculateRequest?
        let serverTotal = dec("999.99")
        let serverPrincipal = dec("100000")
        let online = LPRCalculatorModel(seed: seed, cachedRates: [rate]) { request in
            captured = request
            return LPRCalculateResponse(success: true, totalInterest: serverTotal, totalPrincipal: serverPrincipal,
                                        totalDays: 10, startDate: "2023-01-01", endDate: "2023-01-10", periods: [])
        }
        await online.calculate()
        XCTAssertEqual(online.source, LPRCalculationSource.server)
        XCTAssertEqual(online.result?.totalInterest, dec("999.99"))
        XCTAssertEqual(captured?.yearDays, 360)
        XCTAssertEqual(captured?.principal, "100000")
        XCTAssertNil(captured?.principalChanges)

        let noRates = LPRCalculatorModel(seed: seed, cachedRates: [])
        await noRates.calculate()
        XCTAssertNil(noRates.result)
        XCTAssertNil(noRates.source)
        XCTAssertNotNil(noRates.errorMessage)
    }

    func testLPRInterestExportXLSXContainsSumFormulaAndOfflineNotice() throws {
        let rates = [
            LPRRatePoint(effectiveDate: "2023-01-01", rate1y: dec("3.65"), rate5y: dec("4.30")),
            LPRRatePoint(effectiveDate: "2023-06-20", rate1y: dec("3.55"), rate5y: dec("4.20")),
        ]
        let request = LPRCalculateRequest(startDate: "2023-01-01", endDate: "2023-12-31", principal: "100000", multiplier: "1.5", yearDays: 365)
        let response = LPREngine.calculate(request: request, rates: rates)
        let data = try XCTUnwrap(LPRInterestExport.xlsxData(request: request, response: response, source: .localEstimate))
        let entries = try XCTUnwrap(TestZip.entries(data))
        let sheet = text(entries["xl/worksheets/sheet1.xml"])
        XCTAssertTrue(sheet.contains("<c r=\"H4\" t=\"n\" s=\"5\"><f>SUM(H2:H3)</f><v>5394.86</v></c>"), "利息列合计必须是 SUM 公式")
        XCTAssertTrue(sheet.contains("<c r=\"D2\" t=\"n\" s=\"2\">"), "本金列为货币数值格式")
        XCTAssertTrue(sheet.contains("离线本地预估，联网后以服务端复核为准"), "离线来源必须显著标注")
        XCTAssertTrue(text(entries["xl/workbook.xml"]).contains("name=\"利息计算明细\""))
        XCTAssertEqual(LPRInterestExport.suggestedFileName, "诉讼请求利息计算明细附表.xlsx")
        let serverData = try XCTUnwrap(LPRInterestExport.xlsxData(request: request, response: response, source: .server))
        XCTAssertTrue(text(TestZip.entries(serverData)?["xl/worksheets/sheet1.xml"]).contains("服务端权威计算"))
    }

    // MARK: - LegalDiagramParser / 布局

    func testLegalDiagramParserTimelineFlexibleAliasesAndSafety() throws {
        let raw = """
        {"title":"示例买卖合同履行时间轴","orientation":"horizontal","events":[
          {"date":"2024-01-05","label":"签约","description":"示例甲公司签订买卖合同","citation":"[K2]"},
          {"time":"2024-02-01","title":"付款","cites":[3,4]},
          {"":""}
        ]}
        """
        let timeline = try XCTUnwrap(LegalDiagramParser.parseTimeline(raw))
        XCTAssertEqual(timeline.title, "示例买卖合同履行时间轴")
        XCTAssertEqual(timeline.orientation, .horizontal)
        XCTAssertEqual(timeline.events.count, 2)
        XCTAssertEqual(timeline.events[0].date, "2024-01-05")
        XCTAssertEqual(timeline.events[0].title, "签约")
        XCTAssertEqual(timeline.events[0].detail, "示例甲公司签订买卖合同")
        XCTAssertEqual(timeline.events[0].citations, [2])
        XCTAssertEqual(timeline.events[0].primaryCiteNo, 2)
        XCTAssertEqual(timeline.events[1].citations, [3, 4])
        XCTAssertFalse(timeline.events[0].id.isEmpty)

        let array = try XCTUnwrap(LegalDiagramParser.parseTimeline(#"[{"date":"2024-03-01","title":"开庭","citeNo":"[K7]"}]"#))
        XCTAssertEqual(array.events.count, 1)
        XCTAssertEqual(array.events[0].primaryCiteNo, 7)
        XCTAssertEqual(array.orientation, .vertical)

        let empty = try XCTUnwrap(LegalDiagramParser.parseTimeline("{}"))
        XCTAssertTrue(empty.events.isEmpty)
        XCTAssertNil(LegalDiagramParser.parseTimeline("{bad json"))
        XCTAssertNil(LegalDiagramParser.parseTimeline("   "))
    }

    func testLegalDiagramParserRelationsDropsEmptyNodesAndDanglingEdges() throws {
        let raw = """
        {"title":"示例甲公司股权结构","nodes":[
          {"id":"a","name":"示例甲公司","kind":"company","level":0},
          {"id":"b","name":"示例乙公司","type":"company"},
          {"id":"","name":""},
          {"id":"a","name":"重复节点"},
          {"id":"c","name":"示例甲公司股东","kind":"shareholder","level":2}
        ],"edges":[
          {"from":"a","to":"c","label":"持股 60%","kind":"equity"},
          {"source":"a","target":"b","label":"债权 100 万元"},
          {"from":"a","to":"missing"},
          {"from":"a","to":"a"}
        ]}
        """
        let graph = try XCTUnwrap(LegalDiagramParser.parseRelations(raw))
        XCTAssertEqual(graph.title, "示例甲公司股权结构")
        XCTAssertEqual(graph.nodes.count, 3, "空节点与重复 id 丢弃")
        XCTAssertEqual(graph.nodes.map(\.id), ["a", "b", "c"])
        XCTAssertEqual(graph.edges.count, 2, "悬空边与自环丢弃")
        XCTAssertEqual(graph.edges.first?.label, "持股 60%")
        XCTAssertEqual(graph.edges.first?.kind, "equity")
        let empty = try XCTUnwrap(LegalDiagramParser.parseRelations("{}"))
        XCTAssertTrue(empty.nodes.isEmpty && empty.edges.isEmpty)
        XCTAssertNil(LegalDiagramParser.parseRelations("[]"))
        XCTAssertNil(LegalDiagramParser.parseRelations(""))

        let levels = LegalRelationLayout.computeLevels(nodes: graph.nodes, edges: graph.edges)
        XCTAssertEqual(levels["a"], 0)
        XCTAssertEqual(levels["b"], 1)
        XCTAssertEqual(levels["c"], 2, "显式 level 优先")
        let layout = LegalRelationLayout(graph: graph)
        XCTAssertEqual(layout.placed.count, 3)
        XCTAssertGreaterThan(layout.size.width, 100)
    }

    func testLegalTimelineLayoutHitTestingAndWrap() {
        let timeline = LegalTimeline(title: "示例", orientation: .vertical, events: [
            LegalTimelineEvent(id: "e1", date: "2024-01-05", title: "签约", detail: String(repeating: "示例事实", count: 20), citations: [2]),
            LegalTimelineEvent(id: "e2", date: "2024-02-01", title: "付款", citations: []),
        ])
        let layout = LegalTimelineLayout(timeline: timeline)
        XCTAssertEqual(layout.items.count, 2)
        XCTAssertEqual(layout.event(at: CGPoint(x: 100, y: layout.items[0].anchor.y))?.id, "e1")
        XCTAssertNil(layout.event(at: CGPoint(x: 400, y: 1000)))
        XCTAssertLessThanOrEqual(layout.items[0].detailLines.count, 2)
        let long = LegalTimelineLayout.wrap(String(repeating: "甲", count: 200), limit: 20, maxLines: 2)
        XCTAssertEqual(long.count, 2)
    }

    // MARK: - LegalTableParsing

    func testLegalTableParsingColumnKindsAlignmentAndWidths() throws {
        let kinds = LegalTableParsing.columnKinds(
            header: ["项目", "金额（元）", "占比"],
            rows: [["本金", "¥1,000.00", "50%"], ["利息", "2,000", "50%"]]
        )
        XCTAssertEqual(kinds, [.text, .currency, .percent])
        XCTAssertFalse(kinds[0].isTrailingAligned)
        XCTAssertTrue(kinds[1].isTrailingAligned)
        XCTAssertTrue(kinds[1].isNumeric)
        XCTAssertTrue(kinds[2].isNumeric)

        XCTAssertTrue(LegalTableParsing.needsHorizontalScroll(columnCount: 4, estimatedWidth: 200, availableWidth: 800))
        XCTAssertTrue(LegalTableParsing.needsHorizontalScroll(columnCount: 3, estimatedWidth: 700, availableWidth: 500))
        XCTAssertFalse(LegalTableParsing.needsHorizontalScroll(columnCount: 3, estimatedWidth: 300, availableWidth: 500))
        XCTAssertFalse(LegalTableParsing.needsHorizontalScroll(columnCount: 2, estimatedWidth: 900, availableWidth: 0))

        let widths = LegalTableParsing.columnWidths(header: ["项目", "金额（元）"], rows: [["本金", "100,000.00"]])
        XCTAssertEqual(widths.count, 2)
        XCTAssertTrue(widths.allSatisfy { $0 >= 76 && $0 <= 240 })
        XCTAssertEqual(LegalTableParsing.stretch([100, 100], toFill: 400), [200, 200])
        XCTAssertEqual(LegalTableParsing.stretch([100, 100], toFill: 150), [100, 100], "超宽时按比例滚动不拉伸")
    }
}

// MARK: - 最小 ZIP 读取器（独立 CRC32 校验，验证导出字节合法性）

private enum TestZip {
    static func entries(_ data: Data) -> [String: Data]? {
        let bytes = [UInt8](data)
        guard bytes.count > 22, bytes[0] == 0x50, bytes[1] == 0x4B, bytes[2] == 0x03, bytes[3] == 0x04 else { return nil }
        guard let eocd = (0...(bytes.count - 22)).reversed().first(where: { u32(bytes, $0) == 0x0605_4B50 }) else { return nil }
        let total = Int(u16(bytes, eocd + 10))
        var cursor = Int(u32(bytes, eocd + 16))
        var result: [String: Data] = [:]
        for _ in 0..<total {
            guard cursor + 46 <= bytes.count, u32(bytes, cursor) == 0x0201_4B50 else { return nil }
            let method = u16(bytes, cursor + 10)
            let checksum = u32(bytes, cursor + 16)
            let size = Int(u32(bytes, cursor + 24))
            let nameLength = Int(u16(bytes, cursor + 28))
            let extraLength = Int(u16(bytes, cursor + 30))
            let commentLength = Int(u16(bytes, cursor + 32))
            let localOffset = Int(u32(bytes, cursor + 42))
            guard cursor + 46 + nameLength <= bytes.count, localOffset + 30 <= bytes.count else { return nil }
            let name = String(decoding: bytes[(cursor + 46)..<(cursor + 46 + nameLength)], as: UTF8.self)
            let localNameLength = Int(u16(bytes, localOffset + 26))
            let localExtraLength = Int(u16(bytes, localOffset + 28))
            let start = localOffset + 30 + localNameLength + localExtraLength
            guard start + size <= bytes.count, u32(bytes, localOffset) == 0x0403_4B50,
                  u16(bytes, localOffset + 8) == method, u32(bytes, localOffset + 14) == checksum, method == 0 else { return nil }
            let payload = Array(bytes[start..<(start + size)])
            guard crc32(payload) == checksum else { return nil }
            result[name] = Data(payload)
            cursor += 46 + nameLength + extraLength + commentLength
        }
        return result
    }

    private static func u16(_ bytes: [UInt8], _ offset: Int) -> UInt16 {
        UInt16(bytes[offset]) | (UInt16(bytes[offset + 1]) << 8)
    }

    private static func u32(_ bytes: [UInt8], _ offset: Int) -> UInt32 {
        UInt32(bytes[offset]) | (UInt32(bytes[offset + 1]) << 8) | (UInt32(bytes[offset + 2]) << 16) | (UInt32(bytes[offset + 3]) << 24)
    }

    private static func crc32(_ bytes: [UInt8]) -> UInt32 {
        var crc: UInt32 = 0xFFFF_FFFF
        for byte in bytes {
            crc ^= UInt32(byte)
            for _ in 0..<8 { crc = (crc & 1) == 1 ? (0xEDB8_8320 ^ (crc >> 1)) : (crc >> 1) }
        }
        return crc ^ 0xFFFF_FFFF
    }
}
