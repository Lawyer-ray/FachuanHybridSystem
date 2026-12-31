import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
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

import {
  bindCaseFolder,
  bindContractFolder,
  browseCaseFolders,
  browseContractFolders,
  getCaseContractFolderPath,
  type FolderOwnerKind,
} from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { FolderBrowseTree } from './FolderBrowseTree'

/** 外层成对引号映射：与后端 `normalize_folder_path` 同一口径，只剥首尾配对引号 */
const OUTER_QUOTE_PAIRS: Record<string, string> = {
  "'": "'",
  '"': '"',
  '`': '`',
  '‘': '’',
  '“': '”',
  '「': '」',
  '『': '』',
  '＂': '＂',
}

/**
 * 清理粘贴路径：去首尾空白，反复剥掉成对包裹的外层引号（终端 / Finder 复制常见）。
 * 未闭合引号或位于路径中间的引号原样保留，仍交给后端校验。
 */
function normalizeFolderPathInput(raw: string): string {
  let value = raw.trim()
  while (value.length >= 2) {
    const closing = OUTER_QUOTE_PAIRS[value.charAt(0)]
    if (!closing || value.charAt(value.length - 1) !== closing) break
    const inner = value.slice(1, -1).trim()
    if (!inner) return ''
    value = inner
  }
  return value
}

/**
 * 绑定 / 改绑**绑定文件夹**（项目=合同 / 子项目=案件）：Finder 式的目录选择。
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
 *
 * ═══ 换目录为什么不能直接 setRoot ═══
 * 直接换根时新一层立刻处于 pending，旧列表被卸载成一行「读取中…」——
 * 这就是「点上一级会闪一下」的来源（实测 t+5ms 列表清空、t+250ms 才回来）。
 * 所以换根一律走 `switchRoot`：**先把目标层取进缓存，再一次性提交
 * root / selected / draft**，旧列表一直显示到新数据就位，中间没有空帧。
 * 列表区同时改成固定高度：内容多少都不再改变弹窗尺寸，不会跟着“胀一下”。
 */
export function FolderBindDialog({
  kind,
  ownerId,
  currentPath,
  onClose,
  onBound,
}: {
  /** 绑的是项目（合同）还是子项目（案件）：决定端点、缓存键与文案 */
  kind: FolderOwnerKind
  /** 合同 id 或案件 id */
  ownerId: number
  /** 当前已绑定路径（null = 还没绑过）。选择器从这里展开，上去一级就能看到邻居 */
  currentPath: string | null
  onClose: () => void
  /** 绑定成功后先告诉调用方（案件卡拿它自动切到「文件夹」视图），再关弹窗 */
  onBound?: () => void
}) {
  const qc = useQueryClient()
  const bound = Boolean(currentPath)
  const isCase = kind === 'case'
  const label = isCase ? '案件文件夹' : '合同文件夹'
  /** 浏览端点跟着对象类型走（合同侧管理员口径 / 案件侧登录即可），见 api/folder.ts */
  const browse = isCase ? browseCaseFolders : browseContractFolders

  /**
   * 没绑过的案件：选择器直接从**项目（合同）文件夹**那一层展开。
   * 卷宗就在项目文件夹里，从 `~/Downloads` 一路钻下去纯属折腾。
   */
  const seedQ = useQuery({
    queryKey: workbenchKeys.caseContractFolderPath(ownerId),
    queryFn: () => getCaseContractFolderPath(ownerId),
    enabled: isCase && !bound,
    staleTime: 5 * 60_000,
    retry: false,
  })
  const seedRoot = seedQ.data?.folder_path ?? null

  const [root, setRoot] = useState<string | null>(currentPath)

  // 只把树落过去，**不预选**：绑到项目文件夹本身没意义，要选的是它里面那一层
  useEffect(() => {
    if (root || !seedRoot) return
    setRoot(seedRoot)
  }, [root, seedRoot])
  const [selected, setSelected] = useState(currentPath ?? '')
  const [draft, setDraft] = useState(currentPath ?? '')
  const [busy, setBusy] = useState(false)
  /** 上一级 / 转到 正在取目标层（通常 0ms：首层加载完就预热了父目录） */
  const [navigating, setNavigating] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const target = normalizeFolderPathInput(draft)

  /**
   * 换根的唯一入口：先取数据，再一次性提交三个 state。
   *
   * 取失败也要切过去——那一层会把后端给的原因（不在允许范围 / 无权限…）
   * 显示出来，比「点了没反应」诚实。`ensureQueryData` 命中缓存时是同步
   * resolve，所以正常情况下这次换根只产生一次 render。
   */
  async function switchRoot(next: string) {
    if (!next || navigating) return
    setNavigating(true)
    try {
      await qc.ensureQueryData({
        queryKey: workbenchKeys.folderBrowse(next),
        queryFn: () => browse(next),
        staleTime: 60_000,
      })
    } catch {
      // 失败原因交给那一层自己渲染（query 缓存里已经带着 error）
    }
    setRoot(next)
    setSelected(next)
    setDraft(next)
    setNavigating(false)
  }

  /** 把框里的路径当新的根：树跳过去，选中也跟过去（转到的就是选中的） */
  function jumpToDraft() {
    if (!target) return
    if (target !== draft) setDraft(target)
    void switchRoot(target)
  }

  /** 上一级 = 根与选中都上移；否则父目录只被「路过」，没法被选中 */
  function goUp(parentPath: string) {
    void switchRoot(parentPath)
  }

  function pick(path: string) {
    setSelected(path)
    setDraft(path)
  }

  async function submit() {
    if (!target || busy) return
    if (target !== draft) setDraft(target)
    setBusy(true)
    setError(null)
    try {
      if (isCase) await bindCaseFolder(ownerId, target)
      else await bindContractFolder(ownerId, target)
      toast.success((bound ? '已改绑' : '已绑定') + label)
      // 绑定变了：绑定信息与整棵目录树都要重拉，否则界面上还指着旧目录
      void qc.invalidateQueries({
        queryKey: isCase ? workbenchKeys.caseFolderBinding(ownerId) : workbenchKeys.contractFolderBinding(ownerId),
      })
      void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries(kind, ownerId) })
      onBound?.()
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
          <DialogTitle>{(bound ? '改绑' : '绑定') + label}</DialogTitle>
          <DialogDescription>
            {/* 只留一句：树已经落在该在的那一层，其余靠点（文案多了没人读） */}
            {isCase ? '点一层即选中（已定位到项目文件夹）' : '点一层即选中；也可以粘贴绝对路径'}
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
          <Button variant="outline" onClick={jumpToDraft} disabled={!target || navigating}>
            转到
          </Button>
        </div>

        {/* 固定高度：上下钻、展开/收起都不再改变弹窗尺寸（内容变高变矮都会看着像闪一下） */}
        <div className="h-[280px] overflow-y-auto rounded-card border border-border p-1">
          <FolderBrowseTree
            kind={kind}
            rootPath={root}
            selectedPath={selected}
            onSelect={pick}
            onNavigateUp={goUp}
            navigating={navigating}
          />
        </div>

        {error && <p className="text-small text-status-red-fg">{error}</p>}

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
