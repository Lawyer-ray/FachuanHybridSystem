export function DemoWatermark() {
  return (
    <div className="pointer-events-none fixed right-4 top-[calc(var(--app-navbar-h)+10px)] z-[80] flex items-center gap-1.5 rounded-[999px] border border-status-yellow/40 bg-status-yellow-bg px-2.5 py-1 text-[11px] font-semibold text-status-yellow shadow-sm">
      <span className="size-1.5 rounded-full bg-status-yellow" />
      演示模式 · 样例数据 · 不写入真实业务
    </div>
  )
}
