// @vitest-environment jsdom
/**
 * 法院短信处理链路 API 层。
 *
 * 这一层的每个函数都在做「契约 → 界面」的翻译，翻错了不会报错，只会让律师看到错的东西：
 * · `success !== true` 被当成成功 → 弹窗一路进到「已完成」，实际后端什么都没落；
 * · `copied === undefined` 写成 `copied` → 界面显示「复制 0 个」而不是「不支持」；
 * · 列表的 `status_group` 在 `all` 时**不能**传（后端会按未知分组返回空列表）。
 * 所以这里把每条翻译规则钉住。
 */
import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    method: string
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  let nextJson: unknown = {}
  let nextBlob: Blob = new Blob(['x'])

  const client = {
    get: (path: string, opts?: Record<string, unknown>) => {
      calls.push({ method: 'get', path, opts })
      return {
        json: async () => nextJson,
        blob: async () => nextBlob,
      }
    },
    post: (path: string, opts?: Record<string, unknown>) => {
      calls.push({ method: 'post', path, opts })
      return { json: async () => nextJson }
    },
    delete: (path: string, opts?: Record<string, unknown>) => {
      calls.push({ method: 'delete', path, opts })
      return { json: async () => nextJson }
    },
  }
  return {
    calls,
    client,
    setJson: (v: unknown) => {
      nextJson = v
    },
    setBlob: (v: Blob) => {
      nextBlob = v
    },
  }
})

vi.mock('./tools', () => ({ automationApi: h.client }))
vi.mock('./download', () => ({
  API_BASE_URL: 'http://backend.test',
  withAuthToken: async (url: string) => `${url}?ticket=TICKET`,
}))
vi.mock('@/lib/api', () => ({ UPLOAD_TIMEOUT_MS: 600_000 }))

import {
  abortCourtSmsTask,
  assignCourtSmsCase,
  copyCourtSmsDocsToClipboard,
  courtSmsDocDownloadUrl,
  courtSmsDownloadAllUrl,
  deleteCourtSms,
  fetchCourtSmsDocBlob,
  getCourtSmsDetail,
  listCourtSms,
  retryCourtSms,
  uploadCourtSmsMaterials,
} from './court-sms'

const lastCall = () => h.calls[h.calls.length - 1]!

describe('下载地址与二进制', () => {
  it('单件文书地址走 automation 前缀并换成带票据的绝对地址', async () => {
    expect(await courtSmsDocDownloadUrl(7, 2)).toBe(
      'http://backend.test/automation/court-sms/7/documents/2/download?ticket=TICKET',
    )
  })

  it('打包下载地址同样换票', async () => {
    expect(await courtSmsDownloadAllUrl(7)).toBe(
      'http://backend.test/automation/court-sms/7/documents/download-all?ticket=TICKET',
    )
  })

  it('取二进制走 Authorization 头（不消耗一次性票据）', async () => {
    const blob = new Blob(['pdf'])
    h.setBlob(blob)
    expect(await fetchCourtSmsDocBlob(7, 3)).toBe(blob)
    expect(lastCall()).toMatchObject({ method: 'get', path: 'court-sms/7/documents/3/download' })
  })
})

describe('复制到系统剪贴板', () => {
  it('成功时回传条数，reason 缺省为 null', async () => {
    h.setJson({ success: true, copied: 2 })
    await expect(copyCourtSmsDocsToClipboard(7, [0, 1])).resolves.toEqual({
      success: true,
      copied: 2,
      reason: null,
    })
    expect(lastCall()).toMatchObject({ method: 'post', path: 'court-sms/7/documents/copy-to-clipboard' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ indexes: [0, 1] })
  })

  it('非 macOS（unsupported）时透传 reason，交给调用方降级', async () => {
    h.setJson({ success: false, copied: 0, reason: 'unsupported' })
    await expect(copyCourtSmsDocsToClipboard(7, [0])).resolves.toEqual({
      success: false,
      copied: 0,
      reason: 'unsupported',
    })
  })

  it('只有 message 没有 success 时抛错（不能当成功）', async () => {
    h.setJson({ message: '后端未安装依赖' })
    await expect(copyCourtSmsDocsToClipboard(7, [0])).rejects.toThrow('后端未安装依赖')
  })
})

describe('提交客户转交材料', () => {
  it('files[] 逐个 append，note 非空才带 content', async () => {
    h.setJson({ success: true, data: { id: 11, materials: { saved: ['a.pdf'], skipped: [] } } })
    const files = [new File(['1'], 'a.pdf'), new File(['2'], 'b.pdf')]

    await expect(uploadCourtSmsMaterials(files, '  客户微信转来的判决书  ')).resolves.toEqual({
      id: 11,
      materials: { saved: ['a.pdf'], skipped: [] },
    })

    const call = lastCall()
    expect(call).toMatchObject({ method: 'post', path: 'court-sms/upload' })
    const body = (call.opts as { body: FormData }).body
    expect(body.getAll('files')).toHaveLength(2)
    expect(body.get('content')).toBe('客户微信转来的判决书')
    expect((call.opts as { timeout: number }).timeout).toBe(600_000)
  })

  it('note 全是空白时不带 content', async () => {
    h.setJson({ success: true, data: { id: 12, materials: null } })
    await expect(uploadCourtSmsMaterials([new File(['1'], 'a.pdf')], '   ')).resolves.toEqual({
      id: 12,
      materials: null,
    })
    expect((lastCall().opts as { body: FormData }).body.has('content')).toBe(false)
  })

  it('materials 缺字段时补成空数组（生成物把 saved/skipped 声明成可选）', async () => {
    h.setJson({ success: true, data: { id: 13, materials: {} } })
    await expect(uploadCourtSmsMaterials([new File(['1'], 'a.pdf')])).resolves.toEqual({
      id: 13,
      materials: { saved: [], skipped: [] },
    })
  })

  it('success=false 或 data.id 不是数字都要抛错，且用后端文案', async () => {
    h.setJson({ success: false, message: '文件超限' })
    await expect(uploadCourtSmsMaterials([new File(['1'], 'a.pdf')])).rejects.toThrow('文件超限')

    h.setJson({ success: true, data: {} })
    await expect(uploadCourtSmsMaterials([new File(['1'], 'a.pdf')])).rejects.toThrow('材料提交失败')
  })
})

describe('详情与列表', () => {
  it('详情按 id 取', async () => {
    h.setJson({ id: 7 })
    await expect(getCourtSmsDetail(7)).resolves.toEqual({ id: 7 })
    expect(lastCall()).toMatchObject({ method: 'get', path: 'court-sms/7' })
  })

  it('分页列表：all 不传 status_group（传了后端按未知分组返回空）', async () => {
    h.setJson({ items: [{ id: 1 }], count: 1 })
    await expect(listCourtSms('all', 2)).resolves.toEqual({ items: [{ id: 1 }], count: 1 })
    expect((lastCall().opts as { searchParams: unknown }).searchParams).toEqual({ page: '2' })
  })

  it('分页列表：非 all 才带 status_group', async () => {
    h.setJson({})
    await expect(listCourtSms('needs_action', 1)).resolves.toEqual({ items: [], count: 0 })
    expect((lastCall().opts as { searchParams: unknown }).searchParams).toEqual({
      status_group: 'needs_action',
      page: '1',
    })
  })
})

describe('人工指定案件 / 重跑 / 删除 / 终止', () => {
  it('指定案件成功即 resolve，失败抛后端文案', async () => {
    h.setJson({ success: true })
    await expect(assignCourtSmsCase(7, 488)).resolves.toBeUndefined()
    expect(lastCall()).toMatchObject({ method: 'post', path: 'court-sms/7/assign-case' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ case_id: 488 })

    h.setJson({ success: false, message: '案件已归档' })
    await expect(assignCourtSmsCase(7, 488)).rejects.toThrow('案件已归档')

    h.setJson({ success: false })
    await expect(assignCourtSmsCase(7, 488)).rejects.toThrow('指定案件失败')
  })

  it('重跑与删除只发请求、不看响应', async () => {
    h.setJson({})
    await expect(retryCourtSms(7)).resolves.toBeUndefined()
    expect(lastCall()).toMatchObject({ method: 'post', path: 'court-sms/7/retry' })

    await expect(deleteCourtSms(7)).resolves.toBeUndefined()
    expect(lastCall()).toMatchObject({ method: 'delete', path: 'court-sms/7' })
  })

  it('终止任务：失败要抛，缺文案时有默认话术', async () => {
    h.setJson({ success: true })
    await expect(abortCourtSmsTask(7)).resolves.toBeUndefined()
    expect(lastCall()).toMatchObject({ method: 'post', path: 'court-sms/7/abort-and-delete' })

    h.setJson({ success: false, message: '任务不存在' })
    await expect(abortCourtSmsTask(7)).rejects.toThrow('任务不存在')

    h.setJson({ success: false })
    await expect(abortCourtSmsTask(7)).rejects.toThrow('停止任务失败')
  })
})
