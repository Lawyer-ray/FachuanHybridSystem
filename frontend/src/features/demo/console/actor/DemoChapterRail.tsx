/**
 * 右下角的「幕次导航」：首页 / 第一幕 … 第六幕 / 07 开源，点哪去哪。
 *（原第 07 幕「工具面」已删：最后一页就是开源，编号由 `ACTS.length + 1` 自动落到 07。）
 *
 * ## 为什么要它
 *
 * 胶囊那颗 ▶ 是**按剧本自动演当前页**：点一次要等这一幕的动画跑完（20–30s）。
 * 彩排和现场问答时经常需要「直接跳到第 5 幕看看」或者「回到首页重讲」，等动画是纯浪费。
 * 这一栏只做跳转，不触发任何动画，点下去立刻到那一幕的落地页。
 *
 * ## 版式
 *
 * 竖排小条，贴在胶囊上方右侧：每行 `编号 + 四字标题`，当前所在页高亮（按路径前缀判定）。
 * 刻意做得比胶囊更淡（默认 70% 不透明度，悬停变实）——它是给主持人用的，不该抢观众视线。
 */
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'

import { cn } from '@/lib/utils'

import { fetchDemoContext } from '../demo-api'
import { DEMO_ACT_PLAY_EVENT } from '../demo-mode'
import { ACTS, HEAD_CHAPTER, OUTRO_CHAPTER } from './acts'
import type { ActRouteIds } from './types'

// 首尾两张静态页在 `acts.ts` 里（唯一真相）：这里和历史版本一样只做引用

/** 幕标题压缩成 4–6 个字，栏窄时不换行（取 `·` 前的部分） */
function shortTitle(title: string): string {
  const head = (title.split('·')[0] ?? title).split('与')[0]!.trim()
  return head.length > 5 ? head.slice(0, 5) : head
}

/**
 * @param playingNo 胶囊正在演（或刚演完）的那一幕。**优先级高于按路径判定**，理由见 `currentNo`。
 */
export function DemoChapterRail({ playingNo }: { playingNo?: number } = {}) {
  const { pathname } = useLocation()
  const [ids, setIds] = useState<ActRouteIds | null>(null)
  // 手动点过的那一幕：有几幕共用同一个落地页（比如「回传」和「续封」都在首页 `/`），
  // 光按路径匹配会永远高亮先出现的那一幕，所以点过就以点击为准。
  const [pinned, setPinned] = useState<number | null>(null)

  useEffect(() => {
    let alive = true
    void fetchDemoContext().then((ctx) => {
      if (!alive || !ctx) return
      setIds({ contractId: ctx.contract_id, packId: ctx.pack_message_id, caseId: ctx.case_id })
    })
    return () => {
      alive = false
    }
  }, [])

  const chapters = useMemo(() => {
    const base = ids ?? { contractId: 1, packId: 1, caseId: 1 }
    return [
      HEAD_CHAPTER,
      ...ACTS.map((act) => ({ no: act.no, short: shortTitle(act.title), path: act.route(base) })),
      OUTRO_CHAPTER,
    ]
  }, [ids])

  // 当前所在。判定顺序：手动点过 > **演员正在演的那一幕** > 按路径兜底。
  //
  // 为什么演员优先（2026-12-05 现场 bug）：第一幕的落地页是收件箱 `/material-prep`，
  // 但它 drag 那一拍会把材料包**点开**，于是演完时 URL 变成 `/material-prep/{packId}`
  // ——**那正好是第二幕的落地页**。只按路径判定，第一幕刚演完高亮就跳到「02 立案」，
  // 而屏幕上全还是第一幕的阅读器。路径在这里根本不是可靠信号：同一路径既可能是
  // 「演完第一幕停在这里」，也可能是「正站在第二幕上」。
  const currentNo = useMemo(() => {
    if (pinned !== null) return pinned
    if (typeof playingNo === 'number' && playingNo >= 1) return playingNo
    // 没演过任何一幕（刚打开页面 / 按了 ↻ 之后）：只能按路径判，取**最后**一个匹配
    // （「04 送达」「06 续封」共用首页 `/`，靠后者胜出）
    let hit = -1
    for (const ch of chapters) {
      const base = ch.path.split('?')[0] ?? ch.path
      if (pathname === base || pathname.startsWith(`${base}/`)) hit = ch.no
    }
    return hit
  }, [chapters, pathname, pinned, playingNo])

  // 离开被钉住那一幕的落地页后，解除钉住，恢复按路径判定
  useEffect(() => {
    if (pinned === null) return
    const target = chapters.find((ch) => ch.no === pinned)
    if (!target) return
    const base = target.path.split('?')[0] ?? target.path
    if (!(pathname === base || pathname.startsWith(`${base}/`))) setPinned(null)
  }, [chapters, pathname, pinned, playingNo])

  /**
   * 点某一幕 = **演那一幕**：先亮幕布（那一页有动效），真页面在卡背后加载，点掉卡才开始演。
   *
   * 不再自己 `navigate`：那样屏幕直接进产品页，幕布被跳过。首尾两张静态页
   * （开场 `intro.html` / 收尾 `open-source.html`）不走 React，只能整页跳——它们没有幕布，也不需要。
   */
  const go = (path: string, no: number) => {
    if (path.includes('.html')) {
      window.location.assign(path)
      return
    }
    window.dispatchEvent(new CustomEvent(DEMO_ACT_PLAY_EVENT, { detail: { no } }))
  }

  return (
    <nav
      aria-label="演示幕次导航"
      className="fixed right-3 bottom-[92px] z-[129] flex max-h-[62vh] flex-col gap-[1px] overflow-y-auto rounded-[8px] border border-border bg-card/90 p-[3px] shadow-sm opacity-70 backdrop-blur transition-opacity hover:opacity-100"
    >
      {chapters.map((ch) => {
        const active = ch.no === currentNo
        return (
          <button
            key={ch.no}
            type="button"
            onClick={() => { setPinned(ch.no); go(ch.path, ch.no) }}
            aria-current={active ? 'page' : undefined}
            title={`${ch.no === 0 ? '首页' : ch.no === chapters.length - 1 ? '开源收尾' : `第 ${ch.no} 幕`}：${ch.short}（点了先过幕布，再演这一幕）`}
            className={cn(
              'flex items-center gap-1.5 rounded-[5px] px-1.5 py-[2px] text-left text-[10.5px] leading-[1.5] transition-colors',
              active ? 'bg-foreground text-background' : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
            )}
          >
            <span className="w-[14px] flex-none font-mono text-[9.5px] tabular-nums opacity-70">
              {ch.no === 0 ? '—' : String(ch.no).padStart(2, '0')}
            </span>
            <span className="whitespace-nowrap">{ch.short}</span>
          </button>
        )
      })}
    </nav>
  )
}
