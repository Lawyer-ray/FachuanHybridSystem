export type AgentColumnMode = "docked" | "rail" | "hidden"

export interface AgentColumnOptions {
  hasUnread: boolean
  userOpen: boolean
  typing: boolean
}

export interface AgentColumnDecision {
  mode: AgentColumnMode
  width: number
}

export const AGENT_COLUMN_MIN_DOCKED_WIDTH = 1100
export const AGENT_COLUMN_RAIL_WIDTH = 32
export const AGENT_COLUMN_HIDDEN_WIDTH = 640
export const AGENT_COLUMN_MIN_WIDTH = 336
export const AGENT_COLUMN_MAX_WIDTH = 480
export const AGENT_COLUMN_HYSTERESIS = 40

export function decideAgentColumn(containerWidth: number, opts: AgentColumnOptions): AgentColumnDecision {
  if (!Number.isFinite(containerWidth) || containerWidth <= 0) return { mode: "docked", width: 360 }
  if (containerWidth < AGENT_COLUMN_HIDDEN_WIDTH) return { mode: "hidden", width: 0 }
  const dockedWidth = Math.min(AGENT_COLUMN_MAX_WIDTH, Math.max(AGENT_COLUMN_MIN_WIDTH, Math.round(containerWidth * 0.3)))
  if (containerWidth >= AGENT_COLUMN_MIN_DOCKED_WIDTH) return { mode: "docked", width: dockedWidth }
  if (opts.userOpen && containerWidth >= 900) return { mode: "docked", width: dockedWidth }
  return { mode: "rail", width: AGENT_COLUMN_RAIL_WIDTH }
}

export function nextAgentColumnMode(current: AgentColumnMode, containerWidth: number, opts: AgentColumnOptions): AgentColumnMode {
  const d = decideAgentColumn(containerWidth, opts)
  if (opts.typing && current !== "hidden") return current
  if (current === "docked" && d.mode === "rail" && containerWidth >= AGENT_COLUMN_MIN_DOCKED_WIDTH - AGENT_COLUMN_HYSTERESIS) return "docked"
  return d.mode
}

export const AGENT_COLUMN_OPEN_STORAGE_KEY = "fc.agentColumn.open.v1"
export function loadAgentColumnOpen(): boolean { try { return localStorage.getItem(AGENT_COLUMN_OPEN_STORAGE_KEY) === "1" } catch { return false } }
export function saveAgentColumnOpen(open: boolean): void { try { localStorage.setItem(AGENT_COLUMN_OPEN_STORAGE_KEY, open ? "1" : "0") } catch { /* ignore */ } }
