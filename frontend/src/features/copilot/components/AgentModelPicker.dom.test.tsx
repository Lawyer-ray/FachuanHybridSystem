// @vitest-environment jsdom
/**
 * 单栏模型下拉的「清单过期」提示（jsdom）。
 *
 * 必须成立的事实：
 * 1. **过期清单要在列表顶部就说清**（`models_stale=true`）：律师看到「这个账号没有
 *    opus」会去查套餐，其实后台正在刷新、十秒后自己就变。提示必须带「后台刷新中」，
 *    否则那行灰字只是又一句无从下手的说明。
 * 2. **新鲜清单一个字都不多说**：`models_stale=false`/缺省时不渲染任何提示——这枚
 *    下拉本来就窄（`[kimi-2.6 ▾]`），常态挂一行注脚等于把菜单撑高。
 * 3. **年龄措辞在 domain 里**（`describeAge`）：前端只负责把秒数说成人话，**是否
 *    过期由后端判**（TTL 真相在 `backend/apps/agent/backends/qoder_models.py`）。
 *    四档边界各测一遍，因为写错档位不会报错、只会显示一个假年龄。
 * 4. **既有降级不被破坏**：`models` 为空时整枚下拉仍然不渲染（后端还没上线该字段
 *    的部署照常用多选菜单）。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { describeAge } from '../domain'
import { AgentModelPicker } from './AgentModelPicker'

const MODELS = ['kimi-2.6', 'glm53']

function renderPicker(props: Partial<React.ComponentProps<typeof AgentModelPicker>> = {}) {
  const onChange = vi.fn()
  const rendered = render(
    <AgentModelPicker
      models={MODELS}
      value=""
      defaultModel="kimi-2.6"
      label="Pi"
      disabled={false}
      disabledHint=""
      onChange={onChange}
      {...props}
    />,
  )
  return { onChange, ...rendered }
}

/** 打开下拉（触发按钮的无障碍名带当前模型，见 AgentModelPicker） */
function openPicker() {
  fireEvent.click(screen.getByLabelText('Pi 使用的模型：kimi-2.6'))
}

describe('AgentModelPicker：过期清单提示', () => {
  it('stale=true 时列表顶部说明「更新于多久前 · 后台刷新中」', () => {
    renderPicker({ modelsStale: true, modelsAgeSeconds: 240 })
    openPicker()

    const hint = screen.getByTestId('model-picker-stale-Pi')
    expect(hint.textContent).toBe('清单更新于 4 分钟前 · 后台刷新中')
    expect(hint.textContent).toContain('后台刷新中')
    // 位置是**列表第一行**：它解释整份清单，不挂在某一个模型上
    const listbox = screen.getByRole('listbox', { name: 'Pi 的模型' })
    expect(listbox.firstElementChild).toBe(hint)
  })

  it('年龄未知（models_age_seconds 缺省）时只说「后台刷新中」，不编一个年龄', () => {
    // 后端 `null` = 不适用：宁可少说一句，也不要把「不知道」渲染成「更新于 刚刚」
    renderPicker({ modelsStale: true })
    openPicker()
    expect(screen.getByTestId('model-picker-stale-Pi').textContent).toBe('后台刷新中')
  })

  it('stale=false 时不渲染提示（新鲜清单不打扰）', () => {
    renderPicker({ modelsStale: false, modelsAgeSeconds: 240 })
    openPicker()

    expect(screen.queryByTestId('model-picker-stale-Pi')).toBeNull()
    expect(screen.queryByText(/后台刷新中/)).toBeNull()
    // 下拉本身照常（提示消失不等于整枚控件消失）
    expect(screen.getByRole('option', { name: 'glm53' })).toBeTruthy()
  })

  it('stale 缺省（老后端没这两个字段）时也不渲染提示', () => {
    renderPicker()
    openPicker()

    expect(screen.queryByTestId('model-picker-stale-Pi')).toBeNull()
    expect(screen.queryByText(/后台刷新中/)).toBeNull()
  })

  it('清单为空时整枚下拉仍不渲染（既有降级不被提示破坏）', () => {
    renderPicker({ models: [], modelsStale: true, modelsAgeSeconds: 7200 })

    expect(screen.queryByTestId('model-picker-Pi')).toBeNull()
    expect(screen.queryByLabelText(/使用的模型/)).toBeNull()
    expect(screen.queryByText(/后台刷新中/)).toBeNull()
  })
})

describe('describeAge：秒数 → 人话（四档边界）', () => {
  it('不到 1 分钟说「刚刚」', () => {
    expect(describeAge(0)).toBe('刚刚')
    expect(describeAge(59)).toBe('刚刚')
  })

  it('不到 1 小时按分钟取整', () => {
    expect(describeAge(60)).toBe('1 分钟前')
    expect(describeAge(3599)).toBe('59 分钟前')
  })

  it('不到 1 天按小时取整', () => {
    expect(describeAge(3600)).toBe('1 小时前')
    expect(describeAge(86399)).toBe('23 小时前')
  })

  it('1 天及以上按天取整', () => {
    expect(describeAge(86400)).toBe('1 天前')
    expect(describeAge(3 * 86400 + 5)).toBe('3 天前')
  })

  it('负数与非有限值按「刚刚」处理（时钟回拨 / 字段半截不能显示成怪话）', () => {
    expect(describeAge(-5)).toBe('刚刚')
    expect(describeAge(Number.NaN)).toBe('刚刚')
    expect(describeAge(Number.POSITIVE_INFINITY)).toBe('刚刚')
  })
})
