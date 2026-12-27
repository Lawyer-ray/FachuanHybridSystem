import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import { deleteCaseAssignment } from '../../api'
import type { CaseListItem } from '../../types'
import { SectionCard } from './SectionCard'

/* ───────────────────────── 办案律师 ───────────────────────── */

export function LawyersCard({ raw, onChanged }: { raw: CaseListItem; onChanged: () => void }) {
  const assignments = raw.assignments ?? []
  const remove = useMutation({
    mutationFn: (id: number) => deleteCaseAssignment(id),
    onSuccess: () => {
      toast.success('已取消指派')
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '取消指派失败')),
  })
  return (
    <SectionCard title={`办案律师 · ${assignments.length}`}>
      {assignments.length === 0 ? (
        <p className="text-small text-muted-foreground/70">还没有指派律师。</p>
      ) : (
        <ul className="space-y-1">
          {assignments.map((a) => (
            <li key={a.id ?? a.lawyer} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-small">
              <span className="font-[600] text-secondary-foreground">
                {a.lawyer_detail?.real_name || a.lawyer_detail?.username || `律师 #${a.lawyer}`}
              </span>
              {a.lawyer_detail?.phone && (
                <span className="text-meta text-muted-foreground tabular-nums">{a.lawyer_detail.phone}</span>
              )}
              {a.id != null && (
                <button
                  type="button"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(a.id as number)}
                  className="ml-auto flex-none text-meta text-muted-foreground/70 transition-colors hover:text-status-red-fg disabled:opacity-50 pointer-coarse:min-h-11 pointer-coarse:px-2"
                >
                  取消指派
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-1.5 text-micro text-muted-foreground/60">指派/变更律师在项目页「编辑项目」里做（需管理员权限）。</p>
    </SectionCard>
  )
}
