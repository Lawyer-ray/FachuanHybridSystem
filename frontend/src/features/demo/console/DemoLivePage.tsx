/**
 * Live 自由查看入口（`/demo/live`）：给主持人准备的一屏展厅导航页。
 *
 * 设计约束（交接说明 §7）：
 * - 不复制任何业务路由：所有卡片一律直达真路由（`/`、`/projects/:id` 等），
 *   避免页面内部 `navigate()` 击穿 `/demo/live/*` 前缀；
 * - 进入即设为 `live` 模式：业务真页面上零演示条干扰，仅激活软闸门与右下角倒计时/回演示圆点；
 * - 主案 ID 动态取自 `/api/v1/demo/litigation/context`，`--reset` 重建后绝不点空。
 */

import { useEffect, useState } from 'react'

import {
  Archive,
  ArrowLeft,
  Briefcase,
  FileCheck2,
  FileSearch,
  FolderKanban,
  Home,
  Inbox,
  Landmark,
} from 'lucide-react'

import {
  DEFAULT_DEMO_CONTEXT,
  DEMO_CONTEXT_MISSING_MESSAGE,
  fetchDemoContext,
  fetchFinalArchivePdfUrl,
  isDemoContextReady,
  type DemoContext,
} from './demo-api'
import { setDemoMode } from './demo-mode'

interface LiveDestination {
  id: string
  title: string
  subtitle: string
  badge: string
  href: string
  icon: 'home' | 'reader' | 'project' | 'court' | 'inbox' | 'projects' | 'archive' | 'pdf'
  isPdf?: boolean
}

function renderIcon(kind: LiveDestination['icon']) {
  const cls = 'size-4 text-foreground/80'
  if (kind === 'home') return <Home className={cls} />
  if (kind === 'reader') return <FileSearch className={cls} />
  if (kind === 'project') return <Briefcase className={cls} />
  if (kind === 'court') return <Landmark className={cls} />
  if (kind === 'inbox') return <Inbox className={cls} />
  if (kind === 'projects') return <FolderKanban className={cls} />
  if (kind === 'archive') return <Archive className={cls} />
  return <FileCheck2 className={cls} />
}

export function DemoLivePage() {
  const [ctx, setCtx] = useState<DemoContext>(DEFAULT_DEMO_CONTEXT)
  // 取不到演示上下文时**必须显式报警**：卡片里的 id 会全部是占位值，点进去是空包
  const [ctxMissing, setCtxMissing] = useState(false)
  const [openingPdf, setOpeningPdf] = useState(false)

  useEffect(() => {
    setDemoMode('live')
    let active = true
    void fetchDemoContext().then((data) => {
      if (!active) return
      if (isDemoContextReady(data)) setCtx(data)
      else setCtxMissing(true)
    })
    return () => {
      active = false
    }
  }, [])

  const cards: LiveDestination[] = [
    {
      id: 'home',
      title: '首页 · 今日工作台',
      subtitle: '今日庭期、未来 7 天期限、待认领到账（0.95 命中）与红字发票、机器人汇报',
      badge: '终态全满',
      href: '/',
      icon: 'home',
    },
    {
      id: 'reader',
      title: '45 页整包扫描件阅读器（含自动分段演练）',
      subtitle: '真实 45 页 PDF 原件 + 歪页纠偏 + 15 类 33 份无缝分段 + 双引擎行级核验',
      badge: '真 PDF',
      href: `/material-prep/${ctx.pack_message_id}?demoFlow=preprocess`,
      icon: 'reader',
    },
    {
      id: 'project',
      title: '恒晟五金项目详情（主案）', // privacy-allow
      subtitle: '半风险收费节、14 组证据（45 页精确映射）、6 处回传件核对缺陷',
      badge: `项目 #${ctx.contract_id}`,
      href: `/projects/${ctx.contract_id}`,
      icon: 'project',
    },
    {
      id: 'court',
      title: '一张网立案递交台',
      subtitle: '21 字段要素、三处金额核对（374,928.87）与「不代点提交」人工闸门',
      badge: `案件 #${ctx.case_id}`,
      href: `/bank-litigation/${ctx.case_id}?demoSection=court`,
      icon: 'court',
    },
    {
      id: 'inbox',
      title: '收件箱与 5 类材料包',
      subtitle: '一张网 5 条送达（含未识别/已归位）、IMAP 5 条、5 种状态材料包',
      badge: '三来源',
      href: '/material-prep',
      icon: 'inbox',
    },
    {
      id: 'projects',
      title: '项目总览与程序链',
      subtitle: '7 个项目覆盖一审→二审→执行程序链、已归档、非诉未签/在办与常法顾问',
      badge: '7 项目',
      href: '/projects',
      icon: 'projects',
    },
    {
      id: 'archive',
      title: '归档工作台（特批 2 层）',
      subtitle: '20 项诉讼归档清单、必填项全绿与 5 类真实归档产物',
      badge: '20 项清单',
      href: `/projects/${ctx.contract_id}?demoSection=archive`,
      icon: 'archive',
    },
    {
      id: 'final-pdf',
      title: 'Final 案卷合订本（真 PDF）',
      subtitle: ctx.final_archive_pdf_name ?? '5-Final案卷材料.pdf（封面+登记表+目录+全套案卷）',
      badge: ctx.has_final_archive_pdf ? '已生成' : '待生成',
      href: '#final-pdf',
      icon: 'pdf',
      isPdf: true,
    },
  ]

  const handleOpenCard = async (card: LiveDestination) => {
    if (card.isPdf) {
      setOpeningPdf(true)
      const url = await fetchFinalArchivePdfUrl()
      setOpeningPdf(false)
      if (url) {
        window.open(url, '_blank', 'noopener,noreferrer')
      }
      return
    }
    window.location.assign(card.href)
  }

  const backToStep = () => {
    setDemoMode('step')
    window.location.assign('/demo/litigation')
  }

  return (
    <div className="min-h-screen bg-secondary/30 pb-20">
      <div className="mx-auto w-[min(1140px,94vw)] pt-6">
        <div className="flex flex-wrap items-center gap-3 rounded-[14px] border border-border bg-card px-5 py-4">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="rounded-full bg-foreground px-2.5 py-0.5 text-[10.5px] font-semibold text-background">
                自由查看 · Live
              </span>
              <span className="font-mono text-[11px] text-muted-foreground">
                库：{ctx.db_name} · 软闸门已启用（越界提醒 + 写库二次确认）
              </span>
            </div>
            <h1 className="mt-1.5 text-[18px] font-semibold tracking-tight text-foreground">
              法穿 SI Copilot · 诉讼线终态展厅
            </h1>
            <p className="mt-0.5 text-[12px] text-muted-foreground">
              点击任意卡片直接进入真实业务页面（无演示条遮挡）；按 Esc 或右下角「回演示」随时回到 20 步讲台。
            </p>
          </div>
          <button
            type="button"
            onClick={backToStep}
            className="ml-auto inline-flex items-center gap-1.5 rounded-full bg-foreground px-4 py-2 text-[12px] font-medium text-background hover:opacity-90"
          >
            <ArrowLeft className="size-3.5" />
            返回 20 步演示台
          </button>
        </div>

        {ctxMissing ? (
          <div
            role="alert"
            className="mt-3 rounded-[10px] border border-status-red/40 bg-status-red-bg px-3.5 py-2.5 text-[12px] text-status-red"
          >
            {DEMO_CONTEXT_MISSING_MESSAGE}——下面卡片里的项目/案件/材料包 ID 还是占位值，点进去是空包。
          </div>
        ) : null}

        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {cards.map((card) => (
            <button
              key={card.id}
              type="button"
              onClick={() => void handleOpenCard(card)}
              disabled={card.isPdf && openingPdf}
              className="group flex flex-col rounded-[12px] border border-border bg-card p-4 text-left transition-all hover:border-foreground/40 hover:shadow-md disabled:opacity-60"
            >
              <div className="flex items-center gap-2">
                <span className="grid size-8 place-items-center rounded-[8px] bg-secondary group-hover:bg-foreground/10">
                  {renderIcon(card.icon)}
                </span>
                <span className="ml-auto rounded-full border border-border bg-secondary/60 px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                  {card.badge}
                </span>
              </div>
              <div className="mt-3 text-[13.5px] font-semibold text-foreground">{card.title}</div>
              <p className="mt-1 line-clamp-3 text-[11.5px] leading-relaxed text-muted-foreground">
                {card.subtitle}
              </p>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
