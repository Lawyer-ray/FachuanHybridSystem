import { useState, type ReactNode } from 'react'
import { FileText, FileType2 } from 'lucide-react'

import { cn } from '@/lib/utils'
import { ToolShell } from './shared'
import { DocConvertBody } from './DocConvertBody'
import { DocConverterBody } from './DocConverterBody'
import { HistoryButton } from './history/HistoryParts'
import { ConvertHistoryDialog } from './history/ConvertHistoryDialog'
import { ConverterHistoryDialog } from './history/ConverterHistoryDialog'

/** 这张卡承担两种文书转换：传统起诉状→要素式文书，旧 .doc→.docx */
export type DocToolMode = 'convert' | 'toDocx'

const MODES: ReadonlyArray<{
  key: DocToolMode
  label: string
  icon: ReactNode
  /** 整卡拖放的扩展名白名单（两种模式的入参格式不同） */
  accept: string
  historyTitle: string
}> = [
  {
    key: 'convert',
    label: '要素式转换',
    icon: <FileText className="h-3.5 w-3.5" />,
    accept: '.doc,.docx,.pdf',
    historyTitle: '历史转换记录',
  },
  {
    key: 'toDocx',
    label: 'DOC 转 DOCX',
    icon: <FileType2 className="h-3.5 w-3.5" />,
    accept: '.doc',
    historyTitle: '历史转换任务',
  },
]

/**
 * 卡头切换器：两个模式并排各半，当前模式高亮。
 *
 * 为什么不用「标题 + 一个切换图标」：切换图标只暗示"能换"，不告诉用户换到哪去；
 * 两个并排段位一眼看清本卡有两种能力，点另一段即切过去（默认落在要素式转换）。
 */
function ModeSwitch({
  value,
  onChange,
  disabled,
}: {
  value: DocToolMode
  onChange: (mode: DocToolMode) => void
  disabled: boolean
}) {
  return (
    <div
      role="group"
      aria-label="切换文书转换方式"
      className="flex w-fit min-w-0 items-center gap-[2px] overflow-hidden rounded-ctl bg-secondary p-[2px] @max-[280px]:grid @max-[280px]:w-full @max-[280px]:grid-cols-2"
    >
      {MODES.map((m) => {
        const active = m.key === value
        // 切走就丢状态（主体卸载），所以进行中时禁掉「切走」，只留当前段可点
        const locked = disabled && !active
        return (
          <button
            key={m.key}
            type="button"
            aria-pressed={active}
            disabled={locked}
            title={locked ? '转换进行中，完成后再切换' : `切换到${m.label}`}
            onClick={() => {
              if (!active) onChange(m.key)
            }}
            // 宽卡按内容自然占宽（不拉伸成一整条）；窄卡（<280px）整行两等分，
            // 避免 justify-between 把两段甩到左右两端、中间空出一大截的诡异观感。
            className={cn(
              'min-w-0 truncate rounded-tag px-[6px] py-[2px] text-micro leading-[1.45] font-semibold whitespace-nowrap transition-colors @max-[280px]:px-1 @max-[280px]:text-center',
              active
                ? 'bg-card text-foreground shadow-sm'
                : 'text-muted-foreground hover:text-foreground',
              locked && 'cursor-not-allowed opacity-45 hover:text-muted-foreground',
            )}
          >
            {m.label}
          </button>
        )
      })}
    </div>
  )
}

/**
 * 文书转换合并卡：要素式转换 + DOC 转 DOCX 共用一个卡位，卡头切换。
 *
 * 两件工具原本各占一张卡，卡里都只有一个下拉/文件框 + 一个按钮，并排摆着
 * 一半是空白。合成一张后工具坞从四张卡收成三张，每张卡反而更宽。
 *
 * 状态归属：已选文件提到这一层（`convertFile` / `docxFiles`），主体随模式卸载
 * 也不会把用户刚选的文件丢掉；转换态/结果留在各自主体里，切走即丢——
 * 所以转换进行中（`busy`）禁止切换，避免把在途请求或轮询切没了。
 */
export function DocToolCard() {
  const [mode, setMode] = useState<DocToolMode>('convert')
  const [convertFile, setConvertFile] = useState<File | null>(null)
  const [docxFiles, setDocxFiles] = useState<File[]>([])
  const [historyOpen, setHistoryOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const meta = MODES.find((m) => m.key === mode) ?? MODES[0]!

  const switchMode = (next: DocToolMode) => {
    setHistoryOpen(false) // 别让上一个模式的历史弹窗挂到新模式上
    setMode(next)
  }

  return (
    <ToolShell
      testId="doc-tool-card"
      icon={meta.icon}
      titleFullRow
      title={<ModeSwitch value={mode} onChange={switchMode} disabled={busy} />}
      headerExtra={<HistoryButton title={meta.historyTitle} onClick={() => setHistoryOpen(true)} />}
      dropAccept={meta.accept}
      onDropFiles={mode === 'convert' ? (fs) => setConvertFile(fs[0] ?? null) : setDocxFiles}
    >
      {mode === 'convert' ? (
        <DocConvertBody file={convertFile} onFileChange={setConvertFile} onBusyChange={setBusy} />
      ) : (
        <DocConverterBody files={docxFiles} onFilesChange={setDocxFiles} onBusyChange={setBusy} />
      )}

      <ConvertHistoryDialog open={mode === 'convert' && historyOpen} onOpenChange={setHistoryOpen} />
      <ConverterHistoryDialog open={mode === 'toDocx' && historyOpen} onOpenChange={setHistoryOpen} />
    </ToolShell>
  )
}
