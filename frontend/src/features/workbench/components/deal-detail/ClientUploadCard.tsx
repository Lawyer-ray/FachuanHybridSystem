/**
 * 项目页的「客户上传」卡：给客户法务/对方生成一条**项目文件夹**上传链接。
 *
 * 与材料预处理页的链接不同：`folder_mode=true` + `target_subpath`，客户上传的
 * 文件直接写进本项目的合同文件夹（可选子目录），不生成收件箱材料包。
 *
 * 客户是临时用户：不需要登录；上传页展示的是律师放进 ``律师回复/`` 的结果
 * 文件（不是客户自己的上传），有项目账号的人可以走正常登录进项目与律师协作。
 */

import { useEffect, useState } from 'react'

import { Copy, Link2, Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { copyText } from '@/lib/clipboard'
import { errMessage } from '@/lib/errors'

import { listFolderEntries } from '../../api'
import { buildUploadShareUrl, createProjectUploadLink, listProjectUploadLinks, revokeProjectUploadLink, type UploadLinkRow } from '../../api/upload-links'
import type { WorkbenchDeal } from '../../types'
import { ActionButton, Card, Pill, RailSection } from './ui'

const EXPIRES = [
  { days: 7, label: '7 天' },
  { days: 30, label: '30 天' },
  { days: 90, label: '90 天' },
]

export function ClientUploadCard({ deal }: { deal: WorkbenchDeal }) {
  const [open, setOpen] = useState(false)
  return (
    <Card>
      <RailSection title="客户上传" action={<Pill>外部链接</Pill>}>
        <p className="text-[12px] leading-[1.7] text-muted-foreground">
          客户法务 / 对方无需登录即可上传；文件直接落进本项目的合同文件夹（可选子目录）。定稿放进「律师回复/」，客户在原链接页即可下载。
        </p>
        <div className="mt-2.5">
          <ActionButton dark onClick={() => setOpen(true)}>
            生成客户上传链接
          </ActionButton>
        </div>
        <p className="mt-2 text-[10.5px] leading-[1.6] text-muted-foreground">链接只显示一次；项目根目录会自动建好「律师回复/」，把定稿放进去，客户在原链接就能下载。</p>
      </RailSection>
      {open && <ProjectUploadLinkDialog deal={deal} onClose={() => setOpen(false)} />}
    </Card>
  )
}

function ProjectUploadLinkDialog({ deal, onClose }: { deal: WorkbenchDeal; onClose: () => void }) {
  const [title, setTitle] = useState(deal.client)
  const [note, setNote] = useState('请上传本次材料（合同 / 证据 / 往来记录），律师收到后会与您联系。')
  const [target, setTarget] = useState('')
  /** 更深的子目录（可选）：根目录下拉只列一层，子项目可能在里面 */
  const [deepTarget, setDeepTarget] = useState('')
  const [days, setDays] = useState(30)
  const [folders, setFolders] = useState<Array<{ name: string; subpath: string }>>([])
  const [links, setLinks] = useState<UploadLinkRow[]>([])
  const [created, setCreated] = useState<string>('')
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<UploadLinkRow | null>(null)

  useEffect(() => {
    let cancelled = false
    listFolderEntries('contract', deal.id, '')
      .then((res) => {
        if (!cancelled) setFolders(res.folders ?? [])
      })
      .catch(() => {
        /* 未绑定文件夹：仍可生成根目录链接，后端会校验 */
      })
    listProjectUploadLinks(deal.id)
      .then((rows) => {
        if (!cancelled) setLinks(rows)
      })
      .catch(() => {
        /* 列表失败不阻断新建 */
      })
    return () => {
      cancelled = true
    }
  }, [deal.id])

  const create = async () => {
    if (!title.trim()) {
      toast.error('请填写链接标题')
      return
    }
    setCreating(true)
    try {
      const res = await createProjectUploadLink({
        title: title.trim(),
        note: note.trim(),
        client_name: deal.parties.client,
        contract_id: deal.id,
        expires_days: days,
        target_subpath: deepTarget.trim() || target,
      })
      setCreated(buildUploadShareUrl(res.token))
      setLinks((prev) => [res, ...prev])
      toast.success('链接已生成')
    } catch (e) {
      toast.error(errMessage(e, '生成链接失败'))
    } finally {
      setCreating(false)
    }
  }

  const copy = async () => {
    const ok = await copyText(created)
    if (ok) toast.success('已复制')
    else toast.error('复制失败，请手动全选复制')
  }

  const revoke = async (row: UploadLinkRow) => {
    try {
      const next = await revokeProjectUploadLink(row.id)
      setLinks((prev) => prev.map((r) => (r.id === next.id ? next : r)))
      toast.success('链接已作废')
    } catch (e) {
      toast.error(errMessage(e, '作废失败'))
    } finally {
      setRevoking(null)
    }
  }

  return (
    <>
      <Dialog open onOpenChange={(v) => !v && onClose()}>
        <DialogContent className="max-h-[85vh] max-w-[560px] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>客户上传链接</DialogTitle>
            <DialogDescription>
              客户无需登录，上传直接写进本项目的合同文件夹；链接只显示一次。项目根目录会自动创建「律师回复/」，把给客户的定稿放进去，客户在原链接页即可下载（不需要再单独发送）。
            </DialogDescription>
          </DialogHeader>

          {!created ? (
            <div className="space-y-3">
              <Field label="链接标题">
                <Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
              </Field>
              <Field label="给客户的说明">
                <Textarea value={note} onChange={(e) => setNote(e.target.value)} className="min-h-[72px]" maxLength={500} />
              </Field>
              <Field label="上传到">
                <select
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                  className="h-9 w-full rounded-[6px] border border-input bg-background px-2 text-sm"
                >
                  <option value="">根目录</option>
                  {folders.map((f) => (
                    <option key={f.subpath} value={f.subpath}>
                      {f.name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="更深的子目录（可选）">
                <Input
                  value={deepTarget}
                  onChange={(e) => setDeepTarget(e.target.value)}
                  placeholder="如 2-办案/2026-01-08；填了就以它为准"
                />
              </Field>
              <Field label="有效期">
                <select
                  value={days}
                  onChange={(e) => setDays(Number(e.target.value))}
                  className="h-9 w-full rounded-[6px] border border-input bg-background px-2 text-sm"
                >
                  {EXPIRES.map((o) => (
                    <option key={o.days} value={o.days}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </Field>
              <Button className="w-full" onClick={() => void create()} disabled={creating}>
                {creating ? <Loader2 className="size-4 animate-spin" /> : <Link2 className="size-4" />}
                {creating ? '生成中…' : '生成链接'}
              </Button>
            </div>
          ) : (
            <div className="space-y-3">
              <p className="rounded-[6px] bg-status-yellow-bg px-3 py-2 text-[12px] text-status-yellow">
                链接只显示这一次，关闭后无法再取；如需换发请在下方作废旧链接后重新生成。
              </p>
              <div className="flex gap-2">
                <Input readOnly value={created} className="font-mono text-[11.5px]" />
                <Button variant="outline" onClick={() => void copy()}>
                  <Copy className="size-4" /> 复制
                </Button>
              </div>
              <Button variant="outline" className="w-full" onClick={() => setCreated('')}>
                再生成一条
              </Button>
            </div>
          )}

          {links.length > 0 && (
            <div className="mt-5 border-t border-border-light pt-3">
              <div className="mb-2 text-[11.5px] font-semibold">本项目已生成的链接</div>
              <ul className="space-y-1.5">
                {links.map((row) => (
                  <li key={row.id} className="flex items-center gap-2 rounded-[6px] bg-secondary/50 px-2.5 py-1.5 text-[11.5px]">
                    <span className="min-w-0 flex-1 truncate">{row.title}</span>
                    <span className="text-muted-foreground">{row.target_subpath || '根目录'}</span>
                    <span className={row.state === 'open' ? 'text-status-green' : 'text-muted-foreground'}>
                      {row.state === 'open' ? '生效中' : '已关闭'}
                    </span>
                    {row.state === 'open' && (
                      <button type="button" className="text-status-red hover:underline" onClick={() => setRevoking(row)}>
                        作废
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={revoking !== null}
        onOpenChange={(v) => !v && setRevoking(null)}
        title="作废这条上传链接？"
        description="客户手里的旧链接会立即失效；已上传的文件不受影响。"
        confirmText="作废"
        tone="destructive"
        onConfirm={() => revoking && void revoke(revoking)}
      />
    </>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[11.5px] font-[550] text-muted-foreground">{label}</span>
      {children}
    </label>
  )
}
