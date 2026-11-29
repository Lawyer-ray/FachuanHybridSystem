import { ChevronRight, FileText } from 'lucide-react'

import { cn } from '@/lib/utils'

import { DEMO_TARGETS, type ProjectFixture } from '../../types'

type FileRow = ProjectFixture['fileRows'][number]

/** docx 蓝 / pdf 红，与文件类型徽章同一套语义色；图标本身不染色（15px 下轮廓几乎一样） */
const KIND_CLS: Record<FileRow['kind'], string> = {
  docx: 'bg-status-blue/10 text-status-blue',
  pdf: 'bg-status-red/10 text-status-red',
}

/**
 * 合同文件夹的文件行列表。
 *
 * 演示文件夹只有一层：文件名即 `subpath`。合同行 id 固定为 `contract`，
 * 剧本第 2 幕点它打开编辑器（data-demo 取值见 DEMO_TARGETS.folderRow）；
 * 其余行只回传 subpath，页面决定打开还是忽略。
 */
export function FolderCard({
  files,
  onOpen,
}: {
  files: ProjectFixture['fileRows']
  /** 点某一行：把该文件在演示文件夹内的相对路径交出去 */
  onOpen: (subpath: string) => void
}) {
  return (
    <section className="rounded-[12px] border border-border bg-card shadow-sm">
      <div className="flex items-center gap-2 border-b border-border-light px-3.5 py-2.5">
        <span className="text-[12.5px] font-semibold">合同文件夹</span>
        <span className="rounded-[6px] bg-secondary px-[7px] text-[11px] font-semibold text-secondary-foreground">
          {files.length}
        </span>
      </div>
      <div className="px-1.5 py-1.5">
        {files.map((file) => (
          <button
            key={file.id}
            type="button"
            data-demo={file.id === 'contract' ? DEMO_TARGETS.folderRow : undefined}
            title={`打开 ${file.name}`}
            onClick={() => onOpen(file.name)}
            className="flex w-full items-center gap-2.5 rounded-[8px] px-2 py-[7px] text-left transition-colors hover:bg-secondary"
          >
            <span
              aria-hidden
              className={cn('grid size-[26px] flex-none place-items-center rounded-[6px]', KIND_CLS[file.kind])}
            >
              <FileText className="size-3.5" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[12.5px] font-[550] text-foreground">{file.name}</span>
              <span className="block truncate text-[10.5px] text-muted-foreground">
                {file.meta} · {file.kind.toUpperCase()}
              </span>
            </span>
            <ChevronRight className="size-3.5 flex-none text-muted-foreground/50" aria-hidden />
          </button>
        ))}
      </div>
    </section>
  )
}
