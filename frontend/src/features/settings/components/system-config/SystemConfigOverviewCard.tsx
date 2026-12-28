/**
 * 「常规与状态」页中的管理员系统配置速览卡。
 *
 * 让管理员打开 /settings 第一眼即可看到后端 SystemConfig 的配置规模、完成度、
 * 待完善/异常提醒，并支持一键进入指定分类或全局控制台。
 */
import { useMemo } from 'react'
import { AlertTriangle, ArrowRight, KeyRound, SlidersHorizontal } from 'lucide-react'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { computeConfigStats, groupProgress, shortCategoryLabel } from '../../domain'
import type { SystemConfigGroup } from '../../types'
import { CategoryIcon } from '../category-icons'

interface SystemConfigOverviewCardProps {
  groups: ReadonlyArray<SystemConfigGroup>
  loading: boolean
  onOpenAll: () => void
  onOpenCategory: (category: string) => void
}

export function SystemConfigOverviewCard({
  groups,
  loading,
  onOpenAll,
  onOpenCategory,
}: SystemConfigOverviewCardProps) {
  const stats = useMemo(() => computeConfigStats(groups), [groups])
  const ratio = stats.total > 0 ? Math.round((stats.configured / stats.total) * 100) : 0

  return (
    <section
      aria-labelledby="settings-sysconfig-overview-title"
      className="rounded-panel border border-border bg-card p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="grid size-6 place-items-center rounded-ctl bg-secondary text-secondary-foreground">
              <SlidersHorizontal className="size-3.5" aria-hidden />
            </span>
            <h2 id="settings-sysconfig-overview-title" className="text-lead font-semibold tracking-[-0.01em]">
              系统配置中心
            </h2>
            {!loading && stats.total > 0 ? (
              <StatusBadge tone={stats.alertCount > 0 ? 'red' : 'neutral'} size="xs">
                {stats.configured}/{stats.total} 已配置
              </StatusBadge>
            ) : null}
            {stats.alertCount > 0 ? (
              <StatusBadge tone="red" size="xs">
                <AlertTriangle className="mr-1 size-3" aria-hidden />
                {stats.alertCount} 项解密异常
              </StatusBadge>
            ) : null}
          </div>
          <p className="mt-1.5 text-small leading-[1.7] text-muted-foreground">
            集中管理飞书、企业微信、邮件、OCR、OnlyOffice、企业数据与自动化参数；所有密钥由服务端加密落库。
          </p>
        </div>

        <Button type="button" size="sm" onClick={onOpenAll}>
          管理全部配置
          <ArrowRight className="size-3.5" aria-hidden />
        </Button>
      </div>

      {/* 完成度细条与核心指标 */}
      {!loading && stats.total > 0 ? (
        <div className="mt-4 space-y-3 border-t border-border-light pt-3.5">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-meta text-muted-foreground">
            <span>
              覆盖 <strong className="font-semibold tabular-nums text-foreground">{groups.length}</strong> 个分类
            </span>
            <span className="inline-flex items-center gap-1">
              <KeyRound className="size-3" aria-hidden />
              <strong className="font-semibold tabular-nums text-foreground">{stats.secretCount}</strong> 项敏感凭证
            </span>
            <span>
              未设置 <strong className="font-semibold tabular-nums text-foreground">{stats.unconfigured}</strong> 项
            </span>
            <span className="ml-auto tabular-nums">{ratio}% 已配置</span>
          </div>

          <div className="h-1.5 w-full overflow-hidden rounded-pill bg-secondary">
            <div
              className="h-full rounded-pill bg-foreground transition-[width] duration-300"
              style={{ width: `${ratio}%` }}
            />
          </div>

          {/* 高频分类直达胶囊 */}
          <div className="flex flex-wrap gap-1.5 pt-1">
            {groups.map((group) => {
              const p = groupProgress(group)
              return (
                <button
                  key={group.category}
                  type="button"
                  onClick={() => onOpenCategory(group.category)}
                  className="inline-flex items-center gap-1.5 rounded-ctl border border-border bg-background px-2.5 py-1 text-meta text-secondary-foreground transition-colors hover:border-foreground/40 hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 outline-none"
                >
                  <CategoryIcon category={group.category} className="size-3 text-muted-foreground" />
                  <span>{shortCategoryLabel(group.category, group.label)}</span>
                  <span className="tabular-nums text-muted-foreground">
                    {p.configured}/{p.total}
                  </span>
                </button>
              )
            })}
          </div>
        </div>
      ) : null}
    </section>
  )
}
