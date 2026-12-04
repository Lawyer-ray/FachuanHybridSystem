/**
 * MCP 工具面 · 只留在控制台里的 backstage 面板（演讲里「460 个工具、任何 agent 零学习
 * 成本调用」的那一眼）。**已经不是一幕了**：原第 07 幕「工具面与开源」2026-12-03 删掉，
 * 幕次导航最后一页直接是 07 开源，这里只剩主持人自己翻控制台时看。
 *
 * ## 为什么它是一页而不是一个站
 *
 * 控制台的 9 站表已经排到 254s，加第 10 站会把 4:55 的现场预算挤爆（冷启余量只剩几秒）。
 * 但「460 个工具」是全场最容易被追问、却最没有画面的一句话——光靠口述，评委记住的只是
 * 一个数字。所以它做成收尾站里的一个 `subview`：**翻到它，停在开源页之前**，一句话讲完。
 *
 * ## 数字从哪来（不许在这里编）
 *
 * - **450**：`backend/mcp_server/server.py` 里 `_t(...)` 的注册条数（`grep -cE '^[[:space:]]*_t\('` = 450），
 *   基线由门禁 `backend/tests/ci/unit/mcp_server/test_tool_registration.py` 钉死。
 *   **全量工具面 460** = 这 450 条 + UI 动作 9 条 + 插件工具（`register_plugin_tools`）1 条，
 *   与 README 第一屏同一个数（2026-12-04 复算）。两个数都要能当场讲清差在哪。
 * - 实测性能（3.4s / 71MB @ 8 并发）：`README.md:110` 与共享 MCP 压测记录。
 * - **线上核对**只认一条命令：`make mcp-verify`（MCP 真握手 + 工具面指纹），
 *   本页不重复实现计数逻辑——两份口径必然漂移。
 * - 下面的工具名全部取自 `backend/mcp_server/server.py` 的真实注册（改这里之前先去那边
 *   确认工具还在，别把已删的工具名留在演示页上）。
 */

import { Boxes, Plug, Terminal } from 'lucide-react'

import { SectionTitle } from './LateStationPanels'

/** 真实存在的工具名（按「读 → 建 → 扫 → 生成 → 识别」挑，覆盖案件/客户/材料/文书四条主线） */
const SAMPLE_TOOLS = [
  'list_cases',
  'create_full_case',
  'list_clients',
  'enterprise_prefill',
  'start_folder_scan',
  'generate_case_template',
  'submit_identity_doc_recognition',
  'list_property_clues',
]

const FACTS: { icon: typeof Boxes; label: string; value: string; note: string }[] = [
  {
    icon: Boxes,
    label: '工具总数',
    value: '450',
    note: '内置 `_t(...)` 注册 450 条（门禁测试钉死基线）+ UI 动作 9 条 + 插件 1 条 = 全量 460；线上总数以 `make mcp-verify` 为准',
  },
  {
    icon: Plug,
    label: '接入方式',
    value: '1 份常驻 · :8011',
    note: '所有 agent 共享同一个 MCP 进程，不是每人各起一份 stdio',
  },
  {
    icon: Terminal,
    label: '核对口径',
    value: 'make mcp-verify',
    note: '真握手 + 工具面指纹；需要核数字时跑这一条（要求 :8011 常驻与 :8002 服务账号）',
  },
]

export function McpSurfacePanel() {
  return (
    <div className="flex flex-col gap-3">
      <section className="rounded-[12px] border border-foreground/40 bg-card shadow-xs">
        <SectionTitle title="MCP 工具面" note="任何 AI agent 配一条连接即可调用，不需要读源码" />
        <div className="grid gap-3 p-3.5 @min-[900px]:grid-cols-3">
          {FACTS.map((f) => {
            const Icon = f.icon
            return (
              <div key={f.label} className="rounded-[10px] border border-border bg-background p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <Icon className="size-3.5" aria-hidden />
                  {f.label}
                </div>
                <div className="mt-1 font-mono text-[19px] font-semibold leading-tight text-foreground">{f.value}</div>
                <p className="mt-1 text-[10.5px] leading-[1.6] text-muted-foreground">{f.note}</p>
              </div>
            )
          })}
        </div>
      </section>

      <section className="rounded-[12px] border border-border bg-card">
        <SectionTitle title="工具长什么样" note="真实注册名（backend/mcp_server/server.py）" />
        <div className="flex flex-wrap gap-1.5 p-3.5">
          {SAMPLE_TOOLS.map((name) => (
            <code
              key={name}
              className="rounded-[6px] border border-border bg-muted px-2 py-1 font-mono text-[11px] text-foreground"
            >
              {name}
            </code>
          ))}
          <span className="self-center text-[11px] text-muted-foreground">… 其余 442 个同构注册</span>
        </div>
      </section>

      <p className="rounded-[10px] border border-border bg-card px-4 py-2.5 text-[12px] leading-relaxed text-muted-foreground">
        口径边界：450 是「`server.py` 里 `_t(...)` 的注册条数」，460 是再加 UI 动作 9 条与插件 1 条的全量；两个都不是营销数字，本页不自己数，线上核对一律走
        <code className="mx-1 rounded bg-muted px-1 font-mono text-[11px]">make mcp-verify</code>
        ——同一件事维护两份计数，迟早对不上。
      </p>
    </div>
  )
}
