import { cn } from '@/lib/utils'

/** 演示舞台的卡片壳（与工作台 ui.tsx 的 Card 同视觉，刻意不跨 feature 深引） */
export function Panel({ className, children }: { className?: string; children: React.ReactNode }) {
  return <section className={cn('rounded-[12px] border border-border bg-card shadow-sm', className)}>{children}</section>
}
