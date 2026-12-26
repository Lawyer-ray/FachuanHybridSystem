/**
 * 当事人库的一行：勾选框 + 姓名（`PartyLink`）+ 阵营 + 类型 + 脱敏手机号 +
 * 在办数 + 证件状态 + 更新时间 + 👁 预览。
 *
 * 证件档案本身不在这里——列表接口刻意不下发（避免 N+1），要看得点开抽屉或进 360。
 *
 * ═══ 三条入口，同一个抽屉 ═══
 * 左键点行 / 右键点行 / 行尾 👁（Enter·Space 等价 👁）都打开右侧速览抽屉
 * （`PartyPreviewSheet`）——**不离开列表**，筛选与滚动位置都留着。
 * 姓名仍是 `PartyLink`（新窗口 360），抽屉里的「打开 360 →」是同窗跳转。
 *
 * 与项目列表（`DealRow`）唯一的差别：那边左键进详情页（既有行为不动），这边左键先给
 * 抽屉——律师在当事人库里的第一诉求是「扫一眼这个人」，而不是跳走再按后退回来。
 *
 * 行容器类抽成 `PARTY_ROW_SHELL`：后续要做首屏骨架屏时，骨架行必须与真行用
 * **同一串**类（工作台的 `DEAL_ROW_SHELL` / `DealRowSkeleton` 就是这么配对的），
 * 差 1px 内边距，数据到位时整页就会跳。本页暂未上骨架，原因见 PartyListPage。
 */

import { memo } from 'react'
import { Eye } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { friendlyTime } from '@/lib/format'
import type { Tone } from '@/lib/tone'

import { CLIENT_TYPE_LABEL, DOC_STATUS, SIDE_LABEL, maskPhone } from '../domain'
import type { PartyListItem } from '../types'
import { PartyLink } from './PartyLink'

/** 行结构类：分隔线 + 悬停底色。只放结构，勾选态底色留在 PartyRow 自己身上 */
export const PARTY_ROW_SHELL =
  'border-b border-border-light transition-colors last:border-b-0 hover:bg-secondary/40'

/** `DOC_STATUS.tone` 是本域的语义档（ok/warn/mute），落到徽章色档在组件层翻译 */
const DOC_TONE: Record<'ok' | 'warn' | 'mute', Tone> = {
  ok: 'green',
  warn: 'yellow',
  mute: 'neutral',
}

export interface PartyRowProps {
  party: PartyListItem
  selected: boolean
  onToggle: (id: number) => void
  /** 打开速览抽屉（页面层负责记住 id 与开合，见 `PartyListPage`） */
  onPreview: (id: number) => void
}

/** memo：翻页/勾选一行时不必把整表 20 行全部 reconcile（回调在页面层已稳定） */
export const PartyRow = memo(function PartyRow({ party, selected, onToggle, onPreview }: PartyRowProps) {
  const doc = DOC_STATUS[party.identity_doc_status]
  /**
   * 行级动作的排除口径：行内链接 / 按钮 / 勾选框自己处理点击，别顺手开抽屉。
   *
   * `Element` 而不是 `HTMLElement`：`PartyLink` 的姓名后面跟着一个 `<svg>` 外链箭头，
   * 点在图标上时 `target` 是 `SVGElement`——用 `HTMLElement` 判断会**整条失效**，
   * 结果是「开新标签页 + 弹抽屉」同时发生（2026-12 review 实测）。
   */
  const insideControl = (target: EventTarget | null) =>
    target instanceof Element && target.closest('a,button,input,label,[data-prev]') != null

  return (
    <tr
      data-party-id={party.id}
      // 行可聚焦是有意的：键盘用户 Tab 到行上按 Enter/Space 就能开抽屉（👉 见文件头）。
      // 具名控件仍是行尾的 👁 按钮，屏幕阅读器靠它报「预览 某某」。
      tabIndex={0}
      className={PARTY_ROW_SHELL + ' group cursor-pointer focus-visible:bg-secondary/60 focus-visible:outline-none' + (selected ? ' bg-secondary/60' : '')}
      onClick={(e) => {
        if (insideControl(e.target)) return
        onPreview(party.id)
      }}
      onContextMenu={(e) => {
        // 右键落在姓名链接上：让浏览器出原生菜单（「复制链接地址」是这里唯一有用的动作）
        if (e.target instanceof Element && e.target.closest('a')) return
        // 其余位置右键 = 预览（与项目列表 DealRow 同口径），不弹原生菜单
        e.preventDefault()
        onPreview(party.id)
      }}
      onKeyDown={(e) => {
        // 键盘等价物：Enter / Space 开抽屉；行内控件自己处理按键，不重复触发行级动作
        if (e.key !== 'Enter' && e.key !== ' ') return
        if (insideControl(e.target)) return
        e.preventDefault()
        onPreview(party.id)
      }}
    >
      <td className="py-2.5 pl-4 align-middle">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggle(party.id)}
          aria-label={`选择 ${party.name}`}
          className="h-3 w-3 cursor-pointer accent-foreground pointer-coarse:h-[22px] pointer-coarse:w-[22px]"
        />
      </td>

      <td className="py-2.5 pr-3 align-middle">
        <div className="flex items-center gap-2 overflow-hidden">
          <PartyLink id={party.id} name={party.name} className="max-w-full" />
          {party.duplicate_group ? (
            <StatusBadge tone="yellow" size="xs" title={`重复分组：${party.duplicate_group}`}>
              重复候选
            </StatusBadge>
          ) : null}
        </div>
      </td>

      <td className="px-2 py-2.5 align-middle">
        {/* 阵营用中性药丸而不是语义色：全页只有「证件状态」带颜色，颜色才不贬值 */}
        <span
          className={
            'inline-flex items-center rounded-tag border px-[5px] text-micro leading-[1.6] font-[550] whitespace-nowrap ' +
            (party.is_our_client
              ? 'border-border bg-secondary text-secondary-foreground'
              : 'border-border-light bg-card text-muted-foreground')
          }
        >
          {SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}
        </span>
      </td>

      <td className="px-2 py-2.5 align-middle text-meta text-muted-foreground">
        {CLIENT_TYPE_LABEL[party.client_type]}
      </td>

      <td className="px-2 py-2.5 align-middle text-meta text-muted-foreground tabular-nums">
        {maskPhone(party.phone)}
      </td>

      <td className="px-2 py-2.5 align-middle text-meta tabular-nums">
        {party.case_count > 0 ? (
          `${party.case_count} 件`
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </td>

      <td className="px-2 py-2.5 align-middle">
        <StatusBadge tone={DOC_TONE[doc.tone]} size="xs">
          {doc.label}
        </StatusBadge>
      </td>

      <td className="py-2.5 pr-4 pl-2 align-middle">
        <div className="flex items-center justify-end gap-1.5">
          <button
            type="button"
            data-prev
            title="快速预览（右键行同效）"
            // 可访问名带编号：当事人库**把同名当成常态**（有 duplicate_group 与「重复候选」徽章），
            // 只写姓名时两行同名会导致读屏无法区分、`getByRole` 也会一次命中两个
            aria-label={`预览 ${party.name}（#${party.id}）`}
            className="tap-expand flex size-[26px] items-center justify-center rounded-card text-muted-foreground/70 opacity-40 transition-all hover:bg-foreground hover:text-background hover:opacity-100 group-hover:opacity-100"
            onClick={(e) => {
              e.stopPropagation()
              onPreview(party.id)
            }}
          >
            <Eye className="size-[13px]" />
          </button>
          <span className="text-meta text-muted-foreground tabular-nums">
            {friendlyTime(party.updated_at, { else: 'md', fallback: '—' })}
          </span>
        </div>
      </td>
    </tr>
  )
})
