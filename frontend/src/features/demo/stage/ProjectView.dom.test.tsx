// @vitest-environment jsdom
/**
 * 项目页「AI 初审完成」文案：严重度分布必须由 findings 算出（与复审台 RevisionList 同口径，0 档不显示）。
 * 这里锁「文案计数 = fixture 实际分布」，写死数字必漂移。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'

import { AI_FINDINGS } from '../fixtures'
import { ProjectView } from './ProjectView'

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    {children}
  </QueryClientProvider>
)

describe('ProjectView 材料卡 AI 初审文案', () => {
  it('条数与严重度分布都由 findings 算出', () => {
    const { container } = render(
      <ProjectView note="客户留言" aiState="done" findings={AI_FINDINGS} activity={[]} onStartReview={() => undefined} />,
      { wrapper },
    )
    const text = container.textContent ?? ''
    const count = (s: string) => AI_FINDINGS.filter((f) => f.severity === s).length

    expect(text).toContain(`AI 初审完成：${AI_FINDINGS.length} 条建议`)
    expect(text).toContain(`高风险 ${count('high')}`)
    expect(text.includes('中风险')).toBe(count('medium') > 0)
    expect(text.includes('低风险')).toBe(count('low') > 0)
  })
})
