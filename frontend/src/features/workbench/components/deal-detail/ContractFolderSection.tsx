import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { getContractFolderBinding } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { FolderBindDialog } from './FolderBindDialog'
import { FolderOrganizeDialog } from './FolderOrganizeDialog'
import type { FolderEntryMutation } from './folder-tree-types'
import { FolderTree } from './FolderTree'
import { HeaderAction, SectionHead } from './ui'

/**
 * 右栏「合同文件夹」一节（诉讼页与非诉页共用）。
 *
 * **先查绑定，再决定要不要拉目录**：合同没有绑定文件夹时，`folder-entries` 会
 * 回 404——界面只是兜底成一行错误，控制台却一直有噪音，而且律师根本不知道
 * 「是没绑还是文件夹坏了」。现在未绑定就给一句话 + 一个手工绑定的入口。
 *
 * 绑定要的是**服务器上的绝对路径**（本地存储），这也是项目文件夹的真实形态：
 * 律师的卷宗就在「新工作/200-诉讼/…」这种目录里，不在我们的库里。所以选择器
 * 走 `folder-browse` 列出服务器真实目录（见 FolderBindDialog），不是
 * 在一个输入框里手抄路径。
 *
 * **节级动作只有一行**：「新建」（在树里建子目录）与「改绑定」（换绑定目录）都是
 * 这一节的动作，拆成两行时「新建」看着像树里的一项，还白占一行高度。标题行的
 * 渲染因此交给 FolderTree（它持有新建的创建态），两处标题样式保持一致。
 *
 * 节头与节级动作统一走 `ui.tsx` 的 `SectionHead` / `HeaderAction`（与案件卡
 * `FolderTree` / `CaseFolderPane` 同一套 hover 底、圆角、字号与焦点环），不再另写
 * 一份 `RailAction` + 手抄标题。
 */
export function ContractFolderSection({
  contractId,
  selectedSubpath,
  onOpenFile,
  onReviewFile,
  onFolderMutated,
  standalone = false,
}: {
  contractId: number
  /** 当前预览中的文件（树里那一行高亮） */
  selectedSubpath?: string | null
  onOpenFile?: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  onReviewFile?: (f: { subpath: string; name: string }) => void
  onFolderMutated?: (e: FolderEntryMutation) => void
  /**
   * 独占一张卡时传 true（专项页右栏顶端那张文件夹卡）。
   *
   * 本节平时是事实卡里的**一节**，所以自带一条上分隔线；当它是卡里唯一的
   * 内容时那条线就悬在卡片顶边，看着像多画了一道。只有这里随位置变，
   * 不复制一份组件。
   */
  standalone?: boolean
}) {
  const bindingQ = useQuery({
    queryKey: workbenchKeys.contractFolderBinding(contractId),
    queryFn: () => getContractFolderBinding(contractId),
    staleTime: 5 * 60_000,
  })
  const [bindOpen, setBindOpen] = useState(false)
  const [organizeOpen, setOrganizeOpen] = useState(false)
  const qc = useQueryClient()
  const binding = bindingQ.data ?? null

  return (
    <div className={standalone ? 'px-[18px] pt-[15px] pb-[15px] max-[680px]:px-3.5' : 'border-t border-border-light px-[18px] pt-3.5 pb-[15px] max-[680px]:px-3.5'}>
      {bindingQ.isPending ? (
        <>
          <SectionHead title="合同文件夹" className="mb-1" />
          {/* 右栏节是紧密形态：靠 className 收窄，不另写一份裸 spinner（那样会掉 role="status"） */}
          <LoadingBlock size="sm" text="正在读取绑定…" className="justify-start py-2 text-meta" />
        </>
      ) : bindingQ.isError ? (
        <>
          <SectionHead title="合同文件夹" className="mb-1" />
          {/* 保持本节现有的紧凑灰字样式（与同目录其余右栏节一致），只补上读屏播报 */}
          <div
            role="alert"
            className="flex flex-wrap items-center gap-2 py-1.5 text-meta text-muted-foreground"
          >
            <span>文件夹绑定读取失败</span>
            <button
              type="button"
              className="cursor-pointer rounded-tag underline underline-offset-2 outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none"
              onClick={() => void bindingQ.refetch()}
            >
              重试
            </button>
          </div>
        </>
      ) : !binding ? (
        <>
          <SectionHead
            title="合同文件夹"
            className="mb-1"
            action={<HeaderAction onClick={() => setBindOpen(true)}>＋ 绑定文件夹</HeaderAction>}
          />
          <p className="text-meta leading-[1.6] text-muted-foreground">
            这个项目还没有绑定合同文件夹——绑定后才能在这里看合同文件、发起 AI 审查。
          </p>
        </>
      ) : (
        <FolderTree
          kind="contract"
          ownerId={contractId}
          maxH="max-h-[420px]"
          title="合同文件夹"
          newFolderLabel="新建"
          headerActions={
            <>
              {/* 「AI 整理」放在节级动作里：它作用于整层目录，不是某一行 */}
              {/* 不带图标：右栏标题行只有 300 多像素，图标一挤就把「AI 整理」折成两行 */}
              <HeaderAction onClick={() => setOrganizeOpen(true)}>AI 整理</HeaderAction>
              <HeaderAction onClick={() => setBindOpen(true)}>改绑定</HeaderAction>
            </>
          }
          selectedSubpath={selectedSubpath ?? null}
          onOpenFile={onOpenFile}
          onReviewFile={onReviewFile}
          onEntryMutated={onFolderMutated}
        />
      )}

      {/* 整理完成后刷整棵树：改名/移动会成片改变路径，只刷当前层会留下旧行 */}
      {organizeOpen && (
        <FolderOrganizeDialog
          contractId={contractId}
          onClose={() => setOrganizeOpen(false)}
          onApplied={() => {
            void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries('contract', contractId) })
          }}
        />
      )}

      {/* 按需挂载：每次打开都是干净的初始状态（从当前绑定那一层展开） */}
      {bindOpen && (
        <FolderBindDialog
          kind="contract"
          ownerId={contractId}
          currentPath={binding?.folder_path ?? null}
          onClose={() => setBindOpen(false)}
        />
      )}
    </div>
  )
}
