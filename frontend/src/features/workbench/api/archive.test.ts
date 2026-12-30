// @vitest-environment jsdom
/**
 * 归档 API 层的**路径口径**与**默认值**。
 *
 * 为什么值得单独钉：这一层每个函数都是一行调用，看起来「不会错」，但错的是路径——
 * `contractFolderApi` 与 `contractsApi` 前缀相同、路径段数不同（见 client.ts 的说明），
 * 拼错一段就是 404，而 404 在界面上只表现为「归档清单加载失败」，没人会想到是少了个 `contracts`。
 * 三个 OA 半自动入口还有一层坑：它们走 `/api/v1/oa-archive`，传的是 `contract_id` 还是
 * `case_id`（用印按案件走），传错了 OA 那边会搜到别的案。
 */
import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    prefix: string
    method: string
    path: string
    opts?: unknown
  }
  const calls: Call[] = []
  function makeFake(prefix: string) {
    const rec = (method: string) => (path: string, opts?: unknown) => {
      calls.push({ prefix, method, path, opts })
      return { json: async () => ({ echo: { prefix, method, path } }) }
    }
    return {
      get: rec('get'),
      post: rec('post'),
      put: rec('put'),
      patch: rec('patch'),
      delete: rec('delete'),
    }
  }
  return { calls, makeFake }
})

vi.mock('@/lib/api', () => ({
  UPLOAD_TIMEOUT_MS: 600_000,
  createApiClient: (o: { prefix: string }) => h.makeFake(o.prefix),
}))

vi.mock('./client', () => ({ contractFolderApi: h.makeFake('/api/v1/contracts') }))

import * as archive from './archive'

const FOLDER = '/api/v1/contracts'
const OA = '/api/v1/oa-archive'
const lastCall = () => h.calls[h.calls.length - 1]!

describe('归档清单与整备动作', () => {
  it('清单 / 生成文件夹 / 同步案件材料 / 缩放 A4 / 精简开关 各走一条端点', async () => {
    await archive.getArchiveChecklist(448)
    expect(lastCall()).toMatchObject({ prefix: FOLDER, method: 'get', path: '448/archive/checklist' })

    await archive.generateArchiveFolder(448)
    expect(lastCall()).toMatchObject({ prefix: FOLDER, method: 'post', path: '448/archive/generate-folder' })

    await archive.syncCaseMaterials(448)
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/sync-case-materials' })

    await archive.scaleArchiveToA4(448)
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/scale-to-a4' })

    await archive.toggleCompactArchive(448)
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/toggle-compact' })

    await archive.clearAllArchiveMaterials(448)
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/clear-all' })
  })

  // 后端这三种动作都是逐文件真干活：生成归档要 docx→PDF 三次（LibreOffice 单次上限 60s）
  // 再加合并，同步与 A4 缩放也要遍文件。ky 默认 10s 必被误杀，而界面上只表现为
  // 「请求超时」，后端其实还在落盘（见 folder.test.ts 里 generateCaseFolder 的同款坑）。
  for (const [name, run] of [
    ['generateArchiveFolder', () => archive.generateArchiveFolder(448)],
    ['syncCaseMaterials', () => archive.syncCaseMaterials(448)],
    ['scaleArchiveToA4', () => archive.scaleArchiveToA4(448)],
  ] as const) {
    it(`${name} 传 180s 超时（不吃 ky 默认的 10s）`, async () => {
      await run()
      expect((lastCall().opts as { timeout: number }).timeout).toBe(180_000)
    })
  }

  it('确认归档走 /archive/confirm（不是改合同 status，那个不会把案件一起结案）', async () => {
    await archive.confirmArchive(448)
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/confirm' })
  })

  it('上传材料：multipart 带 file + category（category 就是清单项 code），并放宽超时', async () => {
    const file = new File(['x'], '判决书.pdf', { type: 'application/pdf' })
    await archive.uploadArchiveItem(448, 'judgment', file)

    const call = lastCall()
    expect(call).toMatchObject({ method: 'post', path: '448/archive/upload' })
    const body = (call.opts as { body: FormData }).body
    expect(body).toBeInstanceOf(FormData)
    expect(body.get('category')).toBe('judgment')
    expect((body.get('file') as File).name).toBe('判决书.pdf')
    expect((call.opts as { timeout: number }).timeout).toBe(600_000)
  })

  it('删材料 / 排序 / 移动 / 学规则：方法和 body 都要对', async () => {
    await archive.deleteArchiveMaterial(448, 91)
    expect(lastCall()).toMatchObject({ method: 'delete', path: '448/archive/materials/91' })

    await archive.reorderArchiveMaterials(448, { judgment: [91, 92] })
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/reorder' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ orders: { judgment: [91, 92] } })

    await archive.moveArchiveMaterial(448, 91, 'evidence')
    expect(lastCall()).toMatchObject({ method: 'post', path: '448/archive/materials/91/move' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ target_code: 'evidence' })

    await archive.learnArchiveRules()
    expect(lastCall()).toMatchObject({ method: 'post', path: 'archive/learn-rules' })
  })
})

describe('下载 / 预览地址（要换一次性票据后打开，所以只拼相对路径）', () => {
  it('清单项合并 PDF：默认不带 preview，传 true 才加 ?preview=1', () => {
    expect(archive.archiveItemUrl(448, 'judgment')).toBe(`${FOLDER}/448/archive/download-item/judgment`)
    expect(archive.archiveItemUrl(448, 'judgment', true)).toBe(
      `${FOLDER}/448/archive/download-item/judgment?preview=1`,
    )
  })

  it('清单项 code 里有斜杠时必须编码，否则会被当成多一层路径', () => {
    expect(archive.archiveItemUrl(448, 'a/b c')).toBe(`${FOLDER}/448/archive/download-item/a%2Fb%20c`)
  })

  it('单条材料预览地址带材料 id', () => {
    expect(archive.archiveMaterialUrl(448, 91)).toBe(`${FOLDER}/448/archive/materials/91/preview`)
  })
})

describe('律所 OA 半自动入口（/api/v1/oa-archive）', () => {
  it('打开归档页：默认带上「详见卷宗」与 OA 站点名，可被覆盖', async () => {
    await archive.openArchiveInOA(448)
    expect(lastCall()).toMatchObject({ prefix: OA, method: 'post', path: 'open-oa' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({
      contract_id: 448,
      description: '详见卷宗',
      site_name: '金诚同达OA',
    })

    await archive.openArchiveInOA(448, { description: '判决已生效', siteName: '某分所OA' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({
      contract_id: 448,
      description: '判决已生效',
      site_name: '某分所OA',
    })
  })

  it('申请开票：只传 contract_id + 站点名', async () => {
    await archive.openInvoiceInOA(448)
    expect(lastCall()).toMatchObject({ prefix: OA, path: 'open-invoice' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ contract_id: 448, site_name: '金诚同达OA' })

    await archive.openInvoiceInOA(448, { siteName: '某分所OA' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ contract_id: 448, site_name: '某分所OA' })
  })

  it('归档页接管：只传 contract_id（默认描述/站点名），走长动作超时', async () => {
    await archive.startArchiveTakeover(448)
    expect(lastCall()).toMatchObject({ prefix: OA, method: 'post', path: 'archive-takeover' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({
      contract_id: 448,
      description: '详见卷宗',
      site_name: '金诚同达OA',
    })
    expect((lastCall().opts as { timeout: number }).timeout).toBe(180_000)

    await archive.startArchiveTakeover(448, { siteName: '某分所OA' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({
      contract_id: 448,
      description: '详见卷宗',
      site_name: '某分所OA',
    })
  })

  it('用印接管：只传 case_id + 站点名，走长动作超时', async () => {
    await archive.startStampTakeover(488)
    expect(lastCall()).toMatchObject({ prefix: OA, method: 'post', path: 'stamp-takeover' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({ case_id: 488, site_name: '金诚同达OA' })
    expect((lastCall().opts as { timeout: number }).timeout).toBe(180_000)
  })
})

describe('本 PR 新增的整备端点（产物读盘 / A4 体检 / 单项生成 / 监督卡）', () => {
  it('产物读盘走 /archive/products（工作台一打开就读「上次生成了什么」）', async () => {
    await archive.getArchiveProducts(448)
    expect(lastCall()).toMatchObject({ prefix: FOLDER, method: 'get', path: '448/archive/products' })
  })

  it('A4 体检走 /archive/a4-report（只读，不触发生成）', async () => {
    await archive.getArchiveA4Report(448)
    expect(lastCall()).toMatchObject({ method: 'get', path: '448/archive/a4-report' })
  })

  it('案件材料映射预览走 /archive/case-material-match-map', async () => {
    await archive.getCaseMaterialMatchMap(448)
    expect(lastCall()).toMatchObject({ method: 'get', path: '448/archive/case-material-match-map' })
  })

  // 清单项 code 可能带斜杠与空格（后端用的是常量里的 code，不是展示名）。不编码就会被当成
  // 多一层路径，后端回 404「找不到清单项」——而界面上只表现为「生成失败」。
  it('单项重出模板文书：code 要编码，且同样吃 180s 超时', async () => {
    await archive.generateArchiveItemDoc(448, 'archive_document/a b')
    expect(lastCall()).toMatchObject({
      method: 'post',
      path: '448/archive/generate-doc/archive_document%2Fa%20b',
    })
    expect((lastCall().opts as { timeout: number }).timeout).toBe(180_000)
  })

  it('工作日记正文 / 导出规则 / 重置重同步 / 监督卡检测 各走一条端点，且都放宽超时', async () => {
    const cases = [
      ['generate-work-log', () => archive.generateWorkLogContent(448)],
      ['reset-and-resync', () => archive.resetAndResyncCaseMaterials(448)],
      ['detect-supervision-card', () => archive.detectSupervisionCard(448)],
    ] as const
    for (const [path, run] of cases) {
      await run()
      expect(lastCall()).toMatchObject({ method: 'post', path: `448/archive/${path}` })
      expect((lastCall().opts as { timeout: number }).timeout).toBe(180_000)
    }

    // 导出规则是**全局**动作（不带 contract_id）：多带一段就是 404
    await archive.exportArchiveRulesCode()
    expect(lastCall()).toMatchObject({ method: 'post', path: 'archive/export-rules-code' })
    expect((lastCall().opts as { timeout: number }).timeout).toBe(180_000)
  })
})

describe('OA 全自动提交（apply + 会话轮询）', () => {
  // file_paths 必须是**本机绝对路径**：后端按路径反查合同绑定再交给 Playwright 上传
  // （见 applyArchive 的注释）。传下载链接不会报错，只会「上传了个空文件」。
  it('提交只传 5-Final 的绝对路径，站点名可省略（默认金诚同达OA）', async () => {
    const finalPath = '/media/demo/归档文件夹/5-Final案卷材料（甲）_20261203.pdf'
    await archive.applyArchive([finalPath])
    expect(lastCall()).toMatchObject({ prefix: OA, method: 'post', path: 'apply' })
    expect((lastCall().opts as { json: unknown }).json).toEqual({
      file_paths: [finalPath],
      site_name: '金诚同达OA',
    })

    await archive.applyArchive([finalPath], '某分所OA')
    expect((lastCall().opts as { json: unknown }).json).toEqual({
      file_paths: [finalPath],
      site_name: '某分所OA',
    })
  })

  it('轮询会话走 session/<id>（属主校验在服务端，路径里不能带 contract_id）', async () => {
    await archive.getArchiveSession(77)
    expect(lastCall()).toMatchObject({ prefix: OA, method: 'get', path: 'session/77' })
  })
})
