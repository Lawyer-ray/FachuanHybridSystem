import Foundation

/// 进程内假后端的确定性 token（无 JWT exp，AuthManager 不会提前刷新）。
enum MacUIStubTokens {
    // 仅本机 NWListener 假后端的占位字面量（虚构测试值，非真实凭据）。
    static let access = "stub-access-token-initial"  // pragma: allowlist secret
    static let refresh = "stub-refresh-token-initial"  // pragma: allowlist secret
    static let refreshedAccess = "stub-access-token-refreshed"  // pragma: allowlist secret
    static let refreshedRefresh = "stub-refresh-token-refreshed"  // pragma: allowlist secret
    static let username = "demo-lawyer"
    static let password = "demo-pass-123"  // pragma: allowlist secret
}

/// 假后端保存的最小会话行（字段与 `AgentSession` 的 snake_case 契约一一对应）。
struct MacUIStubSession: Equatable, Sendable {
    var sessionId: String
    var title: String
    var origin: String
    var status: String
    var llmModel: String
    var agentKind: String
    var createdAt: String
    var updatedAt: String
}

/// 已录到的 `POST /agent/sessions/{sid}/messages` 请求。
struct MacUIStubSentMessage: Equatable, Sendable {
    let sessionId: String
    let message: String
    let idempotencyKey: String
}

/// 本地假 Web 页上报的注入态（`/__stub/web-token`）。
struct MacUIStubWebTokenReport: Equatable, Sendable {
    let phase: String
    let access: String
    let refresh: String
    let apiBaseURL: String
}

/// 本地假 Web 页经原生单飞刷新桥拿到的一组回执（`/__stub/refresh-result`）。
struct MacUIStubRefreshReport: Equatable, Sendable {
    let statuses: [Int]
    let bodies: [String]
}

/// 从 socket 字节解析出的最小 HTTP 请求。
struct MacUIStubRequest: Sendable {
    let method: String
    let path: String
    let query: [String: String]
    let headers: [String: String]
    let body: Data
}

enum MacUIStubError: Error, Equatable, Sendable {
    case listenerFailed(String)
}

/// 所有测试夹具只用虚构名称/虚构法条，避免任何真实案号、姓名或凭据。
enum MacUIStubFixtures {
    static let historyUserText = "历史提问：请核对示例合同条款。"
    static let historyAssistantText = "历史回答：已按示例合同逐项核对，请查看引用来源。"
    static let historyCitationName = "示例法典 第一条"
    static let historyCitationText = "示例条款文本，仅用于本地界面验证。"
    static let streamReplyText = "已收到，这是一条确定的示例回复。"

    static let initialSessions: [MacUIStubSession] = [
        MacUIStubSession(
            sessionId: "s-stub-1",
            title: "虚构会话甲",
            origin: "chat",
            status: "active",
            llmModel: "stub-model",
            agentKind: "pi",
            createdAt: "2026-12-20T09:00:00Z",
            updatedAt: "2026-12-20T10:00:00Z"
        ),
        MacUIStubSession(
            sessionId: "s-stub-2",
            title: "虚构会话乙",
            origin: "chat",
            status: "active",
            llmModel: "stub-model",
            agentKind: "pi",
            createdAt: "2026-12-19T09:00:00Z",
            updatedAt: "2026-12-19T10:00:00Z"
        ),
    ]

    static func initialHistories() -> [String: [[String: Any]]] {
        [
            "s-stub-1": [
                historyUserJSON(messageId: 101, content: historyUserText),
                historyAssistantJSON(messageId: 102, content: historyAssistantText, agentKind: "pi"),
            ],
            "s-stub-2": [
                historyUserJSON(messageId: 201, content: "第二个虚构会话的历史提问。"),
            ],
        ]
    }

    static func sessionJSON(_ session: MacUIStubSession) -> [String: Any] {
        [
            "session_id": session.sessionId,
            "title": session.title,
            "origin": session.origin,
            "status": session.status,
            "llm_model": session.llmModel,
            "agent_kind": session.agentKind,
            "created_at": session.createdAt,
            "updated_at": session.updatedAt,
        ]
    }

    static func userJSON() -> [String: Any] {
        [
            "id": 7,
            "username": MacUIStubTokens.username,
            "real_name": "演示律师",
            "is_active": true,
            "is_admin": false,
        ]
    }

    static func historyUserJSON(messageId: Int, content: String) -> [String: Any] {
        [
            "message_id": messageId,
            "role": "user",
            "content": content,
            "tool_name": "",
            "created_at": "2026-12-20T09:30:00Z",
        ]
    }

    static func historyAssistantJSON(messageId: Int, content: String, agentKind: String) -> [String: Any] {
        [
            "message_id": messageId,
            "role": "assistant",
            "content": content,
            "tool_name": "",
            "agent_kind": agentKind,
            "created_at": "2026-12-20T09:30:05Z",
            "metadata": [
                "citations": [citationJSON()],
                "finish_reason": "ok",
            ] as [String: Any],
        ]
    }

    static func citationJSON() -> [String: Any] {
        [
            "cite_no": 1,
            "kind": "statute",
            "name": historyCitationName,
            "text": historyCitationText,
        ]
    }

    /// `agent/sessions/{sid}/messages` 的 SSE 帧：meta → delta ×2 → citations → done。
    static func sseFrames(sessionId: String, agent: String, messageId: Int) -> [String] {
        let events: [[String: Any]] = [
            [
                "type": "meta",
                "run_id": "run-stub-1",
                "agent": agent,
                "session_id": sessionId,
                "agents": [agent],
            ],
            [
                "type": "delta",
                "run_id": "run-stub-1",
                "agent": agent,
                "content": "已收到，",
            ],
            [
                "type": "delta",
                "run_id": "run-stub-1",
                "agent": agent,
                "content": "这是一条确定的示例回复。",
            ],
            [
                "type": "citations",
                "run_id": "run-stub-1",
                "agent": agent,
                "citations": [citationJSON()],
            ],
            [
                "type": "done",
                "run_id": "run-stub-1",
                "agent": agent,
                "session_id": sessionId,
                "message_id": messageId,
                "finish_reason": "ok",
                "context_used_tokens": 120,
                "context_total_tokens": 8000,
            ],
        ]
        return events.enumerated().map { index, event in
            "id: \(index + 1)\ndata: \(MacUIStubBackend.jsonString(event))\n\n"
        }
    }

    static func backendOptionsJSON() -> [[String: Any]] {
        [[
            "kind": "pi",
            "label": "法穿 Agent",
            "description": "本地演示后端",
            "available": true,
            "reason": "",
            "capabilities": [
                "streaming": true,
                "tool_calls": true,
                "approval": true,
                "compaction": true,
                "manual_compaction": true,
                "steer": true,
                "concurrent_in_session": false,
                "skill_delivery": "inline",
            ] as [String: Any],
            "models": ["stub-model"],
            "default_model": "stub-model",
            "models_age_seconds": 0,
            "models_stale": false,
            "thinking_levels": ["off", "low", "high"],
        ]]
    }

    static func usageSummaryJSON() -> [String: Any] {
        [
            "runs": 0,
            "ok_runs": 0,
            "error_runs": 0,
            "cancelled_runs": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cache_hit_rate": 0.0,
            "tool_calls": 0,
            "avg_duration_ms": 0.0,
            "error_rate": 0.0,
            "month_tokens": 0,
            "budget_tokens": 0,
            "budget_warn": false,
        ]
    }

    static func statsJSON() -> [String: Any] {
        [
            "output_tokens": 12,
            "input_tokens": 8,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "context_used_tokens": 120,
            "context_total_tokens": 8000,
            "context_percent": 1.5,
        ]
    }

    /// 本地假 Web 页：documentStart 脚本写入 localStorage 后，上报注入 token，
    /// 并发发起两次 `/api/v1/token/refresh`（经原生单飞桥）并回报两次 200 回执。
    static let webPage = #"""
    <!doctype html>
    <html lang="zh-Hans">
    <head><meta charset="utf-8"><title>法穿本地演示页面</title></head>
    <body>
    <div id="root">法穿本地演示页面</div>
    <script>
    (function () {
      function accessToken() { try { return localStorage.getItem('access_token') || ''; } catch (e) { return ''; } }
      function refreshToken() { try { return localStorage.getItem('refresh_token') || ''; } catch (e) { return ''; } }
      function apiBase() { try { return localStorage.getItem('api_base_url') || ''; } catch (e) { return ''; } }
      function report(phase) {
        try {
          fetch('/__stub/web-token', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              phase: phase,
              access: accessToken(),
              refresh: refreshToken(),
              api_base_url: apiBase()
            })
          });
        } catch (e) {}
      }
      function refreshOnce() {
        return fetch('/api/v1/token/refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh: refreshToken() })
        }).then(function (res) {
          return res.text().then(function (text) { return { status: res.status, body: text }; });
        }).catch(function (error) {
          return { status: 0, body: String(error) };
        });
      }
      report('immediate');
      window.addEventListener('load', function () {
        setTimeout(function () {
          report('after-load');
          Promise.all([refreshOnce(), refreshOnce()]).then(function (results) {
            report('after-refresh');
            try {
              fetch('/__stub/refresh-result', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ results: results })
              });
            } catch (e) {}
          });
        }, 350);
      });
    })();
    </script>
    </body>
    </html>
    """#
}
