import { FileUp, Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'

import { ProjectNameInput } from '../ProjectNameInput'
import { OaIntakeHint } from './OaIntakeHint'
import { INTAKE_ACCEPT, reviewFieldLabel, type ContractIntakeController } from './use-contract-intake'
import type { OaIntakeController } from './use-oa-intake'

/**
 * 项目名称这一格（+ 右侧的「从合同文件识别」图标）+ 这一行下面的回话。
 *
 * ═══ 为什么只有一个输入框 ═══
 * 律师手上的起点只有两种：一句项目名，或者一个 OA 案号。以前是两个框 + 一个入口图标，
 * 等于让他先判断「我这是哪种情况」再找控件——多一次点击、多一行、多一句要解释的话。
 * 现在**案号和项目名共用一个框**：输入像案号（`looksLikeOaCaseNo`）就自动去 OA 查，
 * 查回来把内容换成案名，其余字段一并填好（`useOaIntake`）。
 *
 * ═══ 为什么这一块单独一个文件 ═══
 * 「选文件 → 上传解析 → 回填」带状态（busy / 失败原因 / 摘要），塞回对话框本体会把那个
 * 文件顶过 450 行硬红线；而这一块与「当事人 / 类型 / 阶段 / 收费」互不相干，边界干净：
 * 状态由调用方持有（对话框要拿 `busy` 锁住「创建项目」），这里只负责画。
 */
export function ProjectNameRow({
  name,
  onNameChange,
  intake,
  fileInputRef,
  oa,
}: {
  name: string
  onNameChange: (next: string) => void
  /** 上传解析的整块状态（`useContractIntake`）；`analyze` 没接上时按钮保持禁用 */
  intake: ContractIntakeController
  /** 隐藏的文件输入框（由调用方持有，`intake.open` 点它） */
  fileInputRef: React.RefObject<HTMLInputElement | null>
  /** OA 案号带出的整块状态（`useOaIntake`）；两个端点没接上时填案号就只是填名称 */
  oa: OaIntakeController
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor="new-project-name" className="text-small font-medium">
        项目名称
      </label>
      <div className="flex items-start gap-1.5">
        <div className="min-w-0 flex-1">
          <ProjectNameInput
            id="new-project-name"
            value={name}
            onChange={onNameChange}
            placeholder="例：某市百货有限公司诉乙某买卖合同纠纷，或直接填 OA 案号"
            // 案号形状的输入不查当事人 / 案由候选：那两套候选对这个值只会说「没有匹配」
            suggest={oa.caseNo == null}
            // 回车 = 立刻查（不等停手 700ms），与「停一下就自动查」不冲突
            onEnter={oa.caseNo != null ? oa.submitNow : undefined}
          />
        </div>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          aria-label="从合同文件识别"
          title="从文书识别（判决书图片 / PDF / 合同）：选一份文书，或直接把文件拖进这个窗口"
          disabled={!intake.available || intake.busy}
          onClick={intake.open}
        >
          {intake.busy ? <Loader2 className="size-3.5 animate-spin" /> : <FileUp className="size-3.5" />}
        </Button>
      </div>
      <input
        ref={fileInputRef}
        type="file"
        accept={INTAKE_ACCEPT}
        aria-label="选择合同文件"
        className="hidden"
        onChange={intake.onFileChange}
      />
      <OaIntakeHint oa={oa} />
      <IntakeHint busy={intake.busy} error={intake.error} note={intake.note} />
    </div>
  )
}

/**
 * 识别这一行的三种回话：解析中 / 失败原因 / 成功摘要。
 *
 * 摘要只报**能核对的事实**（哪份文件、多少字、哪些字段要人看一眼），不写「识别成功」
 * 这种结论句——解析出来的值是模型给的，最终以律师在表单里看到并改过的为准。
 */
function IntakeHint({
  busy,
  error,
  note,
}: {
  busy: boolean
  error: string | null
  note: ContractIntakeController['note']
}) {
  if (busy) {
    return <p className="text-meta leading-[1.6] text-muted-foreground">正在解析合同（几十秒，别关窗口）…</p>
  }
  if (error) return <p className="text-meta leading-[1.6] text-status-yellow-fg">{error}</p>
  if (!note) return null

  return (
    <div className="flex flex-col gap-0.5">
      <p className="text-meta leading-[1.6] text-muted-foreground">
        已按 {note.filename} 回填（{note.charCount} 字{note.model ? ` · ${note.model}` : ''}）
        {note.needsReview.length > 0 ? `；待复核：${note.needsReview.map(reviewFieldLabel).join('、')}` : ''}
      </p>
      {/* 全部告警都要露出来：只显示第一条时，「日期未识别」会排在「已忽略律所」后面被吞掉 */}
      {note.warnings.map((warning, index) => (
        <p key={index} className="text-meta leading-[1.6] text-status-yellow-fg">
          {warning}
        </p>
      ))}
    </div>
  )
}
