import { useState } from 'react'
import { CheckCircle2, Loader2, PlugZap, Sparkles, XCircle } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { DialogFooter } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import type { components } from '@/types/api-schema'
import {
  discoverMailSource,
  testMailSourceConnection,
  type TestConnectionResult,
} from '../inbox/api'
import { useSaveArchiveSettings, type InboxSource } from '../inbox/hooks/use-archive-settings'

const PROTOCOL_OPTIONS = [
  { value: 'ews', label: 'Exchange EWS（推荐自建 Exchange）' },
  { value: 'imap', label: 'IMAP（两段式 + IDLE 秒级推送）' },
  { value: 'auto', label: '自动选择（EWS 优先，失败回落 IMAP）' },
] as const

/**
 * 邮箱连接与健康诊断面板（挂在 ArchiveSettingsDialog 的「邮箱连接」页签内）。
 *
 * 解决以往必须进 Django Admin 手填主机/端口/过滤规则且看不到报错的痛点：
 * - 一键「自动识别」：按邮箱域名预设 / MX / RFC 6186 SRV / Exchange EWS 探测自动填参；
 * - 一键「测试连接」：未保存前即可实时验通，展示延迟、IDLE/EWS 能力与可选文件夹；
 * - 同步健康条：直接呈现上次同步状态、耗时与失败原因。
 */
export function MailConnectionPanel({ source, onClose }: { source: InboxSource; onClose: () => void }) {
  const save = useSaveArchiveSettings()
  const [protocol, setProtocol] = useState(source.mail_protocol || 'imap')
  const [imapHost, setImapHost] = useState(source.imap_host || '')
  const [imapPort, setImapPort] = useState(String(source.imap_port || 993))
  const [useSsl, setUseSsl] = useState(source.imap_use_ssl ?? true)
  const [imapAccount, setImapAccount] = useState(source.imap_account || '')
  const [ewsUrl, setEwsUrl] = useState(source.ews_url || '')
  const [pollMinutes, setPollMinutes] = useState(String(source.poll_interval_minutes || 30))
  const [folders, setFolders] = useState<string[]>(
    source.watched_folders && source.watched_folders.length > 0 ? source.watched_folders : ['INBOX'],
  )
  const [blacklist, setBlacklist] = useState(source.sender_blacklist || '')

  const [discovering, setDiscovering] = useState(false)
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<TestConnectionResult | null>(null)
  const [discoverHint, setDiscoverHint] = useState<string | null>(null)

  const probeInput = imapAccount.trim() || source.credential_account || imapHost.trim()

  const handleDiscover = async () => {
    if (!probeInput) {
      toast.error('请先填写邮箱账号或服务器域名')
      return
    }
    setDiscovering(true)
    setDiscoverHint(null)
    try {
      const res = await discoverMailSource(probeInput)
      setProtocol(res.mail_protocol)
      setImapHost(res.imap_host)
      setImapPort(String(res.imap_port))
      setUseSsl(res.imap_use_ssl)
      if (res.ews_url) setEwsUrl(res.ews_url)
      setDiscoverHint(`${res.provider}：${res.hint}`)
      toast.success(`已识别为 ${res.provider}`)
    } catch (e: unknown) {
      toast.error(errMessage(e, '自动识别失败'))
    } finally {
      setDiscovering(false)
    }
  }

  const handleTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      const parsedPort = Number.parseInt(imapPort, 10)
      const res = await testMailSourceConnection(source.id, {
        mail_protocol: protocol,
        imap_host: imapHost.trim(),
        imap_port: Number.isFinite(parsedPort) ? parsedPort : 993,
        imap_use_ssl: useSsl,
        imap_account: imapAccount.trim(),
        ews_url: ewsUrl.trim(),
      })
      setTestResult(res)
      if (res.ok) toast.success(res.message || '连接测试通过')
      else toast.error(res.message || '连接测试失败')
    } catch (e: unknown) {
      toast.error(errMessage(e, '连接测试请求失败'))
    } finally {
      setTesting(false)
    }
  }

  const toggleFolder = (name: string) => {
    setFolders((prev) => {
      if (prev.includes(name)) {
        const next = prev.filter((item) => item !== name)
        return next.length > 0 ? next : ['INBOX']
      }
      return [...prev, name]
    })
  }

  const handleSave = () => {
    const parsedPort = Number.parseInt(imapPort, 10)
    const parsedPoll = Number.parseInt(pollMinutes, 10)
    const body: components['schemas']['MessageSourceUpdateIn'] = {
      mail_protocol: protocol,
      imap_host: imapHost.trim() || null,
      imap_port: Number.isFinite(parsedPort) && parsedPort >= 1 && parsedPort <= 65535 ? parsedPort : 993,
      imap_use_ssl: useSsl,
      imap_account: imapAccount.trim() || null,
      ews_url: ewsUrl.trim() || null,
      poll_interval_minutes: Number.isFinite(parsedPoll) && parsedPoll >= 1 ? parsedPoll : 30,
      watched_folders: folders,
      sender_blacklist: blacklist.trim() ? blacklist : null,
    }
    save
      .mutateAsync({ id: source.id, body })
      .then(() => {
        toast.success('已保存邮箱连接设置')
        onClose()
      })
      .catch((e: unknown) => toast.error(errMessage(e, '保存邮箱连接设置失败')))
  }

  const isFailed = source.last_sync_status === 'failed'
  const availableFolders = testResult?.folders ?? []

  return (
    <>
      <div className="max-h-[calc(var(--app-vh)*60)] space-y-3 overflow-y-auto py-2 pr-1">
        {/* 当前同步健康态条 */}
        <div
          className={cn(
            'rounded-card border px-3 py-2 text-small',
            isFailed
              ? 'border-status-red/30 bg-status-red-bg text-status-red-fg'
              : 'border-border bg-secondary/40 text-secondary-foreground',
          )}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium">
              {isFailed
                ? `最近同步失败（连续 ${source.consecutive_failures ?? 1} 次）`
                : `状态：${source.last_sync_status === 'running' ? '同步中' : '正常'}`}
            </span>
            <span className="text-meta text-muted-foreground">
              {source.last_sync_duration_ms ? `上次耗时 ${source.last_sync_duration_ms} ms` : '尚未测速'}
            </span>
          </div>
          {isFailed && source.last_sync_error && (
            <p className="mt-1 break-all text-meta">{source.last_sync_error}</p>
          )}
        </div>

        {/* 协议选择 + 自动识别 */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label className="text-body font-medium" htmlFor="mail-protocol">
              连接协议
            </label>
            <button
              type="button"
              onClick={() => void handleDiscover()}
              disabled={discovering}
              className="inline-flex items-center gap-1 rounded-ctl border border-input bg-background px-2 py-1 text-meta font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
            >
              {discovering ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
              自动识别
            </button>
          </div>
          <select
            id="mail-protocol"
            value={protocol}
            onChange={(e) => setProtocol(e.target.value)}
            className="h-9 w-full rounded-card border border-input bg-transparent px-2 text-body"
          >
            {PROTOCOL_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          {discoverHint && (
            <p className="rounded-tag bg-status-blue-bg px-2 py-1 text-meta text-status-blue">{discoverHint}</p>
          )}
        </div>

        {/* 服务器参数 */}
        <div className="grid grid-cols-3 gap-2">
          <div className="col-span-2 space-y-1">
            <label className="text-small font-medium" htmlFor="mail-host">
              邮箱主机
            </label>
            <Input
              id="mail-host"
              value={imapHost}
              onChange={(e) => setImapHost(e.target.value)}
              placeholder="如 mail.example.com / imap.exmail.qq.com"
              className="text-small"
            />
          </div>
          <div className="space-y-1">
            <label className="text-small font-medium" htmlFor="mail-port">
              IMAP 端口
            </label>
            <Input
              id="mail-port"
              type="number"
              value={imapPort}
              onChange={(e) => setImapPort(e.target.value)}
              className="text-small"
            />
          </div>
        </div>

        {(protocol === 'ews' || protocol === 'auto') && (
          <div className="space-y-1">
            <label className="text-small font-medium" htmlFor="mail-ews-url">
              Exchange EWS 地址（留空按主机自动推断）
            </label>
            <Input
              id="mail-ews-url"
              value={ewsUrl}
              onChange={(e) => setEwsUrl(e.target.value)}
              placeholder="https://mail.example.com/EWS/Exchange.asmx"
              className="text-small"
            />
          </div>
        )}

        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <label className="text-small font-medium" htmlFor="mail-account">
              登录账号（留空用凭证账号）
            </label>
            <Input
              id="mail-account"
              value={imapAccount}
              onChange={(e) => setImapAccount(e.target.value)}
              placeholder={source.credential_account || 'user@firm.com'}
              className="text-small"
            />
          </div>
          <div className="space-y-1">
            <label className="text-small font-medium" htmlFor="mail-poll">
              兜底轮询间隔（分钟）
            </label>
            <Input
              id="mail-poll"
              type="number"
              min={1}
              value={pollMinutes}
              onChange={(e) => setPollMinutes(e.target.value)}
              className="text-small"
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-small text-secondary-foreground">
          <input
            type="checkbox"
            checked={useSsl}
            onChange={(e) => setUseSsl(e.target.checked)}
            className="size-4"
          />
          启用 SSL/TLS 加密连接（993 端口开启；143 STARTTLS 关闭）
        </label>

        {/* 在线测试连接 */}
        <div className="space-y-2 border-t border-border pt-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-small font-medium">连通性与服务端能力探测</span>
            <Button type="button" variant="outline" size="sm" onClick={() => void handleTest()} disabled={testing}>
              {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PlugZap className="h-3.5 w-3.5" />}
              测试连接
            </Button>
          </div>
          {testResult && (
            <div
              className={cn(
                'space-y-1.5 rounded-card border p-2.5 text-small',
                testResult.ok
                  ? 'border-status-green/30 bg-status-green-bg text-status-green-fg'
                  : 'border-status-red/30 bg-status-red-bg text-status-red-fg',
              )}
            >
              <div className="flex items-center gap-1.5 font-medium">
                {testResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                <span>{testResult.message}</span>
              </div>
              {testResult.ok && (
                <div className="flex flex-wrap gap-1.5 text-micro">
                  <span className="rounded-pill bg-background/70 px-2 py-0.5 text-foreground">
                    协议: {testResult.protocol_used.toUpperCase()}
                  </span>
                  <span className="rounded-pill bg-background/70 px-2 py-0.5 text-foreground">
                    {testResult.supports_idle ? '支持秒级推送 (IDLE/EWS)' : '高频轻量探测'}
                  </span>
                  {testResult.supports_ews && (
                    <span className="rounded-pill bg-status-blue-bg px-2 py-0.5 text-status-blue">
                      支持 Exchange EWS
                    </span>
                  )}
                  {testResult.inbox_count != null && (
                    <span className="rounded-pill bg-background/70 px-2 py-0.5 text-foreground">
                      收件箱 {testResult.inbox_count} 封
                    </span>
                  )}
                </div>
              )}
              {testResult.hint && <p className="text-meta">{testResult.hint}</p>}
            </div>
          )}
        </div>

        {/* 监听文件夹多选（测试连接后可直接点选服务器子文件夹） */}
        <div className="space-y-1.5">
          <span className="text-small font-medium">同步文件夹</span>
          <div className="flex flex-wrap gap-1.5">
            {Array.from(new Set([...folders, ...availableFolders])).map((name) => {
              const active = folders.includes(name)
              return (
                <button
                  key={name}
                  type="button"
                  onClick={() => toggleFolder(name)}
                  className={cn(
                    'rounded-pill border px-2.5 py-0.5 text-meta transition-colors',
                    active
                      ? 'border-foreground bg-foreground text-background'
                      : 'border-border bg-background text-secondary-foreground hover:bg-secondary',
                  )}
                >
                  {name}
                </button>
              )
            })}
          </div>
        </div>

        {/* 发件人黑名单（第一阶段先过滤，不耗附件带宽） */}
        <div className="space-y-1">
          <label className="text-small font-medium" htmlFor="mail-blacklist">
            屏蔽发件人（每行一个关键词，拉取前即过滤）
          </label>
          <textarea
            id="mail-blacklist"
            rows={2}
            value={blacklist}
            onChange={(e) => setBlacklist(e.target.value)}
            placeholder="noreply@&#10;newsletter@"
            className="w-full rounded-card border border-input bg-transparent px-2.5 py-1.5 text-small"
          />
        </div>
      </div>

      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={save.isPending}>
          取消
        </Button>
        <Button onClick={handleSave} disabled={save.isPending}>
          {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          保存连接设置
        </Button>
      </DialogFooter>
    </>
  )
}
