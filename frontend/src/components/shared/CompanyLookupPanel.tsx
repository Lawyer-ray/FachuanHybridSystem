import { useCallback, useEffect, useRef, useState } from 'react'
import { Building2, LoaderCircle } from 'lucide-react'

import { clientDetail } from '@/app/paths'
import { Button } from '@/components/ui/button'
import { errMessage } from '@/lib/errors'

import {
  ENTERPRISE_PROVIDERS,
  prefillCompany,
  searchCompanies,
  type ClientPrefill,
  type CompanyCandidate,
  type EnterpriseProvider,
} from '@/lib/enterprise-lookup'

/**
 * 「查企业」面板：走后端 `enterprise_data`（企查查 / 天眼查 MCP，与 Django admin
 * 里的「企业信息预填」同一套服务），把法人当事人的档案一次性带回来。
 *
 * 为什么这一步不能省：法人客户建档时后端**强制要法定代表人**，只拿名字建不出来。
 * 查企业拿到的统一社会信用代码 / 法人 / 地址一起写进客户档案，后面生成文书、
 * 做利益冲突检索用的才是真数据。
 *
 * ═══ 数据源一次只查一个 ═══
 * 企查查与天眼查收录范围不同（同一家的法人、地址可能不一致），所以给律师一个显式的
 * 数据源选择，**不混查、不合并**。默认企查查；选择会被记住（`savedProvider()`）。
 * 注：旧注释说「天眼查端点返回 404、待修」是误判，已于 2026-12-04 查清并纠正——
 * 详见 `frontend/src/lib/enterprise-lookup.ts` 的
 * `DEFAULT_ENTERPRISE_PROVIDER` 注释与 `docs/harness/pitfalls.md` PIT-035。
 *
 * ═══ 为什么在 `components/shared/` ═══
 * 两个入口都要它：项目编辑页 / 新建项目对话框的当事人检索（挂到项目），以及当事人库的
 * 建档弹窗（把工商档案**填进表单**）。此前只有工作台这一处有，「新建当事人」在另一个
 * 入口里就少了天眼查 / 企查查这一整块能力。措辞按 `context` 变，行为只有一份。
 *
 * 两个必须守住的规矩（与 admin 端一致）：
 * 1. **候选必须人工点选**：同名不同分公司极常见（「某某公司」vs「…第一分公司」），
 *    自动取第一条等于替律师认错了主体；
 * 2. **`existing_client` 不是错误**：命中的是同一信用代码，说明库里已经有这条档案，
 *    此时应当「直接挂到本项目」，再建一条只会多出一个假客户。
 */
/** 两种入口的措辞：同一套行为，一个「挂到项目」、一个「填进建档表单」 */
export type CompanyLookupContext = 'project' | 'library'

const COPY: Record<
  CompanyLookupContext,
  { pick: string; pickExisting: string; existingNote: string; back: string }
> = {
  project: {
    pick: '建档并添加',
    pickExisting: '挂到本项目',
    existingNote: '库里已有该法人，直接挂上',
    back: '返回检索',
  },
  library: {
    pick: '填入表单',
    // 命中已有档案时库内入口渲染的是「打开已有档案」链接，这条值不会被渲染，
    // 留着只是让两种入口的文案表同构，读起来知道「另一种入口在这里会做什么」
    pickExisting: '挂到本项目',
    existingNote: '库里已有该法人（信用代码唯一），别重复建档',
    back: '收起查企业',
  },
}

const PROVIDER_KEY = 'wb-enterprise-provider'

/** 关键词连续输入时的防抖：每击键都发一次 45s 超时的 MCP 企业查询会白占第三方配额 */
const KEYWORD_DEBOUNCE_MS = 300

function savedProvider(): EnterpriseProvider {
  const saved = typeof localStorage === 'undefined' ? null : localStorage.getItem(PROVIDER_KEY)
  return saved === 'tianyancha' || saved === 'qichacha' ? saved : 'qichacha'
}

export function CompanyLookupPanel({
  keyword,
  disabled,
  onPick,
  onBack,
  context = 'project',
}: {
  keyword: string
  disabled?: boolean
  onPick: (input: { prefill: ClientPrefill; existingClientId: number | null; companyName: string }) => void
  onBack: () => void
  /**
   * 入口决定措辞与「库里已有」时的下一步：
   * - `project`（默认）：挂到当前合同 / 项目名册上；
   * - `library`：把工商档案填进建档表单；命中已有档案时只给「打开已有档案」，
   *   不在弹窗里再建一条（`id_number` 唯一，重复建必 400）。
   */
  context?: CompanyLookupContext
}) {
  const copy = COPY[context]
  const [provider, setProvider] = useState<EnterpriseProvider>(savedProvider)
  const providerRef = useRef(provider)
  // 每次查询 / 取资料递增：旧请求回来时序号已变就丢弃（切关键词 / 切数据源 / 换候选）
  const requestSeqRef = useRef(0)
  const [phase, setPhase] = useState<'loading' | 'error' | 'list'>('loading')
  const [items, setItems] = useState<CompanyCandidate[]>([])
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)
  const [picked, setPicked] = useState<{
    prefill: ClientPrefill
    existing: { id: number; name: string } | null
    autoFilled: boolean
  } | null>(null)
  // 自动回填只对「同一 query + 同一数据源 + 同一结果」触发一次；手动改 query / 切源后重新计算
  const autoPickedKeyRef = useRef('')

  /**
   * 取企业资料并立刻回填（不再经过「填入表单」按钮）：点击结果卡片即调用。
   * `auto` = 唯一搜索结果自动触发；命中 `existing_client` 且 `library` 时只展示
   * 「打开已有档案」链接，不调用 onPick（保留既有契约）。
   */
  const pick = useCallback(
    async (candidate: CompanyCandidate, opts: { auto?: boolean } = {}) => {
      const seq = ++requestSeqRef.current
      const pickedProvider = provider
      autoPickedKeyRef.current = `${provider}\u0000${keyword}\u0000${candidate.company_id}\u0000${candidate.company_name}`
      setBusyId(candidate.company_id)
      setError('')
      try {
        const res = await prefillCompany(candidate.company_id, { provider: pickedProvider })
        if (seq !== requestSeqRef.current || providerRef.current !== pickedProvider) return
        const existing = res.existing_client ?? null
        setPicked({ prefill: res.prefill, existing, autoFilled: opts.auto === true })
        // 库内已有档案的 library 入口只给链接，不自动回填（也不给手动回填按钮）
        if (!(existing && context === 'library')) {
          onPick({ prefill: res.prefill, existingClientId: existing?.id ?? null, companyName: res.prefill.name })
        }
      } catch (e) {
        if (seq !== requestSeqRef.current || providerRef.current !== pickedProvider) return
        setError(errMessage(e, '取企业资料没查成'))
      } finally {
        setBusyId(null)
      }
    },
    [context, keyword, onPick, provider],
  )

  const search = useCallback(
    async (signal: { cancelled: boolean }, requestSignal?: AbortSignal) => {
      const seq = ++requestSeqRef.current
      setPhase('loading')
      setError('')
      setPicked(null)
      try {
        // 关键词防抖路径带 AbortSignal（连续输入时中断上一次关键词查询）；其余路径保持原调用形状
        const list = await searchCompanies(
          keyword,
          requestSignal ? { provider, signal: requestSignal } : { provider },
        )
        if (signal.cancelled || seq !== requestSeqRef.current) return
        setItems(list)
        setPhase('list')
      } catch (e) {
        if (signal.cancelled || seq !== requestSeqRef.current) return
        setError(errMessage(e, '企业接口没返回'))
        setPhase('error')
      }
    },
    [keyword, provider],
  )

  const lastKeywordRef = useRef(keyword)
  useEffect(() => {
    const signal = { cancelled: false }
    // 关键词 / 数据源变了：先作废在途的旧查询与取资料响应
    requestSeqRef.current += 1
    setPhase('loading')
    setError('')
    setPicked(null)
    const keywordChanged = lastKeywordRef.current !== keyword
    lastKeywordRef.current = keyword
    if (!keywordChanged) {
      void search(signal)
      return () => {
        signal.cancelled = true
      }
    }
    // 关键词还在连着改：等停顿后再查，并用 AbortSignal 中断上一次关键词查询
    const controller = new AbortController()
    const timer = window.setTimeout(() => void search(signal, controller.signal), KEYWORD_DEBOUNCE_MS)
    return () => {
      signal.cancelled = true
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [search, keyword])

  // 唯一结果：结果从非单条变为单条且尚无选择时，自动选中并回填一次。
  // 同一 query / 数据源 / 结果只触发一次（key 拦住「换一个」后重复触发）；手动点选会在
  // pick() 里先写下 key，因此不会被自动回填抢跑或覆盖。
  useEffect(() => {
    if (phase !== 'list' || picked != null || disabled) return
    if (items.length !== 1) {
      autoPickedKeyRef.current = ''
      return
    }
    const only = items[0]!
    const key = `${provider}\u0000${keyword}\u0000${only.company_id}\u0000${only.company_name}`
    if (autoPickedKeyRef.current === key) return
    autoPickedKeyRef.current = key
    void pick(only, { auto: true })
  }, [disabled, items, keyword, phase, pick, picked, provider])

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center gap-1.5">
        <select
          aria-label="企业数据源"
          value={provider}
          disabled={disabled || busyId != null}
          onChange={(e) => {
            const next = e.target.value as EnterpriseProvider
            providerRef.current = next
            setProvider(next)
            setPicked(null)
            if (typeof localStorage !== 'undefined') localStorage.setItem(PROVIDER_KEY, next)
          }}
          className="h-6 flex-none rounded border border-input bg-transparent px-1 text-meta outline-none focus-visible:border-ring"
        >
          {ENTERPRISE_PROVIDERS.map((p) => (
            <option key={p.value} value={p.value}>
              {p.label}
            </option>
          ))}
        </select>
        <span className="min-w-0 flex-1 truncate text-meta text-muted-foreground">查企业 · {keyword}</span>
        <button type="button" className="flex-none text-micro underline underline-offset-2" onClick={onBack}>
          {copy.back}
        </button>
      </div>

      {phase === 'loading' && (
        <p className="flex items-center gap-1.5 py-1 text-meta text-muted-foreground">
          <LoaderCircle className="size-3.5 animate-spin" /> 查询中…
        </p>
      )}

      {phase === 'error' && (
        <div className="flex flex-wrap items-center gap-2 py-1">
          {/* 不吞错误：接口没配 / 网络不通时原样透出，并给下一步 */}
          <span className="min-w-0 text-meta leading-[1.5] text-status-red-fg">没查成：{error}</span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-6 px-2 text-meta"
            onClick={() => void search({ cancelled: false })}
          >
            重试
          </Button>
          <span className="text-micro text-muted-foreground">或换数据源 / 手动建档</span>
        </div>
      )}

      {phase === 'list' && !picked && (
        <>
          {/* 取资料失败时 phase 仍是 'list'：错误只挂在 `phase === 'error'` 分支的话，
              这里只会「转圈停掉、什么都不说」。原因必须就近显示，候选不能被顶掉（再点即重试）。 */}
          {error && (
            <div className="flex flex-wrap items-center gap-2 py-1">
              <span className="min-w-0 text-meta leading-[1.5] text-status-red-fg">没查成：{error}</span>
              <span className="text-micro text-muted-foreground">点候选重试</span>
            </div>
          )}
          {items.length === 0 ? (
            <p className="py-1 text-meta text-muted-foreground">没查到，换个短一点的关键词试试</p>
          ) : (
            <div className="flex max-h-48 flex-col overflow-y-auto">
              {items.map((c) => (
                <button
                  key={c.company_id || c.company_name}
                  type="button"
                  disabled={disabled || busyId != null}
                  onClick={() => void pick(c)}
                  aria-label={`${c.company_name || '（无名称）'}：点击即回填`}
                  className="flex items-start gap-2 border-b border-border-light px-1 py-1.5 text-left last:border-0 enabled:hover:bg-secondary enabled:active:bg-secondary/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-60"
                >
                  <span className="mt-0.5 grid size-5 flex-none place-items-center rounded bg-secondary">
                    {busyId === c.company_id ? (
                      <LoaderCircle className="size-3 animate-spin" />
                    ) : (
                      <Building2 className="size-3 text-secondary-foreground" />
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-small font-[560] text-foreground">
                      {c.company_name || '（无名称）'}
                    </span>
                    {(c.legal_person || c.status) && (
                      <span className="block text-micro text-muted-foreground">
                        {[c.legal_person && `法人 ${c.legal_person}`, c.status].filter(Boolean).join(' · ')}
                      </span>
                    )}
                  </span>
                </button>
              ))}
            </div>
          )}
        </>
      )}

      {picked && phase !== 'loading' && (
        <div className="flex flex-col gap-1.5">
          <div
            aria-current="true"
            className="rounded-card border border-primary bg-secondary/40 px-2 py-1.5"
          >
            <p className="text-small font-[560] text-foreground">{picked.prefill.name}</p>
            <p className="text-micro leading-[1.6] break-all text-muted-foreground">
              {[
                picked.prefill.legal_representative && `法人 ${picked.prefill.legal_representative}`,
                picked.prefill.id_number,
                picked.prefill.address,
              ]
                .filter(Boolean)
                .join(' · ') || '企业资料为空'}
            </p>
          </div>

          {picked.existing && (
            <p className="text-meta leading-[1.5] text-status-yellow-fg">{copy.existingNote}</p>
          )}

          <div className="flex items-center gap-2">
            {picked.autoFilled && (
              <span className="rounded-tag bg-status-green-bg px-1.5 py-[1px] text-micro text-status-green-fg">
                已自动填入
              </span>
            )}
            {picked.existing && context === 'library' ? (
              // 库里已有同一信用代码的档案：这里只负责把人送到那份档案，不再建第二条
              <Button asChild type="button" size="sm" variant="outline" className="h-7 px-2 text-small">
                <a href={clientDetail(picked.existing.id)} target="_blank" rel="noreferrer">
                  打开已有档案
                </a>
              </Button>
            ) : (
              <span className="text-micro text-muted-foreground">已选中</span>
            )}
            <button
              type="button"
              className="text-micro underline underline-offset-2 text-muted-foreground"
              onClick={() => {
                setPicked(null)
                setError('')
              }}
            >
              换一个
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
