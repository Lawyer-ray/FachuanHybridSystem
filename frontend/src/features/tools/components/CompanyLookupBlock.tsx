/**
 * 小工具页 · 企业信息查询块。
 *
 * 复用 `components/shared/CompanyLookupPanel`（企查查 / 天眼查同一套 `enterprise_data`
 * 后端），本块只负责「输入关键词 → 展开面板 → 展示选中结果」的壳：
 * - 候选必须人工点选（同名分公司很多，不能自动取第一条）由面板自己守住；
 * - 选中后由面板展示预填到的工商信息，命中库内已有档案时面板直接给「打开已有档案」
 *   链接（`context="library"` 的语义），本块不再重复处理。
 */

import { useState } from 'react'
import { Building2 } from 'lucide-react'

import { CompanyLookupPanel } from '@/components/shared/CompanyLookupPanel'
import { PANEL } from '../ui'
import { Button } from '@/components/ui/button'
import type { ClientPrefill } from '@/lib/enterprise-lookup'

export function CompanyLookupBlock() {
  const [keyword, setKeyword] = useState('')
  const [submitted, setSubmitted] = useState('')
  const [picked, setPicked] = useState<{ prefill: ClientPrefill; companyName: string } | null>(null)

  const submit = () => {
    const next = keyword.trim()
    if (!next) return
    setPicked(null)
    setSubmitted(next)
  }

  return (
    <section className={`${PANEL} overflow-hidden`} aria-label="企业信息查询">
      <div className="flex items-center gap-2 px-4 pt-[15px] pb-1">
        <Building2 className="size-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-body font-semibold">企业信息查询</b>
        <span className="min-w-0 truncate text-meta text-muted-foreground">企查查 / 天眼查</span>
      </div>

      <div className="flex flex-col gap-2.5 px-4 pt-2 pb-4">
        <form
          className="flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <input
            type="text"
            aria-label="企业名称关键词"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="输入企业名称关键词"
            className="h-8 min-w-0 flex-1 rounded-card border border-input bg-background px-2.5 text-small text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          />
          <Button type="submit" size="sm" variant="outline" disabled={keyword.trim() === ''}>
            查询
          </Button>
        </form>

        {submitted ? (
          <div className="rounded-card border border-border-light bg-secondary/20 p-2.5">
            <CompanyLookupPanel
              keyword={submitted}
              context="library"
              onPick={({ prefill, companyName }) => setPicked({ prefill, companyName })}
              onBack={() => {
                setSubmitted('')
                setPicked(null)
              }}
            />
            {picked ? (
              <p className="mt-2 text-meta text-muted-foreground">
                已取到「{picked.companyName}」的工商信息（只读展示，不改动档案）。
              </p>
            ) : null}
          </div>
        ) : (
          <p className="text-meta leading-[1.6] text-muted-foreground">
            输入企业名称后点查询，候选需人工点选；命中库内档案时可直接打开已有档案。
          </p>
        )}
      </div>
    </section>
  )
}
