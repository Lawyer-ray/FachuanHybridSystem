import type { ReactNode } from 'react'

import { RailSection } from '../deal-detail/ui'

/** 案件独立页各信息卡的统一外壳（圆角面板 + RailSection 标题行）。 */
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
    <section className="rounded-panel border border-border bg-card shadow-sm">
      <RailSection title={title} action={action}>
        {children}
      </RailSection>
    </section>
  )
}
