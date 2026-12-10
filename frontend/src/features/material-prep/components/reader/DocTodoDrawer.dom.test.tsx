// @vitest-environment jsdom
/**
 * 全卷「证件页待补录」清单（抽屉）单测。
 *
 * 真实痛点：姓名、身份证号、住址就在原页上，只是没读出来——而它们是律师必须
 * 一个字一个字抄进卷宗的东西。164 页里逐页找「哪张身份证没读出身份证号」不可能，
 * 所以这张清单必须做到四件事：
 *  1. 每条说清「哪一页、什么证件、缺什么」；
 *  2. 缺得多的排最前（最急的先看到）；
 *  3. 「查看原页」能跳过去——只能看不能跳的清单等于让人自己再翻一遍；
 *  4. 旧任务没有这项数据时是一句解释，而不是空白抽屉。
 */
import { fireEvent, render, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { reviewKey } from '../../draft'
import type { PageQuality, PageQualityByMi } from '../../types'
import { DocTodoDrawer } from './DocTodoDrawer'

const quality: PageQuality = {
  graphic_pages: [],
  sparse_pages: [],
  blank_pages: [],
  details: {},
  doc_hints: { '23': 'id_card', '42': 'id_card', '144': 'property_cert', '8': 'license' },
  doc_missing: {
    '23': { doc: 'id_card', missing: ['姓名', '身份证号', '住址'] },
    // 字段都在、但整页内容可疑（满是乱码）：missing 为空数组，仍要出现在清单里
    '42': { doc: 'id_card', missing: [] },
    '144': { doc: 'property_cert', missing: ['权证号'] },
  },
}

/** 单份材料的质量按源装槽（`mi` = 0），抽屉只关心页号与缺什么 */
function byMi(quality: PageQuality): PageQualityByMi {
  return { '0': quality }
}

function renderDrawer(over: Partial<Parameters<typeof DocTodoDrawer>[0]> = {}) {
  return render(<DocTodoDrawer open onOpenChange={vi.fn()} pageQualityByMi={byMi(quality)} {...over} />)
}

describe('DocTodoDrawer', () => {
  it('每条列出页号、证件类型与缺失字段', () => {
    const { baseElement } = renderDrawer()
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]')).map((li) => li.textContent ?? '')
    expect(rows[0]).toContain('P23')
    expect(rows[0]).toContain('身份证')
    expect(rows[0]).toContain('缺：姓名、身份证号、住址')
    expect(rows[1]).toContain('P144')
    expect(rows[1]).toContain('不动产权证')
    expect(rows[1]).toContain('缺：权证号')
  })

  it('按缺失字段数量降序：3 个字段的排最前', () => {
    const { baseElement } = renderDrawer()
    const pages = Array.from(baseElement.querySelectorAll('[data-doc-todo]')).map(
      (li) => li.textContent?.match(/^P(\d+)/)?.[1] ?? '',
    )
    // P23 缺 3 项 → 最前；P144 缺 1 项；P42 列不出字段（0 项但整页核对）
    expect(pages).toEqual(['23', '144', '42'])
  })

  it('missing 为空数组时仍列出该页，显示「—（建议整页核对）」而不是隐掉', () => {
    const { baseElement } = renderDrawer()
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]')).map((li) => li.textContent ?? '')
    const row42 = rows.find((t) => t.includes('P42'))
    // 字段都在不等于可以放过：那一页仍要翻
    expect(row42).toBeTruthy()
    expect(row42).toContain('缺：—（建议整页核对）')
  })

  it('没缺字段的证件页不进清单（无补录任务）', () => {
    const { baseElement } = renderDrawer()
    expect(baseElement.textContent).not.toContain('P8')
    expect(baseElement.querySelectorAll('[data-doc-todo]')).toHaveLength(3)
  })

  it('点「查看原页」跳到那一页', () => {
    const onGotoPage = vi.fn()
    const { baseElement } = renderDrawer({ onGotoPage })
    const rows = baseElement.querySelectorAll('[data-doc-todo]')
    fireEvent.click(within(rows[1] as HTMLElement).getByText('查看原页'))
    expect(onGotoPage).toHaveBeenCalledWith(144)
  })

  it('没有 onGotoPage 时不渲染「查看原页」按钮', () => {
    const { baseElement } = renderDrawer()
    expect(baseElement.textContent).not.toContain('查看原页')
  })

  it('摘要给出总页数', () => {
    const { baseElement } = renderDrawer()
    expect(baseElement.textContent).toContain('全卷 3 页证件材料有字段没读出来')
  })

  it('旧任务没有 doc_hints / doc_missing 时给出解释，而不是空白', () => {
    const { baseElement } = renderDrawer({
      pageQualityByMi: byMi({ graphic_pages: [147], sparse_pages: [], blank_pages: [], details: {} }),
    })
    expect(baseElement.textContent).toContain('没有发现需要补录的证件页')
    expect(baseElement.textContent).toContain('旧任务的识别结果里没有这项统计')
    expect(baseElement.querySelectorAll('[data-doc-todo]')).toHaveLength(0)
  })

  it('旧草稿（没有 pageQualityByMi）时不崩，给出空态', () => {
    const { baseElement } = renderDrawer({ pageQualityByMi: null })
    expect(baseElement.textContent).toContain('没有发现需要补录的证件页')
    expect(baseElement.querySelectorAll('[data-doc-todo]')).toHaveLength(0)
  })

  /**
   * 多份 PDF 的页号各自从 1 开始：两份都有 P5 时必须列两条（去重键是 `${mi}:${p}`），
   * 且要能看出是哪一份（否则两行「P5 身份证」完全一样，律师不知道翻哪个文件）。
   */
  it('多份材料同号页各自成条，并标出是哪一份', () => {
    const { baseElement } = renderDrawer({
      pageQualityByMi: {
        '0': { doc_hints: { '5': 'id_card' }, doc_missing: { '5': { doc: 'id_card', missing: ['姓名'] } } },
        '1': { doc_hints: { '5': 'license' }, doc_missing: { '5': { doc: 'license', missing: ['统一社会信用代码'] } } },
      },
    })
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]')).map((li) => li.textContent ?? '')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toContain('材料 1')
    expect(rows[0]).toContain('身份证')
    expect(rows[1]).toContain('材料 2')
    expect(rows[1]).toContain('营业执照')
    // 跳转仍按页号（签名不变）：两行都跳 P5，选哪一份是调用方的事
    expect(baseElement.textContent).toContain('全卷 2 页证件材料有字段没读出来')
  })

  /**
   * 真实后端 payload 回归（576 实测形态，与 `page_quality_summary` 输出逐字同形）。
   *
   * 这条锁的是「后端结构 → 律师看到的那一行」整条链路：一旦后端改字段名、
   * 或前端收窄层漏了一个键，其余单测都是自己造的夹具，照样全绿而真机白屏。
   */
  /**
   * 关掉一条待办（L7）：清单只有「永久驻留」一种结局时，律师补完字段也没法把它
   * 标成已处理，两周后整张清单就被无视了。
   */
  it('点「已处理」把页级键原样交给调用方（组件自己不读写 store）', () => {
    const onToggleReviewed = vi.fn()
    const { baseElement } = renderDrawer({ reviewChecked: [], onToggleReviewed })
    const rows = baseElement.querySelectorAll('[data-doc-todo]')
    // 第二行是 P144（缺 1 项）；键带源（mi=0）与页号，形态由 reviewKey 定义
    fireEvent.click(within(rows[1] as HTMLElement).getByRole('checkbox'))
    expect(onToggleReviewed).toHaveBeenCalledWith('doc_missing:0:144')
  })

  it('已处理的条目降到末尾但仍留在清单里（律师要能反悔）', () => {
    const { baseElement } = renderDrawer({
      reviewChecked: [reviewKey('doc_missing', 0, 23)],
      onToggleReviewed: vi.fn(),
    })
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]'))
    const pages = rows.map((li) => li.textContent?.match(/^P(\d+)/)?.[1] ?? '')
    expect(pages).toEqual(['144', '42', '23'])
    expect(rows[2]?.getAttribute('data-reviewed')).toBe('true')
    expect(rows[0]?.getAttribute('data-reviewed')).toBeNull()
    // 不是隐藏：缺字段明细仍在，律师能点回去取消
    expect(rows[2]?.textContent).toContain('缺：姓名、身份证号、住址')
  })

  it('已处理的行开关处于勾选态，未处理的未勾选', () => {
    const { baseElement } = renderDrawer({
      reviewChecked: [reviewKey('doc_missing', 0, 144)],
      onToggleReviewed: vi.fn(),
    })
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]'))
    const checkedOf = (li: Element) => (within(li as HTMLElement).getByRole('checkbox') as HTMLInputElement).checked
    expect(rows.map(checkedOf)).toEqual([false, false, true])
  })

  it('多份材料同号页只降被勾的那一份（键带源）', () => {
    const page = { doc_hints: { '5': 'id_card' }, doc_missing: { '5': { doc: 'id_card', missing: ['姓名'] } } }
    const { baseElement } = renderDrawer({
      pageQualityByMi: { '0': page, '1': page },
      reviewChecked: [reviewKey('doc_missing', 1, 5)],
      onToggleReviewed: vi.fn(),
    })
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]'))
    expect(rows[0]?.getAttribute('data-reviewed')).toBeNull()
    expect(rows[1]?.getAttribute('data-reviewed')).toBe('true')
  })

  it('全部处理完时提示「这批已核对完，重跑识别后会自动刷新」，且条目不消失', () => {
    const reviewed = [23, 42, 144].map((p) => reviewKey('doc_missing', 0, p))
    const { baseElement } = renderDrawer({ reviewChecked: reviewed })
    expect(baseElement.textContent).toContain('这批已核对完，重跑识别后会自动刷新')
    expect(baseElement.querySelectorAll('[data-doc-todo]')).toHaveLength(3)
  })

  it('旧草稿没有 reviewChecked：不渲染开关、不标已处理、顺序与本功能加入前一致', () => {
    const { baseElement } = renderDrawer()
    expect(baseElement.querySelectorAll('input[type="checkbox"]')).toHaveLength(0)
    expect(baseElement.querySelectorAll('[data-reviewed]')).toHaveLength(0)
    const pages = Array.from(baseElement.querySelectorAll('[data-doc-todo]')).map(
      (li) => li.textContent?.match(/^P(\d+)/)?.[1] ?? '',
    )
    expect(pages).toEqual(['23', '144', '42'])
    expect(baseElement.textContent).not.toContain('这批已核对完')
  })

  it('真实后端 page_quality payload 能直接渲染成清单', () => {
    const realPayload: PageQuality = {
      graphic_pages: [],
      sparse_pages: [23, 30],
      blank_pages: [],
      details: { '23': '这页是身份证，但姓名 / 身份证号 / 住址 均未读出，请人工录入或核对原图' },
      doc_hints: { '23': 'id_card', '30': 'marriage' },
      doc_missing: {
        '23': { doc: 'id_card', missing: ['姓名', '身份证号', '住址'] },
        '30': { doc: 'marriage', missing: [] },
      },
    }
    const { baseElement } = renderDrawer({ pageQualityByMi: byMi(realPayload) })
    const rows = Array.from(baseElement.querySelectorAll('[data-doc-todo]')).map((li) => li.textContent ?? '')
    expect(rows[0]).toContain('P23')
    expect(rows[0]).toContain('身份证')
    expect(rows[0]).toContain('缺：姓名、身份证号、住址')
    // marriage 的中文名必须与后端 _DOC_LABELS 一致（「结婚证」，不是「婚姻状况证明」）
    expect(rows[1]).toContain('P30')
    expect(rows[1]).toContain('结婚证')
    expect(rows[1]).toContain('缺：—（建议整页核对）')
  })
})
