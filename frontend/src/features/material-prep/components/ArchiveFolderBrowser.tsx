import { useState } from 'react'
import { CornerLeftUp, FolderClosed } from 'lucide-react'

import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { useArchiveFolderLevel } from '../inbox/hooks/use-archive-settings'

/**
 * 归档根目录的逐层浏览（`folder-browse` 的一层一请求，不预取整棵树，也不从已存根目录起跳）。
 *
 * - 点一行 = **进入**该目录，不是选中它——选中的动作单独给一个按钮，
 *   这样「先看看里面有什么再决定」不必反复改选中态；
 * - 「选这个文件夹」把**当前这一层**写进草稿；根列表（path 为空）没有可选的路径，
 *   此时按钮禁点（后端此时返回的 path 就是空串）；
 * - 「上一级」只在后端给了 parent 时出现：已在允许范围的根上时 parent 是 null。
 *
 * 根目录不让手抄（`/Users/xxx/新工作/200-诉讼/2026.11.25-[民商事]…` 抄错一个字就是
 * 「保存了但永远不生效」），所以只能点。取数在 `use-archive-settings`。
 */
export function ArchiveFolderBrowser({ sourceId, onPick }: { sourceId: number; onPick: (path: string) => void }) {
  const [path, setPath] = useState('')
  const level = useArchiveFolderLevel(sourceId, path)

  const data = level.data
  const parent = data?.parent ?? null
  const dirs = data?.dirs ?? []

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">选择文件夹</span>
        <button
          type="button"
          onClick={() => onPick(path)}
          disabled={!path}
          className="text-[12px] text-secondary-foreground underline underline-offset-2 transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45"
        >
          选这个文件夹
        </button>
      </div>
      <div className="overflow-hidden rounded-md border border-border">
        {level.isLoading && <LoadingBlock size="sm" text="读取目录…" className="py-4" />}
        {level.isError && (
          <div className="space-y-1 p-2">
            <ErrorBlock
              error={level.error}
              fallback="目录读取失败"
              retryText="重试"
              className="px-2 py-3"
              onRetry={() => void level.refetch()}
            />
            {/* 越界 / 目录被删时重试也没用：留一条回到根列表的出口，
                否则弹窗只能关掉重开 */}
            {path && (
              <button
                type="button"
                onClick={() => setPath('')}
                className="text-[11.5px] text-muted-foreground underline underline-offset-2 hover:text-foreground"
              >
                回到根目录
              </button>
            )}
          </div>
        )}
        {!level.isLoading && !level.isError && (
          <>
            {parent != null && (
              <button
                type="button"
                title={parent}
                onClick={() => setPath(parent)}
                className="flex w-full items-center gap-1.5 border-b border-border px-2 py-1.5 text-left text-[12px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
              >
                <CornerLeftUp className="size-3.5 flex-none" aria-hidden />
                上一级
              </button>
            )}
            {dirs.length === 0 ? (
              <p className="px-2 py-2 text-[11.5px] text-muted-foreground">（这一层没有子文件夹）</p>
            ) : (
              <ul className="max-h-52 overflow-y-auto">
                {dirs.map((dir) => (
                  <li key={dir.path}>
                    <button
                      type="button"
                      title={dir.path}
                      onClick={() => setPath(dir.path)}
                      className="flex w-full items-center gap-1.5 px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-secondary"
                    >
                      <FolderClosed className="size-3.5 flex-none text-muted-foreground" aria-hidden />
                      <span className="min-w-0 flex-1 truncate">{dir.name}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </div>
  )
}
