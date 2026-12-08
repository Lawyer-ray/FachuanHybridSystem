/**
 * 新建项目对话框里两段与渲染无关的小逻辑（开场焦点 + 金额字符串转数字）。
 *
 * 单独放的理由只有一个：对话框本体已经压在 400 行以上（前端红线 >350 软、>450 硬），
 * 再往里加东西就只能靠删注释腾位置——那不是省代码，是把可读性抵押出去。
 */

/**
 * 项目名已经是一整句时的开场焦点：**不交给项目名输入框**。
 *
 * 建议下拉的渲染条件是「聚焦过 + 光标前有查询词」（`ProjectNameInput` 的 `open && keyword`）。
 * 输入框里已经是一整句「甲诉乙买卖合同纠纷」时，光标落在句尾 → 所谓「查询词」就是整句 →
 * 当事人库与案由词库都命中不了 → 下拉里只剩一行「没有匹配的当事人或案由」，正好压住下面
 * 的「当事人」标题。演示预填（`/?demoAction=new-project`）走的就是这条路径，而且 React
 * StrictMode 下挂载副作用会重跑一次、第二次才夺到焦点，此时值已经填好，必然弹出来。
 *
 * 所以修的是「开场谁拿焦点」，不是事后 blur：焦点落到 DialogContent 自己身上（Radix
 * FocusScope 的容器，tabIndex=-1），焦点陷阱、Esc 关闭、Tab 进第一个输入框全部照旧。
 */
export function focusDialogRatherThanName(event: Event) {
  event.preventDefault()
  const container = event.currentTarget
  if (container instanceof HTMLElement) container.focus()
}

/** 空串 / 非数字 → null（金额允许空，但不把 NaN 写进库） */
export function toAmount(text: string): number | null {
  const trimmed = text.trim()
  if (!trimmed) return null
  const n = Number(trimmed)
  return Number.isFinite(n) ? n : null
}
