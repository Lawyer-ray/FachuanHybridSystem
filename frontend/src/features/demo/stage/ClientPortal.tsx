/**
 * 客户法务视角：**复用真实客户上传页的版式**（品牌、虚线拖放区、备注、提交态）。
 *
 * 与真实页的差别只有数据来源：这里不调上传接口，文件是演示合同、备注由剧本输入；
 * 提交后进入「已提交 → AI 审查 → 律师复审 → 律师已回复」的状态机，最终展示
 * 只读的修订清单（客户看到的不是编辑器，是律师改了什么）。
 */

import { CheckCircle2, FilePlus2, Loader2, ShieldCheck, UploadCloud } from 'lucide-react'

import { BrandMark } from '@/components/shared/BrandMark'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'

import { CLIENT_REVISIONS, CONTRACT_NAME, DEMO_DEAL, LAWYER_MESSAGE } from '../fixtures'
import { DEMO_TARGETS } from '../types'

export function ClientPortal({
  attached,
  submitted,
  sent,
  confirmed,
  note,
  onNote,
  onAttach,
  onSubmit,
  reply,
  onReply,
  onConfirm,
  onOpenProject,
  aiDone,
}: {
  attached: boolean
  submitted: boolean
  /** 律师已把修订稿发回客户端 */
  sent: boolean
  confirmed: boolean
  note: string
  onNote: (v: string) => void
  onAttach: () => void
  onSubmit: () => void
  reply: string
  onReply: (v: string) => void
  onConfirm: () => void
  onOpenProject: () => void
  aiDone: boolean
}) {
  return (
    <div className="min-h-screen bg-secondary/40">
      <main className="mx-auto min-h-screen max-w-xl px-4 pb-16 pt-8 sm:px-6">
        <header className="mb-6 flex flex-col items-center gap-1.5 text-center">
          <BrandMark size="lg" />
          <p className="flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <ShieldCheck className="h-3.5 w-3.5" />
            律师专用材料收取通道
          </p>
        </header>

        <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(0,0,0,.04)] sm:p-6">
          <div className="mb-6">
            <h1 className="text-lg leading-snug font-semibold">{DEMO_DEAL.client}</h1>
            <p className="mt-1.5 text-sm text-secondary-foreground">张律师 · 某精密制造（苏州）有限公司 · 常年法律顾问</p>
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border bg-secondary/40 px-3 py-2.5 text-[11.5px] text-muted-foreground">
              <span>
                服务期 {DEMO_DEAL.from} → {DEMO_DEAL.to}
              </span>
              <span>主办 张律师</span>
              <button
                type="button"
                data-demo={DEMO_TARGETS.clientProject}
                onClick={onOpenProject}
                className="ml-auto text-[11.5px] font-semibold text-status-blue underline underline-offset-4 hover:opacity-80"
              >
                查看项目详情 →
              </button>
            </div>
            <p className="mt-3 rounded-lg border border-border bg-secondary/60 px-3 py-2 text-sm leading-6">
              请上传需要审查的合同，并说明项目背景（服务商、地点、你最关心的风险点）。律师收到后会先让 AI 初审，再由律师复审，修订稿会回到这个页面。
            </p>
          </div>

          {!sent ? (
            <>
              <section
                role="button"
                tabIndex={0}
                aria-label="选择要上传的合同"
                data-demo={DEMO_TARGETS.clientUpload}
                className={cn(
                  'cursor-pointer rounded-xl border-2 border-dashed px-4 py-10 text-center transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
                  attached ? 'border-status-green/50 bg-status-green-bg/40' : 'border-zinc-300 hover:border-zinc-400',
                )}
                onClick={onAttach}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onAttach()
                  }
                }}
              >
                <UploadCloud className="mx-auto mb-3 h-8 w-8 text-muted-foreground" aria-hidden />
                <p className="text-sm font-medium">{attached ? '已选择 1 份合同，可提交' : '点击选择文件，或把文件拖到这里'}</p>
                <p className="mt-2 text-xs text-muted-foreground">支持 PDF / Word / Excel / PPT / 图片 / 压缩包；单个文件 ≤ 50MB</p>
              </section>

              {attached && (
                <ul className="mt-4 space-y-2">
                  <li data-demo={DEMO_TARGETS.clientFile} className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2 text-sm">
                    <span className="min-w-0 truncate">{CONTRACT_NAME}</span>
                    <span className="shrink-0 text-xs text-muted-foreground">84 KB · 中英双语</span>
                  </li>
                </ul>
              )}

              <div className="mt-4">
                <Textarea
                  data-demo={DEMO_TARGETS.clientRemark}
                  aria-label="给律师的留言"
                  value={note}
                  maxLength={500}
                  onChange={(e) => onNote(e.target.value)}
                  placeholder="给律师的备注（选填），如：这是对方发来的合同，请重点看外籍保安和仲裁条款"
                  className="min-h-[96px]"
                />
              </div>

              <Button
                data-demo={DEMO_TARGETS.clientSubmit}
                className="mt-4 w-full"
                size="lg"
                disabled={!attached || submitted}
                onClick={onSubmit}
              >
                {submitted ? <CheckCircle2 className="h-4 w-4" /> : <FilePlus2 className="h-4 w-4" />}
                {submitted ? '已提交' : attached ? '提交 1 个文件' : '请先选择文件'}
              </Button>

              {submitted && (
                <div data-demo={DEMO_TARGETS.clientStatus} className="mt-4 rounded-lg border border-status-green/30 bg-status-green-bg px-3 py-2.5 text-sm text-status-green">
                  <p className="flex items-center gap-1.5 font-semibold">
                    <CheckCircle2 className="h-4 w-4" /> 已提交 1 份材料
                  </p>
                  <p className="mt-1 text-[12px] text-status-green/90">
                    {aiDone ? 'AI 初审完成，律师正在复审；修订稿会回到这个页面。' : 'AI 正在初审，律师稍后复审；修订稿会回到这个页面。'}
                    {!aiDone && <Loader2 className="ml-1 inline h-3 w-3 animate-spin" aria-hidden />}
                  </p>
                </div>
              )}
            </>
          ) : (
            <div data-demo={DEMO_TARGETS.clientReview}>
              <div className="rounded-lg border border-status-green/30 bg-status-green-bg px-3 py-2.5 text-sm text-status-green">
                <p className="font-semibold">律师已回复修订稿</p>
                <p className="mt-1 text-[12px] leading-[1.6]">{LAWYER_MESSAGE}</p>
              </div>

              <section data-demo={DEMO_TARGETS.clientRevisions} className="mt-4 space-y-3">
                <h2 className="text-sm font-semibold">律师改了什么（{CLIENT_REVISIONS.length} 处）</h2>
                {CLIENT_REVISIONS.map((r) => (
                  <div key={r.id} className="rounded-lg border border-border px-3 py-2.5">
                    <div className="text-[12px] font-semibold">{r.clause}</div>
                    <p className="mt-1 text-[11.5px] leading-[1.6]">
                      <span className="bg-status-red-bg text-status-red line-through">{r.original}</span>
                      <span className="mx-1 text-muted-foreground">→</span>
                      <span className="bg-status-green-bg text-status-green">{r.suggested}</span>
                    </p>
                    <p className="mt-1 text-[10.5px] text-muted-foreground">{r.note}</p>
                  </div>
                ))}
              </section>

              <div className="mt-4">
                <Textarea
                  data-demo={DEMO_TARGETS.clientReply}
                  aria-label="回复律师"
                  value={reply}
                  maxLength={500}
                  onChange={(e) => onReply(e.target.value)}
                  placeholder="回复律师（例：第 4 条和第 7 条都没问题，可以定稿）"
                  className="min-h-[80px]"
                />
              </div>
              <Button
                data-demo={DEMO_TARGETS.clientConfirm}
                className="mt-3 w-full"
                size="lg"
                disabled={confirmed}
                onClick={onConfirm}
              >
                {confirmed ? <CheckCircle2 className="h-4 w-4" /> : null}
                {confirmed ? '已确认收到' : '确认收到，无异议'}
              </Button>
              {confirmed && (
                <p className="mt-3 flex items-center gap-1.5 text-sm text-status-green">
                  <CheckCircle2 className="h-4 w-4" /> 已回复律师，本次审查完成
                </p>
              )}
            </div>
          )}

          <footer className="mt-10 text-center text-xs text-muted-foreground">
            本链接由律师一对一发送，请勿转发他人 · 演示页面不写入真实业务库
          </footer>
        </div>
      </main>
    </div>
  )
}
