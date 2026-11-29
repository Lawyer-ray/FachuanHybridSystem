import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { bindContractFolder } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { FolderBrowseTree } from './FolderBrowseTree'

/**
 * 绑定 / 改绑合同文件夹：Finder 式的目录选择。
 *
 * ═══ 为什么不是一个路径输入框 ═══
 * 律师记不住 `/Users/xxx/新工作/200-诉讼/2026.11.25-[民商事]…`，手抄错一个字就得到
 * 「路径不存在」；而最常见的诉求是「改绑到隔壁那个案子的文件夹」——以前除了手抄
 * 无路可走。现在可逐层展开、点一行即选中。
 *
 * ═══ 输入框为什么保留 ═══
 * 两件事：粘贴路径直接跳过去（Enter / 转到）；以及**提交的值永远等于框里看得见的
 * 那个路径**（选中一行会回填进来）。避免「树里高亮的是 A、提交的却是 B」这种
 * 改绑最怕的错配——改绑错了会牵连产物读写，不是刷新一下就能恢复的。
 *
 * 弹窗由调用方按需挂载（`{open && <ContractFolderBindDialog/>}`），所以这里不需要
 * 开关态与重置逻辑：每次打开都是干净的初始状态。
 */
export function ContractFolderBindDialog({
  contractId,
  currentPath,
  onClose,
}: {
  contractId: number
  /** 当前已绑定路径（null = 还没绑过）。选择器从这里展开，上去一级就能看到邻居 */
  currentPath: string | null
  onClose: () => void
}) {
  const qc = useQueryClient()
  const bound = Boolean(currentPath)
  const [root, setRoot] = useState<string | null>(currentPath)
  const [selected, setSelected] = useState(currentPath ?? '')
  const [draft, setDraft] = useState(currentPath ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const target = draft.trim()

  /** 把框里的路径当新的根：树跳过去，选中也跟过去（转到的就是选中的） */
  function jumpToDraft() {
    if (!target) return
    setRoot(target)
    setSelected(target)
  }

  /** 上一级 = 根与选中都上移；否则父目录只被「路过」，没法被选中 */
  function goUp(parentPath: string) {
    setRoot(parentPath)
    setSelected(parentPath)
    setDraft(parentPath)
  }

  function pick(path: string) {
    setSelected(path)
    setDraft(path)
  }

  async function submit() {
    if (!target || busy) return
    setBusy(true)
    setError(null)
    try {
      await bindContractFolder(contractId, target)
      toast.success(bound ? '已改绑合同文件夹' : '已绑定合同文件夹')
      // 绑定变了：绑定信息与整棵目录树都要重拉，否则右栏还指着旧目录
      void qc.invalidateQueries({ queryKey: workbenchKeys.contractFolderBinding(contractId) })
      void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries('contract', contractId) })
      onClose()
    } catch (e) {
      setError(errMessage(e, '绑定失败，请检查路径是否存在'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && !busy && onClose()}>
      <DialogContent className="sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>{bound ? '改绑合同文件夹' : '绑定合同文件夹'}</DialogTitle>
          <DialogDescription>
            选这台机器上卷宗所在的目录：展开可以看到下一层，点一行即选中；也可以直接粘贴绝对路径。
            绑定后右栏这里显示目录树，产物（起诉状、证据目录…）也从这里读写。
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2">
          <Input
            aria-label="文件夹路径"
            autoFocus
            value={draft}
            placeholder={currentPath ?? '例：/Users/xxx/新工作/200-诉讼/2026.11.16-[民商事]某某诉某某案'}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                jumpToDraft()
              }
            }}
          />
          <Button variant="outline" onClick={jumpToDraft} disabled={!target}>
            转到
          </Button>
        </div>

        <div className="max-h-[320px] min-h-[180px] overflow-y-auto rounded-[8px] border border-border p-1">
          <FolderBrowseTree rootPath={root} selectedPath={selected} onSelect={pick} onNavigateUp={goUp} />
        </div>

        {error && <p className="text-[12px] text-status-red">{error}</p>}

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button onClick={() => void submit()} disabled={busy || !target}>
            {busy && <Loader2 className="mr-1 size-3.5 animate-spin" />}
            {bound ? '改绑' : '绑定'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
