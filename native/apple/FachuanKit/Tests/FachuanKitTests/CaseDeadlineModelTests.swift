import XCTest
@testable import FachuanKit

final class CaseDeadlineModelTests: XCTestCase {
    private let calendar = CaseDeadlineBuilder.shanghaiCalendar()

    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func date(_ iso: String) -> Date {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: iso)!
    }

    private func wire(
        id: Int,
        type: String = "other",
        label: String = "其他",
        content: String = "样例期限",
        due: String,
        completed: Bool = false
    ) -> ReminderWire {
        ReminderWire(
            id: id,
            caseId: 42,
            reminderType: type,
            reminderTypeLabel: label,
            content: content,
            dueAt: due,
            isCompleted: completed
        )
    }

    // MARK: - 分桶边界 / 倒计时 / 红色纪律

    func testBucketsCountdownAndToneBoundaries() {
        let now = date("2026-12-23T10:00:00+08:00")
        let wires = [
            wire(id: 1, type: "hearing", label: "开庭", content: "样例开庭", due: "2026-12-21T09:30:00+08:00"), // -2
            wire(id: 2, type: "evidence_deadline", label: "举证到期日", content: "样例今天", due: "2026-12-23T23:00:00+08:00"), // 0
            wire(id: 3, type: "evidence_deadline", label: "举证到期日", content: "样例三日", due: "2026-12-26T09:00:00+08:00"), // +3
            wire(id: 4, type: "other", label: "其他", content: "样例四日", due: "2026-12-27T09:00:00+08:00"), // +4
            wire(id: 5, type: "other", label: "其他", content: "样例七日", due: "2026-12-30T09:00:00+08:00"), // +7
            wire(id: 6, type: "other", label: "其他", content: "样例八日", due: "2026-12-31T09:00:00+08:00"), // +8
        ]

        let result = CaseDeadlineBuilder.makeDeadlines(from: wires, now: now, calendar: calendar)

        XCTAssertEqual(result.map(\.id), [1, 2, 3, 4, 5, 6])
        XCTAssertEqual(result.map(\.daysLeft), [-2, 0, 3, 4, 7, 8])
        XCTAssertEqual(
            result.map(\.bucket),
            [.overdue, .within3, .within3, .within7, .within7, .later]
        )
        XCTAssertEqual(
            result.map(\.countdownText),
            ["逾期 2 天", "今天到期", "剩 3 天", "剩 4 天", "剩 7 天", "剩 8 天"]
        )
        // 红色只留给「已逾期」与「3 日内法定期限」；其他 4–7 天为琥珀，>7 天中性。
        XCTAssertEqual(result.map(\.tone), [.red, .red, .red, .amber, .amber, .neutral])
    }

    func testHearingStaysBlueUntilOverdue() {
        let now = date("2026-12-23T10:00:00+08:00")
        let result = CaseDeadlineBuilder.makeDeadlines(
            from: [
                wire(id: 1, type: "hearing", label: "开庭", content: "样例开庭", due: "2026-12-25T09:00:00+08:00"),
                wire(id: 2, type: "other", label: "所内提醒", content: "样例提醒", due: "2026-12-25T09:00:00+08:00"),
            ],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(result.map(\.tone), [.blue, .amber], "开庭用蓝、所内提醒用琥珀")

        let overdueHearing = CaseDeadlineBuilder.makeDeadlines(
            from: [wire(id: 3, type: "hearing", label: "开庭", content: "样例过期开庭", due: "2026-12-22T09:00:00+08:00")],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(overdueHearing.first?.tone, .red, "逾期开庭仍归红色")
    }

    func testLegalDeadlineBeyondThreeDaysIsAmberNotRed() {
        let now = date("2026-12-23T10:00:00+08:00")
        let result = CaseDeadlineBuilder.makeDeadlines(
            from: [
                wire(id: 1, type: "appeal_deadline", label: "上诉期到期日", content: "样例上诉期", due: "2026-12-28T09:00:00+08:00"),
                wire(id: 2, type: "statute_limitations", label: "诉讼时效到期日", content: "样例时效", due: "2027-01-20T09:00:00+08:00"),
            ],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(result.map(\.tone), [.amber, .neutral], "法定期限 >3 天不再用红，>7 天中性")
    }

    // MARK: - 已完成剔除 / 非法日期 / 去重 / 排序 / 空列表

    func testCompletedAndInvalidDueAtAndDuplicatesAreDropped() {
        let now = date("2026-12-23T10:00:00+08:00")
        let result = CaseDeadlineBuilder.makeDeadlines(
            from: [
                wire(id: 1, content: "样例已完成", due: "2026-12-24T09:00:00+08:00", completed: true),
                wire(id: 2, type: "hearing", label: "", content: "样例坏日期", due: "not-a-date"),
                wire(id: 3, content: "样例重复", due: "2026-12-24T09:00:00+08:00"),
                wire(id: 3, content: "样例重复副本", due: "2026-12-25T09:00:00+08:00"),
            ],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(result.map(\.id), [3], "已完成剔除、非法日期跳过、同 id 去重只留首条")
        XCTAssertEqual(result.first?.content, "样例重复")
    }

    func testEmptyLabelFallsBackToRawType() {
        let result = CaseDeadlineBuilder.makeDeadlines(
            from: [wire(id: 1, type: "hearing", label: "  ", due: "2026-12-24T09:00:00+08:00")],
            now: date("2026-12-23T10:00:00+08:00"),
            calendar: calendar
        )
        XCTAssertEqual(result.first?.typeLabel, "hearing")
    }

    func testSortAscendingWithStableIDTieBreak() {
        let now = date("2026-12-23T10:00:00+08:00")
        let result = CaseDeadlineBuilder.makeDeadlines(
            from: [
                wire(id: 9, content: "样例九", due: "2026-12-26T09:00:00+08:00"),
                wire(id: 7, content: "样例七", due: "2026-12-24T09:00:00+08:00"),
                wire(id: 3, content: "样例三", due: "2026-12-24T09:00:00+08:00"),
            ],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(result.map(\.id), [3, 7, 9])
    }

    func testEmptyInputReturnsEmpty() {
        XCTAssertTrue(CaseDeadlineBuilder.makeDeadlines(from: [], now: date("2026-12-23T10:00:00+08:00")).isEmpty)
    }

    // MARK: - 跨年 / 时区（上海日历日，不随设备时区/UTC 漂移）

    func testCrossYearAndUTCZTimestampUsesShanghaiCalendarDay() {
        // 上海 2026-12-30 23:30；UTC 2026-12-30 16:30 = 上海 2026-12-31 00:30 → 明天（剩 1 天）。
        let now = date("2026-12-30T23:30:00+08:00")
        let result = CaseDeadlineBuilder.makeDeadlines(
            from: [
                wire(id: 1, content: "样例跨年Z", due: "2026-12-30T16:30:00Z"),
                wire(id: 2, content: "样例跨年加八", due: "2027-01-05T09:00:00+08:00"),
            ],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(result.map(\.daysLeft), [1, 6])
        XCTAssertEqual(result.map(\.bucket), [.within3, .within7])
        XCTAssertEqual(result.map(\.countdownText), ["剩 1 天", "剩 6 天"])
    }

    func testMicrosecondsAndNaiveLocalTimestampsParse() {
        XCTAssertNotNil(CaseDeadlineBuilder.parseDueAt("2026-12-31T09:00:00.123456+08:00"))
        XCTAssertNotNil(CaseDeadlineBuilder.parseDueAt("2026-12-31T09:00:00.123+08:00"))
        XCTAssertNotNil(CaseDeadlineBuilder.parseDueAt("2026-12-31T09:00:00+08:00"))
        XCTAssertNotNil(CaseDeadlineBuilder.parseDueAt("2026-12-31T09:00:00"), "无偏移按上海本地时间解释")
        XCTAssertNil(CaseDeadlineBuilder.parseDueAt("2026-13-40"), "非法日期必须返回 nil")
    }

    // MARK: - 线协议解码

    func testReminderWireDecodesSnakeCaseAndCaseKey() throws {
        let json = #"""
        [
          {
            "id": 101,
            "contract": null,
            "case": 42,
            "case_log": null,
            "reminder_type": "evidence_deadline",
            "reminder_type_label": "举证到期日",
            "content": "样例：提交证据清单",
            "metadata": {"k": "v"},
            "due_at": "2026-12-26T09:00:00+08:00",
            "is_completed": false,
            "completed_at": null,
            "created_at": "2026-12-20T10:00:00+08:00",
            "updated_at": "2026-12-20T10:00:00+08:00",
            "created_by": 7
          }
        ]
        """#
        let wires = try FachuanJSON.decoder().decode([ReminderWire].self, from: Data(json.utf8))
        XCTAssertEqual(wires.count, 1)
        XCTAssertEqual(wires[0].id, 101)
        XCTAssertEqual(wires[0].caseId, 42)
        XCTAssertEqual(wires[0].reminderType, "evidence_deadline")
        XCTAssertEqual(wires[0].reminderTypeLabel, "举证到期日")
        XCTAssertEqual(wires[0].content, "样例：提交证据清单")
        XCTAssertEqual(wires[0].dueAt, "2026-12-26T09:00:00+08:00")
        XCTAssertFalse(wires[0].isCompleted)
    }

    // MARK: - LiveReminderAPI 只读请求形状

    func testLiveReminderAPIGetsCaseRemindersWithBearerAndCaseID() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            [{"id":1,"contract":null,"case":42,"case_log":null,"reminder_type":"hearing","reminder_type_label":"开庭","content":"样例开庭","metadata":{},"due_at":"2026-12-25T09:00:00+08:00","is_completed":false,"completed_at":null,"created_at":"2026-12-20T10:00:00+08:00","updated_at":"2026-12-20T10:00:00+08:00","created_by":7}]
            """#)
        }
        let api = LiveReminderAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: NetMockTokenStore(access: "token-1"),
            session: NetMockURLProtocol.makeSession()
        )
        let wires = try await api.listCaseReminders(caseId: 42)
        XCTAssertEqual(wires.map(\.id), [1])
        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/reminders/list")
        XCTAssertEqual(request.url?.query, "case_id=42")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
        XCTAssertNil(request.body, "只读接口不得携带请求体")
    }

    func testLiveReminderAPISkipsInvalidCaseIdWithoutRequest() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            XCTFail("非法 caseId 不应发请求：\(request)")
            return .json("[]")
        }
        let api = LiveReminderAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: NetMockTokenStore(access: "token-1"),
            session: NetMockURLProtocol.makeSession()
        )
        let wires = try await api.listCaseReminders(caseId: 0)
        XCTAssertTrue(wires.isEmpty)
        XCTAssertTrue(recorder.requests.isEmpty)
    }
}
