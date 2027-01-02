import { useState } from 'react'
import { Loader2, ShieldCheck } from 'lucide-react'

import { fmtCNDate, partyCopyText } from '../../domain'
import { safeHttpUrl } from '@/lib/url'
import { PartyLink } from '@/features/party'
import type { WorkbenchDeal } from '../../types'
import { ConflictBadge, ConflictSidePanel } from '../ConflictPanel'
import { CopyButton } from '../CopyButton'
import { railFacts, railParties } from './detail-domain'
import { useProjectPartyConflicts } from './use-project-party-conflicts'
import { KV, RailAction, RailSection } from './ui'

/**
 * 右栏里合同层面的档案节：当事人（含项目级按需 OA 利冲复核）/ 收费 / 补充协议 / 合同要素。
 * 左列只放案件本身（程序链），合同的事全在右栏这张卡里；空节不渲染，
 * 收费例外（统计条与收款行的 ＋ 始终有意义，即使还一分钱没收）。
 * 收费节本体在 RailFees（钱与票两条线分开，见其注释）。
 */

export function RailParties({ deal }: { deal: WorkbenchDeal }) {
  const { rows, firstOther } = railParties(deal)
  const { lookups, checking, checkAll, retry } = useProjectPartyConflicts(deal.id)
  const [selectedName, setSelectedName] = useState<string | null>(null)

  if (rows.length === 0) return null

  const hasChecked = Object.keys(lookups).length > 0
  const selectedRow = selectedName ? rows.find((r) => r.name.trim() === selectedName) ?? null : null
  const selectedLookup = selectedName ? lookups[selectedName] ?? null : null

  const runConflictCheck = () => {
    void checkAll(rows.map((r) => ({ name: r.name, ours: r.ours }))).then((focusName) => {
      if (focusName) setSelectedName(focusName)
    })
  }

  return (
    <RailSection
      title={'当事人 · ' + rows.length}
      action={
        <RailAction onClick={runConflictCheck} disabled={checking}>
          <span className="inline-flex items-center gap-1">
            {checking ? (
              <Loader2 className="size-3 animate-spin" aria-hidden />
            ) : (
              <ShieldCheck className="size-3" aria-hidden />
            )}
            {checking ? '核查中…' : hasChecked ? '重查利冲' : '利冲复核'}
          </span>
        </RailAction>
      }
    >
      {rows.map((p, i) => {
        const keyName = p.name.trim()
        const lookup = lookups[keyName]
        return (
          <div
            key={p.name + '|' + p.role}
            // 我方在前，首个对方上方留白断组——分组靠留白，不加「对方当事人 · N」之类标签
            className={
              'border-b border-border-light py-[6px] last:border-b-0 ' +
              (i === firstOther && firstOther > 0 ? 'mt-3' : '')
            }
          >
            <div className="flex items-start gap-2">
              <span className="min-w-0 flex-1">
                <PartyLink id={p.clientId} name={p.name} />
                <span className={'ml-1.5 text-micro ' + (p.ours ? 'text-foreground' : 'text-muted-foreground')}>
                  {p.role || '当事人'}
                </span>
                {lookup && (
                  <span className="ml-1.5 inline-block align-middle">
                    <ConflictBadge
                      name={keyName}
                      lookup={lookup}
                      active={selectedName === keyName}
                      onToggle={() => setSelectedName((cur) => (cur === keyName ? null : keyName))}
                    />
                  </span>
                )}
              </span>
              <CopyButton title="复制该当事人信息" getText={() => partyCopyText(p)} />
            </div>
            {(p.legalRep || p.phone || p.idno || p.address) && (
              <div className="mt-px text-meta leading-[1.55] break-all text-muted-foreground tabular-nums">
                {p.legalRep && (
                  <span className="mr-2.5 whitespace-nowrap max-[680px]:block max-[680px]:whitespace-normal">
                    法定代表人 {p.legalRep}
                  </span>
                )}
                {p.phone && (
                  <span className="mr-2.5 whitespace-nowrap max-[680px]:block max-[680px]:whitespace-normal">
                    {p.phone}
                  </span>
                )}
                {p.idno && (
                  <span className="mr-2.5 whitespace-nowrap max-[680px]:block max-[680px]:whitespace-normal max-[680px]:break-all">
                    {p.idno}
                  </span>
                )}
                {p.address && <span className="max-[680px]:block">{p.address}</span>}
              </div>
            )}
          </div>
        )
      })}

      {selectedName && selectedLookup && (
        <ConflictSidePanel
          name={selectedName}
          lookup={selectedLookup}
          onRetry={selectedRow ? () => retry(selectedRow.name, selectedRow.ours) : undefined}
          onClose={() => setSelectedName(null)}
          className="mt-3 max-h-[340px]"
        />
      )}
    </RailSection>
  )
}

/**
 * 统一的「收费」节在 RailFees.tsx：费用事实 + 已收/已开票/未收统计 + 收款线 + 发票线
 * （钱与票分开，先付款后开票 / 先开票后付款两种顺序都有入口）。
 */

export function RailSupps({ deal }: { deal: WorkbenchDeal }) {
  if (deal.supps.length === 0) return null
  return (
    <RailSection title={'补充协议 · ' + deal.supps.length}>
      {deal.supps.map((s) => (
        <div key={s.id} className="border-b border-border-light py-[6px] last:border-b-0">
          <div className="text-small font-[560] text-secondary-foreground">{s.name}</div>
          <div className="mt-px text-meta text-muted-foreground tabular-nums">
            {fmtCNDate(s.created_at)}
            {s.parties.length ? ' · ' + s.parties.length + ' 方当事人' : ''}
          </div>
        </div>
      ))}
    </RailSection>
  )
}

export function RailFacts({ deal }: { deal: WorkbenchDeal }) {
  const facts = railFacts(deal)
  if (facts.length === 0 && !deal.customTerms) return null
  return (
    <RailSection title="合同要素">
      {facts.map(([k, v]) => (
        <KV
          key={k}
          k={k}
          v={v}
          kw={56}
          href={k === 'OA 编号' && deal.oaUrl ? safeHttpUrl(deal.oaUrl, '#') : undefined}
        />
      ))}
      {deal.customTerms && <KV k="收费条款" v={deal.customTerms} kw={56} muted />}
    </RailSection>
  )
}
