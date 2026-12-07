export function DemoWatermark() {
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-[80] flex items-center gap-1.5 rounded-pill border border-status-yellow/40 bg-status-yellow-bg px-2.5 py-1 text-meta font-semibold text-status-yellow-fg shadow-sm">
      <span className="size-1.5 rounded-full bg-status-yellow" />
      演示模式 · 样例数据 · 不写入真实业务
    </div>
  )
}
