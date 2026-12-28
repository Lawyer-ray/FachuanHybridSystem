/**
 * 设置页左侧工作台导航栏（宽容器吸顶侧栏 + 窄容器紧凑横条）。
 *
 * 承载两层结构：
 * 1. 全员可见：常规与状态、账号与安全；
 * 2. 管理员专属：系统配置总览 + 按业务领域分组的后端 SystemConfig 分类目录 + 后台专项入口。
 */
import { useMemo } from 'react'
import { ExternalLink, KeyRound, LayoutGrid, ShieldCheck, SlidersHorizontal } from 'lucide-react'
import { cn } from '@/lib/utils'
import { ADMIN_COMPANION_LINKS } from '../constants'
import {
  computeConfigStats,
  groupProgress,
  organizeSidebarDomains,
  shortCategoryLabel,
} from '../domain'
import type { SettingsSection, SystemConfigGroup } from '../types'
import { CategoryIcon } from './category-icons'

interface SettingsRailProps {
  section: SettingsSection
  activeCategory: string | null
  onSelect: (section: SettingsSection, category?: string | null) => void
  isAdmin: boolean
  configGroups: ReadonlyArray<SystemConfigGroup>
  configsLoading: boolean
}

function RailItem({
  active,
  onClick,
  icon,
  label,
  trailing,
  hasAlert = false,
}: {
  active: boolean
  onClick: () => void
  icon: React.ReactNode
  label: string
  trailing?: React.ReactNode
  hasAlert?: boolean
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'group flex w-full items-center gap-2 rounded-ctl px-2.5 py-1.5 text-left text-small transition-colors outline-none',
        'focus-visible:ring-2 focus-visible:ring-ring/50 pointer-coarse:min-h-11',
        active
          ? 'bg-foreground font-semibold text-background'
          : 'text-secondary-foreground hover:bg-secondary hover:text-foreground',
      )}
    >
      <span
        className={cn(
          'flex-none',
          active ? 'text-background' : 'text-muted-foreground group-hover:text-foreground',
        )}
      >
        {icon}
      </span>
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {hasAlert ? (
        <span
          className="size-1.5 flex-none rounded-pill bg-status-red"
          title="存在解密异常配置"
          aria-label="存在异常"
        />
      ) : null}
      {trailing ? (
        <span
          className={cn(
            'flex-none text-micro tabular-nums',
            active ? 'text-background' : 'text-muted-foreground',
          )}
        >
          {trailing}
        </span>
      ) : null}
    </button>
  )
}

export function SettingsRail({
  section,
  activeCategory,
  onSelect,
  isAdmin,
  configGroups,
  configsLoading,
}: SettingsRailProps) {
  const stats = useMemo(() => computeConfigStats(configGroups), [configGroups])
  const domains = useMemo(() => organizeSidebarDomains(configGroups), [configGroups])

  return (
    <>
      {/* 窄容器 / Copilot 并排让位时的紧凑横条导航 */}
      <nav
        aria-label="设置分区"
        className="mb-5 flex flex-wrap items-center gap-2 @min-[860px]:hidden"
      >
        <div className="inline-flex items-center gap-1 rounded-card border border-border bg-card p-1 shadow-sm">
          <button
            type="button"
            onClick={() => onSelect('general')}
            className={cn(
              'rounded-ctl px-3 py-1 text-small transition-colors',
              section === 'general'
                ? 'bg-foreground font-semibold text-background'
                : 'text-secondary-foreground hover:bg-secondary',
            )}
          >
            常规与状态
          </button>
          <button
            type="button"
            onClick={() => onSelect('account')}
            className={cn(
              'rounded-ctl px-3 py-1 text-small transition-colors',
              section === 'account'
                ? 'bg-foreground font-semibold text-background'
                : 'text-secondary-foreground hover:bg-secondary',
            )}
          >
            账号与安全
          </button>
          {isAdmin ? (
            <button
              type="button"
              onClick={() => onSelect('config', null)}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-ctl px-3 py-1 text-small transition-colors',
                section === 'config'
                  ? 'bg-foreground font-semibold text-background'
                  : 'text-secondary-foreground hover:bg-secondary',
              )}
            >
              系统配置
              {stats.total > 0 ? <span className="text-micro tabular-nums">{stats.total}</span> : null}
            </button>
          ) : null}
        </div>

        {isAdmin && section === 'config' && configGroups.length > 0 ? (
          <select
            aria-label="选择系统配置分类"
            value={activeCategory ?? ''}
            onChange={(e) => onSelect('config', e.target.value || null)}
            className="h-8 min-w-[160px] rounded-ctl border border-border bg-card px-2.5 text-small text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
          >
            <option value="">全部分类（{stats.total} 项）</option>
            {configGroups.map((g) => (
              <option key={g.category} value={g.category}>
                {g.label}（{g.items.length}）
              </option>
            ))}
          </select>
        ) : null}
      </nav>

      {/* 宽容器左侧吸顶导航栏 */}
      <aside className="hidden @min-[860px]:block">
        <div className="sticky top-[calc(var(--app-navbar-h)+20px)] max-h-[calc(var(--app-vh)*100-var(--app-navbar-h)-36px)] space-y-5 overflow-y-auto pr-2 pb-6">
          {/* 分组一：个人与工作台 */}
          <nav aria-label="工作台设置" className="space-y-0.5">
            <div className="px-2.5 pb-1 text-micro font-semibold tracking-wider text-muted-foreground uppercase">
              工作台
            </div>
            <RailItem
              active={section === 'general'}
              onClick={() => onSelect('general')}
              icon={<SlidersHorizontal className="size-3.5" aria-hidden />}
              label="常规与状态"
            />
            <RailItem
              active={section === 'account'}
              onClick={() => onSelect('account')}
              icon={<KeyRound className="size-3.5" aria-hidden />}
              label="账号与安全"
            />
          </nav>

          {/* 分组二：系统配置（管理员） */}
          {isAdmin ? (
            <nav aria-label="系统配置分类" className="space-y-3 border-t border-border-light pt-4">
              <div className="space-y-0.5">
                <div className="flex items-center justify-between px-2.5 pb-1">
                  <span className="text-micro font-semibold tracking-wider text-muted-foreground uppercase">
                    系统配置
                  </span>
                  {!configsLoading && stats.total > 0 ? (
                    <span className="text-micro tabular-nums text-muted-foreground">
                      {stats.configured}/{stats.total}
                    </span>
                  ) : null}
                </div>
                <RailItem
                  active={section === 'config' && activeCategory === null}
                  onClick={() => onSelect('config', null)}
                  icon={<LayoutGrid className="size-3.5" aria-hidden />}
                  label="全部配置"
                  hasAlert={stats.alertCount > 0}
                  trailing={stats.total > 0 ? String(stats.total) : undefined}
                />
              </div>

              {domains.map((domain) => (
                <div key={domain.key} className="space-y-0.5">
                  <div className="px-2.5 pb-0.5 text-micro font-medium text-muted-foreground">
                    {domain.label}
                  </div>
                  {domain.groups.map((group) => {
                    const progress = groupProgress(group)
                    return (
                      <RailItem
                        key={group.category}
                        active={section === 'config' && activeCategory === group.category}
                        onClick={() => onSelect('config', group.category)}
                        icon={<CategoryIcon category={group.category} />}
                        label={shortCategoryLabel(group.category, group.label)}
                        hasAlert={progress.hasAlert}
                        trailing={`${progress.configured}/${progress.total}`}
                      />
                    )
                  })}
                </div>
              ))}
            </nav>
          ) : null}

          {/* 分组三：Django 后台独立平台管理页 */}
          {isAdmin ? (
            <div className="space-y-1 border-t border-border-light pt-4">
              <div className="flex items-center gap-1.5 px-2.5 pb-0.5 text-micro font-semibold tracking-wider text-muted-foreground uppercase">
                <ShieldCheck className="size-3" aria-hidden />
                关联管理后台
              </div>
              {ADMIN_COMPANION_LINKS.map((link) => (
                <a
                  key={link.href}
                  href={link.href}
                  target="_blank"
                  rel="noreferrer"
                  className="flex items-center justify-between gap-2 rounded-ctl px-2.5 py-1.5 text-small text-muted-foreground no-underline transition-colors hover:bg-secondary hover:text-foreground"
                  title={link.hint}
                >
                  <span className="truncate">{link.label}</span>
                  <ExternalLink className="size-3 shrink-0" aria-hidden />
                </a>
              ))}
            </div>
          ) : null}
        </div>
      </aside>
    </>
  )
}
