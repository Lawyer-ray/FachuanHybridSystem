/**
 * 项目页的「客户上传」卡：给客户法务/对方生成一条**项目文件夹**上传链接。
 *
 * 与材料预处理页的链接不同：`folder_mode=true`，客户上传的文件直接写进本项目的
 * 合同文件夹，不生成收件箱材料包。
 *
 * **落点由后端定死**：`<绑定根>/客户资料/<YYYY.MM.DD>-<客户备注|客户上传材料>`。
 * 这里不再提供「上传到哪个子目录」——外部客户没有判断该放哪一栏的上下文，
 * 让他选只会把同一批材料散落到根目录、办案、律师资料各处。日期子目录由后端在
 * 上传那一刻建，一批一批分开放。
 *
 * **没绑定文件夹就发不出链接**：客户上传无处落地。后端会拒（`LINK_FOLDER_REQUIRED`），
 * 前端在这里就先拦住并把话说明白，别让人填完整个弹窗才被拒。
 *
 * 客户是临时用户：不需要登录；上传页展示的是律师放进 ``律师回复/`` 的结果
 * 文件（不是客户自己的上传），有项目账号的人可以走正常登录进项目与律师协作。
 */

import { useEffect, useState } from 'react'

import { Copy, Link2, Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { copyText } from '@/lib/clipboard'
import { errMessage } from '@/lib/errors'

import { getContractFolderBinding } from '../../api'
import { buildUploadShareUrl, createProjectUploadLink, listProjectUploadLinks, revokeProjectUploadLink, type UploadLinkRow } from '../../api/upload-links'
import type { WorkbenchDeal } from '../../types'
import { ActionButton, Card, Pill } from './ui'

const EXPIRES = [
  { days: 7, label: '7 天' },
  { days: 30, label: '30 天' },
  { days: 90, label: '90 天' },
]

export function ClientUploadCard({ deal }: { deal: WorkbenchDeal }) {
  const [open, setOpen] = useState(false)
  /** 是否已绑定文件夹：null = 还在查（此时先不禁用，避免闪一下灰按钮） */
  const [bound, setBound] = useState<boolean | null>(null)

  useEffect(() => {
    let cancelled = false
    getContractFolderBinding(deal.id)
      .then((b) => {
        if (!cancelled) setBound(b !== null)
      })
      .catch(() => {
        /* 查不到绑定信息不该把入口锁死：真没绑定时后端/弹窗还会再拦一次 */
        if (!cancelled) setBound(null)
      })
    return () => {
      cancelled = true
    }
  }, [deal.id])

  const blocked = bound === false

  return (
    /* 一行的尺寸：标题+标签 / 一句说明 / 右侧主按钮。细则（只显示一次、落到哪个日期目录）
       全部下沉到弹窗——卡片只是入口，站在这儿的人不需要先读两段说明。 */
    <Card>
      <div className="flex items-center gap-3 px-[18px] py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h4 className="text-small font-[620]">客户上传</h4>
            <Pill>外部链接</Pill>
          </div>
          <p className="mt-1 text-meta leading-[1.55] text-muted-foreground">
            对方免登录上传，一律落进「客户资料」，并按上传日期自动建子目录（如 2026.12.01-客户上传材料）；
            定稿放「律师回复/」，客户在原链接即可下载。
          </p>
          {blocked && (
            <p className="mt-1 text-meta leading-[1.55] text-status-red-fg">
              本项目还没绑定文件夹，客户上传无处落地——先在右栏「合同文件夹」绑定目录，再来生成链接。
            </p>
          )}
        </div>
        <ActionButton dark disabled={blocked} title={blocked ? '先绑定合同文件夹' : undefined} onClick={() => setOpen(true)}>
          生成客户上传链接
        </ActionButton>
      </div>
      {open && <ProjectUploadLinkDialog deal={deal} onClose={() => setOpen(false)} />}
    </Card>
  )
}

function ProjectUploadLinkDialog({ deal, onClose }: { deal: WorkbenchDeal; onClose: () => void }) {
  const [title, setTitle] = useState(deal.client)
  const [note, setNote] = useState('请上传本次材料（合同 / 证据 / 往来记录），律师收到后会与您联系。')
  const [days, setDays] = useState(30)
  const [links, setLinks] = useState<UploadLinkRow[]>([])
  /** 列表三态（见 components/shared/AsyncState）：「没读到」不能长得跟「没有链接」一样 */
  const [listLoading, setListLoading] = useState(true)
  const [listError, setListError] = useState<string | null>(null)
  /** 加一跳让下面的 effect 重拉列表（重试入口用） */
  const [listNonce, setListNonce] = useState(0)
  const [created, setCreated] = useState<string>('')
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<UploadLinkRow | null>(null)

  useEffect(() => {
    let cancelled = false
    listProjectUploadLinks(deal.id)
      .then((rows) => {
        if (!cancelled) setLinks(rows)
      })
      .catch((e) => {
        /* 列表失败不阻断新建，但必须让人看见：否则「接口挂了」被读成「还没有链接」 */
        if (!cancelled) setListError(errMessage(e, '已生成链接读取失败'))
      })
      .finally(() => {
        if (!cancelled) setListLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [deal.id, listNonce])

  const retryList = () => {
    setListLoading(true)
    setListError(null)
    setListNonce((n) => n + 1)
  }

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
              客户无需登录，上传直接写进本项目合同文件夹；链接只显示一次。定稿放「律师回复/」，客户在原链接页即可下载。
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
              {/* 落点不给选：客户上传统一进「客户资料」，日期子目录后台上传时自动建。
                  这里只说清楚会发生什么，不留可改的控件。 */}
              <div className="rounded-ctl bg-secondary/60 px-3 py-2 text-meta leading-[1.6] text-muted-foreground">
                客户上传的文件统一落到<b className="font-[620] text-secondary-foreground">客户资料/</b>
                ，并按上传当天自动建子目录（如 <span className="tabular-nums">2026.12.01-客户上传材料</span>
                ，客户在链接页填的备注会接在日期后面）。
              </div>
              <Field label="有效期">
                <select
                  value={days}
                  onChange={(e) => setDays(Number(e.target.value))}
                  className="h-9 w-full rounded-ctl border border-input bg-background px-2 text-body"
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
              <p className="rounded-ctl bg-status-yellow-bg px-3 py-2 text-small text-status-yellow-fg">
                链接只显示这一次，关闭后无法再取；需换发请在下方作废旧链接后重新生成。
              </p>
              <div className="flex gap-2">
                <Input readOnly value={created} className="font-mono text-meta" />
                <Button variant="outline" onClick={() => void copy()}>
                  <Copy className="size-4" /> 复制
                </Button>
              </div>
              <Button variant="outline" className="w-full" onClick={() => setCreated('')}>
                再生成一条
              </Button>
            </div>
          )}

          {(listLoading || listError !== null) && (
            <div className="mt-5 border-t border-border-light pt-3">
              {listLoading && <LoadingBlock size="sm" text="正在读取已生成的链接…" className="py-4" />}
              {listError && (
                <ErrorBlock error={listError} fallback="已生成链接读取失败" retryText="重试" onRetry={retryList} />
              )}
            </div>
          )}

          {links.length > 0 && (
            <div className="mt-5 border-t border-border-light pt-3">
              <div className="mb-2 text-meta font-semibold">本项目已生成的链接</div>
              <ul className="space-y-1.5">
                {links.map((row) => (
                  <li key={row.id} className="flex items-center gap-2 rounded-ctl bg-secondary/50 px-2.5 py-1.5 text-meta">
                    <span className="min-w-0 flex-1 truncate">{row.title}</span>
                    <span className="text-muted-foreground">{row.target_subpath ? `${row.target_subpath}/日期子目录` : '客户资料'}</span>
                    <span className={row.state === 'open' ? 'text-status-green-fg' : 'text-muted-foreground'}>
                      {row.state === 'open' ? '生效中' : '已关闭'}
                    </span>
                    {row.state === 'open' && (
                      <button type="button" className="text-status-red-fg hover:underline" onClick={() => setRevoking(row)}>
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
      <span className="mb-1 block text-meta font-[550] text-muted-foreground">{label}</span>
      {children}
    </label>
  )
}
