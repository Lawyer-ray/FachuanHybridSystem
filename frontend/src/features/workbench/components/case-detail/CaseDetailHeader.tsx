import { ChevronLeft, MoreHorizontal } from 'lucide-react'
import { Link, useNavigate } from 'react-router'

import { caseDetail, projectDetail, projectEdit } from '@/app/paths'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { crumbName } from '../deal-detail/detail-domain'
import { CaseNo } from '../deal-detail/ui'
import type { DealCase } from '../../types'

/**
 * 案件详情页页头：沿用 new-litigation-visualization 的 V8 顶栏语法——
 * 返回箭头 + 宋体大标题（文件标题用宋体、正文黑体）+ 状态 pill + 一行 meta；
 * 右侧动作按「主操作深色实底、次操作描边、低频收进 ⋯ 菜单」两层。
 *
 * 设计纪律（visual-style.md）：
 * - 平面，无阴影无渐变；层级靠字号、留白和 1px 线；
 * - 状态只用中性灰点，只有真正的例外才给颜色；
 * - 标题用宋体，正文保持无衬线。
 */
export function CaseDetailHeader({
  c,
  rawName,
  contractId,
  contractName,
  siblings = [],
  onDraft,
  onOpenActions,
  onLinkPrevious,
}: {
  c: DealCase
  rawName: string
  contractId: number | null
  contractName: string
  /** 同项目其他案件（可选）：页头给一个下拉直接切换，不必回右栏卡片再点 */
  siblings?: Array<{ id: number; name: string; proc: string; done: boolean }>
  onDraft: () => void
  onOpenActions?: () => void
  onLinkPrevious: () => void
}) {
  const navigate = useNavigate()
  return (
    <header className="mb-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-small text-muted-foreground">
        <button
          type="button"
          onClick={() => {
            if (contractId != null) void navigate(projectDetail(contractId))
            else void navigate(-1)
          }}
          aria-label="返回"
          title={contractId != null ? '回到所属项目' : '返回上一页'}
          className="-ml-1 grid size-7 place-items-center rounded-ctl transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:size-11 pointer-coarse:-ml-2"
        >
          <ChevronLeft className="size-4" aria-hidden />
        </button>
        <Link to="/projects" className="transition-colors hover:text-foreground">
          项目
        </Link>
        <span className="text-muted-foreground/45">/</span>
        {contractId != null ? (
          <Link
            to={projectDetail(contractId)}
            title={contractName}
            className="max-w-[28ch] truncate transition-colors hover:text-foreground"
          >
            {crumbName(contractName, 24)}
          </Link>
        ) : (
          <span className="text-muted-foreground/60">无所属项目</span>
        )}
        <span className="text-muted-foreground/45">/</span>
        <span className="min-w-0 break-words font-[550] text-foreground">{crumbName(rawName, 18)}</span>
      </div>

      {/* 窄屏：标题区与操作按钮各占一整行（basis-full），避免操作栏把标题挤成窄柱折成多行 */}
      <div className="mt-1.5 flex flex-wrap items-start gap-x-5 gap-y-2">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1.5 max-[680px]:basis-full">
          <h1
            className="font-serif text-hero leading-[1.3] font-[700] tracking-[0.005em] break-all max-[680px]:text-title"
            title={rawName}
          >
            {rawName}
          </h1>
          <span className="inline-flex flex-none items-center gap-1.5 rounded-pill bg-secondary px-2.5 py-[3px] text-small whitespace-nowrap text-secondary-foreground">
            <span
              aria-hidden
              className={'size-[6px] rounded-full ' + (c.done ? 'bg-muted-foreground/50' : 'bg-status-blue')}
            />
            {c.done ? '已结' : '在办'}
          </span>
          {c.proc && <span className="text-lead font-[650] text-secondary-foreground">{c.proc}</span>}
          {c.numbers.map((n) => (
            <CaseNo key={n}>{n}</CaseNo>
          ))}
        </div>

        <div className="ml-auto flex flex-none flex-wrap items-center gap-2 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full">
          {onOpenActions && (
            <button
              type="button"
              onClick={onOpenActions}
              title="本案办理：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印"
              className="flex h-[30px] items-center rounded-card border border-border bg-card px-3 text-small font-[550] whitespace-nowrap text-secondary-foreground transition-colors hover:bg-secondary pointer-coarse:h-11"
            >
              办理
            </button>
          )}
          <button
            type="button"
            onClick={onDraft}
            title="按文书类型起草一份新文书，落进本案文件夹"
            className="flex h-[30px] items-center rounded-card border border-foreground bg-foreground px-3 text-small font-[600] whitespace-nowrap text-background transition-opacity hover:opacity-85 pointer-coarse:h-11"
          >
            ＋ 生成文书
          </button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label="更多案件操作"
                title="更多操作"
                className="grid size-[30px] place-items-center rounded-card border border-border bg-card text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:size-11"
              >
                <MoreHorizontal className="size-4" aria-hidden />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-[180px]">
              <DropdownMenuItem onSelect={onLinkPrevious}>关联前序案件</DropdownMenuItem>
              {contractId != null && (
                <>
                  <DropdownMenuItem asChild>
                    <Link to={projectDetail(contractId)}>回到项目</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link to={projectEdit(contractId)}>编辑项目</Link>
                  </DropdownMenuItem>
                </>
              )}
              {siblings.length > 0 && (
                <>
                  <DropdownMenuItem disabled className="text-meta text-muted-foreground">
                    同项目其他案件
                  </DropdownMenuItem>
                  {siblings.map((s) => (
                    <DropdownMenuItem key={s.id} asChild>
                      <Link to={caseDetail(s.id, contractId)}>
                        {s.proc} · {s.name}
                      </Link>
                    </DropdownMenuItem>
                  ))}
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-small text-muted-foreground tabular-nums">
        {c.auth && <span className="font-[550] text-secondary-foreground">{c.auth}</span>}
        {c.from && <span>收案 {c.from}</span>}
        {c.cause && <span>{c.cause}</span>}
        {c.target != null && c.target > 0 && <span>标的 {fmtTarget(c.target)}</span>}
        {c.preserv != null && c.preserv > 0 && <span>保全 {fmtTarget(c.preserv)}</span>}
        {c.groupName && <span className="text-muted-foreground/70">{c.groupName}</span>}
      </div>
    </header>
  )
}

function fmtTarget(n: number): string {
  return `¥${n.toLocaleString('zh-CN')}`
}
