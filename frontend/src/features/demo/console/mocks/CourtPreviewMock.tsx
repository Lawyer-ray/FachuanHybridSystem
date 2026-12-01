/**
 * 外部系统 mock ②：人民法院在线服务「网上立案 · 提交前预览」。
 *
 * 视觉真实感：仿广东法院网上立案政府站蓝白顶栏 + 五步官方进度条 + 21 个真实字段按官方分区排布
 * + 6 份已上传 PDF 材料条 + 醒目的「执业红线 · 系统不代点提交」锁止底栏。
 */

import { CheckCircle2, FileText, Landmark, Lock, ShieldAlert } from 'lucide-react'

const STEP_LABELS = ['选择法院', '当事人信息', '诉讼请求', '材料上传', '核对预览']

const UPLOADED_DOCS = [
  { name: '民事起诉状（恒晟五金诉雅居家具）.pdf', pages: 4 }, // privacy-allow
  { name: '起诉证据清单（14组45页）.pdf', pages: 2 },
  { name: '授权委托书.pdf', pages: 1 },
  { name: '法定代表人身份证明书.pdf', pages: 1 },
  { name: '送达地址确认书.pdf', pages: 2 },
  { name: '委托代理合同.pdf', pages: 3 },
]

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
    { title: '一、案件与管辖信息', items: [...caseInfo, ...rest] },
    { title: '二、诉讼请求与标的核算', items: claims },
    { title: '三、原被告主体与送达信息', items: parties },
  ].filter((g) => g.items.length > 0)
}

export function CourtPreviewMock({ fields, stopNote }: CourtPreviewMockProps) {
  const groups = groupFields(fields)

  return (
    <div className="overflow-hidden rounded-[8px] border border-border bg-card shadow-sm text-[12px] text-foreground">
      {/* 仿真浏览器地址栏 */}
      <div className="flex items-center gap-2 border-b border-border bg-secondary/70 px-3 py-1.5">
        <div className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-full bg-status-red/80" aria-hidden />
          <span className="size-2.5 rounded-full bg-status-yellow/80" aria-hidden />
          <span className="size-2.5 rounded-full bg-status-green/80" aria-hidden />
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-1.5 rounded-[5px] border border-border bg-background px-2.5 py-0.5 font-mono text-[11px] text-muted-foreground">
          <Lock className="size-3 shrink-0 text-status-green" aria-hidden />
          <span className="truncate">https://zxfw.court.gov.cn/wsla/case-preview?court=440112</span>
        </div>
        <span className="shrink-0 rounded-[4px] border border-status-red/30 bg-status-red-bg px-2 py-0.5 text-[10.5px] font-medium text-status-red">
          演示页 · 未连接一张网
        </span>
      </div>

      {/* 官方深蓝政府站抬头 */}
      <div className="flex flex-wrap items-center gap-2.5 bg-[#0f4c81] px-4 py-2.5 text-white">
        <span className="grid size-7 place-items-center rounded-full bg-white/15">
          <Landmark className="size-4" aria-hidden />
        </span>
        <div>
          <div className="text-[14px] font-semibold leading-tight tracking-wide">人民法院在线服务 · 广东</div>
          <div className="text-[10.5px] text-sky-100/90">网上立案 · 申请信息最终核对预览</div>
        </div>
        <div className="ml-auto flex items-center gap-1.5 text-[11px] text-sky-100">
          {STEP_LABELS.map((step, i) => {
            const current = i === STEP_LABELS.length - 1
            return (
              <span
                key={step}
                className={
                  current
                    ? 'rounded-full bg-white px-2.5 py-0.5 font-semibold text-[#0f4c81]'
                    : 'hidden items-center gap-1 rounded-full bg-white/10 px-2 py-0.5 sm:inline-flex'
                }
              >
                {!current ? <CheckCircle2 className="size-3 text-emerald-300" aria-hidden /> : null}
                {i + 1}.{step}
              </span>
            )
          })}
        </div>
      </div>

      {/* 核对表单主体 */}
      <div className="max-h-[410px] space-y-3 overflow-y-auto px-4 py-3">
        {groups.map((group) => (
          <section key={group.title}>
            <div className="mb-1.5 flex items-center gap-2 border-l-[3px] border-[#0f4c81] pl-2 text-[12px] font-semibold text-foreground">
              <span>{group.title}</span>
              <span className="font-mono text-[10.5px] font-normal text-muted-foreground">{group.items.length} 项已填</span>
            </div>
            <dl className="grid grid-cols-1 border-t border-l border-border sm:grid-cols-2">
              {group.items.map((field) => (
                <div key={field.label} className="grid grid-cols-[106px_1fr] border-r border-b border-border">
                  <dt className="bg-secondary/45 px-2.5 py-1.5 text-[11px] text-muted-foreground">{field.label}</dt>
                  <dd className="px-2.5 py-1.5 text-[11.5px] font-medium text-foreground break-words">{field.value}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}

        {/* 已上传电子材料 */}
        <section>
          <div className="mb-1.5 flex items-center gap-2 border-l-[3px] border-[#0f4c81] pl-2 text-[12px] font-semibold text-foreground">
            <span>四、已上传电子立案材料</span>
            <span className="font-mono text-[10.5px] font-normal text-status-green">6 份齐全 · 13 页</span>
          </div>
          <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
            {UPLOADED_DOCS.map((doc) => (
              <div
                key={doc.name}
                className="flex items-center gap-1.5 rounded-[5px] border border-border bg-secondary/35 px-2 py-1.5 text-[11px]"
              >
                <FileText className="size-3.5 shrink-0 text-status-red" aria-hidden />
                <span className="min-w-0 flex-1 truncate text-foreground" title={doc.name}>{doc.name}</span>
                <span className="shrink-0 font-mono text-[10px] text-muted-foreground">{doc.pages}P</span>
              </div>
            ))}
          </div>
        </section>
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
          系统不代点提交
        </span>
        <span className="min-w-0 flex-1 text-[11.5px] font-medium text-foreground">{stopNote}</span>
      </div>
    </div>
  )
}
