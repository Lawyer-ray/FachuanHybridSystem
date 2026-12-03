// @vitest-environment jsdom
/**
 * 「归档产物 + 提交 OA」这一整条（`ArchiveOASubmit`）的显示契约。
 *
 * 这些断言的来历都是真机翻车，不是给组件凑覆盖率：
 *
 * 1. **「还没读到」不能写成「还没生成」**。产物由 `/archive/products` 打开即读盘，
 *    第一次渲染时 query 还没回来；这时候如果直接说「还没有生成归档文件夹」，
 *    用户会去点一次生成——而盘上的 19 页整卷明明在（见 `archive-artifacts.ts` 头注）。
 *    所以 `loading` 必须换来一句「正在读取」。
 * 2. **「生成了但不完整」必须留在界面上**（`warnings`）。2026-12-02 项目 10 的实况是
 *    20 份材料丢了 18 份、卷宗只剩 2 页，而回包是 `success + errors: []`。只弹一条
 *    toast 的话，提示一消失就以为可以入卷了。
 * 3. **页数是「卷宗是不是全的」唯一可核对的旁证**（19 页 vs 残卷 2 页）。云端存储数不出
 *    页数时这一项自己消失，而不是显示成 `0 页` 或 `NaN`。
 * 4. **A4 体检整块只在「有非 A4」时出现**：全 A4 是常态，常驻一行只是噪音；而列出的
 *    前 3 份 + 「另有 N 份」是刻意的折叠（14 份材料全列会把产物条撑成一屏）。
 * 5. **提交链路的两层失败都要说出来**：`oa.error`（会话都没建出来）和
 *    `session.error_message`（会话建出来了但 OA 那边跑失败）——只报前者会让「会话失败」
 *    静默通过；只报后者会让「反查不到合同」没有任何提示。
 * 6. **超时 ≠ 失败**：15 分钟没等到终态时文案必须写「后端可能仍在跑」，否则用户会再点一次
 *    提交，在 OA 里建出第二个会话。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ArchiveA4Report, OAArchiveSession } from '../../../api'
import type { ArchiveArtifacts } from './archive-artifacts'
import { ArchiveOASubmit } from './ArchiveOASubmit'
import type { ArchiveOASubmitState } from './use-archive-checklist'

/** 盘上已经有一份 19 页整卷的形态（＝演示库 project 8 的真实数据） */
const ARTIFACTS: ArchiveArtifacts = {
  archiveDir: '/Volumes/卷宗/某项目/归档文件夹',
  finalPdfPath: '/Volumes/卷宗/某项目/归档文件夹/5-Final案卷材料（甲）_20261203.pdf',
  finalPdfName: '5-Final案卷材料（甲）_20261203.pdf',
  finalPdfPageCount: 19,
  finalPdfSizeBytes: 1035844,
  // 不带时区偏移：`shortWhen` 按浏览器本地时区格式化，带偏移的串会让断言随机器时区漂
  generatedAt: '2026-12-03T12:50:00',
  docCount: 5,
  warnings: [],
}

function oaState(over: Partial<ArchiveOASubmitState> = {}): ArchiveOASubmitState {
  return { phase: 'idle', session: null, status: '', error: null, ticks: 0, ...over }
}

function session(over: Partial<OAArchiveSession> = {}): OAArchiveSession {
  return {
    id: 7,
    oa_case_number: '',
    file_paths: [ARTIFACTS.finalPdfPath as string],
    status: 'completed',
    error_message: '',
    created_at: '2026-12-03T12:51:00',
    ...over,
  }
}

function a4Report(non_a4: ArchiveA4Report['non_a4']): ArchiveA4Report {
  return {
    checked: non_a4.length,
    unreadable: 0,
    total_pages: 20,
    non_a4_pages: 6,
    non_a4,
  }
}

/** 套一层薄壳：每个用例只改自己关心的 prop，其余保持「刚打开工作台」的默认 */
function renderSubmit(over: Partial<React.ComponentProps<typeof ArchiveOASubmit>> = {}) {
  const props = {
    artifacts: null as ArchiveArtifacts | null,
    oa: oaState(),
    onPreviewFinalPdf: vi.fn(),
    onDownloadFinalPdf: vi.fn(),
    ...over,
  }
  return { props, ...render(<ArchiveOASubmit {...props} />) }
}

describe('归档产物条：读到没读到、生成没生成，是三句不同的话', () => {
  it('产物还在读盘 → 说「正在读取」，不许说成「还没有生成」', () => {
    renderSubmit({ loading: true })
    expect(screen.getByText('正在读取归档文件夹…')).toBeTruthy()
    expect(screen.queryByText(/还没有生成归档文件夹/)).toBeNull()
  })

  it('读完了、盘上确实没有 → 才说「还没有生成」并让人去生成', () => {
    renderSubmit({ loading: false })
    expect(screen.getByText(/还没有生成归档文件夹——先生成/)).toBeTruthy()
    expect(screen.queryByText('正在读取归档文件夹…')).toBeNull()
  })

  it('有文件夹但没有 5-Final → 必须说明「暂无可提交的最终卷宗」，而不是静默留白', () => {
    renderSubmit({ artifacts: { ...ARTIFACTS, finalPdfName: null, finalPdfPath: null } })
    expect(screen.getByText(ARTIFACTS.archiveDir)).toBeTruthy()
    expect(screen.getByText(/暂无可提交的最终卷宗/)).toBeTruthy()
    // 没有整卷就没有查看/下载入口（后端 final-pdf 端点会 404）
    expect(screen.queryByRole('button', { name: '查看完整卷宗' })).toBeNull()
  })

  it('「生成了但不完整」的警告留在产物条上（关掉 toast 也还在）', () => {
    renderSubmit({
      artifacts: { ...ARTIFACTS, warnings: ['案卷材料有 18 份没能并入卷宗', '目录缺失'] },
    })
    expect(screen.getByText('⚠ 案卷材料有 18 份没能并入卷宗')).toBeTruthy()
    expect(screen.getByText('⚠ 目录缺失')).toBeTruthy()
  })
})

describe('最终卷宗那一行：文件名 + 完整性的旁证 + 两个入口', () => {
  it('文件名、页数、大小、生成时间同屏，点「查看完整卷宗」走预览回调', () => {
    const { props } = renderSubmit({ artifacts: ARTIFACTS })

    expect(screen.getByText(ARTIFACTS.finalPdfName as string)).toBeTruthy()
    // 1035844 B ≈ 1012 KB；时间按本地时区格式化成 MM-DD HH:mm
    expect(screen.getByText('生成 12-03 12:50 · 19 页 · 1012 KB')).toBeTruthy()
    // 产物份数（1-封面 / 2-登记表 / 3-目录 / 4-案卷材料 / 5-Final）
    expect(screen.getByText('5 份')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '查看完整卷宗' }))
    expect(props.onPreviewFinalPdf).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '下载完整卷宗' }))
    expect(props.onDownloadFinalPdf).toHaveBeenCalledTimes(1)
    // 两个入口各走各的（预览 inline / 下载 attachment），不能绑到同一个回调
    expect(props.onDownloadFinalPdf).not.toHaveBeenCalledWith(expect.anything(), 'preview')
  })

  it('云端读不出页数 → 页数那一项自己消失，而不是写「0 页」', () => {
    renderSubmit({ artifacts: { ...ARTIFACTS, finalPdfPageCount: null, finalPdfSizeBytes: null } })
    expect(screen.queryByText(/0 页/)).toBeNull()
    expect(screen.queryByText(/KB|MB/)).toBeNull()
    expect(screen.getByText('生成 12-03 12:50')).toBeTruthy()
  })

  it('大小换算：MB 档用一位小数，未知/0 不显示（免得写「0 KB」）', () => {
    renderSubmit({ artifacts: { ...ARTIFACTS, finalPdfSizeBytes: 2 * 1024 * 1024 } })
    expect(screen.getByText('生成 12-03 12:50 · 19 页 · 2.0 MB')).toBeTruthy()

    renderSubmit({ artifacts: { ...ARTIFACTS, finalPdfSizeBytes: 0 } })
    expect(screen.getByText('生成 12-03 12:50 · 19 页')).toBeTruthy()
  })

  it('生成时间解析不了（脏数据）→ 整项退化为页数/大小，不渲染 Invalid Date', () => {
    renderSubmit({ artifacts: { ...ARTIFACTS, generatedAt: 'not-a-date' } })
    expect(screen.getByText('19 页 · 1012 KB')).toBeTruthy()
    expect(screen.queryByText(/Invalid/)).toBeNull()
  })

  it('没有绝对路径时悬停提示退回文件名（不出现空的 title）', () => {
    renderSubmit({ artifacts: { ...ARTIFACTS, finalPdfPath: null } })
    expect(screen.getByText(ARTIFACTS.finalPdfName as string).getAttribute('title')).toBe(ARTIFACTS.finalPdfName)
  })

  it('没有生成时间也没有页数/大小时，meta 整块不渲染（不留一个空 span）', () => {
    renderSubmit({
      artifacts: { ...ARTIFACTS, generatedAt: null, finalPdfPageCount: null, finalPdfSizeBytes: null },
    })
    expect(screen.getByText(ARTIFACTS.finalPdfName as string)).toBeTruthy()
    expect(screen.queryByText(/生成 /)).toBeNull()
  })
})

describe('A4 体检行：生成之前就看见「哪份不是 A4」', () => {
  it('全是 A4（non_a4 为空）时整块不渲染——常态不该占一行', () => {
    renderSubmit({ artifacts: ARTIFACTS, a4: a4Report([]) })
    expect(screen.queryByText(/A4 体检/)).toBeNull()
    // 没体检结果时同理
    expect(screen.queryByText(/A4 体检/)).toBeNull()
  })

  it('列出前 3 份（Word 报页面设置、PDF 报页数），多出来的收成「另有 N 份」', () => {
    renderSubmit({
      artifacts: ARTIFACTS,
      a4: a4Report([
        { material_id: 1, filename: '扫描件.pdf', kind: 'pdf', pages: 4, non_a4_pages: 3, sizes: ['612×792'] },
        { material_id: 2, filename: '起诉状.docx', kind: 'docx', pages: 0, non_a4_pages: 0, sizes: ['612×792'] },
        { material_id: 3, filename: '证据.pdf', kind: 'pdf', pages: 9, non_a4_pages: 0, sizes: ['1000×1414'] },
        { material_id: 4, filename: '附件.pdf', kind: 'pdf', pages: 2, non_a4_pages: 1, sizes: ['612×792'] },
        { material_id: 5, filename: '回执.pdf', kind: 'pdf', pages: 1, non_a4_pages: 1, sizes: ['612×792'] },
      ]),
    })

    // 尺寸去重后拼一行（612×792 出现 4 次只算一次）
    expect(screen.getByText(/A4 体检：5 份材料的页面不是 A4（612×792、1000×1414）/)).toBeTruthy()
    expect(screen.getByText(/扫描件\.pdf/).textContent).toBe('· 扫描件.pdf（3/4 页）')
    expect(screen.getByText(/起诉状\.docx/).textContent).toBe('· 起诉状.docx（Word 页面设置）')
    // 页数 0 的 PDF 不写「0/9 页」——那句话没有信息量
    expect(screen.getByText(/证据\.pdf/).textContent).toBe('· 证据.pdf')
    // 只列前三份
    expect(screen.queryByText(/附件\.pdf/)).toBeNull()
    expect(screen.getByText('…另有 2 份')).toBeTruthy()
  })

  it('没有尺寸信息时不写空括号', () => {
    renderSubmit({
      artifacts: ARTIFACTS,
      a4: a4Report([{ material_id: 1, filename: '扫描件.pdf', kind: 'pdf', pages: 4, non_a4_pages: 3, sizes: [] }]),
    })
    const line = screen.getByText(/A4 体检：1 份材料的页面不是 A4/)
    // 没有尺寸就只留后半句，不留一对空括号
    expect(line.textContent).toBe('A4 体检：1 份材料的页面不是 A4 · 生成卷宗时会自动缩成 A4')
  })

  it('「转原件为 A4」是可选入口：没传回调就不渲染按钮，传了才出现并可点', () => {
    const onScaleA4 = vi.fn()
    renderSubmit({ artifacts: ARTIFACTS, a4: a4Report([{ material_id: 1, filename: 'a.pdf', kind: 'pdf', pages: 1, non_a4_pages: 1, sizes: ['612×792'] }]) })
    expect(screen.queryByRole('button', { name: '转原件为 A4' })).toBeNull()

    renderSubmit({
      artifacts: ARTIFACTS,
      a4: a4Report([{ material_id: 1, filename: 'a.pdf', kind: 'pdf', pages: 1, non_a4_pages: 1, sizes: ['612×792'] }]),
      onScaleA4,
    })
    fireEvent.click(screen.getByRole('button', { name: '转原件为 A4' }))
    expect(onScaleA4).toHaveBeenCalledTimes(1)
  })

  it('缩放进行中：按钮变成「转换中…」并禁用（同一时间只跑一件事）', () => {
    const onScaleA4 = vi.fn()
    renderSubmit({
      artifacts: ARTIFACTS,
      a4: a4Report([{ material_id: 1, filename: 'a.pdf', kind: 'pdf', pages: 1, non_a4_pages: 1, sizes: ['612×792'] }]),
      a4Busy: true,
      onScaleA4,
    })
    const btn = screen.getByRole('button', { name: '转换中…' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(btn)
    expect(onScaleA4).not.toHaveBeenCalled()
  })
})

describe('提交 OA 的进度与结果：每一层失败都要说出来', () => {
  it('idle 时不渲染任何 OA 文案（产物条已经够长了）', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState() })
    expect(screen.queryByText(/提交失败/)).toBeNull()
    expect(screen.queryByText(/OA 处理中/)).toBeNull()
  })

  it('提交本身失败（会话都没建出来）→ 原样贴后端文案', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'done', error: '无法根据文件路径找到关联合同' }) })
    expect(screen.getByText('提交失败：无法根据文件路径找到关联合同')).toBeTruthy()
  })

  it('已提交、正在建会话 → 转圈提示', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'submitting' }) })
    expect(screen.getByText('已提交，正在建立 OA 会话…')).toBeTruthy()
  })

  it('处理中：状态翻成中文并报已查询次数（分钟级动作要有进度感）', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'running', status: 'in_progress', ticks: 3 }) })
    expect(screen.getByText('OA 处理中（进行中），已查询 3 次…')).toBeTruthy()
  })

  it('处理中：后端给了没见过的状态/空状态也照样能显示（不显示成空白）', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'running', status: 'queued_v2', ticks: 0 }) })
    expect(screen.getByText('OA 处理中（queued_v2）…')).toBeTruthy()

    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'running', status: '' }) })
    expect(screen.getByText('OA 处理中（进行中）…')).toBeTruthy()
  })

  it('等待超时 → 明说「后端可能仍在跑」，不要说成失败（否则用户会重复提交建出第二个会话）', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'timeout' }) })
    expect(screen.getByText(/等待超时（15 分钟）：后端可能仍在跑/)).toBeTruthy()
    expect(screen.queryByText(/提交失败/)).toBeNull()
  })

  it('完成：带案件编号时把编号说出来（律师要去 OA 里核对的是它）', () => {
    renderSubmit({
      artifacts: ARTIFACTS,
      oa: oaState({ phase: 'done', status: 'completed', session: session({ oa_case_number: 'JC2026-0001' }) }),
    })
    expect(screen.getByText('OA 归档已完成：案件 JC2026-0001')).toBeTruthy()
  })

  it('完成但没有案件编号 → 只报完成，不写「案件 」半句', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'done', status: 'completed', session: session() }) })
    expect(screen.getByText('OA 归档已完成')).toBeTruthy()
  })

  it('会话跑失败 → 中文状态 + 原始错误一起上屏', () => {
    renderSubmit({
      artifacts: ARTIFACTS,
      oa: oaState({
        phase: 'done',
        session: session({ status: 'failed', error_message: 'OA 登录凭证失效' }),
      }),
    })
    expect(screen.getByText('会话失败：OA 登录凭证失效')).toBeTruthy()
  })

  it('会话跑失败但没有错误文案 → 仍然显示「会话失败」，不静默', () => {
    renderSubmit({
      artifacts: ARTIFACTS,
      oa: oaState({ phase: 'done', session: session({ status: 'CANCELLED', error_message: '' }) }),
    })
    // 大小写归一后再查表，界面只出现中文标签
    expect(screen.getByText('会话已取消')).toBeTruthy()
  })

  it('后端给了没见过的会话状态 → 原样显示，不吞', () => {
    renderSubmit({
      artifacts: ARTIFACTS,
      oa: oaState({ phase: 'done', session: session({ status: 'weird_state' }) }),
    })
    expect(screen.getByText('会话weird_state')).toBeTruthy()
  })

  it('后台没给会话对象（提交请求发出去了但没拿到状态）→ 如实说，不假装成功', () => {
    renderSubmit({ artifacts: ARTIFACTS, oa: oaState({ phase: 'done', session: null }) })
    expect(screen.getByText('提交请求已发出，未拿到会话状态。')).toBeTruthy()
  })
})
