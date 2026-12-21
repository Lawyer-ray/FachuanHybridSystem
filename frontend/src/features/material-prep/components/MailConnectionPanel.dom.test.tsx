// @vitest-environment jsdom
/**
 * 邮箱连接与健康诊断面板。
 *
 * 这个面板是「未保存前先验通」的唯一入口，测试盯四件事：
 * 同步健康条如实反映上次失败与耗时、自动识别/测试连接回填草稿并给出能力结论、
 * 文件夹多选永不清空、保存时把表单归一成后端 MessageSourceUpdateIn。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DiscoverMailResult, TestConnectionResult } from '../inbox/api'
import type { InboxSource } from '../inbox/hooks/use-archive-settings'

const apiMock = vi.hoisted(() => ({
  discoverMailSource: vi.fn(),
  testMailSourceConnection: vi.fn(),
}))
const hooksMock = vi.hoisted(() => ({ useSaveArchiveSettings: vi.fn() }))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('../inbox/api', () => apiMock)
vi.mock('../inbox/hooks/use-archive-settings', () => hooksMock)
vi.mock('sonner', () => ({ toast: toastMock }))

import { MailConnectionPanel } from './MailConnectionPanel'

const baseSource: InboxSource = {
  id: 3,
  display_name: '案件邮箱',
  source_type: 'imap',
  credential_account: '',
  is_enabled: true,
  poll_interval_minutes: 30,
  sync_since: null,
  auto_archive_root: '',
  auto_archive_since: null,
  auto_case_file_since: null,
  auto_convert_since: null,
  mail_protocol: 'imap',
  imap_host: 'imap.example.com',
  imap_port: 993,
  imap_use_ssl: true,
  imap_account: 'user@example.com',
  ews_url: '',
  watched_folders: ['INBOX'],
  sender_whitelist: '',
  sender_blacklist: '',
  last_sync_at: null,
  last_sync_status: 'success',
  last_sync_error: '',
  last_sync_new_count: 0,
  last_sync_duration_ms: 0,
  consecutive_failures: 0,
  created_at: '2026-12-01T00:00:00Z',
}

function makeSource(over: Partial<InboxSource> = {}): InboxSource {
  return { ...baseSource, ...over }
}

function discoverResult(over: Partial<DiscoverMailResult> = {}): DiscoverMailResult {
  return {
    domain: 'example.com',
    provider: '腾讯企业邮',
    mail_protocol: 'imap',
    imap_host: 'imap.exmail.qq.com',
    imap_port: 993,
    imap_use_ssl: true,
    ews_url: '',
    ews_available: false,
    supports_idle: true,
    hint: '已按域名预设匹配',
    ...over,
  }
}

function testResult(over: Partial<TestConnectionResult> = {}): TestConnectionResult {
  return {
    ok: true,
    protocol_used: 'imap',
    host: 'imap.example.com',
    latency_ms: 42,
    capabilities: [],
    supports_idle: true,
    supports_ews: false,
    folders: [],
    inbox_count: null,
    message: '连接成功',
    hint: '',
    ...over,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

beforeEach(() => {
  vi.clearAllMocks()
  hooksMock.useSaveArchiveSettings.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({}),
    isPending: false,
  })
})

describe('MailConnectionPanel 同步健康条', () => {
  it('同步失败时显示连续失败次数、错误详情与耗时；缺省连续次数按 1 计', () => {
    const { unmount } = render(
      <MailConnectionPanel
        source={makeSource({
          last_sync_status: 'failed',
          consecutive_failures: 3,
          last_sync_error: 'IMAP AUTHENTICATIONFAILED',
          last_sync_duration_ms: 860,
        })}
        onClose={vi.fn()}
      />,
    )
    expect(screen.getByText('最近同步失败（连续 3 次）')).toBeTruthy()
    expect(screen.getByText('IMAP AUTHENTICATIONFAILED')).toBeTruthy()
    expect(screen.getByText('上次耗时 860 ms')).toBeTruthy()
    unmount()

    render(
      <MailConnectionPanel
        source={makeSource({
          last_sync_status: 'failed',
          consecutive_failures: undefined,
          last_sync_error: '',
          last_sync_duration_ms: 0,
        })}
        onClose={vi.fn()}
      />,
    )
    expect(screen.getByText('最近同步失败（连续 1 次）')).toBeTruthy()
    expect(screen.getByText('尚未测速')).toBeTruthy()
    expect(screen.queryByText('IMAP AUTHENTICATIONFAILED')).toBeNull()
  })

  it('同步中与正常态各自给出对应文案', () => {
    const { unmount } = render(
      <MailConnectionPanel
        source={makeSource({ last_sync_status: 'running', last_sync_duration_ms: 0 })}
        onClose={vi.fn()}
      />,
    )
    expect(screen.getByText('状态：同步中')).toBeTruthy()
    expect(screen.getByText('尚未测速')).toBeTruthy()
    unmount()

    render(
      <MailConnectionPanel
        source={makeSource({ last_sync_status: 'success', last_sync_duration_ms: 120 })}
        onClose={vi.fn()}
      />,
    )
    expect(screen.getByText('状态：正常')).toBeTruthy()
    expect(screen.getByText('上次耗时 120 ms')).toBeTruthy()
  })
})

describe('MailConnectionPanel 初始值与协议切换', () => {
  it('载入已保存配置，选 ews/auto 显示 EWS 地址输入框，选 imap 隐藏', () => {
    render(
      <MailConnectionPanel
        source={makeSource({
          mail_protocol: 'ews',
          imap_host: 'mail.example.com',
          imap_port: 1143,
          imap_use_ssl: false,
          imap_account: 'lawyer@example.com',
          ews_url: 'https://mail.example.com/EWS/Exchange.asmx',
          poll_interval_minutes: 15,
          watched_folders: ['INBOX', 'Sent'],
          sender_blacklist: 'noreply@',
        })}
        onClose={vi.fn()}
      />,
    )

    const protocol = screen.getByLabelText('连接协议') as HTMLSelectElement
    expect(protocol.value).toBe('ews')
    expect((screen.getByLabelText('邮箱主机') as HTMLInputElement).value).toBe('mail.example.com')
    expect((screen.getByLabelText('IMAP 端口') as HTMLInputElement).value).toBe('1143')
    expect((screen.getByLabelText(/启用 SSL/) as HTMLInputElement).checked).toBe(false)
    expect((screen.getByLabelText(/登录账号/) as HTMLInputElement).value).toBe('lawyer@example.com')
    expect((screen.getByLabelText(/Exchange EWS 地址/) as HTMLInputElement).value).toBe(
      'https://mail.example.com/EWS/Exchange.asmx',
    )
    expect((screen.getByLabelText(/兜底轮询间隔/) as HTMLInputElement).value).toBe('15')
    expect((screen.getByLabelText(/屏蔽发件人/) as HTMLTextAreaElement).value).toBe('noreply@')
    expect(screen.getByRole('button', { name: 'INBOX' }).className).toContain('bg-foreground')
    expect(screen.getByRole('button', { name: 'Sent' }).className).toContain('bg-foreground')

    fireEvent.change(protocol, { target: { value: 'auto' } })
    expect(screen.getByLabelText(/Exchange EWS 地址/)).toBeTruthy()
    fireEvent.change(protocol, { target: { value: 'imap' } })
    expect(screen.queryByLabelText(/Exchange EWS 地址/)).toBeNull()
  })

  it('未配置字段回落到默认值（imap / 993 / 30 / INBOX / 开启 SSL）', () => {
    const { unmount } = render(
      <MailConnectionPanel
        source={makeSource({
          mail_protocol: '',
          imap_host: '',
          imap_port: 0,
          imap_use_ssl: undefined,
          imap_account: '',
          ews_url: '',
          poll_interval_minutes: 0,
          watched_folders: undefined,
          sender_blacklist: '',
        })}
        onClose={vi.fn()}
      />,
    )
    expect((screen.getByLabelText('连接协议') as HTMLSelectElement).value).toBe('imap')
    expect((screen.getByLabelText('邮箱主机') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('IMAP 端口') as HTMLInputElement).value).toBe('993')
    expect((screen.getByLabelText(/启用 SSL/) as HTMLInputElement).checked).toBe(true)
    expect((screen.getByLabelText(/兜底轮询间隔/) as HTMLInputElement).value).toBe('30')
    expect((screen.getByLabelText(/屏蔽发件人/) as HTMLTextAreaElement).value).toBe('')
    expect(screen.getByRole('button', { name: 'INBOX' }).className).toContain('bg-foreground')
    unmount()

    // 显式空数组同样回落到 INBOX
    render(
      <MailConnectionPanel source={makeSource({ watched_folders: [] })} onClose={vi.fn()} />,
    )
    expect(screen.getByRole('button', { name: 'INBOX' }).className).toContain('bg-foreground')
  })
})

describe('MailConnectionPanel 自动识别', () => {
  it('账号与主机都为空时提示先填写，不发请求', () => {
    render(
      <MailConnectionPanel
        source={makeSource({ imap_account: '', credential_account: '', imap_host: '' })}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /自动识别/ }))
    expect(toastMock.error).toHaveBeenCalledWith('请先填写邮箱账号或服务器域名')
    expect(apiMock.discoverMailSource).not.toHaveBeenCalled()
  })

  it('识别成功：回填协议/主机/端口/SSL/EWS 并展示提示', async () => {
    const d = deferred<DiscoverMailResult>()
    apiMock.discoverMailSource.mockReturnValueOnce(d.promise)
    render(
      <MailConnectionPanel
        source={makeSource({
          imap_account: ' lawyer@example.com ',
          imap_host: 'old.example.com',
          mail_protocol: 'imap',
        })}
        onClose={vi.fn()}
      />,
    )

    const btn = screen.getByRole('button', { name: /自动识别/ }) as HTMLButtonElement
    fireEvent.click(btn)
    expect(apiMock.discoverMailSource).toHaveBeenCalledWith('lawyer@example.com')
    expect(btn.disabled).toBe(true)
    expect(btn.querySelector('.animate-spin')).toBeTruthy()

    d.resolve(
      discoverResult({
        provider: '腾讯企业邮',
        mail_protocol: 'ews',
        imap_host: 'imap.exmail.qq.com',
        imap_port: 993,
        imap_use_ssl: false,
        ews_url: 'https://exmail.qq.com/EWS/Exchange.asmx',
        hint: '按域名预设识别',
      }),
    )

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('已识别为 腾讯企业邮'))
    expect((screen.getByLabelText('连接协议') as HTMLSelectElement).value).toBe('ews')
    expect((screen.getByLabelText('邮箱主机') as HTMLInputElement).value).toBe('imap.exmail.qq.com')
    expect((screen.getByLabelText('IMAP 端口') as HTMLInputElement).value).toBe('993')
    expect((screen.getByLabelText(/启用 SSL/) as HTMLInputElement).checked).toBe(false)
    expect((screen.getByLabelText(/Exchange EWS 地址/) as HTMLInputElement).value).toBe(
      'https://exmail.qq.com/EWS/Exchange.asmx',
    )
    expect(screen.getByText('腾讯企业邮：按域名预设识别')).toBeTruthy()
    await waitFor(() => expect(btn.disabled).toBe(false))
  })

  it('识别探针依次回退凭证账号与主机名，空 ews_url 不覆盖原值', async () => {
    apiMock.discoverMailSource.mockResolvedValueOnce(discoverResult({ mail_protocol: 'auto', ews_url: '' }))
    const { unmount } = render(
      <MailConnectionPanel
        source={makeSource({
          imap_account: '',
          credential_account: 'cred@example.com',
          imap_host: 'imap.example.com',
          mail_protocol: 'auto',
          ews_url: 'https://old.example.com/EWS/Exchange.asmx',
        })}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /自动识别/ }))
    await waitFor(() => expect(apiMock.discoverMailSource).toHaveBeenCalledWith('cred@example.com'))
    expect((screen.getByLabelText(/Exchange EWS 地址/) as HTMLInputElement).value).toBe(
      'https://old.example.com/EWS/Exchange.asmx',
    )
    expect(screen.getByText('腾讯企业邮：已按域名预设匹配')).toBeTruthy()
    unmount()

    apiMock.discoverMailSource.mockResolvedValueOnce(discoverResult())
    render(
      <MailConnectionPanel
        source={makeSource({ imap_account: '', credential_account: '', imap_host: ' mail.example.com ' })}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /自动识别/ }))
    await waitFor(() => expect(apiMock.discoverMailSource).toHaveBeenLastCalledWith('mail.example.com'))
  })

  it('识别失败：toast 透出后端原话并恢复按钮', async () => {
    apiMock.discoverMailSource.mockRejectedValueOnce(new Error('MX 查询超时'))
    render(<MailConnectionPanel source={makeSource()} onClose={vi.fn()} />)
    const btn = screen.getByRole('button', { name: /自动识别/ }) as HTMLButtonElement
    fireEvent.click(btn)

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('MX 查询超时'))
    expect(btn.disabled).toBe(false)
    expect(screen.queryByText(/腾讯企业邮：/)).toBeNull()
  })
})

describe('MailConnectionPanel 测试连接', () => {
  it('成功：端口非法回落 993，展示协议/IDLE/EWS/收件箱/提示与服务器文件夹', async () => {
    const d = deferred<TestConnectionResult>()
    apiMock.testMailSourceConnection.mockReturnValueOnce(d.promise)
    render(
      <MailConnectionPanel
        source={makeSource({
          imap_host: 'imap.example.com',
          imap_account: 'user@example.com',
          ews_url: ' https://ignored.example.com/EWS ',
        })}
        onClose={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText('邮箱主机'), { target: { value: ' imap.example.com ' } })
    fireEvent.change(screen.getByLabelText('IMAP 端口'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText(/登录账号/), { target: { value: ' user@example.com ' } })

    const btn = screen.getByRole('button', { name: /测试连接/ }) as HTMLButtonElement
    fireEvent.click(btn)
    expect(btn.disabled).toBe(true)
    expect(btn.querySelector('.animate-spin')).toBeTruthy()
    expect(apiMock.testMailSourceConnection).toHaveBeenCalledWith(3, {
      mail_protocol: 'imap',
      imap_host: 'imap.example.com',
      imap_port: 993,
      imap_use_ssl: true,
      imap_account: 'user@example.com',
      ews_url: 'https://ignored.example.com/EWS',
    })

    d.resolve(
      testResult({
        ok: true,
        protocol_used: 'ews',
        supports_idle: false,
        supports_ews: true,
        inbox_count: 12,
        message: '连接成功，延迟 32ms',
        hint: '仅同步 INBOX 及其子文件夹',
        folders: ['INBOX', 'Sent', 'Archive'],
      }),
    )

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('连接成功，延迟 32ms'))
    await waitFor(() => expect(btn.disabled).toBe(false))
    expect(screen.getByText('连接成功，延迟 32ms')).toBeTruthy()
    expect(screen.getByText('协议: EWS')).toBeTruthy()
    expect(screen.getByText('高频轻量探测')).toBeTruthy()
    expect(screen.getByText('支持 Exchange EWS')).toBeTruthy()
    expect(screen.getByText('收件箱 12 封')).toBeTruthy()
    expect(screen.getByText('仅同步 INBOX 及其子文件夹')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'INBOX' })).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Archive' })).toBeTruthy()
  })

  it('成功但无细节：默认成功文案、IDLE 标签，不显示 EWS/收件箱/提示', async () => {
    apiMock.testMailSourceConnection.mockResolvedValueOnce(
      testResult({
        ok: true,
        protocol_used: 'imap',
        supports_idle: true,
        supports_ews: false,
        inbox_count: null,
        message: '',
        hint: '',
        folders: undefined as unknown as string[],
      }),
    )
    render(<MailConnectionPanel source={makeSource({ watched_folders: ['INBOX'] })} onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /测试连接/ }))

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('连接测试通过'))
    expect(screen.getByText('协议: IMAP')).toBeTruthy()
    expect(screen.getByText('支持秒级推送 (IDLE/EWS)')).toBeTruthy()
    expect(screen.queryByText('支持 Exchange EWS')).toBeNull()
    expect(screen.queryByText(/收件箱/)).toBeNull()
    expect(screen.queryByText('仅同步 INBOX 及其子文件夹')).toBeNull()
  })

  it('失败：展示后端失败原因且不显示成功能力标签；消息为空时用兜底文案', async () => {
    apiMock.testMailSourceConnection.mockResolvedValueOnce(
      testResult({
        ok: false,
        message: '认证失败：密码过期',
        supports_idle: true,
        supports_ews: true,
        inbox_count: 5,
        folders: ['Sent'],
      }),
    )
    const { unmount } = render(<MailConnectionPanel source={makeSource()} onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /测试连接/ }))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('认证失败：密码过期'))
    expect(screen.getByText('认证失败：密码过期')).toBeTruthy()
    expect(screen.queryByText('协议: IMAP')).toBeNull()
    expect(screen.queryByText('支持秒级推送 (IDLE/EWS)')).toBeNull()
    expect(screen.queryByText('支持 Exchange EWS')).toBeNull()
    expect(screen.queryByText('收件箱 5 封')).toBeNull()
    unmount()

    apiMock.testMailSourceConnection.mockResolvedValueOnce(testResult({ ok: false, message: '' }))
    render(<MailConnectionPanel source={makeSource()} onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /测试连接/ }))
    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('连接测试失败'))
  })

  it('请求抛错：toast 透出 errMessage', async () => {
    apiMock.testMailSourceConnection.mockRejectedValueOnce(new Error('网络不通'))
    render(<MailConnectionPanel source={makeSource()} onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /测试连接/ }))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('网络不通'))
    expect(screen.queryByText('连接成功')).toBeNull()
  })
})

describe('MailConnectionPanel 文件夹切换', () => {
  it('服务器文件夹并入去重；可增可减，唯一选中项不会被清空', async () => {
    apiMock.testMailSourceConnection.mockResolvedValueOnce(
      testResult({ folders: ['INBOX', 'Sent', 'Archive'] }),
    )
    render(
      <MailConnectionPanel
        source={makeSource({ watched_folders: ['INBOX', 'Sent'] })}
        onClose={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /测试连接/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Archive' })).toBeTruthy())
    expect(screen.getAllByRole('button', { name: 'INBOX' })).toHaveLength(1)

    const archive = screen.getByRole('button', { name: 'Archive' })
    expect(archive.className).not.toContain('bg-foreground')
    fireEvent.click(archive)
    expect(archive.className).toContain('bg-foreground')

    const sent = screen.getByRole('button', { name: 'Sent' })
    fireEvent.click(sent)
    expect(sent.className).not.toContain('bg-foreground')
    fireEvent.click(archive)
    expect(archive.className).not.toContain('bg-foreground')

    // 只剩 INBOX 一个选中项时再点它，不允许清零
    fireEvent.click(screen.getByRole('button', { name: 'INBOX' }))
    expect(screen.getByRole('button', { name: 'INBOX' }).className).toContain('bg-foreground')
  })
})

describe('MailConnectionPanel 保存', () => {
  it('trim 文本、原样保留黑名单，成功后 toast 并关闭', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({})
    hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync, isPending: false })
    const onClose = vi.fn()
    render(
      <MailConnectionPanel
        source={makeSource({
          id: 7,
          mail_protocol: 'imap',
          imap_use_ssl: true,
          watched_folders: ['INBOX', 'Sent'],
        })}
        onClose={onClose}
      />,
    )

    fireEvent.change(screen.getByLabelText('连接协议'), { target: { value: 'ews' } })
    fireEvent.change(screen.getByLabelText('邮箱主机'), { target: { value: ' mail.example.com ' } })
    fireEvent.change(screen.getByLabelText('IMAP 端口'), { target: { value: '1143' } })
    fireEvent.change(screen.getByLabelText(/登录账号/), { target: { value: ' user@example.com ' } })
    fireEvent.change(screen.getByLabelText(/Exchange EWS 地址/), {
      target: { value: ' https://mail.example.com/EWS/Exchange.asmx ' },
    })
    fireEvent.change(screen.getByLabelText(/兜底轮询间隔/), { target: { value: '15' } })
    fireEvent.click(screen.getByLabelText(/启用 SSL/))
    fireEvent.change(screen.getByLabelText(/屏蔽发件人/), { target: { value: ' noreply@ ' } })

    fireEvent.click(screen.getByRole('button', { name: '保存连接设置' }))

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('已保存邮箱连接设置'))
    expect(mutateAsync).toHaveBeenCalledWith({
      id: 7,
      body: {
        mail_protocol: 'ews',
        imap_host: 'mail.example.com',
        imap_port: 1143,
        imap_use_ssl: false,
        imap_account: 'user@example.com',
        ews_url: 'https://mail.example.com/EWS/Exchange.asmx',
        poll_interval_minutes: 15,
        watched_folders: ['INBOX', 'Sent'],
        sender_blacklist: ' noreply@ ',
      },
    })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('空字段转 null，非法端口与轮询间隔回落 993 / 30', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({})
    hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync, isPending: false })
    const onClose = vi.fn()
    render(
      <MailConnectionPanel
        source={makeSource({
          id: 9,
          imap_host: '',
          imap_account: '',
          ews_url: '',
          sender_blacklist: '   ',
          watched_folders: ['INBOX'],
        })}
        onClose={onClose}
      />,
    )

    fireEvent.change(screen.getByLabelText('IMAP 端口'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText(/兜底轮询间隔/), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: '保存连接设置' }))

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(1))
    expect(mutateAsync.mock.calls[0]![0]).toEqual({
      id: 9,
      body: {
        mail_protocol: 'imap',
        imap_host: null,
        imap_port: 993,
        imap_use_ssl: true,
        imap_account: null,
        ews_url: null,
        poll_interval_minutes: 30,
        watched_folders: ['INBOX'],
        sender_blacklist: null,
      },
    })
    expect(onClose).toHaveBeenCalled()
  })

  it('端口越界（0 / 70000）与轮询间隔 0 回落默认', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({})
    hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync, isPending: false })
    const { unmount } = render(<MailConnectionPanel source={makeSource({ id: 5 })} onClose={vi.fn()} />)

    fireEvent.change(screen.getByLabelText('IMAP 端口'), { target: { value: '0' } })
    fireEvent.change(screen.getByLabelText(/兜底轮询间隔/), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: '保存连接设置' }))
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(1))
    expect(mutateAsync.mock.calls[0]![0].body.imap_port).toBe(993)
    expect(mutateAsync.mock.calls[0]![0].body.poll_interval_minutes).toBe(30)
    unmount()

    render(<MailConnectionPanel source={makeSource({ id: 5 })} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('IMAP 端口'), { target: { value: '70000' } })
    fireEvent.click(screen.getByRole('button', { name: '保存连接设置' }))
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2))
    expect(mutateAsync.mock.calls[1]![0].body.imap_port).toBe(993)
  })

  it('保存失败：toast 展示错误原话且不关闭弹窗', async () => {
    hooksMock.useSaveArchiveSettings.mockReturnValue({
      mutateAsync: vi.fn().mockRejectedValue(new Error('没有权限修改该来源')),
      isPending: false,
    })
    const onClose = vi.fn()
    render(<MailConnectionPanel source={makeSource()} onClose={onClose} />)

    fireEvent.click(screen.getByRole('button', { name: '保存连接设置' }))
    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('没有权限修改该来源'))
    expect(onClose).not.toHaveBeenCalled()
  })

  it('保存中：取消与保存按钮禁用，保存按钮显示转圈', () => {
    hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync: vi.fn(), isPending: true })
    render(<MailConnectionPanel source={makeSource()} onClose={vi.fn()} />)

    expect((screen.getByRole('button', { name: '取消' }) as HTMLButtonElement).disabled).toBe(true)
    const saveBtn = screen.getByRole('button', { name: '保存连接设置' }) as HTMLButtonElement
    expect(saveBtn.disabled).toBe(true)
    expect(saveBtn.querySelector('.animate-spin')).toBeTruthy()
  })
})

describe('MailConnectionPanel 取消', () => {
  it('点击取消调用 onClose', () => {
    const onClose = vi.fn()
    render(<MailConnectionPanel source={makeSource()} onClose={onClose} />)
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
