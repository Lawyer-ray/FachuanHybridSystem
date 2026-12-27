import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { createCaseNumber, deleteCaseNumber } from '../../api'
import type { CaseListItem } from '../../types'
import { caseNumberValid, normalizeCaseNumber } from './notices'
import { SectionCard } from './SectionCard'

/** 案号输入示例（虚构案号，仅占位文案） */
const CASE_NO_PLACEHOLDER = '例：（2025）粤0605民初1234号' // privacy-allow 虚构案号

/* ───────────────────────── 案号 ───────────────────────── */

export function CaseNumbersCard({ raw, caseId, onChanged }: { raw: CaseListItem; caseId: number; onChanged: () => void }) {
  const [value, setValue] = useState('')
  const add = useMutation({
    mutationFn: () => createCaseNumber(caseId, normalizeCaseNumber(value)),
    onSuccess: () => {
      toast.success('已添加案号')
      setValue('')
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '添加案号失败')),
  })
  const del = useMutation({
    mutationFn: (id: number) => deleteCaseNumber(id),
    onSuccess: () => {
      toast.success('已删除案号')
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '删除案号失败')),
  })
  const numbers = raw.case_numbers ?? []
  return (
    <SectionCard title={`案号 · ${numbers.length}`}>
      {numbers.length === 0 ? (
        <p className="text-small text-muted-foreground/70">还没有案号。立案后把案号补在这里。</p>
      ) : (
        <ul className="space-y-1">
          {numbers.map((n) => (
            <li key={n.id ?? n.number} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-small">
              <span className="min-w-0 flex-1 break-all font-[600] text-secondary-foreground tabular-nums">{n.number}</span>
              {n.remarks && <span className="text-meta text-muted-foreground">{n.remarks}</span>}
              {n.id != null && (
                <button
                  type="button"
                  disabled={del.isPending}
                  onClick={() => del.mutate(n.id as number)}
                  className="flex-none text-meta text-muted-foreground/70 transition-colors hover:text-status-red-fg disabled:opacity-50 pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:px-2"
                >
                  删除
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <form
        className="mt-2 flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!caseNumberValid(value)) return
          add.mutate()
        }}
      >
        <Input
          aria-label="新案号"
          placeholder={CASE_NO_PLACEHOLDER}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="h-8 min-w-0 flex-1 max-w-[320px]"
        />
        <Button type="submit" size="sm" variant="outline" className="flex-none" disabled={!caseNumberValid(value) || add.isPending}>
          {add.isPending ? <Loader2 className="size-3.5 animate-spin" /> : '添加案号'}
        </Button>
      </form>
    </SectionCard>
  )
}
