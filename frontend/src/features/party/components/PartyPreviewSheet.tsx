/**
 * 当事人速览抽屉：在**不离开列表**的前提下看这个人是谁、证件齐不齐、挂着哪些项目。
 *
 * ═══ 为什么要有它（与 360 页的分工）═══
 * 当事人库列表页（`/clients`）的痛点是「只看得到一行」：想知道这个人还挂着哪些项目，只能点姓名——那是
 * **新窗口**，回来时筛选和滚动位置全丢。抽屉把 360 的**内容**搬过来（同一张档案卡、
 * 同一套关联四栏、同一层取数与改档逻辑），但**保留列表上下文**：
 * 左键点行 / 右键点行 / 行尾 👁 / 行上 Enter 都开这一个抽屉，关掉就还在原来那一页。
 *
 * 与项目列表的习惯对齐（`workbench/components/DealRow.tsx` + `DealSheet.tsx`）：
 * 右键与「👁 预览」开抽屉、姓名/详情仍通向完整页面。两个抽屉用的是同一个 `Sheet` 壳，
 * 观感不需要第二次设计。
 *
 * ═══ 为什么不并排、也不放利冲与删除 ═══
 * - 抽屉最宽 680px：360 页那种「左卡右栏并排」在这里会挤成两条缝，改成**上下堆叠**
 *   （档案卡在上、关联四栏在下），信息一样全，读起来是一条竖线。
 * - 利冲检查、删除是**决定性动作**（删除还被后端 5 类关联守卫），它们在 360 页里有
 *   二次确认、阻塞项清单与失败回路；塞进速览抽屉只会让人在「随手点开的一层浮层」里
 *   做不可逆的事。抽屉底部给一句话把人送到 360。
 *
 * ═══ 开关模型（照抄 DealSheet）═══
 * `open` 与 `partyId` 分离：关闭时父级保留最后一份 id，Radix 才能把滑出动画播完；
 * 抽屉里的编辑态在关闭时复位，免得下次打开别人时还停在编辑中。
 */

import { useCallback, useState } from 'react'
import { toast } from 'sonner'

import { clientDetail } from '@/app/paths'
import { SHEET_HEADER_ACTION_BTN, SMALL_OUTLINE_BTN } from '@/components/shared/button-styles'
import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Sheet, SheetBody, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'

import { SIDE_LABEL } from '../domain'
import { usePartyDetail } from '../hooks/use-party-detail'
import type { PartyWriteInput } from '../types'
import { PartyArchiveCard } from './PartyArchiveCard'
import { PartyRelationsTabs } from './PartyRelationsTabs'

export interface PartyPreviewSheetProps {
  /** 预览哪一位；关闭时父级保留最后一份（退出动画要靠它） */
  partyId: number | null
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 「打开 360 →」：父级给的是站内跳转；不传则退化成新窗口打开 */
  onOpenDetail?: (id: number) => void
}

export function PartyPreviewSheet({ partyId, open, onOpenChange, onOpenDetail }: PartyPreviewSheetProps) {
  // 抽屉没有路由 id（列表页的 URL 要留给筛选与页码），id 由调用方直接给；
  // `enabled: open` 让关闭后停查、但 key 不抖，滑出动画期间仍能靠缓存渲染完。
  const { party, relations, isLoading, error, refetch, update } = usePartyDetail(partyId ?? undefined, {
    // 关闭态停查（缓存与 key 都不动，退出动画期间仍能渲染完）
    enabled: open,
  })
  const [editing, setEditing] = useState(false)

  const saveParty = useCallback(
    async (patch: Partial<PartyWriteInput>) => {
      try {
        await update.mutateAsync(patch)
        setEditing(false)
        toast.success('档案已保存')
      } catch (e) {
        toast.error(errMessage(e, '保存失败'))
        // 抛回去：EditBody 靠它决定「别把编辑态关掉」
        throw e
      }
    },
    [update],
  )

  // 一次都没打开过：没有任何可渲染的人（关闭后的最后一次渲染仍带着 partyId）
  if (partyId == null) return null

  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next) setEditing(false)
        onOpenChange(next)
      }}
    >
      <SheetContent
        // 比默认 580 宽一点：关联四栏里的项目名 / 案号一行放得下，不必横向滚动
        className="max-w-[min(640px,calc(100vw-1.75rem))]"
        // 本抽屉没有副标题：显式声明，免得 Radix 因缺 Description 打开发期告警
        aria-describedby={undefined}
        // 右键点空白遮罩 = 收起抽屉（不弹浏览器原生菜单），与 DealSheet 同口径
        overlayProps={{
          onContextMenu: (e) => {
            e.preventDefault()
            onOpenChange(false)
          },
        }}
      >
        <SheetHeader>
          <div className="flow-root">
            {/* 「打开 360」右浮动进标题流：长名字首行自动绕开它（与 DealSheet 的「详情 →」同构） */}
            {onOpenDetail ? (
              <button type="button" className={SHEET_HEADER_ACTION_BTN} onClick={() => onOpenDetail(partyId)}>
                打开 360 →
              </button>
            ) : (
              <a
                href={clientDetail(partyId)}
                target="_blank"
                rel="noreferrer"
                className={SHEET_HEADER_ACTION_BTN}
              >
                打开 360 →
              </a>
            )}
            <SheetTitle>{party?.name ?? '当事人'}</SheetTitle>
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11.5px] text-muted-foreground">
            {party ? (
              <>
                <StatusBadge tone="neutral">
                  {SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}
                </StatusBadge>
                <StatusBadge tone="neutral">{party.client_type_label}</StatusBadge>
                <span className="tabular-nums">#{party.id}</span>
                <span className="tabular-nums">
                  在办 案件 {party.case_count} · 合同 {party.contract_count}
                </span>
              </>
            ) : (
              <span className="tabular-nums">#{partyId}</span>
            )}
            {!isLoading && party ? (
              <button
                type="button"
                // 边框/圆角/配色沿用 360 页那套小描边按钮，只把高度收进 11.5px 的 meta 行
                className={cn(SMALL_OUTLINE_BTN, 'ml-auto h-[23px] px-2 text-[11.5px] disabled:opacity-50')}
                disabled={update.isPending}
                onClick={() => setEditing((v) => !v)}
              >
                {editing ? '退出编辑' : '编辑'}
              </button>
            ) : null}
          </div>
        </SheetHeader>

        <SheetBody className="px-5 py-4">
          {isLoading ? (
            <LoadingBlock text="正在加载当事人…" className="py-14" />
          ) : !party || !relations ? (
            // 没拿到人就别渲染半张卡：404（已被删 / 无权限）也走这里，文案由后端给
            <ErrorBlock
              error={error}
              fallback="当事人不存在，可能已被删除"
              onRetry={() => void refetch()}
              retryText="重试"
              className="mx-auto mt-8 max-w-md px-4 py-4 text-sm"
            />
          ) : (
            <div className="flex flex-col gap-3">
              <PartyArchiveCard
                party={party}
                editing={editing}
                saving={update.isPending}
                onEditingChange={setEditing}
                onSave={saveParty}
              />
              <PartyRelationsTabs
                partyId={party.id}
                party={party}
                relations={relations}
                identityDocs={party.identity_docs}
                onRefresh={() => void refetch()}
              />
              <p className="pb-2 text-[11px] leading-[1.6] text-muted-foreground">
                利冲检查与删除是决定性动作（删除还受 5 类关联守卫约束），请在上面的「打开 360 →」里做。
              </p>
            </div>
          )}
        </SheetBody>
      </SheetContent>
    </Sheet>
  )
}
