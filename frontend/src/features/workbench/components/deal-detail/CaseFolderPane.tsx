import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FolderPen, FolderSync } from 'lucide-react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import { generateCaseFolder } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { CaseFolderBindingInfo } from '../../types'
import { FolderBindDialog } from './FolderBindDialog'
import type { FolderEntryMutation } from './folder-tree-types'
import { FolderTree } from './FolderTree'
import { HeaderAction } from './ui'

/**
 * 案件卡（子项目 / 审级）的「文件夹」视图：三态一个组件。
 *
 * - **没绑定** → 说清楚卷宗在哪、给「＋ 绑定文件夹」入口（这里是唯一的入口：
 *   段头的 日志/文件夹 切换与绑定无关，所以没绑过的案子也点得进来看见它）
 * - **绑定了但打不开**（目录被移动/拔盘）→ 先说「路径失效」再上树。直接甩一棵
 *   空树，律师会以为卷宗丢了
 * - **绑定了** → 目录树 + 「改绑定」（树自己带「新建」，两个都是节级动作，同行）
 *
 * 绑定后自动切回本视图（`onBound`）：绑了就是要看它，不然还得再点一次「文件夹」。
 *
 * 「生成文件夹」两个入口（树头与未绑定态）都走同一个 mutation：它落盘到**合同**
 * 绑定的文件夹，所以「案件还没绑、合同已经绑」时先生成、再绑到生成出来的那一层也成立。
 * 未绑定态里它不再是第二枚全宽按钮（两枚全宽按钮互相打架），而是说明段末的文字链。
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
  const qc = useQueryClient()

  /**
   * 生成案件文件夹（模板文书按卷宗结构落盘到合同文件夹里）。
   *
   * 失败也是 200 + `success: false`，所以判定在返回值里；未绑定合同文件夹时后端回的是
   * ZIP 二进制，`generateCaseFolder` 已把那条分支转成「请先绑定文件夹」的错，不会冒出
   * 「Unexpected token」这种读不懂的 JSON 解析错。
   */
  const generate = useMutation({
    mutationFn: () => generateCaseFolder(caseId),
    onSuccess: (r) => {
      if (!r.success) {
        toast.error(r.message || '生成文件夹失败', { duration: 8000 })
        return
      }
      // 生成落在合同文件夹里：案件若正好绑到那一层，刷新后树里就能看到新目录
      void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries('case', caseId) })
      toast.success(r.message || '已生成案件文件夹', { duration: 6000 })
    },
    onError: (e) => toast.error(errMessage(e, '生成文件夹失败'), { duration: 8000 }),
  })
  const generating = generate.isPending
  /** 生成是长动作：pending 期间重入会开第二条生成（重复建目录），直接忽略 */
  const runGenerate = () => {
    if (generating) return
    generate.mutate()
  }

  return (
    <>
      {binding ? (
        <>
          {!binding.is_accessible && (
            <p className="mb-1.5 text-meta leading-[1.6] text-status-yellow-fg">
              绑定的目录现在打不开（可能被移动或拔盘）：{binding.folder_path_display}
              <button
                type="button"
                className="ml-1 cursor-pointer underline underline-offset-2 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
                onClick={() => setBindOpen(true)}
              >
                改绑定
              </button>
            </p>
          )}
          <FolderTree
            kind="case"
            ownerId={caseId}
            title="案件文件夹"
            newFolderLabel="新建"
            newFolderAriaLabel="新建文件夹"
            treeLabel="案件文件夹"
            headerActions={
              <>
                <HeaderAction onClick={runGenerate} disabled={generating}>
                  <FolderSync aria-hidden className="size-3.5 flex-none" />
                  {generating ? '生成中…' : '生成文件夹'}
                </HeaderAction>
                <HeaderAction onClick={() => setBindOpen(true)}>
                  <FolderPen aria-hidden className="size-3.5 flex-none" />
                  改绑定
                </HeaderAction>
              </>
            }
            onOpenFile={onOpenFile}
            selectedSubpath={selectedSubpath ?? null}
            onEntryMutated={onFolderMutated}
          />
        </>
      ) : (
        <>
          <p className="mb-2 text-meta leading-[1.6] text-muted-foreground">
            这个案件还没绑定文件夹。卷宗一般在项目文件夹里某一层（如 2026.04.22-[民商事]某某案），
            绑好后起诉状 / 证据目录就直接在这里读写。
            {/* 没绑案件文件夹 ≠ 生成不了：生成落的是**合同**文件夹那一层，
                案件生成后再绑进它里面即可。以前这里是一枚无边框的第二个全宽按钮，
                与主按钮上下叠着抢注意力，改成段末文字链 */}
            <button
              type="button"
              disabled={generating}
              onClick={runGenerate}
              className="ml-1 cursor-pointer underline underline-offset-2 outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60 pointer-coarse:min-h-11 pointer-coarse:px-2"
            >
              {generating ? '正在生成案件文件夹…' : '或者先生成文件夹'}
            </button>
          </p>
          <button
            type="button"
            onClick={() => setBindOpen(true)}
            className="inline-flex w-full cursor-pointer items-center justify-center rounded-card border border-dashed border-border py-2 text-meta text-muted-foreground transition-colors outline-none hover:border-ring/50 hover:bg-secondary/40 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11"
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
