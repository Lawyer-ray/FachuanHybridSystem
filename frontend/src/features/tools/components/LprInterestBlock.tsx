/**
 * 小工具页 · LPR 利息计算器块。
 *
 * 复用后端已上线的接口（`/api/v1/lpr/rates/latest`、`/api/v1/lpr/calculate`，后端无需改动）：
 * - 头部展示最新一期 LPR（一年期 / 五年期 / 生效日），查询失败不阻塞计算；
 * - 智能粘贴区：`parseInterestClaimText` 识别诉状利息请求，自动填表并提示缺失项；
 * - 表单：本金 / 起止日期 / 利率模式（LPR · 自定义 · 迟延履行）/ 计息基准 / 日期计算方式；
 * - 结果：总利息大数字 + 计息天数 / 本金 + 分段明细表 + 复制结果。
 *
 * `rate_mode: 'lpr'` 时后端可能触发 LPR 自动同步（最长 120s），calculate 请求超时 130s，
 * loading 中提示「正在检查并同步 LPR 数据…」。
 */

import { useState, type ReactNode } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Calculator, Copy } from 'lucide-react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'
import {
  calculateInterest,
  getLatestLprRate,
  type InterestCalculateRequest,
  type InterestCalculateResponse,
  type CalculationPeriod,
} from '../api/lpr'
import { parseInterestClaimText, type ParseInterestClaimResult } from '../lpr/lpr-parse'
import { BTN_PRIMARY, FIELD, PANEL } from '../ui'

type RateModeUi = 'lpr' | 'custom' | 'delay'
type RateType = '1y' | '5y'
type CustomUnit = 'percent' | 'permille' | 'permyriad'
type YearDays = '360' | '365' | '0'
type DateInclusion = 'both' | 'start_only' | 'end_only' | 'neither'

interface CalcForm {
  principal: string
  start_date: string
  end_date: string
  rateMode: RateModeUi
  rateType: RateType
  multiplier: string
  customUnit: CustomUnit
  customValue: string
  yearDays: YearDays
  dateInclusion: DateInclusion
}

const EMPTY_FORM: CalcForm = {
  principal: '',
  start_date: '',
  end_date: '',
  rateMode: 'lpr',
  rateType: '1y',
  multiplier: '1',
  customUnit: 'percent',
  customValue: '',
  yearDays: '360',
  dateInclusion: 'both',
}

const DELAY_RATE_PERMYRIAD = 1.75
const UNIT_SUFFIX: Record<CustomUnit, string> = { percent: '%/年', permille: '‰/天', permyriad: '‱/天' }
const RATE_MODES: Array<[RateModeUi, string]> = [['lpr', 'LPR'], ['custom', '自定义'], ['delay', '迟延履行']]
const CUSTOM_UNITS: Array<[CustomUnit, string]> = [
  ['percent', '年利率 %'],
  ['permille', '每天千分之 ‰'],
  ['permyriad', '每天万分之 ‱'],
]
const INCLUSIONS: Array<[DateInclusion, string]> = [
  ['both', '起止日期均计算在内'],
  ['start_only', '只计起始日'],
  ['end_only', '只计截止日'],
  ['neither', '起止均不计'],
]

function formatMoney(v: string | number | null | undefined): string {
  const n = Number(v ?? 0)
  if (!Number.isFinite(n)) return '0.00'
  return n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

/** 表单 → 请求体；必填缺失或数值非法返回 null（主按钮禁用） */
function buildPayload(form: CalcForm): { payload: InterestCalculateRequest; mode: RateModeUi } | null {
  const principal = form.principal.replace(/[,，\s]/g, '')
  const principalNum = Number(principal)
  if (!form.start_date || !form.end_date || !principal || !Number.isFinite(principalNum) || principalNum <= 0) {
    return null
  }
  let rate_mode: 'lpr' | 'custom' = 'lpr'
  let multiplier = 1
  let custom_rate_unit: CustomUnit = 'percent'
  let custom_rate_value: number | null = null
  if (form.rateMode === 'lpr') {
    const m = Number(form.multiplier)
    multiplier = Number.isFinite(m) && m > 0 ? m : 1
  } else if (form.rateMode === 'custom') {
    const cv = Number(form.customValue)
    if (!form.customValue.trim() || !Number.isFinite(cv)) return null
    rate_mode = 'custom'
    custom_rate_unit = form.customUnit
    custom_rate_value = cv
  } else {
    // 迟延履行：admin 同款口径 —— 万分之 1.75/天
    rate_mode = 'custom'
    custom_rate_unit = 'permyriad'
    custom_rate_value = DELAY_RATE_PERMYRIAD
  }
  return {
    mode: form.rateMode,
    payload: {
      start_date: form.start_date,
      end_date: form.end_date,
      principal,
      rate_mode,
      rate_type: form.rateType,
      multiplier,
      custom_rate_unit,
      custom_rate_value,
      year_days: Number(form.yearDays),
      date_inclusion: form.dateInclusion,
    },
  }
}

function formFromParse(r: ParseInterestClaimResult): CalcForm {
  const mode: RateModeUi = r.rate_mode === 'custom' ? 'custom' : r.rate_mode === 'delay' ? 'delay' : 'lpr'
  return {
    ...EMPTY_FORM,
    principal: r.principal ?? '',
    start_date: r.start_date ?? '',
    end_date: r.end_date ?? '',
    rateMode: mode,
    rateType: r.rate_type === '5y' ? '5y' : '1y',
    multiplier: r.multiplier != null ? String(r.multiplier) : '1',
    customUnit: r.custom_rate_unit ?? 'percent',
    customValue: r.custom_rate_value != null ? String(r.custom_rate_value) : '',
    yearDays: r.year_days === 365 ? '365' : '360',
  }
}

function describeParse(r: ParseInterestClaimResult): string {
  const principal = r.principal ? `¥${formatMoney(r.principal)}` : '未识别'
  const dates = `${r.start_date ?? '?'} → ${r.end_date ?? '?'}`
  let rate = '未识别利率'
  if (r.rate_mode === 'delay') rate = `迟延履行 ${DELAY_RATE_PERMYRIAD}‱/天`
  else if (r.rate_mode === 'lpr') rate = `${r.rate_type === '5y' ? '五年期以上' : '一年期'} LPR ×${r.multiplier ?? 1}`
  else if (r.rate_mode === 'custom' && r.custom_rate_value != null) {
    const unit = r.custom_rate_unit ?? 'percent'
    rate = unit === 'percent' ? `年利率 ${r.custom_rate_value}%` : `${r.custom_rate_value}${UNIT_SUFFIX[unit]}`
  }
  return `已识别：本金 ${principal} · ${dates} · ${rate}`
}

function periodRateText(period: CalculationPeriod, mode: RateModeUi, fallbackUnit: CustomUnit): string {
  const num = Number(period.rate)
  const value = Number.isFinite(num) ? num.toFixed(2) : String(period.rate)
  if (mode === 'lpr') return `${value}%/年`
  const unit = (period.rate_unit as CustomUnit | null | undefined) ?? fallbackUnit
  return `${value}${UNIT_SUFFIX[unit] ?? '%/年'}`
}

/** 表单控件外壳：标签 + 控件（紧凑 grid 一格） */
function FieldBox({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-meta text-muted-foreground">{label}</span>
      {children}
    </label>
  )
}


function SelectField<T extends string>({ label, ariaLabel, value, onChange, options }: {
  label: string
  ariaLabel: string
  value: T
  onChange: (v: T) => void
  options: Array<[T, string]>
}) {
  return (
    <FieldBox label={label}>
      <select aria-label={ariaLabel} value={value} onChange={(e) => onChange(e.target.value as T)} className={FIELD}>
        {options.map(([v, text]) => (
          <option key={v} value={v}>{text}</option>
        ))}
      </select>
    </FieldBox>
  )
}

export function LprInterestBlock() {
  const [form, setForm] = useState<CalcForm>(EMPTY_FORM)
  const [smartText, setSmartText] = useState('')
  const [summary, setSummary] = useState('')
  const [warnings, setWarnings] = useState<string[]>([])
  const [calcMode, setCalcMode] = useState<RateModeUi>('lpr')
  const [calcUnit, setCalcUnit] = useState<CustomUnit>('percent')
  const [result, setResult] = useState<InterestCalculateResponse | null>(null)
  const [error, setError] = useState('')

  const rateQuery = useQuery({ queryKey: ['lpr-latest'], queryFn: getLatestLprRate, staleTime: 60_000 })

  const calcMutation = useMutation({
    mutationFn: (payload: InterestCalculateRequest) => calculateInterest(payload),
    onSuccess: (res) => {
      setResult(res)
      setError(res.success ? '' : res.message || '计算失败，请稍后重试')
    },
    onError: (e) => {
      setResult(null)
      setError(errMessage(e, '计算失败，请稍后重试'))
    },
  })

  const set = <K extends keyof CalcForm>(key: K, value: CalcForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }))

  const startCalc = (built: { payload: InterestCalculateRequest; mode: RateModeUi }, unit: CustomUnit) => {
    setError('')
    setCalcMode(built.mode)
    setCalcUnit(unit)
    calcMutation.mutate(built.payload)
  }

  const handleCalculate = () => {
    const built = buildPayload(form)
    if (!built || calcMutation.isPending) return
    startCalc(built, form.customUnit)
  }

  const handleSmartPaste = () => {
    const parsed = parseInterestClaimText(smartText)
    const next = formFromParse(parsed)
    setForm(next)
    setSummary(describeParse(parsed))
    setWarnings(parsed.warnings)
    setError('')
    const complete =
      parsed.start_date !== null &&
      parsed.end_date !== null &&
      parsed.principal !== null &&
      parsed.matched.rate &&
      parsed.rate_mode !== null
    if (!complete) return
    const built = buildPayload(next)
    if (built) startCalc(built, next.customUnit)
  }

  const copyResult = () => {
    if (!result?.success) return
    const text = `LPR利息计算结果\n总利息: ¥${formatMoney(result.total_interest)}\n计息天数: ${result.total_days ?? 0}天\n本金: ¥${formatMoney(result.total_principal)}`
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(text).then(
        () => toast.success('已复制计算结果'),
        () => toast.error('复制失败，请手动复制'),
      )
    } else {
      toast.error('复制失败，请手动复制')
    }
  }

  const rate = rateQuery.data
  const pending = calcMutation.isPending
  const canCalculate = buildPayload(form) !== null && !pending
  const periods = result?.periods ?? []
  const rateText = rate
    ? `一年期 ${rate.rate_1y}% · 五年期 ${rate.rate_5y}% · 生效日 ${rate.effective_date}`
    : rateQuery.isError
      ? '当前 LPR 利率暂不可用'
      : '正在读取当前 LPR…'

  return (
    <section className={`${PANEL} overflow-hidden`} aria-label="LPR 利息计算器">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-4 pt-[15px] pb-1">
        <Calculator className="size-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-body font-semibold">LPR 利息计算器</b>
        <span className="text-meta text-muted-foreground">智能粘贴 · 分段计息</span>
        <span className="ml-auto text-meta text-muted-foreground tabular-nums">{rateText}</span>
      </div>

      <div className="flex flex-col gap-3 px-4 pt-2 pb-4">
        {/* 智能粘贴识别 */}
        <div className="flex flex-col gap-2 rounded-card border border-border bg-secondary/30 p-3">
          <textarea
            aria-label="智能粘贴文本"
            rows={3}
            value={smartText}
            onChange={(e) => setSmartText(e.target.value)}
            placeholder="粘贴诉状里的利息请求，例如：以100,000.00元为基数，自2025年1月1日起至2025年12月31日止，按一年期LPR的1.5倍计算"
            className={`${FIELD} resize-y`}
          />
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className={BTN_PRIMARY} onClick={handleSmartPaste} disabled={pending}>
              识别并填入
            </button>
            {summary ? <span className="text-meta text-secondary-foreground">{summary}</span> : null}
          </div>
          {warnings.length > 0 ? (
            <ul className="flex flex-col gap-0.5 text-meta text-status-yellow-fg">
              {warnings.map((w, i) => <li key={i}>· {w}</li>)}
            </ul>
          ) : null}
        </div>

        {/* 表单 */}
        <div className="grid grid-cols-2 gap-x-3 gap-y-2 @min-[720px]:grid-cols-4">
          <FieldBox label="本金（元）">
            <input type="text" inputMode="decimal" aria-label="本金" value={form.principal} onChange={(e) => set('principal', e.target.value)} placeholder="100000.00" className={`${FIELD} tabular-nums`} />
          </FieldBox>
          <FieldBox label="开始日期">
            <input type="date" aria-label="开始日期" value={form.start_date} onChange={(e) => set('start_date', e.target.value)} className={FIELD} />
          </FieldBox>
          <FieldBox label="结束日期">
            <input type="date" aria-label="结束日期" value={form.end_date} onChange={(e) => set('end_date', e.target.value)} className={FIELD} />
          </FieldBox>
          <SelectField label="利率模式" ariaLabel="利率模式" value={form.rateMode} onChange={(v) => set('rateMode', v)} options={RATE_MODES} />

          {form.rateMode === 'lpr' ? (
            <>
              <SelectField label="利率类型" ariaLabel="利率类型" value={form.rateType} onChange={(v) => set('rateType', v)} options={[['1y', '一年期 LPR'], ['5y', '五年期以上 LPR']]} />
              <FieldBox label="倍数">
                <input type="number" step="0.1" min="0" aria-label="利率倍数" value={form.multiplier} onChange={(e) => set('multiplier', e.target.value)} className={`${FIELD} tabular-nums`} />
              </FieldBox>
            </>
          ) : null}

          {form.rateMode === 'custom' ? (
            <>
              <SelectField label="单位" ariaLabel="自定义利率单位" value={form.customUnit} onChange={(v) => set('customUnit', v)} options={CUSTOM_UNITS} />
              <FieldBox label="数值">
                <input type="number" step="0.01" aria-label="自定义利率数值" value={form.customValue} onChange={(e) => set('customValue', e.target.value)} className={`${FIELD} tabular-nums`} />
              </FieldBox>
            </>
          ) : null}

          {form.rateMode === 'delay' ? (
            <FieldBox label="迟延履行利率">
              <input type="text" disabled aria-label="迟延履行利率" value={`${DELAY_RATE_PERMYRIAD}‱/天（固定）`} className={`${FIELD} opacity-70`} />
            </FieldBox>
          ) : null}

          <SelectField label="计息基准" ariaLabel="计息基准" value={form.yearDays} onChange={(v) => set('yearDays', v)} options={[['360', '360 天/年'], ['365', '365 天/年'], ['0', '实际天数']]} />
          <SelectField label="日期计算方式" ariaLabel="日期计算方式" value={form.dateInclusion} onChange={(v) => set('dateInclusion', v)} options={INCLUSIONS} />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={BTN_PRIMARY} onClick={handleCalculate} disabled={!canCalculate}>
            {pending ? '计算中…' : '计算利息'}
          </button>
          {pending ? <span className="text-meta text-muted-foreground">正在检查并同步 LPR 数据…</span> : null}
          {!canCalculate && !pending ? (
            <span className="text-meta text-muted-foreground">请填写本金与起止日期（自定义利率需填数值）</span>
          ) : null}
        </div>

        {error ? (
          <p role="alert" className="rounded-card border border-status-red/40 bg-status-red-bg px-3 py-2 text-small text-status-red-fg">
            {error}
          </p>
        ) : null}

        {result?.success ? (
          <div className="flex flex-col gap-3">
            <section className="rounded-card border border-border bg-secondary/30 px-3 py-2.5">
              <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
                <div>
                  <div className="text-meta text-muted-foreground">总利息</div>
                  <div className="text-display leading-[1.2] font-bold tabular-nums">¥{formatMoney(result.total_interest)}</div>
                </div>
                <div>
                  <div className="text-meta text-muted-foreground">计息天数</div>
                  <div className="text-title font-semibold tabular-nums">{result.total_days ?? 0} 天</div>
                </div>
                <div>
                  <div className="text-meta text-muted-foreground">加权平均本金</div>
                  <div className="text-title font-semibold tabular-nums">¥{formatMoney(result.total_principal)}</div>
                </div>
                <button type="button" className={`${BTN_PRIMARY} ml-auto`} onClick={copyResult}>
                  <Copy className="size-3" aria-hidden />
                  复制结果
                </button>
              </div>
              {result.sync_info ? <p className="mt-2 text-meta text-muted-foreground">{result.sync_info}</p> : null}
            </section>

            {periods.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-meta">
                  <thead>
                    <tr className="border-b border-border text-left text-muted-foreground">
                      <th className="px-2 py-1.5 font-medium">起止日期</th>
                      <th className="px-2 py-1.5 text-right font-medium">本金</th>
                      <th className="px-2 py-1.5 font-medium">利率</th>
                      <th className="px-2 py-1.5 text-right font-medium">天数</th>
                      <th className="px-2 py-1.5 text-right font-medium">利息</th>
                    </tr>
                  </thead>
                  <tbody>
                    {periods.map((p, i) => (
                      <tr key={`${p.start_date}-${p.end_date}-${i}`} className="border-b border-border-light last:border-0">
                        <td className="px-2 py-1.5 whitespace-nowrap tabular-nums">{p.start_date} ~ {p.end_date}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">¥{formatMoney(p.principal)}</td>
                        <td className="px-2 py-1.5 whitespace-nowrap tabular-nums">{periodRateText(p, calcMode, calcUnit)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{p.days}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">¥{formatMoney(p.interest)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  )
}
