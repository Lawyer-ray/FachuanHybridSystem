import { useQuery } from '@tanstack/react-query'

import { LoadingBlock } from '@/components/shared/AsyncState'

import { getCaseFolderBinding } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { CaseFolderPane } from '../deal-detail/CaseFolderPane'
import type { FolderEntryMutation } from '../deal-detail/folder-tree-types'
import { RailSection } from '../deal-detail/ui'

/**
 * 案件独立页的卷宗文件夹卡：查询绑定的三态（未绑定 / 可达 / 不可达）由
 * `CaseFolderPane` 自己呈现；这里只负责取绑定与在途占位。
 */
export function CaseDetailFolder({
  caseId,
  onOpenFile,
  selectedSubpath,
  onFolderMutated,
}: {
  caseId: number
  onOpenFile: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath: string | null
  onFolderMutated: (e: FolderEntryMutation) => void
}) {
  const bindingQ = useQuery({
    queryKey: workbenchKeys.caseFolderBinding(caseId),
    queryFn: () => getCaseFolderBinding(caseId),
    staleTime: 5 * 60_000,
    retry: false,
  })
  return (
    <div className="rounded-panel border border-border bg-card shadow-sm">
      <RailSection title="卷宗文件夹">
        {bindingQ.isPending ? (
          <LoadingBlock size="sm" text="正在读取案件材料…" className="justify-start py-2" />
        ) : (
          <>
            {bindingQ.isError && (
              <div className="pb-1 text-meta text-muted-foreground">
                案件文件夹状态读取失败
                <button
                  type="button"
                  className="ml-2 cursor-pointer underline underline-offset-2 hover:text-foreground"
                  onClick={() => void bindingQ.refetch()}
                >
                  重试
                </button>
              </div>
            )}
            <CaseFolderPane
              caseId={caseId}
              binding={bindingQ.data ?? null}
              onOpenFile={onOpenFile}
              selectedSubpath={selectedSubpath}
              onFolderMutated={onFolderMutated}
            />
          </>
        )}
      </RailSection>
    </div>
  )
}
