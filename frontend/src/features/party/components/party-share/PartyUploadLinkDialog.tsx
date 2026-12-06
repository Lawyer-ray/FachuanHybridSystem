/**
 * 当事人 360 →「给这位当事人发补料上传链接」。
 *
 * 此前上传链接只有一个入口：材料预处理页那份通用弹窗（`material-prep` 的
 * ShareLinkDialog），还得手输当事人称呼。当事人页没有任何入口，等于「想找张三补一份
 * 合同原件」要先跑去别的页面、再把人名手打一遍。这里把入口挂到当事人身上：
 * `client_name` 直接取 `party.name`，不再手输。
 *
 * 三个刻意的取舍：
 * - **一个对话框两个阶段**（填表 → 出链接），不叠第二层弹窗：token 明文只回一次，
 *   再弹一层「结果窗口」只是把同一个动作拆成两处关闭逻辑，用户容易连点关掉看不见链接。
 * - **出链接后就地展示 + 复制**，并写明「发给当事人，他打开就能传文件」——这条链接
 *   不走站内消息，得由律师自己贴到微信/短信里。
 * - **失败在表单里报**（`role="alert"` + 后端原文），不关窗、不清表单：重试成本最低。
 *
 * 链接的拼法在 `use-upload-link.ts` 的 `uploadLinkUrl`（后端只回 token，没有 url）。
 */

import { Check, Copy } from 'lucide-react'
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
import { Textarea } from '@/components/ui/textarea'
import { useCopyFeedback } from '@/hooks/use-copy-feedback'

import { EXPIRES_DAYS, useUploadLink, type PartyUploadLinkResult } from './use-upload-link'

export interface PartyUploadLinkDialogProps {
  open: boolean
  onOpenChange: (v: boolean) => void
  /**
   * 收件人：只有 `name` 会进请求（作 `client_name`）。`id` **当前不入请求体** ——
   * `POST /api/v1/inbox/upload-links` 的入参只有自由文本 `client_name`
   * （`UploadLinkCreateIn` 没有 client_id）；保留它只是让调用方直接传整个 `party`，
   * 不必先剥字段。
   */
  party: { id: number; name: string }
  /**
   * 可关联的项目（委托合同）。当事人 360 直接把 `relations.contracts` 传进来即可
   * （`PartyRelationContract` 结构上兼容 `{id, name}`）；不传就只有「不关联」一项。
   */
  contracts?: Array<{ id: number; name: string }>
}

/** 到期日只到「日」：补料链接的期限精度是周/月级，带上时分反而占地方 */
function formatExpiry(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
}

/**
 * 成功后的链接条：明文 + 复制（含图标反馈）+ 到期与「只此一次」提醒。
 *
 * 复制状态放在这个子组件里（而不是提到对话框）：它随链接条一起卸载，
 * 关窗重开、或换了新链接时不会残留上一次的「已复制」。
 */
function CreatedLinkBox({ result }: { result: PartyUploadLinkResult }) {
  const { copied, copy } = useCopyFeedback()

  const copyLink = () => {
    void copy(result.url).then((ok) => {
      // 内网 http 部署下 navigator.clipboard 可能不存在（见 lib/clipboard），失败必须说出来
      if (ok) toast.success('已复制链接')
      else toast.error('复制失败，请手动选择复制')
    })
  }

  return (
    <div className="space-y-2 py-1">
      <div className="flex items-center gap-2">
        <Input
          readOnly
          aria-label="补料上传链接"
          className="font-mono text-small"
          value={result.url}
          onFocus={(e) => e.target.select()}
        />
        <Button type="button" size="sm" variant="outline" onClick={copyLink}>
          {copied ? <Check className="size-4 text-status-green-fg" /> : <Copy className="size-4" />}
          {copied ? '已复制' : '复制链接'}
        </Button>
      </div>
      <p className="text-small text-muted-foreground">发给当事人，他打开就能传文件。</p>
      <p className="text-meta leading-[1.6] text-muted-foreground">
        {result.expiresAt ? `${formatExpiry(result.expiresAt)} 到期 · ` : ''}
        明文只显示这一次，关掉对话框后如需再发请重新生成。
      </p>
    </div>
  )
}

export function PartyUploadLinkDialog({ open, onOpenChange, party, contracts = [] }: PartyUploadLinkDialogProps) {
  const { form, patchForm, busy, error, created, submit, canSubmit } = useUploadLink({ open, partyName: party.name })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{created ? '补料上传链接已生成' : '发补料上传链接'}</DialogTitle>
          <DialogDescription>
            {created
              ? '把下面的链接发给当事人，他打开就能传文件，材料会进收件箱。'
              : `生成一条一次性上传链接发给${party.name}：对方打开就能传文件，不再走邮件来回。`}
          </DialogDescription>
        </DialogHeader>

        {created ? (
          <CreatedLinkBox result={created} />
        ) : (
          <div className="space-y-3 py-1">
            <p className="text-small text-muted-foreground">
              发给：<span className="font-medium text-foreground">{party.name}</span>
              <span className="ml-1.5">（上传页上的「客户称呼」就用这个，不用再填）</span>
            </p>

            <div className="space-y-1.5">
              <label htmlFor="party-upload-link-title" className="block text-body font-medium">
                标题 <span className="text-destructive">*</span>
              </label>
              <Input
                id="party-upload-link-title"
                autoFocus
                maxLength={200}
                placeholder="如：张三·补交合同原件"
                value={form.title}
                onChange={(e) => patchForm({ title: e.target.value })}
              />
            </div>

            <div className="grid grid-cols-[1fr_110px] gap-3">
              <div className="space-y-1.5">
                <label htmlFor="party-upload-link-contract" className="block text-body font-medium">
                  关联项目
                </label>
                <select
                  id="party-upload-link-contract"
                  className="h-9 w-full rounded-card border bg-transparent px-2 text-body"
                  value={form.contractId ?? ''}
                  onChange={(e) => patchForm({ contractId: e.target.value ? Number(e.target.value) : null })}
                >
                  <option value="">不关联</option>
                  {contracts.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1.5">
                <label htmlFor="party-upload-link-expires" className="block text-body font-medium">
                  有效期
                </label>
                <select
                  id="party-upload-link-expires"
                  className="h-9 w-full rounded-card border bg-transparent px-2 text-body"
                  value={form.expiresDays}
                  onChange={(e) => patchForm({ expiresDays: Number(e.target.value) })}
                >
                  {EXPIRES_DAYS.map((days) => (
                    <option key={days} value={days}>
                      {days} 天
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="party-upload-link-note" className="block text-body font-medium">
                说明 <span className="font-normal text-muted-foreground">（选填）</span>
              </label>
              <Textarea
                id="party-upload-link-note"
                rows={3}
                maxLength={500}
                placeholder="展示在当事人的上传页，如：请把合同原件和微信聊天记录一起传上来"
                value={form.note}
                onChange={(e) => patchForm({ note: e.target.value })}
              />
            </div>

            {error && (
              <p role="alert" className="rounded-card border border-destructive/40 bg-destructive/5 px-3 py-2 text-small text-destructive">
                {error}
              </p>
            )}
          </div>
        )}

        <DialogFooter>
          {created ? (
            <Button onClick={() => onOpenChange(false)}>完成</Button>
          ) : (
            <>
              <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
                取消
              </Button>
              <Button onClick={() => void submit()} disabled={!canSubmit}>
                {busy ? '生成中…' : '生成链接'}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
