/**
 * 从「主持人当前所在的真实页面」反推演示步号。
 *
 * ## 为什么需要它
 *
 * `DemoCuebar` 原来只在按空格 / `←` `→` / 点按钮时写 `fachuan.demo.step`。主持人中途
 * 觉得某一页值得多讲两句，从顶部菜单手点了「首页 / 预处理 / 项目」，页面换了、遥控条
 * 却还停在旧步号 —— 下一次按空格会把他带到错误的一步，现场只能靠点控制台图标救。
 * 反推就是在每次路由变化时，拿当前 URL 去认领「这一步是谁」。
 *
 * ## 判据为什么不是「pathname 相等」
 *
 * 若干步共用同一个 pathname（`/`、`/projects`、`/material-prep`），区分它们的只有 query：
 * 第 2 步是 `/material-prep/{id}?demoAction=new-project`、第 12 步是 `/?demoCourtSmsId=…`；第 6 步与
 * 第 14 步都在 `/projects/{id}`，只看路径会让「回源/归档」互抢。所以 query 必须参与匹配。
 *
 * ## 边界（刻意不做的三件事）
 *
 * 1. **不解析、不改写 URL**：只读 `pathname + search`。把 `?demoFlow=preprocess` 这类
 *    演示参数从地址栏抹掉，会让刷新后的页面回不到演示态。
 * 2. **不触发跳转**：匹配成功只写步号，不 `location.assign`。反推若带跳转，主持人
 *    一进页面就被弹走，比不同步更糟。
 * 3. **匹配不上就不动步号**：`/`（首页，无参）、`/login`、任意业务深链都不认领。
 *    宁可遥控条旧一点，也不能把步号重置到第 1 步。
 */

export interface MatchableStep {
  routeTemplate?: string
}

interface ParsedTemplate {
  segments: string[]
  query: Array<[string, string]>
}

/** 模板占位符：`{contractId}` / `{packId}` / `{courtSmsId}` —— 路径段或 query 值都可能是它。 */
function isPlaceholder(value: string): boolean {
  return value.startsWith('{') && value.endsWith('}')
}

function parseTemplate(template: string): ParsedTemplate {
  const [rawPath = '', rawQuery = ''] = template.split('?', 2)
  const segments = rawPath.split('/').filter(Boolean)
  const query = rawQuery
    .split('&')
    .filter(Boolean)
    .map((pair) => {
      const [key, ...rest] = pair.split('=')
      return [key ?? '', rest.join('=')] as [string, string]
    })
  return { segments, query }
}

function parseLocation(pathname: string, search: string): ParsedTemplate {
  const segments = pathname.split('/').filter(Boolean)
  const query: Array<[string, string]> = []
  new URLSearchParams(search).forEach((value, key) => query.push([key, value]))
  return { segments, query }
}

/** 模板与当前 URL 是否同一页：路径段逐段对（占位段任意值），模板里的 query 必须命中。 */
function matchesTemplate(template: ParsedTemplate, location: ParsedTemplate): boolean {
  if (template.segments.length !== location.segments.length) return false
  for (const [i, segment] of template.segments.entries()) {
    const actual = location.segments[i] ?? ''
    if (isPlaceholder(segment)) {
      if (actual === '') return false
      continue
    }
    if (segment !== actual) return false
  }
  for (const [key, expected] of template.query) {
    const actual = location.query.find(([k]) => k === key)?.[1]
    if (actual === undefined) return false
    if (isPlaceholder(expected)) {
      if (actual === '') return false
      continue
    }
    if (expected !== actual) return false
  }
  return true
}

/**
 * 返回命中的步下标；一个都不命中返回 `null`（调用方据此保持原步号）。
 *
 * 多步命中同一 URL 时的取舍：取**与当前步号最近**的那一个，距离相同再取更靠前的。
 * 为什么不是「总是取第一个」：第 6 步（回源）与第 14 步（归档）都在 `/projects/{id}`
 * 上换 `demoSection`，如果某天模板收敛成同一串参数，取第一个会让主持人在第 14 步
 * 手点一下就说自己被拽回第 6 步。以当前步号为锚，来回切换时至少不会越跳越远。
 */
export function matchStepIndexByLocation(
  pathname: string,
  search: string,
  steps: ReadonlyArray<MatchableStep>,
  currentIndex: number,
): number | null {
  const location = parseLocation(pathname, search)
  let best: { index: number; distance: number } | null = null
  for (const [index, step] of steps.entries()) {
    const template = step.routeTemplate
    if (!template) continue
    if (!matchesTemplate(parseTemplate(template), location)) continue
    const distance = Math.abs(index - currentIndex)
    if (best === null || distance < best.distance) best = { index, distance }
  }
  return best?.index ?? null
}
