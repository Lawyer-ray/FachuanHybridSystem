import { useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { FileUp, Link2, Loader2, Sparkles, X } from 'lucide-react'
import { toast } from 'sonner'

import { bankLitigation, projectDetail } from '@/app/paths'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { ProjectNameInput } from './ProjectNameInput'

import { analyzeContractIntake, type IntakeAnalyzeResult } from '../api/intake'
import { lookupOaGuids, previewOaProject, type OaPreviewPayload } from '../api/oa-link'
import { createBlankProject, createProjectFromDraft, createProjectFromOa, currentLawyerId } from '../api/project'

/**
 * 新建项目对话框：三种起点，一个出口。
 *
 * ═══ 为什么去掉「从示例开始」 ═══
 * 示例模板是原型期的占位能力：建出来的是**假数据**（虚构当事人、虚构金额），律师还得
 * 一条条改成真的。真要做的事只有两件——手填，或者**把手上已有的合同/案件导进来**。
 * 所以改成两个导入入口：
 *   ① **从 OA 案号**：律师常先在 OA 立好案，这里按案号把案号/当事人/金额拉回来；
 *   ② **AI 智能导入合同**：把合同文件（docx/pdf/txt）拖进来，LLM 解析后回填表单。
 *
 * ═══ 三者关系 ═══
 * 不是互斥的 tab：项目名可以手填，也可以由 OA / AI 带出来；后两者谁先成功用谁，
 * 结果都只是**填表**，最终都走同一个创建出口（`POST /contracts/full`）。
 * AI 解析**不写库**（后端只落临时文件），解析错了最坏是几个字段不准。
 */
const OA_CASE_TYPE_LABEL: Record<string, string> = {
  civil: '民事诉讼',
  criminal: '刑事',
  administrative: '行政',
  labor: '劳动仲裁',
  intl: '涉外',
  advisor: '顾问',
}

export function NewProjectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)

  /* ── 从 OA 导入 ── */
  const [oaCaseNo, setOaCaseNo] = useState('')
  const [oaPreview, setOaPreview] = useState<OaPreviewPayload | null>(null)
  const [oaBusy, setOaBusy] = useState(false)
  const [oaError, setOaError] = useState<string | null>(null)

  /* ── AI 智能导入合同 ── */
  const fileRef = useRef<HTMLInputElement>(null)
  const [dragOver, setDragOver] = useState(false)
  const [aiBusy, setAiBusy] = useState(false)
  const [aiResult, setAiResult] = useState<IntakeAnalyzeResult | null>(null)
  const [aiError, setAiError] = useState<string | null>(null)

  const draft = aiResult?.draft ?? null
  const canSubmit = (name.trim().length > 0 || oaPreview != null || draft != null) && !busy && !oaBusy && !aiBusy

  async function loadFromOa() {
    const caseNo = oaCaseNo.trim()
    if (!caseNo) return
    setOaBusy(true)
    setOaError(null)
    setOaPreview(null)
    try {
      const guids = await lookupOaGuids(caseNo)
      if (guids.length === 0) {
        setOaError('OA 里没有找到这个案号对应的案件')
        return
      }
      if (guids.length > 1) {
        setOaError(`这个案号在 OA 里命中 ${guids.length} 个案件，先去「项目办理 → 同步 OA 案号」里选定一个`)
        return
      }
      const payload = await previewOaProject(guids[0]!)
      setOaPreview(payload)
      if (!name.trim()) setName(payload.name || caseNo)
    } catch (e) {
      setOaError(errMessage(e, '从 OA 读取失败'))
    } finally {
      setOaBusy(false)
    }
  }

  async function analyze(file: File) {
    setAiBusy(true)
    setAiError(null)
    setAiResult(null)
    try {
      const result = await analyzeContractIntake(file)
      setAiResult(result)
      if (!name.trim()) setName(result.draft.fields.name || result.draft.raw_title || '')
    } catch (e) {
      setAiError(errMessage(e, '解析失败'))
    } finally {
      setAiBusy(false)
    }
  }

  async function submit() {
    if (!canSubmit) return
    setBusy(true)
    try {
      const lawyerId = await currentLawyerId()

      if (draft) {
        toast.loading('正在按解析结果建项目…', { id: 'newproj' })
        const { contractId } = await createProjectFromDraft(draft, lawyerId)
        await qc.invalidateQueries({ queryKey: ['cases'] })
        toast.success('项目已创建', { id: 'newproj', duration: 4000 })
        onOpenChange(false)
        if (contractId != null) void navigate(projectDetail(contractId))
        return
      }

      if (oaPreview) {
        toast.loading('正在从 OA 建项目…', { id: 'newproj' })
        const { contractId } = await createProjectFromOa(oaPreview, lawyerId, oaCaseNo.trim())
        await qc.invalidateQueries({ queryKey: ['cases'] })
        toast.success('已从 OA 立项', { id: 'newproj', duration: 4000 })
        onOpenChange(false)
        if (contractId != null) void navigate(projectDetail(contractId))
        return
      }

      const created = await createBlankProject(name.trim(), lawyerId)
      await qc.invalidateQueries({ queryKey: ['cases'] })
      toast.success('项目已创建')
      onOpenChange(false)
      void navigate(created.contractId != null ? projectDetail(created.contractId) : bankLitigation(created.caseId))
    } catch (e) {
      toast.error(`建项目失败：${errMessage(e, '未知错误')}`, { duration: 6000 })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[620px]">
        <DialogHeader>
          <DialogTitle>新建项目</DialogTitle>
          <DialogDescription>
            手填一个名字就行；也可以把手上已有的东西导进来 —— OA 案号，或者一份合同文件。
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-4 pt-1">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="new-project-name" className="text-[12px] font-medium">
              项目名称
            </label>
            {/* 边打边给当事人 / 案由候选：这两类都是库里已有的数据，不该让人裸敲 */}
            <ProjectNameInput
              id="new-project-name"
              value={name}
              onChange={setName}
              placeholder="例：某市百货有限公司诉乙某买卖合同纠纷"
            />
          </div>

          {/* ① AI 智能导入合同：把合同文件拖进来，LLM 解析后回填 */}
          <div className="flex flex-col gap-1.5">
            <span className="flex items-center gap-1.5 text-[12px] font-medium">
              <Sparkles className="size-3.5 text-muted-foreground" />
              AI 智能导入合同（可选）
            </span>
            <div
              onDragOver={(e) => {
                e.preventDefault()
                setDragOver(true)
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault()
                setDragOver(false)
                const f = e.dataTransfer.files?.[0]
                if (f) void analyze(f)
              }}
              className={cn(
                'flex flex-col items-center justify-center gap-1 rounded-[9px] border border-dashed px-4 py-5 text-center transition-colors',
                dragOver ? 'border-foreground/50 bg-secondary/60' : 'border-border hover:border-foreground/25',
              )}
            >
              {aiBusy ? (
                <span className="flex items-center gap-2 text-[12px] text-muted-foreground">
                  <Loader2 className="size-3.5 animate-spin" /> 正在解析合同（几十秒，别关窗口）…
                </span>
              ) : (
                <>
                  <span className="text-[12.5px]">
                    把合同文件拖到这里，或{' '}
                    <button
                      type="button"
                      className="underline underline-offset-2 hover:text-foreground"
                      onClick={() => fileRef.current?.click()}
                    >
                      点击选择文件
                    </button>
                  </span>
                  <span className="text-[11px] text-muted-foreground">
                    一次一份（docx / pdf / txt）；文件只用于本次解析，不会归到项目材料里
                  </span>
                </>
              )}
            </div>
            <input
              ref={fileRef}
              type="file"
              accept=".docx,.pdf,.txt"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) void analyze(f)
              }}
            />
            {aiError && <p className="text-[11.5px] leading-[1.6] text-status-yellow">{aiError}</p>}
            {aiResult && draft && (
              <div className="rounded-[8px] border border-border bg-secondary/30 px-3 py-2">
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-[11.5px] font-[620]">
                      已解析 {aiResult.document.filename}
                      <span className="ml-1.5 font-normal text-muted-foreground">
                        {aiResult.document.char_count} 字 · {aiResult.model}
                      </span>
                    </p>
                    <p className="mt-1 text-[11px] leading-[1.55] text-muted-foreground">
                      我方 {draft.parties.filter((p) => p.suggested_role === 'PRINCIPAL').length} ·
                      对方 {draft.parties.filter((p) => p.suggested_role !== 'PRINCIPAL').length} ·
                      已匹配客户 {draft.parties.filter((p) => p.client_id != null).length}/
                      {draft.parties.length}
                      {draft.needs_review.length ? ` · 待复核：${draft.needs_review.join('、')}` : ''}
                    </p>
                    {aiResult.warnings.length > 0 && (
                      <p className="mt-1 text-[11px] leading-[1.55] text-status-yellow">{aiResult.warnings[0]}</p>
                    )}
                  </div>
                  <button
                    type="button"
                    className="flex-none text-muted-foreground/60 hover:text-foreground"
                    title="清除解析结果"
                    onClick={() => setAiResult(null)}
                  >
                    <X className="size-3.5" />
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* ② 从 OA 案号导入 */}
          <div className="flex flex-col gap-1.5">
            <span className="flex items-center gap-1.5 text-[12px] font-medium">
              <Link2 className="size-3.5 text-muted-foreground" />
              从 OA 案号导入（可选）
            </span>
            <div className="flex gap-2">
              <Input
                value={oaCaseNo}
                onChange={(e) => setOaCaseNo(e.target.value)}
                placeholder="律所 OA 案号，例：20XXOA0001"
                className="h-9"
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void loadFromOa()
                }}
              />
              <Button variant="outline" className="h-9" disabled={!oaCaseNo.trim() || oaBusy} onClick={() => void loadFromOa()}>
                {oaBusy ? <Loader2 className="size-3.5 animate-spin" /> : '查询'}
              </Button>
            </div>
            {oaError && <p className="text-[11.5px] leading-[1.6] text-status-yellow">{oaError}</p>}
            {oaPreview && (
              <div className="rounded-[8px] border border-border bg-secondary/30 px-3 py-2">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[11.5px]">
                  <span className="font-[620] text-foreground">{oaPreview.name || '（OA 无案件名）'}</span>
                  {oaPreview.case_number && <span className="text-muted-foreground">案号 {oaPreview.case_number}</span>}
                </div>
                <p className="mt-1 text-[11px] leading-[1.55] text-muted-foreground">
                  {OA_CASE_TYPE_LABEL[oaPreview.case_type ?? ''] ?? oaPreview.case_type ?? '案型未知'}
                  {' · '}我方 {oaPreview.clients.length} · 对方 {oaPreview.opponents.length}
                  {oaPreview.clients.some((c) => c.client_id == null) || oaPreview.opponents.some((c) => c.client_id == null)
                    ? '（部分当事人在本地还没有客户档案，建好后可在项目页补）'
                    : ''}
                </p>
              </div>
            )}
          </div>
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button disabled={!canSubmit} onClick={() => void submit()}>
            {busy ? <Loader2 className="size-3.5 animate-spin" /> : <FileUp className="size-3.5" />}
            创建项目
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
