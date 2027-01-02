/**
 * 输入区：Enter 发送、Shift+Enter 换行；流式期间变为「停止」+ 可插话（steer）。
 * 三种提交路径：常规 Enter/发送钮 → store.send；流式中 Enter → store.steer（不改写
 * 当前输出，可整条撤回）；后台模式提交后立即返回、跑完写进会话通知。
 *
 * `/` 弹命令菜单（技能补全 `/skill:名字 ` + 内置命令；取数与分发在 use-skill-slash）、
 * `@` 弹引用菜单（案件/合同/文书/文件夹；交互态在 use-mention-menu）；底栏显示上下文水位。
 *
 * **两个菜单共用一条按键管线**：两者的 `onKeyDown` 由本文件的 `menuKeyDown` 合成一个
 * 塞进 `useComposerSubmit`，于是「IME 守卫 → Shift+Enter 放行 → 菜单是否吃掉这个键 →
 * 发送」的顺序只有一处（use-composer-submit），不可能出现「一个吃 Enter、另一个把
 * Enter 落到发送」的竞态。两者也共用同一个 token 检测器（`detectMentionToken`）与
 * 同一个草稿改写原语（`applyMention`）。
 *
 * 主题：中性灰阶，无 emoji；发送成功静默，失败由 MessageList 的错误行兜底。
 *
 * 布局：输入区自带 `@container`，按**输入区自己的净宽**（不是浏览器视口）在两
 * 种排法间切换。窄（净宽 < 480px：手机、被拖窄的面板）输入框独占一行、工具条
 * 落到它下面一行；宽则维持原来「工具条｜输入框｜发送钮」同一行。用容器查询而
 * 不是 `sm:`：桌面面板最小只有 420px（`usePanelResize` 的 `MIN_WIDTH`），与手机
 * 同病，媒体查询量不到面板宽度。
 *
 * 拆分记录：ComposerFooter / ComposerQuote / PendingChips / ComposerToolbar / ComposerActions、
 * use-composer-submit（submit + handleKeyDown + autoGrow + growTextarea /
 * MAX_COMPOSER_HEIGHT）、use-composer-intake（框选引用 / 选区预填）、
 * use-skill-slash（`/` 菜单取数 + 补全 + 光标复位）。submit 牵动 speech / slash /
 * send 三个 hook 的协调顺序，改它之前先读 use-composer-submit.ts 的文件头。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Undo2 } from 'lucide-react'
import { toast } from 'sonner'

import { applyMention, type MentionInsert, type MentionToken } from '../domain'
import { useComposerIntake } from '../hooks/use-composer-intake'
import { useDraft } from '../hooks/use-draft'
import { growTextarea, useComposerSubmit } from '../hooks/use-composer-submit'
import { useMentionMenu } from '../hooks/use-mention-menu'
import { useSkillSlash } from '../hooks/use-skill-slash'
import { useSpeechInput } from '../hooks/use-speech-input'
import { defaultAgentKind } from '../store/backends'
import { useCopilot } from '../store'
import type { CopilotScope } from '../types'
import { BackgroundRuns } from './BackgroundRuns'
import { ComposerActions } from './ComposerActions'
import { ComposerFooter } from './ComposerFooter'
import { ComposerQuote } from './ComposerQuote'
import { ComposerToolbar } from './ComposerToolbar'
import { MentionMenu } from './MentionMenu'
import { PendingChips } from './PendingChips'
import { SlashMenu } from './SlashMenu'

/** 引用候选 listbox 的 id：textarea 的 aria-controls 指向它 */
const MENTION_LISTBOX_ID = 'composer-mention-listbox'

/** 流式中的「已插话 N 条」提示条（撤回按钮在前一排，两者共用一行） */
const STEER_BAR_CLASS = 'mb-1.5 flex items-center gap-1.5 px-1 text-meta text-muted-foreground'
const REVOKE_BUTTON_CLASS = 'flex h-6 flex-none items-center gap-1 rounded-ctl px-1.5 transition-colors hover:bg-secondary hover:text-foreground'
/*
 * 窄容器的换行阈值是 480px（输入区净宽），写在下面各个 `@min-[480px]:` 类里。
 *
 * 这个数来自「同排要多少宽」：工具条（时钟 + 模型摘要 + 附件 + 语音）≈ 220–250px、
 * 发送钮 32px、三道间距 24px，再给输入框留出能显示一整句占位符的 ~160px，合计
 * 约 440–470。低于它硬挤，占位符会折成两三行、贴着麦克风竖着排（手机上的实际
 * 表现）。改工具条按钮数量、或改模型摘要的最大宽度时，回来重算这个数。
 *
 * 触摸目标也跟着这一档走：窄容器里图标钮 32px、宽容器回落 28px（鼠标精度高，
 * 不需要占那么多地方）。
 */

/**
 * @param steerEnabled 当前后端是否支持运行中插话/追问（`BackendCapabilities.steer`），由
 *   CopilotPanel 按会话/待建会话的后端能力传入；`false` 时流式中不再提示「插话补充
 *   指令」，Enter 改为明确告知等本轮结束（见 use-composer-submit）。不由本组件从 store
 *   算：已建会话的后端只存在于会话列表缓存里，那是 CopilotPanel 的数据源。
 * @param compactionEnabled 当前后端是否支持上下文压缩（`BackendCapabilities.compaction`），
 *   `false` 时隐藏 `/compact` 命令与底栏点击压缩入口。
 */
export function Composer({
  steerEnabled = true,
  compactionEnabled = true,
}: {
  steerEnabled?: boolean
  compactionEnabled?: boolean
}) {
  // 草稿按会话持久化：切会话/刷新都不丢（律师常写一整段事实，重打一遍代价很高）
  const [text, setText] = useDraft(useCopilot((s) => s.sessionId))
  const [bgMode, setBgMode] = useState(false)
  const streaming = useCopilot((s) => s.streaming)
  // 后端登录成功后要重新拉清单：那一行从置灰变可选（见 AgentLoginDialog 的 onDone）
  const loadBackends = useCopilot((s) => s.loadBackends)
  const queuedSteers = useCopilot((s) => s.queuedSteers)
  const pendingFiles = useCopilot((s) => s.pendingFiles)
  const pendingRefs = useCopilot((s) => s.pendingRefs)
  const pendingQuote = useCopilot((s) => s.pendingQuote)
  const setPendingQuote = useCopilot((s) => s.setPendingQuote)
  const uploading = useCopilot((s) => s.uploadingAttachments)
  // 发送全过程在途（建会话/上传附件期间）：与 uploading 一起置忙，堵住
  // 「上传完成 → 消息入列」这段两者都为 false 的窗口里的二次提交
  const sending = useCopilot((s) => s.sending)
  const addAttachmentFiles = useCopilot((s) => s.addAttachmentFiles)
  // 本轮跑哪几个 AI（多答）：清单 + 已选 + 默认项，「选满 4 个」由菜单自己置灰
  const backends = useCopilot((s) => s.backends)
  // 清单拉取状态：空清单要区分「正在拉 / 拉失败 / 真的没有」，别一律说「暂不可用」
  const backendsState = useCopilot((s) => s.backendsState)
  const answerAgents = useCopilot((s) => s.answerAgents)
  // 各栏的模型（与勾选分存：勾选决定跑不跑，模型决定跑哪个）
  const answerModels = useCopilot((s) => s.answerModels)
  const answerRoles = useCopilot((s) => s.answerRoles)
  const answerScopes = useCopilot((s) => s.answerScopes)
  const answerKbIds = useCopilot((s) => s.answerKbIds)
  const toggleAnswerAgent = useCopilot((s) => s.toggleAnswerAgent)
  const setAnswerModel = useCopilot((s) => s.setAnswerModel)
  const setAnswerRole = useCopilot((s) => s.setAnswerRole)
  const setAnswerScope = useCopilot((s) => s.setAnswerScope)
  const setAnswerKbIds = useCopilot((s) => s.setAnswerKbIds)
  const defaultKind = useCopilot((s) => defaultAgentKind(s.backends))
  const send = useCopilot((s) => s.send)
  const stop = useCopilot((s) => s.stop)
  const steer = useCopilot((s) => s.steer)
  const followUp = useCopilot((s) => s.followUp)
  const steering = useCopilot((s) => s.steering)
  const revokeQueuedSteers = useCopilot((s) => s.revokeQueuedSteers)
  const submitTask = useCopilot((s) => s.submitTask)
  // 业务范围与 `@` 引用（文书/文件夹取当前案件/合同的绑定文件夹）
  const context = useCopilot((s) => s.context)
  const addMention = useCopilot((s) => s.addMention)
  const clearMentions = useCopilot((s) => s.clearMentions)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  /** 光标位置：`@`/`/` 的 token 识别要的是「光标前」而不是「草稿末尾」 */
  const [caret, setCaret] = useState(0)

  /** 语音听写（Chrome/Edge 原生，zh-CN）：内容实时进草稿；onText 带 autoGrow——语音进来也要长个儿 */
  const speech = useSpeechInput({
    onText: (t) => {
      setText(t)
      requestAnimationFrame(autoGrow)
    },
  })

  // 权限拒绝这类用户必须知道原因的失败，弹一次 toast（悬停 title 太隐蔽）
  useEffect(() => {
    if (speech.error) toast.error('语音输入失败', { description: speech.error })
  }, [speech.error])

  // `/` 菜单（技能清单 + 补全）：取数与分发全在 hook，本组件只管把菜单挂到输入框上
  const slash = useSkillSlash({ text, setText, textareaRef, setCaret, compactionEnabled })

  /** 业务范围（对象形状要稳定：源列表按它 memo，变了会重拉候选） */
  const scope = useMemo<CopilotScope | undefined>(
    () => (context ? { origin: context.origin, refId: context.refId } : undefined),
    [context],
  )

  /**
   * `@` 选中：改写草稿 + 落进 pendingMentions。
   *
   * 草稿里只放人能读的 `@名字 `（`insertText`），协议块留在 `clipboardText`，
   * 由 outgoing 在发送时缀到正文后——否则一行正文被十几个不可读字符打断。
   */
  const onPickMention = useCallback(
    (insert: MentionInsert, token: MentionToken) => {
      const next = applyMention(text, token, insert)
      setText(next.text)
      addMention(insert)
      // 受控值下一帧才提交，光标必须那时再复位（现在设会被 React 覆写）
      requestAnimationFrame(() => {
        const el = textareaRef.current
        if (!el) return
        el.focus()
        el.setSelectionRange(next.caret, next.caret)
        setCaret(next.caret)
        growTextarea(el)
      })
    },
    [addMention, setText, text],
  )

  const mention = useMentionMenu({ text, caret, scope, onPick: onPickMention })

  /**
   * 菜单按键的**唯一**裁决点：先 `@` 引用菜单，再 `/` 命令菜单。
   * 返回 true = 已被菜单消费，`use-composer-submit` 会 preventDefault 并短路发送。
   */
  const menuKeyDown = (event: React.KeyboardEvent): boolean =>
    mention.onKeyDown(event) === 'consumed' || slash.onKeyDown(event)

  /**
   * 发送 + 成功清引用：`onQueued(true)` 表示消息已入列（store/turn-send.ts 那里也在此
   * 清 pendingFiles/pendingRefs）。失败时保留 chips，重试不丢引用。
   */
  const sendWithMentions = useCallback(
    async (outgoing: string, onQueued?: (sent: boolean) => void) => {
      await send(outgoing, (sent) => {
        if (sent) clearMentions()
        onQueued?.(sent)
      })
    },
    [clearMentions, send],
  )

  const { submit, submitFollowUp, handleKeyDown, autoGrow, onCompositionStart, onCompositionEnd } = useComposerSubmit({
    text, setText, textareaRef, pendingFiles, pendingRefs, pendingQuote, uploading, sending,
    streaming, steerEnabled, bgMode, setBgMode, speech, steer, followUp, submitTask,
    // 两个菜单合一个入口进提交管线：顺序与互斥只由这一处决定
    slash: { onKeyDown: menuKeyDown },
    send: sendWithMentions,
  })

  // 两条外部写入通道：框选引用（挂引用卡）与选区预填（追加文字），见 hook 文件头
  useComposerIntake({ setText, setPendingQuote, textareaRef, autoGrow })

  /** 点快捷 pill：直接替换草稿（是明确动作，别把两条指令拼在一起），光标落末尾 */
  const applyPrompt = (prompt: string) => {
    setText(prompt)
    requestAnimationFrame(() => {
      const el = textareaRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(el.value.length, el.value.length)
      autoGrow()
    })
  }

  const placeholder = speech.listening
    ? '正在听写…说完点麦克风结束，可手动修改后发送'
    : streaming
      ? steerEnabled
        ? '插话补充指令，Enter 送达当前对话…'
        : '当前后端不支持中途插话，本轮结束后再发送…'
      : bgMode
        ? '后台运行：提交后可关闭页面，跑完会在会话里通知你…'
        : '让它做什么，或问它…'
  /** 已挂附件/文件夹引用：有它们时后台任务不适用，发送钮也不算空 */
  const hasPendingAttachments = pendingFiles.length > 0 || pendingRefs.length > 0
  /** 输入框是否有内容（正文 / 附件 / 文件夹引用 / 框选引用任一） */
  const hasPayload = Boolean(text.trim()) || hasPendingAttachments || Boolean(pendingQuote)

  return (
    // `@container`：下面的 @min-[480px] 全部量「输入区净宽」而不是视口宽度
    <div className="@container flex-none border-t border-border p-2.5">
      {/* 内容限宽居中：与消息栏同宽对齐（两边都走 max-w-6xl，宽度一致不错位） */}
      <div className="mx-auto w-full max-w-6xl">
        {/* 后台还有东西在跑（断线续跑 / 子任务 / 任务式会话）：清单为空时它自己不渲染 */}
        <BackgroundRuns />
        {/* 框选引用（豆包式）：选区挂成引用条、输入框保持空白；快捷 pills 一键补指令，随消息出站 */}
        {pendingQuote && (
          <ComposerQuote quote={pendingQuote} onRemove={() => setPendingQuote(null)} onPickPrompt={applyPrompt} />
        )}
        <PendingChips />
        {streaming && queuedSteers.length > 0 && (
          <div className={STEER_BAR_CLASS}>
            <span className="min-w-0 flex-1 truncate">已插话 {queuedSteers.length} 条，将在本轮生效</span>
            <button type="button" className={REVOKE_BUTTON_CLASS} onClick={() => void revokeQueuedSteers()} aria-label="撤回插话" title="撤回已排队、尚未生效的插话">
              <Undo2 className="h-3 w-3" />
              撤回
            </button>
          </div>
        )}
        {/* 窄容器下 flex-wrap 生效：输入框（order-1）+ 发送钮（order-2）在第一排，
            工具条整排（basis-full）落到第二排；宽容器下三者的 order 复位成 DOM 顺序 */}
        <div className="relative flex flex-wrap items-end gap-2 rounded-panel border border-border bg-background px-2.5 py-1.5 shadow-sm transition-[border-color,box-shadow] duration-150 focus-within:border-foreground/30 focus-within:ring-4 focus-within:ring-foreground/10">
          {slash.open && !mention.open && (
            <SlashMenu items={slash.items} selectedIndex={slash.index} onHover={slash.setIndex} onSelect={slash.apply} />
          )}
          {mention.open && (
            <MentionMenu
              id={MENTION_LISTBOX_ID}
              groups={mention.groups}
              highlight={mention.highlight}
              onHover={mention.onHover}
              onPick={(target) => mention.pick(target)}
            />
          )}
          {/* 工具条整排换行：窄容器里它再也抢不到输入框的宽度（见文件头「布局」） */}
          <div
            data-composer-toolbar
            className="order-3 flex basis-full shrink-0 items-center gap-1.5 @min-[480px]:order-none @min-[480px]:basis-auto @min-[480px]:gap-2"
          >
            <ComposerToolbar
              bgMode={bgMode}
              onToggleBgMode={() => setBgMode((v) => !v)}
              bgToggleDisabled={streaming || hasPendingAttachments || sending}
              backends={backends}
              backendsState={backendsState}
              answerAgents={answerAgents}
              answerModels={answerModels}
              answerRoles={answerRoles}
              answerScopes={answerScopes}
              answerKbIds={answerKbIds}
              defaultAgentKind={defaultKind}
              onToggleAnswerAgent={toggleAnswerAgent}
              onSelectAnswerModel={setAnswerModel}
              onSelectAnswerRole={setAnswerRole}
              onSelectAnswerScope={setAnswerScope}
              onSelectAnswerKbIds={setAnswerKbIds}
              onRefreshBackends={() => void loadBackends()}
              // 流式中不能改：本轮已开流，改了只会让按钮与已发出的那一轮对不上
              answerDisabled={streaming || sending}
              answerHint=""
              attachDisabled={streaming || uploading || sending}
              onPickFiles={() => fileInputRef.current?.click()}
              fileInputRef={fileInputRef}
              onFilesPicked={addAttachmentFiles}
              speech={speech}
              speechBase={text}
            />
          </div>
          {/* 焦点始终在 textarea（combobox 模式）：菜单只挂 aria-activedescendant。
              不把 role 改成 combobox —— 那会让「按文本框跳转」的读屏用户找不到这个框，
              且既有测试与交互都以 textbox 为准 */}
          <textarea
            ref={textareaRef}
            value={text}
            rows={1}
            placeholder={placeholder}
            aria-autocomplete="list"
            aria-haspopup="listbox"
            aria-expanded={mention.open}
            aria-controls={mention.open ? MENTION_LISTBOX_ID : undefined}
            className="order-1 min-w-0 max-h-30 min-h-6 flex-1 resize-none bg-transparent text-body leading-relaxed text-foreground outline-none placeholder:text-muted-foreground @min-[480px]:order-none"
            onChange={(e) => {
              // 听写中手动改字：以编辑后的全文为新基线，后续听写在其后追加
              if (speech.listening) speech.rebase(e.target.value)
              setText(e.target.value)
              setCaret(e.target.selectionStart ?? e.target.value.length)
              autoGrow()
            }}
            // 点选/方向键移动光标后 token 会变：不跟踪就只在「敲字」那天才认得引用
            onSelect={(e) => setCaret(e.currentTarget.selectionStart ?? 0)}
            onKeyDown={handleKeyDown}
            onCompositionStart={onCompositionStart}
            onCompositionEnd={onCompositionEnd}
          />
          {/* 发送/停止钮：窄容器里它与输入框同排（order-2），宽容器回到行尾 */}
          <ComposerActions
            streaming={streaming}
            onSubmit={submit}
            onSubmitFollowUp={submitFollowUp}
            onStop={stop}
            steerEnabled={steerEnabled}
            hasDraft={Boolean(text.trim())}
            steering={steering}
            sendDisabled={uploading || sending || !hasPayload}
            uploading={uploading}
            bgMode={bgMode}
          />
        </div>
        <ComposerFooter bgMode={bgMode} compactionEnabled={compactionEnabled} />
      </div>
    </div>
  )
}
