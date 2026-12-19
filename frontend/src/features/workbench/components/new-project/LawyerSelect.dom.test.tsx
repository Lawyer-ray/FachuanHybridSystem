// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import type { LawyerQuery } from '../../api/contract'
import { LeadLawyerPicker } from './LeadLawyerPicker'

function lawyer(id: number) {
  return { id, real_name: `测试候选${id}`, phone: null, license_no: null, law_firm_name: null }
}

it('万人目录：翻页与搜索时保留页外已选人，始终只渲染一页选项', async () => {
  const source = vi.fn(async ({ ids, search, beforeId, limit }: LawyerQuery) => {
    if (ids) return ids.map(lawyer)
    if (search) return [lawyer(9)]
    return Array.from({ length: limit ?? 0 }, (_, i) => lawyer((beforeId ?? 10001) - i - 1))
  })
  const onChange = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = (id: number | null) => (
    <QueryClientProvider client={client}>
      <LeadLawyerPicker lawyers={source} value={id} onChange={onChange} />
    </QueryClientProvider>
  )
  const { rerender } = render(view(null))
  await screen.findByRole('option', { name: /测试候选10000/ })
  rerender(view(1))
  await screen.findByRole('option', { name: '测试候选1 · #1' })
  fireEvent.click(screen.getByText('下一页'))
  await screen.findByRole('option', { name: /测试候选9970/ })
  expect(source).toHaveBeenCalledWith(expect.objectContaining({ beforeId: 9971, limit: 31 }))
  expect(screen.getAllByRole('option')).toHaveLength(31)
  expect(screen.queryByRole('option', { name: /测试候选10000/ })).toBeNull()
  fireEvent.change(screen.getByLabelText('搜索主办律师'), { target: { value: '测试候选9' } })
  await waitFor(() => expect(source).toHaveBeenCalledWith(expect.objectContaining({ search: '测试候选9', beforeId: undefined })))
  await screen.findByRole('option', { name: '测试候选9 · #9' })
  expect((screen.getByLabelText('主办律师') as HTMLSelectElement).value).toBe('1')
  expect(onChange).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('主办律师'), { target: { value: '9' } })
  expect(onChange).toHaveBeenCalledWith(9)
})
