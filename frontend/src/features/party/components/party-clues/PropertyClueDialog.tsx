/**
 * 财产线索的新建 / 编辑弹窗。
 *
 * 两条口径是刻意的：
 * - **类型先选，内容按类型带模板骨架**：新建时按类型取一次后端模板（银行账户给
 *   「户名 / 开户行 / 银行账号」），律师照着填比对着空白框想格式快。切换类型时只有
 *   「内容还是空的」或「内容还是上一个类型的骨架」才替换——已经动过笔的内容不能被
 *   下拉框吃掉。编辑既有线索不预填（那份内容已经是律师写过的），但编辑时切类型、
 *   而内容是空的，仍然补骨架。
 * - **模板只是脚手架，拿不到就不给**：`GET /property-clues/content-template` 挂了
 *   也照样能保存，只在内容为空时给一句灰字提示，不弹红字、不拦提交。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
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
import { Textarea } from '@/components/ui/textarea'
import { errMessage } from '@/lib/errors'

import { createPropertyClue, getPropertyClueTemplate, updatePropertyClue } from '../../api'
import type { PropertyClue } from '../../types'
import { CLUE_TYPES, CLUE_TYPE_LABEL, toClueType, type ClueType } from './property-clue-types'

/**
 * 模板是后端的一张静态字典（`_CONTENT_TEMPLATES`）：同一次会话里同一类型只值得取一次。
 * 缓存放模块级，重开弹窗不再打接口；失败不写缓存，下次切换/重开照常重试。
 */
const templateCache = new Map<string, string>()

/** 取骨架，失败回 null（调用方据此只提示、不拦路） */
async function fetchSkeleton(type: ClueType): Promise<string | null> {
  const cached = templateCache.get(type)
  if (cached != null) return cached
  try {
    const { template } = await getPropertyClueTemplate(type)
    templateCache.set(type, template)
    return template
  } catch {
    return null
  }
}

export function PropertyClueDialog({
  open,
  onOpenChange,
  partyId,
  clue,
  onSaved,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  partyId: number
  /** null = 新建；给一条 = 编辑它 */
  clue: PropertyClue | null
  /** 保存成功后调：父级负责失效列表缓存并通知外层 */
  onSaved: () => void
}) {
  const [clueType, setClueType] = useState<ClueType>('bank')
  const [content, setContent] = useState('')
  const [error, setError] = useState('')
  const [templateFailed, setTemplateFailed] = useState(false)
  /** 最近一次套上的骨架：切类型时据此判断「内容还没被改过」 */
  const lastTemplate = useRef('')
  /** 在途模板请求的序号：慢回来的旧响应不许盖掉新类型的骨架或用户已输入的内容 */
  const templateSeq = useRef(0)

  const applyTemplate = useCallback(async (type: ClueType) => {
    const seq = ++templateSeq.current
    const skeleton = await fetchSkeleton(type)
    if (seq !== templateSeq.current) return
    if (skeleton == null) {
      setTemplateFailed(true)
      return
    }
    const previous = lastTemplate.current
    lastTemplate.current = skeleton
    setContent((prev) => (prev.trim() === '' || prev === previous ? skeleton : prev))
    setTemplateFailed(false)
  }, [])

  // 每次打开都搬到初始态；新建顺手抓一次当前类型的骨架
  useEffect(() => {
    if (!open) return
    // 作废在途的模板请求：上一次开窗没回来的响应不能写进这一次的表单
    templateSeq.current += 1
    const initial = toClueType(clue?.clue_type)
    setClueType(initial)
    setContent(clue?.content ?? '')
    setError('')
    setTemplateFailed(false)
    lastTemplate.current = ''
    // 编辑不预填：那份内容已经是律师写好的
    if (clue == null) void applyTemplate(initial)
  }, [open, clue, applyTemplate])

  const save = useMutation({
    mutationFn: () =>
      clue == null
        ? createPropertyClue(partyId, { clue_type: clueType, content })
        : updatePropertyClue(clue.id, { clue_type: clueType, content }),
    onSuccess: () => {
      toast.success(clue == null ? '线索已添加' : '线索已保存')
      onSaved()
      onOpenChange(false)
    },
    onError: (err) => setError(errMessage(err, '保存失败，请稍后重试')),
  })

  const pending = save.isPending
  const editing = clue != null

  /** 切类型：已写过的内容不会被模板吃掉（判定在 applyTemplate 内），空内容则补骨架 */
  function handleTypeChange(value: string) {
    const next = toClueType(value)
    setClueType(next)
    void applyTemplate(next)
  }

  return (
    <Dialog
      open={open}
      // 保存中不许 Esc / 点遮罩关掉：请求已发出，关窗只会让人以为没保存
      onOpenChange={(next) => {
        if (!pending) onOpenChange(next)
      }}
    >
      {/* minmax(0,1fr)：DialogContent 是单列 auto grid，长账号会把列撑宽、右侧控件被挤出视口 */}
      <DialogContent className="grid-cols-[minmax(0,1fr)] max-h-[calc(100%-2rem)] overflow-y-auto sm:max-w-[440px]">
        <DialogHeader>
          <DialogTitle className="text-[15px]">{editing ? '编辑财产线索' : '新增财产线索'}</DialogTitle>
          <DialogDescription className="mt-0.5 text-[12px]">
            {editing
              ? '类型与内容都会写回这条线索；附件在列表行里上传与删除。'
              : '先选类型，内容会自动带一段填表骨架（可以改）。'}
          </DialogDescription>
        </DialogHeader>

        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate()
          }}
        >
          <label className="flex flex-col gap-1.5">
            <span className="text-[12px] font-medium">线索类型</span>
            <select
              className="h-9 w-full rounded-md border border-input bg-transparent px-2 text-sm"
              value={clueType}
              disabled={pending}
              onChange={(e) => handleTypeChange(e.target.value)}
            >
              {CLUE_TYPES.map((type) => (
                <option key={type} value={type}>
                  {CLUE_TYPE_LABEL[type]}
                </option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-1.5">
            <span className="text-[12px] font-medium">线索内容</span>
            <Textarea
              className="min-h-[150px] text-[12.5px] leading-[1.7]"
              value={content}
              disabled={pending}
              placeholder="可填写户名、账号、开户行、金额、线索来源等"
              onChange={(e) => setContent(e.target.value)}
            />
          </label>

          {templateFailed && content.trim() === '' ? (
            <p className="text-[11px] text-muted-foreground">模板暂时取不到，可直接填写内容</p>
          ) : null}

          {error ? (
            <p role="alert" className="text-[12px] leading-relaxed text-destructive">
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={pending}
              onClick={() => onOpenChange(false)}
            >
              取消
            </Button>
            <Button type="submit" size="sm" disabled={pending}>
              {pending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
