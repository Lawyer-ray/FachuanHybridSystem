import { useEffect, useState } from 'react'
import { Loader2, Search } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'
import { searchCases } from '../../api'
import { PendingRuns, PolicyToggle } from '../../doc-verify'
import type { AssignInfo, CaseRow, InfoField } from '../../types'
import {
  isArchiveToCaseFolderEnabled,
  isVerifyAfterReturnEnabled,
  setArchiveToCaseFolderEnabled,
  setVerifyAfterReturnEnabled,
} from './use-assign-launch'
import { cn } from '@/lib/utils'

type Target = 'existing' | 'new'
type ContractOpt = 'has' | 'none'

export function AssignModal({
  open,
  count,
  infos,
  onCancel,
  onConfirm,
}: {
  open: boolean
  count: number
  infos: InfoField[]
  onCancel: () => void
  onConfirm: (assign: AssignInfo) => void
}) {
  const [target, setTarget] = useState<Target>('existing')
  const [contract, setContract] = useState<ContractOpt>('has')
  const [pickCase, setPickCase] = useState<CaseRow | null>(null)
  // 「同时归档到案件文件夹」默认勾选。状态由 use-assign-launch 模块持有
  // （为什么不在本组件里、也没走 AssignInfo：见那边的注释），这里只是渲染镜像。
  const [archiveToFolder, setArchiveToFolder] = useState<boolean>(() => isArchiveToCaseFolderEnabled())
  // 「回传后核对内容」的模块级偏好同上：新建案件直接按它落库。选中既有案件后
  // 显示值改由该案的服务端策略决定（见 PolicyToggle），这份偏好只作读不到时的兜底。
  // 两个勾选都不随弹窗开关重置——它们是偏好，不是本次归案的参数。
  const [verifyAfterReturn, setVerifyAfterReturn] = useState<boolean>(() => isVerifyAfterReturnEnabled())

  const who = infos.find((f) => f.k === '委托人')?.v || ''
  // 生成委托合同要用的字段：委托人不填不能提交，另两个可空
  const [fields, setFields] = useState<Record<string, string>>({
    委托人: '',
    对方当事人: '',
    标的额: '',
  })
  const setField = (k: string, v: string) => setFields((prev) => ({ ...prev, [k]: v }))

  // 案件检索：输入停 250ms 才请求、空关键词不发；上一请求由 signal 自动中止
  // （无响应竞态）；raw 值只管「清空即清列表」
  const {
    keyword: q,
    setKeyword: setQ,
    data: searched = [],
    isSearching: loading,
    error,
  } = useTypeaheadSearch<CaseRow[]>({
    queryKey: (kw) => ['mp-case-search', kw],
    queryFn: ({ keyword, signal }) => searchCases(keyword, signal),
    enabled: open && target === 'existing',
  })
  const rawKw = q.trim()
  // 空关键词不显示旧候选（对齐旧实现「清空输入即清列表」）
  const cases = rawKw ? searched : []

  useEffect(() => {
    if (error) toast.error('案件搜索失败，请检查后端')
  }, [error])

  useEffect(() => {
    if (!open) return
    setTarget('existing')
    setContract('has')
    setQ('')
    setPickCase(null)
    setFields({
      委托人: infos.find((f) => f.k === '委托人')?.v || '',
      对方当事人: infos.find((f) => f.k === '对方当事人')?.v || '',
      标的额: infos.find((f) => f.k === '标的额')?.v || '',
    })
    // 依赖只写 open：挂载点是 ReaderDialogs 的 `{showAssign && <AssignModal open …>}`，
    // 每次打开都是新挂载，infos 必为最新，旧值预填不可达；把 infos / setQ 加进来
    // 反而会在 infos 变动时冲掉用户正在填的字段。
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  // Esc / 遮罩点击 / 焦点陷阱 / 焦点归还 / 背景滚动锁全部交给 Radix Dialog。
  // 注意：Radix 的 Esc 只作用于它自己的 DismissableLayer，不会触发
  // use-reader-keys 的冒泡监听，所以 Esc 只会关这一个弹窗，不会连阅读器一起关。
  if (!open) return null

  const why =
    target === 'existing'
      ? pickCase
        ? '将追加到所选案件'
        : '先在上面选一个案件'
      : contract === 'none'
        ? (fields['委托人'] ?? '').trim()
          ? '将据此生成委托合同'
          : '写个委托人就能生成合同'
        : '不用再填别的，直接建案'

  const okDisabled =
    (target === 'existing' && !pickCase) ||
    (target === 'new' && contract === 'none' && !(fields['委托人'] ?? '').trim())

  const confirm = () => {
    if (okDisabled) return
    let assign: AssignInfo
    if (target === 'existing' && pickCase) {
      assign = {
        target: 'existing',
        caseId: pickCase.id,
        caseNo: pickCase.filing_number || pickCase.case_numbers?.[0]?.number,
        caseTitle: pickCase.name,
      }
    } else if (target === 'new' && contract === 'has') {
      assign = { target: 'new' }
    } else {
      // 只带上非空字段，别把空串塞给后端
      const contractFields: Record<string, string> = {}
      for (const [k, v] of Object.entries(fields)) {
        if (v.trim()) contractFields[k] = v.trim()
      }
      assign = { target: 'new', contractFields }
    }
    onConfirm(assign)
  }

  return (
    <Dialog open onOpenChange={(o) => !o && onCancel()}>
      <DialogContent
        aria-describedby={undefined}
        className="flex max-h-[calc(var(--app-vh)*86)] w-full max-w-[620px] flex-col gap-0 rounded-panel border-border bg-card p-0 shadow-md"
      >
        {/* 头部：关闭按钮复用 DialogContent 自带的右上角 DialogClose（比手写头部按钮
            少一份重复实现），标题纯展示、不再附加入口 */}
        <div className="flex items-center justify-between border-b border-border px-5 py-4 pr-12">
          <DialogTitle id="assign-modal-title" className="text-lead font-semibold">材料归属</DialogTitle>
        </div>

        <div className="px-5 py-2 text-small text-muted-foreground">
          {count} 份材料{who && <> · 委托人 {who}</>}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-4">
          {/* 追加到已有案件 */}
          <label
            className={cn(
              'flex cursor-pointer gap-3 rounded-panel border p-3.5 transition-colors',
              target === 'existing' ? 'border-status-blue bg-status-blue-bg/40' : 'border-border hover:bg-secondary/50',
            )}
          >
            <input type="radio" name="t" checked={target === 'existing'} onChange={() => setTarget('existing')} className="mt-0.5" />
            <div>
              <div className="text-body font-medium">追加到已有案件</div>
              <div className="mt-0.5 text-small text-muted-foreground">同一案子收到的新材料 —— 输入案号或当事人自己找</div>
            </div>
          </label>
          {target === 'existing' && (
            <div className="mt-2 rounded-panel border border-border bg-card p-3">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                <input
                  autoFocus
                  value={q}
                  onChange={(e) => {
                    setQ(e.target.value)
                    setPickCase(null)
                  }}
                  placeholder="输入案号 / 当事人 / 案由"
                  className="h-9 w-full rounded-panel border border-input bg-background pl-8 pr-3 text-body outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
                />
              </div>
              <div className="mt-2 max-h-[220px] overflow-y-auto">
                {loading && <div className="flex items-center gap-2 px-1 py-2 text-small text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> 搜索中…</div>}
                {!q && <div className="px-1 py-2 text-small text-muted-foreground">输入关键词后会在这里显示匹配的案件</div>}
                {q && !loading && cases.length === 0 && (
                  <div className="px-1 py-2 text-small text-muted-foreground">没有匹配的案件 —— 换个关键词，或改用「新建案件」</div>
                )}
                {cases.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => setPickCase(c)}
                    className={cn(
                      'flex w-full items-center gap-2 rounded-panel px-2.5 py-2 text-left hover:bg-secondary',
                      pickCase?.id === c.id && 'bg-status-blue-bg ring-1 ring-status-blue/30',
                    )}
                  >
                    <span className="min-w-0 flex-1 truncate text-body">{c.name}</span>
                    <span className="flex-none text-meta tabular-nums text-muted-foreground">
                      {c.filing_number || c.case_numbers?.[0]?.number || '无案号'}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {/* 选中案件后摊开「这案子有哪些回传件还没裁决」：归案与回传核对是同一个
              案子的两件事，在这里一次看全，律师不必再去别处找第二个入口。 */}
          {target === 'existing' && pickCase && (
            <div className="mt-2">
              <PendingRuns caseId={pickCase.id} />
            </div>
          )}

          {/* 新建案件 */}
          <label
            className={cn(
              'mt-2.5 flex cursor-pointer gap-3 rounded-panel border p-3.5 transition-colors',
              target === 'new' ? 'border-status-blue bg-status-blue-bg/40' : 'border-border hover:bg-secondary/50',
            )}
          >
            <input type="radio" name="t" checked={target === 'new'} onChange={() => setTarget('new')} className="mt-0.5" />
            <div>
              <div className="text-body font-medium">新建案件</div>
              <div className="mt-0.5 text-small text-muted-foreground">这批材料属于一个新案子</div>
            </div>
          </label>
          {target === 'new' && (
            <div className="mt-2 rounded-panel border border-border bg-card p-3">
              <label className="flex items-center gap-2 text-body">
                <input type="radio" name="c" checked={contract === 'has'} onChange={() => setContract('has')} />
                已有委托合同，直接建案
              </label>
              <div className="mt-2 rounded-panel border border-dashed border-zinc-300 px-3 py-2 text-small text-muted-foreground">
                合同检索为占位模块，后续接入真实合同库。现在就按「直接建案」处理。
              </div>

              <label className="mt-3 flex items-center gap-2 text-body">
                <input type="radio" name="c" checked={contract === 'none'} onChange={() => setContract('none')} />
                还没有合同，先创建合同
              </label>
              {contract === 'none' && (
                <div className="mt-2 rounded-panel border border-border p-3">
                  <div className="mb-2 text-small text-muted-foreground">生成委托合同要用到这些 —— 在这儿补就行，右栏没记也没关系。</div>
                  {['委托人', '对方当事人', '标的额'].map((k) => (
                    <label key={k} className="mb-2 flex items-center gap-2 text-small">
                      <span className="w-[72px] flex-none">{k}</span>
                      <input
                        value={fields[k] ?? ''}
                        placeholder={k === '委托人' ? '姓名或单位' : '可以空'}
                        onChange={(e) => setField(k, e.target.value)}
                        className="h-8 flex-1 rounded-card border border-input bg-background px-2 text-body outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
                      />
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* 底部 */}
        <div className="border-t border-border px-5 py-3.5">
          {/* 归案成功后按拆分任务把每段落进案件卷宗目录；归档失败只提示、不影响归案 */}
          <label className="flex cursor-pointer items-center gap-2 text-small">
            <input
              type="checkbox"
              checked={archiveToFolder}
              onChange={(e) => {
                setArchiveToFolder(e.target.checked)
                setArchiveToCaseFolderEnabled(e.target.checked)
              }}
            />
            同时归档到案件文件夹（按案件卷宗命名）
          </label>
          {/* 回传后核对内容：选中了案件就以该案的**服务端策略**为准（切换即写库，见
              PolicyToggle）；新建案件还没有案子可写，先按偏好，归案成功后由
              use-assign-launch 落库 */}
          <PolicyToggle
            caseId={target === 'existing' ? pickCase?.id : undefined}
            checked={verifyAfterReturn}
            onChange={(next) => {
              setVerifyAfterReturn(next)
              setVerifyAfterReturnEnabled(next)
            }}
          />
          <div className="mt-2.5 flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-small text-muted-foreground">{why}</span>
            <Button variant="outline" size="sm" onClick={onCancel}>
              取消
            </Button>
            <Button size="sm" disabled={okDisabled} onClick={confirm}>
              确认并继续
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
