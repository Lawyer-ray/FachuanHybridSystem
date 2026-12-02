/**
 * 外部系统 mock ②：全国法院「一张网」（人民法院在线服务网）网上立案 · 预览核对页。
 *
 * 严格按本仓库真实立案自动化代码 `backend/plugins/court_automation/filing/playwright_filing/service.py`
 * 的民事一审 6 步流程建模：
 *   1. 选择法院（为他人或公司等组织申请）
 *   2. 立案须知（已阅读同意立案须知内容 + 已准备诉状）
 *   3. 选择案由（买卖合同纠纷 · 案由码 0300）
 *   4. 上传诉讼材料（真实 6 槽位，含送达地址确认书引入签章）
 *   5. 填写案件信息（标的金额 / 原告法人 / 被告法人 / 执业律师代理人·同意电子送达=是）
 *   6. 预览核对（`_step6_preview_submit`：停在预览页，绝不代点提交）
 *
 * 顶部那条 6 步进度**快速扫一遍**（见 `PREVIEW_STEP_MS`）：一张网填报本身是几秒钟的事，
 * 所以这里只要"看得出它在一步一步走"，不做逐句讲解的节奏（6 步慢放档合计约 2.6s）。
 * 走满 6 步就停在「预览核对」——不自动提交，正文与底部红线锁止栏保持原样。
 */

import { useEffect, useState } from 'react'

import { CheckCircle2, FileText, Landmark, Lock, ShieldAlert, Terminal } from 'lucide-react'

import { DEMO_STATE_EVENT, getDemoStepIndex, pacedMs } from '../demo-mode'
import { useDemoPace } from '../use-demo-pace'

const PLAYWRIGHT_STEPS = [
  { no: 1, title: '选择法院', detail: '为他人或公司等组织申请 · 广州市黄埔区人民法院' },
  { no: 2, title: '立案须知', detail: '已阅读同意立案须知内容 · 已准备诉状' },
  { no: 3, title: '选择案由', detail: '民事一审 · 买卖合同纠纷（0300）' },
  { no: 4, title: '上传诉讼材料', detail: '6 个法定槽位全部上传（含引入签章）' },
  { no: 5, title: '填写案件信息', detail: '标的 374,928.87 · 原被告法人 · 执业律师代理人' },
  { no: 6, title: '预览核对', detail: '已停在预览页 · 系统不代点提交' },
]

/** 与 playwright_filing/service.py _step4_upload_materials 严格一致的 6 个材料槽位 */
const REAL_UPLOAD_SLOTS = [
  { idx: 0, slot: '起诉状', file: '民事起诉状（恒晟五金诉雅居家具）.pdf', pages: 4 }, // privacy-allow
  { idx: 1, slot: '当事人身份证明', file: '原告营业执照及法定代表人身份证明.pdf', pages: 2 },
  { idx: 2, slot: '委托代理人委托手续和身份材料', file: '授权委托书_律师证_所函.pdf', pages: 3 },
  { idx: 3, slot: '证据目录及证据材料', file: '证据清单（一）及45页合订证据.pdf', pages: 47 },
  { idx: 4, slot: '送达地址确认书（引入签章）', file: '送达地址确认书_已引入电子签章.pdf', pages: 2 },
  { idx: 5, slot: '其他材料', file: '财产保全申请书及计算明细表.pdf', pages: 4 },
]

const TOTAL_STEPS = PLAYWRIGHT_STEPS.length

/**
 * 单步停留时长（正常速度）。第 1 步挂载即亮，往后 5 次跳步 ≈ 1.3s（慢放档 ≈ 2.6s）。
 *
 * 为什么是 260ms：一张网填报这一段讲稿只带一句「它会一项项填好、停在预览页与」——
 * 观众需要看到"在走"，但不需要逐项等（900ms/步会变成 7 秒多的空等，把节奏拖死）。
 * 想要更慢/更快就交给演示慢放旋钮（slow ×2 / fast ×0.5），不在这种轻量动效上再留一个常量。
 */
const PREVIEW_STEP_MS = 260

/** jsdom 没有 matchMedia（`undefined`）：裸调用会炸测试，必须走可选链。 */
function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/**
 * 「重演纪元」：控制台每翻一步就变一次。
 *
 * 为什么需要它：第 10/11 步都落在同一站（`court`），`StationBody` 不重挂组件——只在挂载时
 * 演一遍的话，讲到「6 步自动填报 → 停在预览页」那一步时画面早就走完了。调用点
 * （`panels/StationPanels.tsx`）不在本次改动范围内，所以拿演示步号当 key：步号一变
 * （含切 subview 回来）就重演一遍。慢放旋钮只改节奏、不改步号，不会误触发重演。
 */
function useDemoStepEpoch(): number {
  const [epoch, setEpoch] = useState(getDemoStepIndex)

  useEffect(() => {
    const sync = () => setEpoch(getDemoStepIndex())
    window.addEventListener(DEMO_STATE_EVENT, sync)
    return () => window.removeEventListener(DEMO_STATE_EVENT, sync)
  }, [])

  return epoch
}

interface CourtPreviewMockProps {
  fields: { label: string; value: string }[]
  stopNote: string
}

function groupFields(fields: { label: string; value: string }[]) {
  const caseInfo = fields.filter((f) => ['案件类型', '案由', '受理法院', '审判程序', '是否申请保全', '代理律师'].includes(f.label))
  const parties = fields.filter((f) => f.label.startsWith('原告') || f.label.startsWith('被告') || f.label === '送达地址')
  const claims = fields.filter((f) => f.label.includes('金额') || f.label.includes('货款') || f.label.includes('违约金') || f.label.includes('受理费'))
  const used = new Set([...caseInfo, ...parties, ...claims].map((f) => f.label))
  const rest = fields.filter((f) => !used.has(f.label))
  return [
    { title: '一、案件基本信息', items: [...caseInfo, ...rest] },
    { title: '二、诉讼标的与费用核算', items: claims },
    { title: '三、原被告（法人）与执业律师代理人信息（同意电子送达：是）', items: parties },
  ].filter((g) => g.items.length > 0)
}

export function CourtPreviewMock({ fields, stopNote }: CourtPreviewMockProps) {
  const groups = groupFields(fields)
  const pace = useDemoPace()
  const stepEpoch = useDemoStepEpoch()
  const [reduced] = useState(prefersReducedMotion)
  // 已点亮到第几步（1..6）。第 6 步 = 预览核对，到站即停，不往下演提交
  const [litStep, setLitStep] = useState(() => (reduced ? TOTAL_STEPS : 1))

  // 重新进入（控制台翻回这一步）从头演：主持人可能把这一段重讲一遍
  useEffect(() => {
    setLitStep(reduced ? TOTAL_STEPS : 1)
  }, [reduced, stepEpoch])

  // 一次只排下一步：慢放旋钮中途改档，下一步立刻按新节奏走，不从头再来
  useEffect(() => {
    if (reduced || litStep >= TOTAL_STEPS) return
    const id = window.setTimeout(() => setLitStep((n) => n + 1), pacedMs(PREVIEW_STEP_MS, pace))
    return () => window.clearTimeout(id)
  }, [litStep, pace, reduced])

  return (
    <div className="overflow-hidden rounded-[8px] border border-border bg-card text-[12px] text-foreground shadow-sm">
      {/* 仿真浏览器地址栏：使用真实一张网入口 URL */}
      <div className="flex items-center gap-2 border-b border-border bg-secondary/70 px-3 py-1.5">
        <div className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-full bg-status-red/80" aria-hidden />
          <span className="size-2.5 rounded-full bg-status-yellow/80" aria-hidden />
          <span className="size-2.5 rounded-full bg-status-green/80" aria-hidden />
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-1.5 rounded-[5px] border border-border bg-background px-2.5 py-0.5 font-mono text-[11px] text-muted-foreground">
          <Lock className="size-3 shrink-0 text-status-green" aria-hidden />
          <span className="truncate">https://zxfw.court.gov.cn/zxfw/#/pagesWsla/pc/zxla/pick-case-type/index</span>
        </div>
        <span className="shrink-0 rounded-[4px] border border-status-red/30 bg-status-red-bg px-2 py-0.5 text-[10.5px] font-medium text-status-red">
          演示模拟 · 1:1 映射真实一张网脚本
        </span>
      </div>

      {/* 官方深蓝政府站抬头 + 真实 6 步进度 */}
      <div className="flex flex-wrap items-center gap-2 bg-[#0f4c81] px-3.5 py-1.5 text-white">
        <span className="grid size-5 place-items-center rounded-full bg-white/15">
          <Landmark className="size-3" aria-hidden />
        </span>
        <div>
          <div className="text-[11.5px] font-semibold leading-tight">人民法院在线服务网 · 全国法院「一张网」</div>
          <div className="text-[10px] text-sky-100/80">网上立案 · 民事一审 · 提交前最终核对预览</div>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-1 text-[10.5px] text-sky-100">
          {PLAYWRIGHT_STEPS.map((step) => {
            const done = step.no < litStep
            const current = step.no === litStep
            return (
              <span
                key={step.no}
                title={step.detail}
                aria-current={current ? 'step' : undefined}
                data-step-state={done ? 'done' : current ? 'current' : 'todo'}
                className={
                  current
                    ? 'rounded-full bg-white/95 px-2 py-0.5 text-[10px] font-semibold text-[#0f4c81]'
                    : done
                      ? 'hidden items-center gap-1 rounded-full bg-white/10 px-1.5 py-0.5 text-[10px] text-sky-100 transition-colors sm:inline-flex'
                      : 'hidden items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-sky-100/45 transition-colors sm:inline-flex'
                }
              >
                {done ? <CheckCircle2 className="size-2.5 text-emerald-300" aria-hidden /> : null}
                {step.no}.{step.title}
              </span>
            )
          })}
        </div>
      </div>

      {/* 核对表单主体 */}
      <div className="max-h-[410px] space-y-3 overflow-y-auto px-4 py-3">
        {groups.map((group) => (
          <section key={group.title}>
            <div className="mb-1 flex items-center gap-2 border-l-2 border-foreground/50 pl-2 text-[11.5px] font-semibold text-foreground">
              <span>{group.title}</span>
              <span className="font-mono text-[10.5px] font-normal text-muted-foreground">{group.items.length} 项已回填</span>
            </div>
            <dl className="grid grid-cols-1 overflow-hidden rounded-[7px] border border-border/70 sm:grid-cols-2">
              {group.items.map((field) => (
                <div key={field.label} className="grid grid-cols-[104px_1fr] border-b border-border/60 last:border-b-0 sm:[&:nth-last-child(2)]:border-b-0">
                  <dt className="border-r border-border/50 bg-secondary/30 px-2.5 py-1.5 text-[10.5px] text-muted-foreground">{field.label}</dt>
                  <dd className="break-words px-2.5 py-1.5 text-[11px] font-medium text-foreground">{field.value}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}

        {/* 与 _step4_upload_materials 严格对齐的 6 个上传槽位 */}
        <section>
          <div className="mb-1 flex items-center gap-2 border-l-2 border-foreground/50 pl-2 text-[11.5px] font-semibold text-foreground">
            <span title="1:1 对应真实脚本 _step4_upload_materials 的 6 个槽位">四、已上传诉讼材料（6 个槽位）</span>
            <span className="font-mono text-[10.5px] font-normal text-status-green">6/6 已上传</span>
          </div>
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
            {REAL_UPLOAD_SLOTS.map((item) => (
              <div
                key={item.idx}
                className="flex items-start gap-2 rounded-[6px] border border-border bg-secondary/35 px-2.5 py-1.5 text-[11px]"
              >
                <FileText className="mt-0.5 size-3.5 shrink-0 text-status-red" aria-hidden />
                <div className="min-w-0 flex-1">
                  <div className="truncate font-semibold text-foreground">{item.idx + 1}. {item.slot}</div>
                  <div className="truncate text-[10.5px] text-muted-foreground" title={item.file}>
                    {item.file} · {item.pages}P
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Playwright 自动化回执日志 */}
        <div className="flex items-center gap-2 rounded-[6px] border border-border bg-zinc-950 px-3 py-1.5 font-mono text-[11px] text-emerald-300">
          <Terminal className="size-3.5 shrink-0" aria-hidden />
          <span className="truncate">
            立案流程执行完成（已到预览页，未提交）
          </span>
        </div>
      </div>

      {/* 底部：执业红线锁止栏 */}
      <div className="flex flex-wrap items-center gap-2.5 border-t border-status-red/30 bg-status-red-bg/50 px-4 py-2.5">
        <button
          type="button"
          disabled
          className="inline-flex h-[32px] shrink-0 cursor-not-allowed items-center gap-1.5 rounded-[5px] border border-border bg-secondary px-4 text-[12px] font-semibold text-muted-foreground opacity-80"
        >
          <Lock className="size-3.5" aria-hidden />
          提交立案申请
        </button>
        <span className="inline-flex items-center gap-1 rounded-[4px] border border-status-red/40 bg-card px-2 py-0.5 text-[11px] font-semibold text-status-red">
          <ShieldAlert className="size-3.5" aria-hidden />
          执业红线 · 系统不代点提交
        </span>
        <span className="min-w-0 flex-1 text-[11.5px] font-medium text-foreground">{stopNote}</span>
      </div>
    </div>
  )
}
