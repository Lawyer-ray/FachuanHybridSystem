import { useState } from 'react'

import type { CaseFolderBindingInfo } from '../../types'
import { FolderBindDialog } from './FolderBindDialog'
import type { FolderEntryMutation } from './folder-tree-types'
import { FolderTree } from './FolderTree'
import { RailAction } from './ui'

/**
 * 案件卡（子项目 / 审级）的「文件夹」视图：三态一个组件。
 *
 * - **没绑定** → 说清楚卷宗在哪、给「＋ 绑定文件夹」入口（这里是唯一的入口：
 *   段头的 日志/文件夹 切换与绑定无关，所以没绑过的案子也点得进来看见它）
 * - **绑定了但打不开**（目录被移动/拔盘）→ 先说「路径失效」再上树。直接甩一棵
 *   空树，律师会以为卷宗丢了
 * - **绑定了** → 目录树 + 「改绑」（树自己带「新建」，两个都是节级动作，同行）
 *
 * 绑定后自动切回本视图（`onBound`）：绑了就是要看它，不然还得再点一次「文件夹」。
 *
 * 从 `CaseSection` 拆出来的原因：案件卡本体（段头 / meta / 当事人 / 时间轴）已经很长，
 * 这一段是独立的关注点（绑定态三态 + 弹窗），混在一起两边都难读。
 */
export function CaseFolderPane({
  caseId,
  binding,
  onOpenFile,
  selectedSubpath,
  onFolderMutated,
  onBound,
}: {
  caseId: number
  /** 绑定信息（`getCaseFolderBinding` 的结果；null = 没绑过） */
  binding: CaseFolderBindingInfo | null
  onOpenFile?: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath?: string | null
  onFolderMutated?: (e: FolderEntryMutation) => void
  /** 绑定成功后通知调用方（切到本视图） */
  onBound?: () => void
}) {
  const [bindOpen, setBindOpen] = useState(false)

  return (
    <>
      {binding ? (
        <>
          {!binding.is_accessible && (
            <p className="mb-1.5 text-[11.5px] leading-[1.6] text-status-yellow">
              绑定的目录现在打不开（可能被移动或拔盘）：{binding.folder_path_display}
              <button
                type="button"
                className="ml-1 cursor-pointer underline underline-offset-2 hover:text-foreground"
                onClick={() => setBindOpen(true)}
              >
                改绑
              </button>
            </p>
          )}
          <FolderTree
            kind="case"
            ownerId={caseId}
            newFolderLabel="新建"
            headerActions={<RailAction onClick={() => setBindOpen(true)}>改绑</RailAction>}
            onOpenFile={onOpenFile}
            selectedSubpath={selectedSubpath ?? null}
            onEntryMutated={onFolderMutated}
          />
        </>
      ) : (
        <>
          <p className="mb-1.5 text-[11.5px] leading-[1.6] text-muted-foreground">
            这个案件还没绑定文件夹。卷宗一般在项目文件夹里某一层（如 2026.04.22-[民商事]某某案），
            绑好后起诉状 / 证据目录就直接在这里读写。
          </p>
          <button
            type="button"
            onClick={() => setBindOpen(true)}
            className="w-full rounded-[8px] border border-dashed border-border py-2 text-[11.5px] text-muted-foreground/80 transition-colors hover:border-ring/50 hover:bg-secondary/40"
          >
            ＋ 绑定文件夹
          </button>
        </>
      )}

      {/* 按需挂载：每次打开都是干净的初始状态（从当前绑定那一层展开） */}
      {bindOpen && (
        <FolderBindDialog
          kind="case"
          ownerId={caseId}
          currentPath={binding?.folder_path ?? null}
          onBound={onBound}
          onClose={() => setBindOpen(false)}
        />
      )}
    </>
  )
}
