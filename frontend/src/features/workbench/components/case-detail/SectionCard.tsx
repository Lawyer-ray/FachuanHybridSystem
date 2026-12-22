import type { ReactNode } from 'react'

import { RailSection } from '../deal-detail/ui'

/**
 * 案件详情页各信息卡的统一外壳（圆角面板 + 小标题行）。
 * 平面：只有 1px 边与底色，不带阴影；标题走 10 号大写灰字（V8 的 `.sec` 语法）。
 */
export function SectionCard({
  title,
  action,
  children,
}: {
  title: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="rounded-panel border border-border bg-card">
      <RailSection title={title} action={action}>
        {children}
      </RailSection>
    </section>
  )
}
