import { useCallback, useEffect, useRef, useState } from 'react'
import { FileImage, LoaderCircle, Upload } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { errMessage } from '@/lib/errors'
import {
  DOC_TYPE_LABEL,
  hasFillableField,
  partyFromIdDoc,
  recognizeIdentityDoc,
  type IdentityRecognizeResult,
  type PartyFromIdDoc,
} from '@/lib/identity-doc'

/**
 * 三条入口（粘贴 / 选图 / 拖入）共用的本地预检：非图片与超大文件在组件内说清原因、
 * 不外发 `/identity-doc/recognize`。此前只有粘贴过滤了 `image/`，选图只靠 `accept` 提示
 * （切成「所有文件」就绕过了）、拖入完全不校验，非图片还会先裂一张预览图。
 * 20MB：手机原图 2~8MB 留足余量，后端另有 nginx 200m 与 PIL 像素护栏兜底。
 */
const IDENTITY_DOC_MAX_BYTES = 20 * 1024 * 1024

/** 非图片 / 超过上限一律本地拒绝，理由由调用方就地显示 */
function identityDocRejectReason(file: { type: string; size: number }): string | null {
  if (!file.type.startsWith('image/')) return '这不是图片：请拖入或选择证件照片（JPG / PNG 等）'
  if (file.size > IDENTITY_DOC_MAX_BYTES) {
    return `图片超过 ${IDENTITY_DOC_MAX_BYTES / 1024 / 1024}MB，请压缩或截图后再识别`
  }
  return null
}

/**
 * 「粘贴 / 拖入 / 选一张证件照片 → 自动填表」的唯一实现。
 *
 * 律师手上通常就是一张截图 / 照片，Ctrl+V 最省事，所以**三条入口**都接：粘贴、选图、拖入。
 * 识别走 `lib/identity-doc.ts`（与 Django admin 的「证件智能识别」同一个端点，后端是
 * 「提交云端 Job → 轮询」的形态，实测最坏 77 秒，超时给 120s 见该文件注释）。
 *
 * ═══ 为什么在 `components/shared/` ═══
 * 当事人建档弹窗（`features/party`）与办案工作台的新增当事人弹窗（`features/workbench`）
 * 都要它。此前两边各写一份：一边接住了粘贴、另一边只接了文件选择，同一个「新建当事人」
 * 在两个入口里能力不一样——**这就是提权到 shared 的理由**，不是顺手搬代码。
 *
 * ═══ 三条不静默的规则 ═══
 * 1. 识别失败（`success:false` 或请求抛错）一律在**本组件内**显示可读原因，表单不回填；
 * 2. 认出了证件类型但**没读出能填的字段**也要说（对着空表单，人会以为功能坏了）；
 * 3. 自己掐掉的请求（换图 / 关弹窗）不算失败，不糊红字。
 *
 * ═══ 两种尺度 ═══
 * `compact` 是新建项目弹窗右侧那一格（10px 字、40px 预览）；默认是当事人弹窗里的主区块
 * （12px 字、64px 预览、多一句「别关弹窗」）。尺度不同，行为完全一致。
 */
export interface IdentityDocScanProps {
  /** 没图时的提示：按当前建档类型说清该贴哪张证件（「按 Ctrl/⌘+V 粘贴身份证照片」） */
  hint: string
  /** 识别出可填字段时回填；失败不回调，原因显示在本组件里 */
  onRecognized: (mapped: PartyFromIdDoc) => void
  /** 「识别中」要能禁掉提交：状态往外报一份（可选，按钮不在本组件里时用） */
  onBusyChange?: (busy: boolean) => void
  /** 整页粘贴监听：弹窗打开时才挂（常驻面板默认挂） */
  listenPaste?: boolean
  /** 提交中 / 只读：三条入口一起禁用 */
  disabled?: boolean
  /** 紧凑版（新建项目弹窗那一格） */
  compact?: boolean
}

export function IdentityDocScan({
  hint,
  onRecognized,
  onBusyChange,
  listenPaste = true,
  disabled,
  compact = false,
}: IdentityDocScanProps) {
  const [recognizing, setRecognizing] = useState(false)
  const [preview, setPreview] = useState<string | null>(null)
  const [recognized, setRecognized] = useState<IdentityRecognizeResult | null>(null)
  const [error, setError] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const previewUrlRef = useRef<string | null>(null)
  /** 在途识别请求：换图 / 关弹窗要能把它掐掉（后端那份识别要跑几十秒） */
  const abortRef = useRef<AbortController | null>(null)
  /** 回调放 ref：它们每次渲染都是新闭包，写进 effect 依赖会让粘贴监听反复重挂 */
  const onRecognizedRef = useRef(onRecognized)
  const onBusyChangeRef = useRef(onBusyChange)
  useEffect(() => {
    onRecognizedRef.current = onRecognized
    onBusyChangeRef.current = onBusyChange
  }, [onRecognized, onBusyChange])

  const busy = useCallback((v: boolean) => {
    setRecognizing(v)
    onBusyChangeRef.current?.(v)
  }, [])

  const recognize = useCallback(
    async (file: File | Blob) => {
      // 连贴两张 / 换图时作废上一张：否则先发的那次晚回来会覆盖后一张的结果
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      busy(true)
      setError('')
      setRecognized(null)
      try {
        const result = await recognizeIdentityDoc(file, { signal: controller.signal })
        setRecognized(result)
        if (!result.success) {
          setError(result.error || '这张图没认出来，可以手填，或换一张更清楚的')
          return
        }
        const mapped = partyFromIdDoc(result)
        if (!hasFillableField(result)) return
        onRecognizedRef.current(mapped)
      } catch (e) {
        // 自己掐掉的不算失败（换图 / 关弹窗），别在预览图下糊一行红字
        if (controller.signal.aborted) return
        setError(
          errMessage(
            e,
            '证件识别没成功，可以手填',
            // 云端 OCR 排队超时：说清楚「还能怎么办」，不要只说「请稍后重试」
            '识别用时过长已中断：可以先手填，或换一张更清晰的照片再识别一次',
          ),
        )
      } finally {
        // 只认「最后一次请求」的收尾：早先那次的 finally 晚到会把新一轮的「识别中」关掉
        if (abortRef.current === controller) {
          abortRef.current = null
          busy(false)
        }
      }
    },
    [busy],
  )

  const takeFile = useCallback(
    (file: File | Blob) => {
      // 三条入口共用这一道闸：被拒的连预览图都不生成，更不会外发识别
      const reason = identityDocRejectReason(file)
      if (reason) {
        setError(reason)
        return
      }
      // 换图时把上一张的 object URL 释放掉（不释放会一直占着内存）
      if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current)
      let url: string | null = null
      try {
        url = URL.createObjectURL(file)
      } catch {
        // jsdom / 老浏览器没有 createObjectURL：预览图不是必需品，留空即可
      }
      previewUrlRef.current = url
      setPreview(url)
      void recognize(file)
    },
    [recognize],
  )

  // 弹窗一打开就接住整页的粘贴事件：律师手上就是一张截图/照片，Ctrl+V 最省事
  useEffect(() => {
    if (!listenPaste) return
    const onPaste = (e: ClipboardEvent) => {
      if (disabled) return
      const items = Array.from(e.clipboardData?.items ?? [])
      // 剪贴板里同时有文字（网页选区 / Word 的图文混排）时让位给默认粘贴：监听挂在 document 上，
      // 抢占就会把正在输入框里粘的文字吞掉，还白跑一次最坏 120s 的识别、回来覆盖已填内容
      if (items.some((i) => i.type.startsWith('text/'))) return
      const item = items.find((i) => i.type.startsWith('image/'))
      const file = item?.getAsFile()
      if (!file) return
      e.preventDefault()
      takeFile(file)
    }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [listenPaste, disabled, takeFile])

  // 关弹窗 / 卸载时掐掉在途识别 + 释放预览图
  useEffect(
    () => () => {
      abortRef.current?.abort()
      if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current)
    },
    [],
  )

  const s = compact ? COMPACT : NORMAL
  const docLabel = recognized ? (DOC_TYPE_LABEL[recognized.doc_type] ?? recognized.doc_type) : ''

  return (
    <div
      onDragOver={(e) => {
        // 不 preventDefault 收不到 drop（浏览器默认「不可放置」）
        e.preventDefault()
      }}
      onDrop={(e) => {
        e.preventDefault()
        if (disabled) return
        const file = e.dataTransfer.files?.[0]
        if (file) takeFile(file)
      }}
      className={s.box}
    >
      {preview ? (
        <img src={preview} alt="证件预览" className={s.preview} />
      ) : (
        <span className={s.placeholder}>
          <FileImage className={s.placeholderIcon} />
        </span>
      )}

      <div className="min-w-0 flex-1">
        {recognizing ? (
          <p className={s.recognizing}>
            <LoaderCircle className={s.spinner} /> {s.recognizingText}
          </p>
        ) : recognized?.success && !hasFillableField(recognized) ? (
          // 认出了证件类型但没读出能填的字段：直说，否则人对着空表单以为功能坏了
          <p className={s.emptyFields}>认出是{docLabel}，但没读出能填的字段。{s.fillHint}</p>
        ) : recognized?.success ? (
          <p className={s.recognized}>
            已识别：{docLabel}
            {recognized.confidence > 0 && (
              <span className="ml-1 text-muted-foreground">
                置信度 {Math.round(recognized.confidence * 100)}%
              </span>
            )}
          </p>
        ) : (
          <p className={s.hint}>{hint}</p>
        )}
        {error && <p className={s.error}>{error}</p>}
        <div className={s.actions}>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className={s.button}
            disabled={disabled}
            onClick={() => fileRef.current?.click()}
          >
            <Upload className={s.buttonIcon} />
            {preview ? '换一张' : '选择图片'}
          </Button>
          <span className={s.actionHint}>{s.trailingHint}</span>
        </div>
      </div>
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        aria-label="选择证件图片"
        className="hidden"
        disabled={disabled}
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) takeFile(file)
          e.target.value = ''
        }}
      />
    </div>
  )
}

/** 弹窗主区域那一块：预览 64px、正文 12px，识别中多一句「别关弹窗」 */
const NORMAL = {
  box: 'flex items-center gap-3 rounded-panel border border-dashed border-border bg-secondary/30 p-3',
  preview: 'size-16 flex-none rounded object-cover',
  placeholder: 'grid size-16 flex-none place-items-center rounded bg-secondary',
  placeholderIcon: 'size-6 text-muted-foreground',
  recognizing: 'flex items-center gap-1.5 text-small text-muted-foreground',
  spinner: 'size-3.5 animate-spin',
  recognizingText: '识别中…（云端 OCR 通常 10–80 秒，别关弹窗）',
  emptyFields: 'text-small leading-[1.5] text-status-red-fg',
  fillHint: '换一张更清晰的，或直接手填。',
  recognized: 'text-small text-foreground',
  hint: 'text-small text-muted-foreground',
  error: 'mt-1 text-meta leading-[1.5] text-status-red-fg',
  actions: 'mt-1.5 flex items-center gap-2',
  button: 'h-7 gap-1 px-2 text-small',
  buttonIcon: 'size-3',
  actionHint: 'text-micro text-muted-foreground',
  trailingHint: '或把图片拖进来',
} as const

/** 紧凑版（新建项目弹窗里那一格）：预览 40px、正文 10.5px */
const COMPACT = {
  box: 'flex items-center gap-2 rounded-ctl border border-dashed border-border bg-secondary/30 p-1.5',
  preview: 'size-10 flex-none rounded object-cover',
  placeholder: 'grid size-10 flex-none place-items-center rounded bg-secondary',
  placeholderIcon: 'size-4 text-muted-foreground',
  recognizing: 'flex items-center gap-1 text-micro text-muted-foreground',
  spinner: 'size-3 animate-spin',
  recognizingText: '识别中…（云端 OCR 10–80 秒）',
  emptyFields: 'mt-0.5 text-micro leading-[1.5] text-status-red-fg',
  fillHint: '可手填',
  recognized: 'text-micro text-foreground',
  hint: 'text-micro text-muted-foreground',
  error: 'mt-0.5 text-micro leading-[1.5] text-status-red-fg',
  actions: 'mt-1 flex items-center gap-1.5',
  button: 'h-6 gap-1 px-1.5 text-micro',
  buttonIcon: 'size-2.5',
  actionHint: 'text-micro text-muted-foreground',
  trailingHint: '或拖入 / 粘贴',
} as const
