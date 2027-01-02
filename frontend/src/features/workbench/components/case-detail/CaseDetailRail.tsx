import { toast } from 'sonner'

import { EmptyBlock } from '@/components/shared/AsyncState'
import { PartyLink } from '@/features/party'
import { copyText } from '@/lib/clipboard'

import type { ReminderOut } from '../../types'
import type { Deadline } from '../deal-detail/detail-domain'
import { dueDays, dueLabel, dueTone, dueToneLabel } from '../deal-detail/detail-domain'
import { CopyText, DueGlyph, KV, RailAction, RailSection } from '../deal-detail/ui'
import type { CaseDetailLawyer, LinkedPartyGroup } from './domain'
import { caseFacts } from './domain'
import type { CaseListItem } from '../../types'

/**
 * 案件独立页右侧事实栏：期限 · 当事人（带 360 链接）· 联系人 · 办案律师 · 案件事实。
 *
 * 与项目页右栏同位但**只放本案**的事实；空节不渲染（收费与合同层面的事实留在
 * 项目页，不在这里重复一遍）。卷宗文件夹与同项目其他案件由页面另置卡片，
 * 避免本文件再次依赖 folder tree（那是另一整块查询与 mutation）。
 */
export function CaseDetailRail({
  raw,
  lawyers,
  partyGroups,
  deadlines,
  reminders,
  today,
  compact = false,
  onAddDue,
}: {
  raw: CaseListItem
  lawyers: CaseDetailLawyer[]
  partyGroups: LinkedPartyGroup[]
  deadlines: Deadline[]
  reminders: ReminderOut[]
  today: Date
  /**
   * 概览页签已渲染可编辑的「基本信息 / 当事人 / 办案律师」卡时传 true，
   * 右栏只保留「期限 / 日志提醒 / 法院联系人」，避免同屏左右重复展示同一份信息；
   * 切到日志 / 卷宗 / 证据等其他页签时传 false，右栏完整提供速查信息。
   */
  compact?: boolean
  /** 新增期限入口；孤案（无合同）不传——提醒归属二选一里没有可用合同可选 */
  onAddDue?: () => void
}) {
  const copy = (text: string) => {
    void copyText(text).then(() => toast.success('已复制'))
  }
  const facts = caseFacts(raw)
  const contactRows = raw.contacts ?? []

  // `id` 是页头「最近期限」chip 的滚动落点：本卡第一节就是期限，落到卡顶即期限节顶
  return (
    <div id="rail-deadlines" className="rounded-panel border border-border bg-card">
      <RailSection
        title="期限"
        action={onAddDue && deadlines.length > 0 ? <RailAction onClick={onAddDue}>＋ 新增</RailAction> : undefined}
      >
        {deadlines.length === 0 ? (
          <EmptyBlock
            className="justify-start px-0 py-0 text-left text-small text-muted-foreground"
            action={onAddDue ? <RailAction onClick={onAddDue}>＋ 新增期限</RailAction> : undefined}
          >
            暂无未来期限
          </EmptyBlock>
        ) : (
          deadlines.map((d) => {
            const tone = dueTone(d.due, today)
            const toneLabel = dueToneLabel(tone, dueDays(d.due, today) ?? d.daysLeft)
            const urgent = tone === 'today' || tone === 'overdue'
            return (
              <div key={d.key} className="grid grid-cols-[14px_1fr] py-1.5">
                <span className="relative">
                  <DueGlyph tone={tone} label={toneLabel} className="absolute top-[6px] left-[3px]" />
                </span>
                <span className="min-w-0 pl-[7px]">
                  <span
                    className={
                      'block text-small leading-[1.5] ' +
                      (urgent ? 'font-[640] text-status-red-fg' : 'text-secondary-foreground')
                    }
                  >
                    {d.typeLabel && (
                      <span className="mr-[5px] rounded-tag border border-border-light bg-secondary px-[5px] align-[-1px] text-micro font-[620] text-secondary-foreground">
                        {d.typeLabel}
                      </span>
                    )}
                    {d.content}
                  </span>
                  <span
                    className={
                      'mt-px block text-meta whitespace-nowrap tabular-nums max-[680px]:whitespace-normal ' +
                      (urgent
                        ? 'text-status-red-fg'
                        : tone === 'soon3'
                          ? 'text-status-yellow-fg'
                          : 'text-muted-foreground')
                    }
                  >
                    {dueLabel(d.due, today)} · {toneLabel}
                  </span>
                </span>
              </div>
            )
          })
        )}
        {reminders.some((r) => r.is_completed) && (
          <div className="mt-1 text-micro text-muted-foreground">
            已完成 {reminders.filter((r) => r.is_completed).length} 条（不在期限栏显示）
          </div>
        )}
      </RailSection>

      {!compact && partyGroups.length > 0 && (
        <RailSection title={`当事人 · ${partyGroups.reduce((n, g) => n + g.people.length, 0)}`}>
          {partyGroups.map((g) => (
            <div key={g.status} className="border-b border-border-light py-1.5 last:border-b-0">
              <div className="text-micro text-muted-foreground">{g.status}</div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5">
                {g.people.map((p) => (
                  <span key={p.name} className="inline-flex min-w-0 items-center gap-1.5">
                    <span
                      aria-hidden
                      className={
                        'size-[7px] flex-none ' +
                        (p.ours ? 'rounded-full bg-foreground' : 'rounded-tag border border-muted-foreground/55')
                      }
                    />
                    <PartyLink id={p.clientId} name={p.name} className="max-w-full break-words text-small" />
                    <span className={'text-micro ' + (p.ours ? 'text-foreground' : 'text-muted-foreground')}>
                      {p.ours ? '我方' : '对方'}
                    </span>
                  </span>
                ))}
              </div>
            </div>
          ))}
        </RailSection>
      )}

      {(raw.logs ?? []).some((l) => (l.reminders ?? []).length > 0) && (
        <RailSection title="日志提醒">
          {(raw.logs ?? []).flatMap((l) =>
            (l.reminders ?? []).map((r) => (
              <div key={'lr' + r.id} className="flex items-baseline gap-2 py-1 text-small">
                <span className="min-w-0 flex-1 break-words">{r.content}</span>
                <span className="flex-none text-meta text-muted-foreground tabular-nums">
                  {r.due_at.slice(0, 10)}
                </span>
              </div>
            )),
          )}
        </RailSection>
      )}

      {contactRows.length > 0 && (
        <RailSection title="法院联系人">
          {contactRows.map((r) => (
            <div key={(r.id ?? 0) + r.name} className="py-1">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-small">
                <span className="font-semibold">{r.name}</span>
                {r.role_display && <span className="text-meta text-muted-foreground">{r.role_display}</span>}
                {r.phone && (
                  <span className="ml-auto flex items-baseline gap-1 whitespace-nowrap text-small font-[560] text-secondary-foreground tabular-nums">
                    {r.phone}
                    <CopyText text={r.phone} onCopy={copy} />
                  </span>
                )}
              </div>
              {(r.authority_name || r.address) && (
                <div className="text-meta leading-[1.6] break-words text-muted-foreground">
                  {[r.authority_name, r.address].filter(Boolean).join(' · ')}
                </div>
              )}
              {r.note && <div className="text-meta text-muted-foreground">{r.note}</div>}
            </div>
          ))}
        </RailSection>
      )}

      {!compact && lawyers.length > 0 && (
        <RailSection title="办案律师">
          {lawyers.map((l) => (
            <div key={l.id} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-1 text-body">
              <b className="font-[640]">{l.name}</b>
              {l.phone && (
                <span className="ml-auto flex items-baseline gap-1 whitespace-nowrap text-meta text-muted-foreground tabular-nums">
                  {l.phone}
                  <CopyText text={l.phone} onCopy={copy} />
                </span>
              )}
            </div>
          ))}
        </RailSection>
      )}

      {!compact && facts.length > 0 && (
        <RailSection title="案件事实">
          <div className="grid grid-cols-1">
            {facts.map(([k, v]) => (
              <KV key={k} k={k} v={v} kw={72} />
            ))}
          </div>
        </RailSection>
      )}
    </div>
  )
}
