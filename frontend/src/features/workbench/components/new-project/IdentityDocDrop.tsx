import { useCallback, useEffect, useRef, useState } from 'react'
import { FileImage, LoaderCircle, Upload } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { errMessage } from '@/lib/errors'

import {
  partyFromIdDoc,
  recognizeIdentityDoc,
  type IdentityRecognizeResult,
  type PartyFromIdDoc,
} from '../../api'

/**
 * 建档面板里的「粘贴证件照片 → 自动填表」入口。
 *
 * 律师手上通常就是一张截图 / 照片，Ctrl+V 最省事，所以**三条入口**都接：粘贴、选图、拖入。
 * 识别走 `api/client-identity.ts`（与 Django admin 的「证件智能识别」同一个端点，
 * 后端是「提交云端 Job → 轮询」的形态，实测最坏 77 秒，超时给 120s 见该文件注释）。
 *
 * ═══ 三条不静默的规则 ═══
 * 1. 识别失败（`success:false` 或请求抛错）一律在**本组件内**显示可读原因，页脚不回填；
 * 2. 认出了证件类型但**没读出能填的字段**也要说（对着空表单，人会以为功能坏了）；
 * 3. 自己掐掉的请求（换图 / 关面板）不算失败，不糊红字。
 *
 * 只在浮层打开时挂载：粘贴监听随挂载登记、随卸载撤销，不会影响同一页面的其它输入框。
 */

/** 证件类型 → 中文（认不出的类型原样显示代码，不吞掉） */
const DOC_TYPE_LABEL: Record<string, string> = {
  id_card: '身份证',
  passport: '护照',
  hk_macao_permit: '港澳通行证',
  residence_permit: '居住证',
  household_register: '户口本',
  business_license: '营业执照',
  legal_rep_id_card: '法定代表人身份证',
}

/** 识别结果里有没有能填进表单的值：`success` ≠「填得进去」（只剩到期日的证件也是 success） */
function hasFillableField(mapped: PartyFromIdDoc): boolean {
  return Boolean(mapped.name || mapped.idNumber || mapped.legalRepresentative || mapped.phone || mapped.address)
}

export function IdentityDocDrop({
  hint,
  onRecognized,
}: {
  /** 没图时的提示：按当前建档类型说清该贴哪张证件 */
  hint: string
  /** 识别出可填字段时回填；失败不回调，原因显示在本组件里 */
  onRecognized: (mapped: PartyFromIdDoc) => void
}) {
  const [recognizing, setRecognizing] = useState(false)
  const [preview, setPreview] = useState<string | null>(null)
  const [recognized, setRecognized] = useState<IdentityRecognizeResult | null>(null)
  const [error, setError] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const previewUrlRef = useRef<string | null>(null)
  /** 在途识别请求：换图 / 关面板要能把它掐掉（后端那份识别要跑几十秒） */
  const abortRef = useRef<AbortController | null>(null)
  /** 回填函数放 ref：它每次渲染都是新闭包，写进 effect 依赖会让粘贴监听反复重挂 */
  const onRecognizedRef = useRef(onRecognized)
  useEffect(() => {
    onRecognizedRef.current = onRecognized
  }, [onRecognized])

  const recognize = useCallback(async (file: File | Blob) => {
    // 连贴两张 / 换图时作废上一张：否则先发的那次晚回来会覆盖后一张的结果
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setRecognizing(true)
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
      if (!hasFillableField(mapped)) return
      onRecognizedRef.current(mapped)
    } catch (e) {
      // 自己掐掉的不算失败（换图 / 关面板）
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
        setRecognizing(false)
      }
    }
  }, [])

  const takeFile = useCallback(
    (file: File | Blob) => {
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

  // 面板一打开就接住整页的粘贴事件：律师手上就是一张截图/照片，Ctrl+V 最省事
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const item = Array.from(e.clipboardData?.items ?? []).find((i) => i.type.startsWith('image/'))
      const file = item?.getAsFile()
      if (!file) return
      e.preventDefault()
      takeFile(file)
    }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [takeFile])

  // 关面板时掐掉在途识别 + 释放预览图
  useEffect(
    () => () => {
      abortRef.current?.abort()
      if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current)
    },
    [],
  )

  return (
    <div
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        const file = e.dataTransfer.files?.[0]
        if (file) takeFile(file)
      }}
      className="flex items-center gap-2 rounded-[6px] border border-dashed border-border bg-secondary/30 p-1.5"
    >
      {preview ? (
        <img src={preview} alt="证件预览" className="size-10 flex-none rounded object-cover" />
      ) : (
        <span className="grid size-10 flex-none place-items-center rounded bg-secondary">
          <FileImage className="size-4 text-muted-foreground" />
        </span>
      )}

      <div className="min-w-0 flex-1">
        {recognizing ? (
          <p className="flex items-center gap-1 text-[10.5px] text-muted-foreground">
            <LoaderCircle className="size-3 animate-spin" /> 识别中…（云端 OCR 10–80 秒）
          </p>
        ) : recognized?.success ? (
          <p className="text-[10.5px] text-foreground">
            已识别：{DOC_TYPE_LABEL[recognized.doc_type] ?? recognized.doc_type}
            {recognized.confidence > 0 && (
              <span className="ml-1 text-muted-foreground">置信度 {Math.round(recognized.confidence * 100)}%</span>
            )}
          </p>
        ) : (
          <p className="text-[10.5px] text-muted-foreground">{hint}</p>
        )}
        {error && <p className="mt-0.5 text-[10px] leading-[1.5] text-status-red">{error}</p>}
        {recognized?.success && !hasFillableField(partyFromIdDoc(recognized)) && (
          // 认出了证件类型但没读出字段：直说，否则人对着空表单以为功能坏了
          <p className="mt-0.5 text-[10px] leading-[1.5] text-status-red">
            认出是{DOC_TYPE_LABEL[recognized.doc_type] ?? recognized.doc_type}，但没读出能填的字段，可手填
          </p>
        )}
        <div className="mt-1 flex items-center gap-1.5">
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-6 gap-1 px-1.5 text-[10.5px]"
            onClick={() => fileRef.current?.click()}
          >
            <Upload className="size-2.5" />
            {preview ? '换一张' : '选择图片'}
          </Button>
          <span className="text-[10px] text-muted-foreground">或拖入 / 粘贴</span>
        </div>
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        aria-label="选择证件图片"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) takeFile(file)
          e.target.value = ''
        }}
      />
    </div>
  )
}
