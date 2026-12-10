/**
 * 待办清单的「已处理」标记：键的拼法与增删规则（L7）。
 *
 * ## 为什么这份记录记的是律师的判断，而不是机器事实
 *
 * `page_quality` 说「这次识别结果里这页缺了姓名 / 身份证号」——那是机器事实，
 * 重跑识别就会变。清单每条右侧的「已处理」开关记录的是**律师的判断**
 * （“这页我看过了、字段已经补好了”），它不因后端重算而失效，所以写进
 * `DraftState.reviewChecked`、随草稿持久化，与 quality 数据分开存。
 *
 * 也正因如此，键只由「种类 + 源 + 页号」决定，**不含缺的字段列表**：
 * 重跑识别后同一页可能从「缺 3 个字段」变成「缺 1 个」，律师勾过的
 * 「已处理」必须还挂在这一页上，而不是漂到别的条目或凭空消失。
 *
 * ## 键的形态：`<种类>:<源>:<页号>`
 *
 * 页号在多份 PDF 之间会重复（每份都从 1 开始），所以必须带源 `mi`。
 * 种类用全名而不是短码：这些键会进草稿 JSON，排查「这页为什么显示已处理」
 * 时要能一眼读懂。与 `review-ids.ts` 的 `reviewItemId`（条目级键，带内容签名）
 * 共用同一个 `reviewChecked` 数组，但前缀不同、不会互撞。
 */

/**
 * 一条待办的页级键，如 `doc_missing:0:23`（第 0 份材料的第 23 页缺字段）。
 *
 * `kind` 取值对应当前已知的三张清单：证件页待补录、取字失败页、无坐标页。
 * 清单之间共用 `reviewChecked`，靠这个前缀分开，所以**改任一种类的拼法
 * 都等于让该清单已存的「已处理」全部失效**，属持久化契约。
 */
export function reviewKey(kind: 'doc_missing' | 'ocr_failed' | 'no_bbox', mi: number, page: number): string {
  return `${kind}:${mi}:${page}`
}

/**
 * 这条待办是否已被律师标记为处理过。
 *
 * 旧草稿没有 `reviewChecked`：缺记录一律视为**未处理**。反过来把
 * 「没有记录」当成「都处理过」会让整张清单看起来已经收工，那是在撒
 * 一个会让律师漏抄字段的谎。
 */
export function isReviewed(checked: readonly string[] | undefined, key: string): boolean {
  return checked?.includes(key) ?? false
}

/**
 * 勾 / 取消一条「已处理」，返回新数组。
 *
 * 返回新数组而不是就地改：草稿是不可变状态，就地改不会触发订阅者重渲染、
 * 也不会走防抖保存——律师点了勾，界面却毫无反应还丢标记。传入的数组可能是
 * store 里正被别处持有的那份，所以只读入参、绝不回写。
 *
 * 记录里若因历史数据出现重复键，取消时一次清干净，避免「勾了取消不掉」。
 */
export function toggleReviewed(checked: readonly string[] | undefined, key: string): string[] {
  const cur = checked ?? []
  return cur.includes(key) ? cur.filter((k) => k !== key) : [...cur, key]
}
