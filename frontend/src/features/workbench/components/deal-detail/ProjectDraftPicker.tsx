import { Link } from 'react-router'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

import type { DealCase } from '../../types'
import { caseDetail } from '@/app/paths'
import { StateDot } from './ui'

/**
 * 「生成文书」的案件选择弹窗：项目页下可以挂多案，而文书起草按案件走（DraftDialog
 * 需要 case_id 才能落到案件文件夹）；项目页不再内嵌案件卡，所以这里先把律师导到
 * 对应案件详情页，再在那边用同一套起草入口。
 */
export function ProjectDraftPicker({
  open,
  cases,
  projectId,
  onClose,
}: {
  open: boolean
  cases: DealCase[]
  projectId: number
  onClose: () => void
}) {
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-[440px]">
        <DialogHeader>
          <DialogTitle>选择要生成文书的案件</DialogTitle>
          <DialogDescription>
            文书按案件起草：点一案进入案件页，在页头点「＋ 生成文书」即可。
          </DialogDescription>
        </DialogHeader>
        <ul className="space-y-1.5 pt-1">
          {cases.map((c) => (
            <li key={c.id}>
              <Link
                to={caseDetail(c.id, projectId)}
                onClick={onClose}
                className="flex w-full items-center gap-2 rounded-card border border-border px-3 py-2 text-left text-small transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11"
              >
                <StateDot state={c.done ? 'done' : 'cur'} size={7} />
                <span className="flex-none font-[620] text-secondary-foreground">{c.proc}</span>
                <span className="min-w-0 flex-1 truncate text-muted-foreground">{c.name}</span>
              </Link>
            </li>
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
