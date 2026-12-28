/**
 * 设置页工作台壳层：统一顶头 + 左侧吸顶目录栏 + 右侧专注内容区。
 *
 * - 全员可见：常规与状态（外观主题 + 后端/队列/LLM 实时状态）、账号与安全（社交绑定 + 通行密钥）；
 * - 管理员专属：后端 SystemConfig 全量配置管理（按分类目录、全文检索、智能类型编辑、运维动作）；
 * - 容器查询 `@container` 驱动两栏与单栏自适应（Copilot 面板并排让位或手机视口自动收拢）；
 * - URL 查询参数同步（`?section=...&cat=...`），并完全保留 `?bound=` 社交绑定回调语义。
 */
import { Suspense, useCallback, useEffect, useState } from 'react'
import { Lock, Search } from 'lucide-react'
import { LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { BindingsPanelLazy, useAuth } from '@/features/auth'
import { useSettingsNav } from '../hooks/use-settings-nav'
import { useSystemConfigs } from '../hooks/use-system-configs'
import '../settings.css'
import { SettingsRail } from './SettingsRail'
import { SystemStatus } from './SystemStatus'
import { ThemePicker } from './ThemePicker'
import { SystemConfigOverviewCard } from './system-config/SystemConfigOverviewCard'
import { SystemConfigWorkspace } from './system-config/SystemConfigWorkspace'

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

export function SettingsPage() {
  const user = useAuth((s) => s.user)
  const isAdmin = Boolean(user?.is_admin)
  const { section, activeCategory, selectSection } = useSettingsNav()
  const [searchQuery, setSearchQuery] = useState('')
  const [focusSearchSeq, setFocusSearchSeq] = useState(0)

  const configsQuery = useSystemConfigs(isAdmin)
  const configGroups = configsQuery.data?.groups ?? []
  const categories = configsQuery.data?.categories ?? []

  const jumpToConfigSearch = useCallback(
    (initialQuery?: string) => {
      if (!isAdmin) return
      if (initialQuery !== undefined) setSearchQuery(initialQuery)
      selectSection('config', null)
      setFocusSearchSeq((n) => n + 1)
    },
    [isAdmin, selectSection],
  )

  // 全局快捷键 `/`：管理员在设置页任意位置按 `/` 直接切入系统配置搜索框
  useEffect(() => {
    if (!isAdmin) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey || isEditableTarget(e.target)) return
      e.preventDefault()
      jumpToConfigSearch()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [isAdmin, jumpToConfigSearch])

  return (
    <main className="app-page-enter @container mx-auto max-w-[1220px] px-6 pt-6 pb-20 @min-[1100px]:px-8 max-[760px]:px-3.5 max-[760px]:pt-4">
      {/* 统一工作台页头：单行精炼，保证全页唯一 h1 */}
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="text-display font-bold tracking-[-0.02em] text-foreground">设置</h1>
            {isAdmin ? (
              <StatusBadge tone="neutral" size="xs">
                系统管理员
              </StatusBadge>
            ) : null}
          </div>
          <p className="mt-1 text-small leading-[1.6] text-muted-foreground">
            {isAdmin
              ? '管理工作台偏好、服务运行状态、账号安全与后端系统配置。'
              : '管理工作台外观、实时服务状态与账号登录安全。'}
          </p>
        </div>

        {isAdmin ? (
          <button
            type="button"
            onClick={() => jumpToConfigSearch()}
            className="inline-flex h-8 items-center gap-2 rounded-ctl border border-border bg-card px-3 text-small text-muted-foreground shadow-sm transition-colors hover:border-foreground/35 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 outline-none"
          >
            <Search className="size-3.5" aria-hidden />
            <span>搜索系统配置…</span>
            <kbd className="rounded-tag border border-border bg-secondary px-1.5 text-micro text-muted-foreground">
              /
            </kbd>
          </button>
        ) : null}
      </header>

      {/* 主体两栏工作区：左侧吸顶目录 + 右侧专注内容区 */}
      <div className="mt-6 grid grid-cols-1 gap-8 @min-[860px]:grid-cols-[232px_minmax(0,1fr)]">
        <SettingsRail
          section={section}
          activeCategory={activeCategory}
          onSelect={selectSection}
          isAdmin={isAdmin}
          configGroups={configGroups}
          configsLoading={configsQuery.isLoading}
        />

        <div className="min-w-0">
          {section === 'general' ? (
            <div className="space-y-8">
              <ThemePicker />

              {isAdmin ? (
                <SystemConfigOverviewCard
                  groups={configGroups}
                  loading={configsQuery.isLoading}
                  onOpenAll={() => selectSection('config', null)}
                  onOpenCategory={(cat) => selectSection('config', cat)}
                />
              ) : null}

              <section aria-labelledby="settings-status-title">
                <h2 id="settings-status-title" className="text-lead font-semibold tracking-[-0.01em]">
                  系统状态
                </h2>
                <p className="mb-3.5 mt-1 text-small leading-[1.7] text-muted-foreground">
                  后端服务、任务队列与 LLM 网关的实时状态。数据只在本页打开时读取，不在后台轮询。
                </p>
                <SystemStatus />
              </section>
            </div>
          ) : section === 'account' ? (
            <section>
              <Suspense fallback={<LoadingBlock text="正在加载…" className="py-10 text-small" />}>
                <BindingsPanelLazy />
              </Suspense>
            </section>
          ) : isAdmin ? (
            <SystemConfigWorkspace
              groups={configGroups}
              categories={categories}
              loading={configsQuery.isLoading}
              error={configsQuery.error}
              onRetry={() => void configsQuery.refetch()}
              activeCategory={activeCategory}
              onSelectCategory={(cat) => selectSection('config', cat)}
              searchQuery={searchQuery}
              onSearchQueryChange={setSearchQuery}
              focusSearchSeq={focusSearchSeq}
            />
          ) : (
            <div className="rounded-panel border border-border bg-card p-8 text-center shadow-sm">
              <div className="mx-auto grid size-10 place-items-center rounded-panel bg-secondary text-muted-foreground">
                <Lock className="size-4" aria-hidden />
              </div>
              <h2 className="mt-3 text-lead font-semibold text-foreground">仅系统管理员可访问系统配置</h2>
              <p className="mt-1 text-small text-muted-foreground">
                如需调整飞书、OCR、邮件或第三方密钥等全局参数，请联系律所管理员处理。
              </p>
              <Button type="button" variant="outline" size="sm" className="mt-4" onClick={() => selectSection('general')}>
                返回常规与状态
              </Button>
            </div>
          )}
        </div>
      </div>
    </main>
  )
}
