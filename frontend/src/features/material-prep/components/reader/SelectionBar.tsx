/** 选页汇总条（原型 selbar）：底部浮条，左侧计数、中间说明、右侧操作 */

export function SelectionBar({
  count,
  cross,
  onClear,
  onApply,
}: {
  count: number
  cross: boolean
  onClear: () => void
  onApply: () => void
}) {
  return (
    // 底栏已删，浮条贴底 16px；手机收到屏宽内并允许换行（四段内容一行放不下会横向溢出屏幕）
    <div className="fixed bottom-4 left-1/2 z-[60] flex -translate-x-1/2 items-center gap-3 rounded-panel border border-border bg-card px-4 py-2 shadow-md max-[760px]:w-[calc(100vw-16px)] max-[760px]:flex-wrap max-[760px]:justify-center max-[760px]:gap-x-3 max-[760px]:gap-y-1.5 max-[760px]:px-3">
      <span className="text-body font-medium tabular-nums">{count} 页</span>
      <span className="text-small text-muted-foreground">
        {cross ? '来自多份材料，将合并为一份' : '来自同一份，将独立成一份新材料'}
      </span>

      <button type="button" onClick={onClear} className="text-small text-secondary-foreground hover:underline">
        取消选择
      </button>
      <button
        type="button"
        onClick={onApply}
        className="rounded-card bg-foreground px-3 py-1.5 text-small font-medium text-background hover:opacity-85"
      >
        {cross ? '合并为一份材料' : '独立成一份材料'}
      </button>
    </div>
  )
}
