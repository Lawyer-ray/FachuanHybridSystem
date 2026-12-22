import { Link, useNavigate } from 'react-router'

import { caseDetail, projectDetail, projectEdit } from '@/app/paths'
import { caseMetaParts, crumbName } from '../deal-detail/detail-domain'
import { ActionButton, CaseNo, MetaLine } from '../deal-detail/ui'
import type { DealCase } from '../../types'

/**
 * 案件独立页页头：面包屑（项目 / 合同名 / 案件）＋ 案件全名主标题 ＋ 一行事实
 * （阶段 / 在办 / 案号 / 受理机构 / 收案 / 案由 / 标的 / 保全）＋ 动作区。
 *
 * 与项目页「安静页头」同一套语汇；差别是动作区只放**案件级**动作：
 * 生成文书 / 办理 / 关联前序 / 回到项目 / 编辑项目。项目级动作（建卷 / 开票 /
 * 归档）留在项目页，避免在某一审级上重复出现「建卷」入口。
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
  const metaParts = caseMetaParts(c)
  return (
    <header className="mb-4">
      <nav className="mb-3.5 flex flex-wrap items-center gap-[7px] text-small text-muted-foreground">
        <Link to="/projects" className="transition-colors hover:text-foreground">
          项目
        </Link>
        <span>/</span>
        {contractId != null ? (
          <Link
            to={projectDetail(contractId)}
            title={contractName}
            className="max-w-full truncate transition-colors hover:text-foreground"
          >
            {crumbName(contractName, 24)}
          </Link>
        ) : (
          <span className="text-muted-foreground/70">无所属项目</span>
        )}
        <span>/</span>
        <span className="font-[550] text-foreground" title={rawName}>
          {crumbName(rawName, 18)}
        </span>
      </nav>

      <div className="flex flex-wrap items-start gap-[18px]">
        <div className="min-w-0 flex-1 max-[680px]:basis-full">
          <h1 className="text-display leading-[1.4] font-[760] tracking-[-0.022em] break-all max-[680px]:text-title">
            {rawName}
          </h1>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2 pt-1.5 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full max-[680px]:pt-0">
          {siblings.length > 0 && (
            <select
              aria-label="切换到同项目其他案件"
              title="同项目其他案件：切换后直接打开那一案的独立页"
              value=""
              onChange={(e) => {
                if (e.target.value) void navigate(caseDetail(Number(e.target.value), contractId))
              }}
              className="h-[27px] max-w-[220px] rounded-card border border-border bg-card px-2 text-meta text-secondary-foreground outline-none focus-visible:border-ring"
            >
              <option value="">同项目其他案件（{siblings.length}）</option>
              {siblings.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.proc} · {s.name}
                </option>
              ))}
            </select>
          )}
          <ActionButton dark sm title="按文书类型起草一份新文书，落进本案文件夹" onClick={onDraft}>
            ＋ 生成文书
          </ActionButton>
          {onOpenActions && (
            <ActionButton
              sm
              onClick={onOpenActions}
              title="本案办理：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印"
            >
              办理
            </ActionButton>
          )}
          <ActionButton sm onClick={onLinkPrevious} title="把本案接到它前面那一程的案件上（补录程序血缘）">
            关联前序案件
          </ActionButton>
          {contractId != null && (
            <>
              <ActionButton sm to={projectDetail(contractId)} title="回到所属项目详情页">
                回到项目
              </ActionButton>
              <ActionButton sm to={projectEdit(contractId)} title="编辑项目基本信息 / 收费 / 代理阶段">
                编辑项目
              </ActionButton>
            </>
          )}
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
        <span className="flex items-center gap-1 text-meta font-[550] whitespace-nowrap text-muted-foreground">
          <span className={'size-[5px] rounded-full ' + (c.done ? 'bg-muted-foreground/50' : 'bg-status-blue')} />
          {c.done ? '已结' : '在办'}
        </span>
        <span className="text-lead font-[730] tracking-[-0.015em] text-secondary-foreground">{c.proc}</span>
        {c.numbers.map((n) => (
          <CaseNo key={n}>{n}</CaseNo>
        ))}
        {c.groupName && <span className="text-meta text-muted-foreground/85">{c.groupName}</span>}
      </div>
      <MetaLine
        parts={metaParts}
        className="mt-1 flex flex-wrap items-center text-small leading-[1.9] text-muted-foreground tabular-nums"
      />
    </header>
  )
}
