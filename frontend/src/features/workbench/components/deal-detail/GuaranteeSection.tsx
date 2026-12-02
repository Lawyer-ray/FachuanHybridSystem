import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { FileSearch, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'

import {
  bindGuaranteeQuote,
  ensureGuaranteeQuote,
  getGuaranteeInfo,
  getGuaranteeSession,
  retryGuaranteeQuote,
  startGuarantee,
} from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { ActionRow } from './ActionRow'
import { maxApplyAmountYi, quoteRange, quoteSummary } from './guarantee-quote'
import { statusLabel, type ActionRunner, type ActionStatusOf, type ActionStarted } from './use-action-session'

/**
 * 本案级的两行：**财产保全询价**（上）与**申请担保**（下）。
 *
 * ═══ 为什么是两行、不是一行，也不是一个弹窗 ═══
 * 「先询价 → 在报价里选一家 → 拿这一家去申请担保」是一条**连续**的链，而且整条都属于
 * **这一个案件**：换审级要重新立、重新担保，保全金额也是案件字段。所以它既不该躲进弹窗
 * （一条线被切成两屏），也不该合成一个按钮（选完公司就没有回看报价的地方）。
 * 两行上下挨着、报价表直接摊在询价行下面，才是最短的路径。
 *
 * ═══ 与后台 admin「一张网申请担保」的关系（同一个后端契约）═══
 * | 动作 | 端点 |
 * | --- | --- |
 * | 读就绪信息 + 本案已绑定的报价 | `GET court-guarantee/case-info/{id}` |
 * | 发起询价（同金额自动复用） | `POST quote/ensure` |
 * | 绑定同金额历史询价 | `POST quote/{qid}/bind` |
 * | 重试失败 / 部分成功 | `POST quote/{qid}/retry` |
 * | 真的提交 | `POST execute` |
 * 唯一没搬的是「删除询价 / 解绑」——纠错动作留在 admin 更安全（误点代价比省一次跳转高）。
 *
 * ═══ 状态归谁 ═══
 * 选定的保险公司 / 咨询员编号 / 被申请人都归这里（两行共用一套选择）；
 * 提交后的**会话**仍归抽屉的 `run` 槽位（同一时间只跑一件），所以回执贴在担保行里。
 */
const QUOTE_POLL_MS = 3000

type Busy = 'quote' | 'bind' | 'retry' | null

function quoteInFlight(status: string | undefined): boolean {
  return status === 'pending' || status === 'running'
}

export function GuaranteeSection({
  caseId,
  run,
  statusOf,
}: {
  caseId: number
  run: ActionRunner
  statusOf: ActionStatusOf
}) {
  const q = useQuery({
    queryKey: workbenchKeys.guaranteeInfo(caseId),
    queryFn: () => getGuaranteeInfo(caseId),
    staleTime: 30_000,
    /** 询价是异步任务：报价会一条条回来，只有「有没有人在看这一屏」时才值得每 3 秒问一次 */
    refetchInterval: (query) => (quoteInFlight(query.state.data?.quote_context?.status) ? QUOTE_POLL_MS : false),
  })
  const info = q.data
  const quote = info?.quote_context ?? null
  const reusable = info?.reusable_quotes ?? []
  const respondents = info?.respondent_options ?? []
  const companies = info?.insurance_company_options ?? []

  /** 三个选择都用「本地 override + 回落到后端默认」，省掉一堆 useEffect 同步 */
  const [companyOverride, setCompanyOverride] = useState<string | null>(null)
  const [codeOverride, setCodeOverride] = useState<string | null>(null)
  const [idsOverride, setIdsOverride] = useState<number[] | null>(null)
  const [pickedQuoteId, setPickedQuoteId] = useState('')
  const [busy, setBusy] = useState<Busy>(null)
  const [error, setError] = useState<string | null>(null)

  const company = companyOverride ?? info?.insurance_company_name ?? ''
  const code = codeOverride ?? info?.consultant_code ?? ''
  /** 多于一个被申请人时才需要显式传；默认全选（后端 `None` 就是全选） */
  const respondentIds = idsOverride ?? respondents.map((r) => r.party_id)
  const multiRespondent = respondents.length > 1

  const toggleRespondent = (id: number) =>
    setIdsOverride(respondentIds.includes(id) ? respondentIds.filter((x) => x !== id) : [...respondentIds, id])

  const guaranteeRunning = statusOf('guarantee')?.running === true
  /** 阻断原因：与后端 `canStartQuote` / `canExecute` 同一口径，点之前就说清 */
  const cannotQuote = !info?.preserve_amount
    ? '先在案件里维护保全金额（preservation_amount）'
    : !info?.has_court_credential
      ? '缺这个法院的一张网账号：先去后台「账号凭证」配一条'
      : null
  const cannotExecute = !info?.court_name
    ? '未设管辖法院：先在案件的「主管机关」里填受理法院'
    : !info?.has_court_credential
      ? '缺这个法院的一张网账号：先去后台「账号凭证」配一条'
      : !info?.our_party_is_plaintiff_side
        ? '我方当事人不是申请方，系统禁止发起担保申请'
        : !info?.preserve_amount
          ? '先在案件里维护保全金额（preservation_amount）'
          : multiRespondent && respondentIds.length === 0
            ? '至少选择一个被申请人'
            : null

  /** 两行挨着时同一句原因只说一次（保全金额缺失两行都挡住，重复两遍就成了噪音） */
  const submitWarn = cannotExecute && cannotExecute !== cannotQuote ? cannotExecute : null

  /** 询价三件（发起 / 绑定 / 重试）回包同形：成功就重拉，失败把后端原话上屏 */
  const runQuoteOp = async (key: Exclude<Busy, null>, fn: () => Promise<{ success: boolean; message: string }>) => {
    setBusy(key)
    setError(null)
    try {
      const r = await fn()
      if (!r.success) setError(r.message || '询价失败')
      else toast.success(r.message || '已发起询价', { duration: 5000 })
      await q.refetch()
    } catch (e) {
      setError(errMessage(e, '询价失败'))
    } finally {
      setBusy(null)
    }
  }

  const submit = () =>
    void run(
      'guarantee',
      () =>
        startGuarantee({
          caseId,
          insuranceCompanyName: company,
          consultantCode: code.trim(),
          selectedRespondentIds: multiRespondent ? respondentIds : null,
        }).then((r): ActionStarted => ({ sessionId: r.session_id, text: [statusLabel(r.status), r.message].filter(Boolean).join(' · ') })),
      getGuaranteeSession,
      '担保提交失败：缺一张网账号、未维护保全金额，或被申请人为空',
    )

  return (
    <>
      {/* ① 询价：报价表直接摊在行下面，选公司只需要一次点击 */}
      <ActionRow
        icon={<FileSearch className="size-[14px]" />}
        title="财产保全询价"
        meta={
          q.isPending
            ? '读取中…'
            : q.isError
              ? '询价信息读取失败'
              : [quoteSummary(quote), quote?.recommended_company ? null : error].filter(Boolean).join(' · ')
        }
        warn={quote?.error_message || (busy == null ? error : null) || cannotQuote || undefined}
        action={quote?.can_retry ? '重试询价' : busy === 'quote' ? '询价中…' : '发起询价'}
        actionTitle={cannotQuote ?? '让各家保险公司报价（异步，几十秒到几分钟）；同金额已有询价会自动复用'}
        disabled={busy != null || cannotQuote != null}
        onAction={() =>
          void runQuoteOp(
            quote?.can_retry ? 'retry' : 'quote',
            () => (quote?.can_retry ? retryGuaranteeQuote(caseId, quote.quote_id) : ensureGuaranteeQuote(caseId)),
          )
        }
        extras={
          quote || reusable.length > 0 ? (
            <div className="space-y-2">
              {quote && quote.items.length > 0 && (
                <ul className="overflow-hidden rounded-[8px] border border-border-light">
                  {quote.items.map((item) => {
                    const picked = item.company_name === company
                    return (
                      <li
                        key={item.id}
                        className={cn(
                          'flex items-center gap-2 px-2.5 py-1.5',
                          picked && 'bg-secondary/50',
                        )}
                      >
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[11.5px] leading-[1.5] font-[560]">
                            {item.company_name}
                            {item.is_recommended && <span className="ml-1 text-[10px]" title="最低报价">🏆</span>}
                          </span>
                          <span className="block text-[10.5px] leading-[1.4] text-muted-foreground tabular-nums">
                            {quoteRange(item.min_amount, item.max_amount)} · 最高 {maxApplyAmountYi(item.max_apply_amount)}
                          </span>
                        </span>
                        <button
                          type="button"
                          disabled={picked || guaranteeRunning}
                          onClick={() => setCompanyOverride(item.company_name)}
                          className={cn(
                            'flex-none rounded-[6px] border px-2 py-[2px] text-[10.5px] transition-colors',
                            picked
                              ? 'border-foreground/20 bg-foreground/[0.06] text-muted-foreground'
                              : 'border-border bg-card hover:bg-secondary/60',
                          )}
                        >
                          {picked ? '已选用' : '选用'}
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
              {reusable.length > 0 && (
                <div className="flex items-center gap-1.5">
                  <select
                    className="h-[28px] min-w-0 flex-1 rounded-[7px] border border-border bg-card px-1.5 text-[11px]"
                    value={pickedQuoteId}
                    disabled={busy != null || cannotQuote != null}
                    onChange={(e) => setPickedQuoteId(e.target.value)}
                    aria-label="同保全金额历史询价记录"
                  >
                    <option value="">复用同保全金额的历史询价…</option>
                    {reusable.map((r) => (
                      <option key={r.quote_id} value={String(r.quote_id)}>
                        {`${r.created_at_display || '-'} · 已获取报价 ${r.success_count}/${r.total_companies}${r.is_bound ? '（已绑定）' : ''}`}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    disabled={busy != null || !pickedQuoteId}
                    onClick={() => void runQuoteOp('bind', () => bindGuaranteeQuote(caseId, Number(pickedQuoteId)))}
                    className="flex-none rounded-[6px] border border-border bg-card px-2 py-[3px] text-[10.5px] transition-colors hover:bg-secondary/60 disabled:opacity-55"
                  >
                    {busy === 'bind' ? '绑定中…' : '绑定'}
                  </button>
                </div>
              )}
            </div>
          ) : undefined
        }
      />

      {/* ② 担保：用上面选定的那家公司；保险公司与编号摆在行内，不另开窗 */}
      <ActionRow
        icon={<ShieldCheck className="size-[14px]" />}
        title="申请担保"
        meta={
          q.isPending
            ? '读取中…'
            : info
              ? [
                  info.preserve_category,
                  info.has_case_number ? '已有案号' : '无案号',
                  info.preserve_amount ? `保全 ¥${info.preserve_amount}` : '未维护保全金额',
                  company,
                ]
                  .filter(Boolean)
                  .join(' · ')
              : '担保信息读取失败'
        }
        warn={submitWarn ?? undefined}
        action={guaranteeRunning ? '提交中…' : '申请担保'}
        actionTitle="把本案的保全担保申请真的提交到法院（外部副作用）"
        disabled={cannotExecute != null || q.isError}
        run={statusOf('guarantee')}
        onAction={submit}
        extras={
          info ? (
            <div className="space-y-2">
              {multiRespondent && (
                <div className="rounded-[8px] border border-dashed border-border bg-secondary/20 px-2.5 py-1.5">
                  <p className="mb-1 text-[10.5px] font-[600] text-secondary-foreground">被申请人（默认全选）</p>
                  <div className="flex flex-wrap gap-x-3 gap-y-1">
                    {respondents.map((r) => (
                      <label key={r.party_id} className="flex cursor-pointer items-center gap-1 text-[11px]">
                        <input
                          type="checkbox"
                          className="size-3"
                          checked={respondentIds.includes(r.party_id)}
                          disabled={guaranteeRunning}
                          onChange={() => toggleRespondent(r.party_id)}
                        />
                        <span>
                          {r.name}
                          {r.legal_status_display ? `（${r.legal_status_display}）` : ''}
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              )}
              <div className="flex items-center gap-1.5">
                <select
                  className="h-[28px] min-w-0 flex-1 rounded-[7px] border border-border bg-card px-1.5 text-[11px]"
                  value={company}
                  disabled={guaranteeRunning}
                  onChange={(e) => setCompanyOverride(e.target.value)}
                  aria-label="保险公司"
                >
                  {companies.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                  {company && !companies.includes(company) && <option value={company}>{company}</option>}
                </select>
                <input
                  className="h-[28px] w-[112px] flex-none rounded-[7px] border border-border bg-card px-1.5 text-[11px]"
                  value={code}
                  disabled={guaranteeRunning}
                  placeholder="咨询员编号"
                  onChange={(e) => setCodeOverride(e.target.value)}
                  aria-label="咨询员编号"
                />
              </div>
            </div>
          ) : undefined
        }
      />
    </>
  )
}
