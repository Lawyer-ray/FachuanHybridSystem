/**
 * 输入区右端的动作组：常规态是一个发送钮，流式中换成「插话 / 追问 / 停止生成」。
 *
 * 从 Composer 拆出（后者贴着 350 行软红线）：本文件只管「这一排放哪几个按钮、
 * 各自什么时候可点」；状态与提交动作全部由 Composer 的 hook 算好后传进来，
 * 这里不碰 store、不发请求。
 *
 * 尺寸与定位都跟着输入区的容器查询走（`@min-[480px]` 量的是 Composer 上
 * `@container` 的净宽，见 Composer 文件头的「布局」）：
 *
 * - 窄容器（手机 / 拖到最小的面板）：按钮 32px（手指），整排 `order-2` 与输入框
 *   同一排、贴右；
 * - 宽容器：按钮回落 28px（鼠标），`order` 复位，回到「工具条｜输入框｜发送钮」
 *   这一排的行尾。
 *
 * 两个定位（order / 尺寸）都写在本组件的外壳与常量上：Composer 只负责给整排
 * 摆位置，不再各写一份。
 */

import { ArrowUp, Square } from 'lucide-react'

/** 流式中的「插话 / 跟进」：次要动作，描边胶囊；窄容器高 32px、宽容器 28px；触屏 44px */
const QUEUE_ACTION_BUTTON_CLASS =
  'flex h-8 flex-none items-center rounded-full border border-border bg-secondary/60 px-2 text-meta font-medium text-foreground transition-colors hover:bg-secondary disabled:opacity-40 @min-[480px]:h-7 pointer-coarse:h-11 pointer-coarse:px-3'
/** 停止生成：主色实底，与发送钮同一个位置；触屏 44px */
const STOP_BUTTON_CLASS =
  'flex h-8 w-8 flex-none items-center justify-center rounded-full bg-foreground text-background transition-opacity hover:opacity-85 @min-[480px]:h-7 @min-[480px]:w-7 pointer-coarse:h-11 pointer-coarse:w-11'
const SEND_BUTTON_CLASS =
  'copilot-send flex h-8 w-8 flex-none items-center justify-center rounded-full disabled:opacity-30 disabled:shadow-none @min-[480px]:h-7 @min-[480px]:w-7 pointer-coarse:h-11 pointer-coarse:w-11'

export function ComposerActions({
  streaming,
  onSubmit,
  onSubmitFollowUp,
  onStop,
  steerEnabled,
  hasDraft,
  steering,
  sendDisabled,
  uploading,
  bgMode,
}: {
  /** 本轮正在跑：右端换成停止钮（+ 可插话时的「插话 / 追问」） */
  streaming: boolean
  /** 常规态点击 = 发送；流式中「插话」也走它 */
  onSubmit: () => void
  /** 流式中「追问」：本轮结束后自动发出去 */
  onSubmitFollowUp: () => void
  onStop: () => void
  /** 后端支持运行中插话（`BackendCapabilities.steer`） */
  steerEnabled: boolean
  /** 草稿非空：流式里空草稿不摆「插话 / 追问」，只留停止钮 */
  hasDraft: boolean
  /** 插话/追问正在送达（两枚按钮一起置灰） */
  steering: boolean
  /** 发送钮禁用：上传中 / 发送中 / 输入框空无一物 */
  sendDisabled: boolean
  /** 附件上传中（只用于悬停提示，别让用户以为点了没反应） */
  uploading: boolean
  /** 后台任务模式：发送钮的语义从「发送」变成「提交后台任务」 */
  bgMode: boolean
}) {
  return (
    <div className="order-2 flex flex-none items-center gap-1 @min-[480px]:order-none">
      {streaming ? (
        <>
          {steerEnabled && hasDraft && (
            <>
              <button
                type="button"
                className={QUEUE_ACTION_BUTTON_CLASS}
                disabled={steering}
                onClick={onSubmit}
                aria-label="插话"
                title="插话补充指令（当前步骤完成后立即生效，Enter）"
              >
                插话
              </button>
              <button
                type="button"
                className={QUEUE_ACTION_BUTTON_CLASS}
                disabled={steering}
                onClick={onSubmitFollowUp}
                aria-label="追问"
                title="本轮结束后自动追问"
              >
                追问
              </button>
            </>
          )}
          <button type="button" className={STOP_BUTTON_CLASS} onClick={onStop} aria-label="停止生成" title="停止生成（已生成部分会保留）">
            <Square className="h-3 w-3 fill-current" />
          </button>
        </>
      ) : (
        <button
          type="button"
          className={SEND_BUTTON_CLASS}
          onClick={onSubmit}
          disabled={sendDisabled}
          aria-label={bgMode ? '提交后台任务' : '发送'}
          title={uploading ? '附件上传中…' : undefined}
        >
          <ArrowUp className="h-3.5 w-3.5" strokeWidth={2.5} />
        </button>
      )}
    </div>
  )
}
