// @vitest-environment jsdom
/**
 * workbench/index.ts 出口测试（jsdom）。
 *
 * 这一层是 feature 的对外契约，函数体虽小但决定了懒加载拆包是否生效：
 * - 两个 preload 加载器必须是真正的动态 import（返回 Promise，且能拿到组件）
 * - 两个 Lazy 组件必须是 React.lazy（typeof === 'object' 且带 $$typeof）
 *
 * 这里直接调用加载器验证 chunk 可取，并对 Lazy 做类型断言，
 * 不渲染真实页面（那会连带拉入整域依赖）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import {
  DealDetailPageLazy,
  EditProjectPageLazy,
  NewProjectDialog,
  preloadDealDetailPage,
  preloadEditProjectPage,
  preloadWorkbenchPage,
  WorkbenchPageLazy,
} from './index'
import { NewProjectDialogLazy, WorkbenchPageLazy as WorkbenchPageLazyFromLazy } from './lazy'

const SRC = resolve(__dirname, '../..')

describe('workbench/index 出口', () => {
  it('preloadWorkbenchPage 返回 Promise 并能取到 WorkbenchPage', async () => {
    const p = preloadWorkbenchPage()
    expect(typeof p.then).toBe('function')
    const mod = await p
    expect(typeof mod.WorkbenchPage).toBe('function')
  })

  // 这条会把整个详情页依赖图（含 pdfjs）动态拉一遍：并行跑测试时 5s 默认超时
  // 经常不够，给到 20s——它验的是「chunk 能取到」，不是速度
  it('preloadDealDetailPage 返回 Promise 并能取到 DealDetailPage', async () => {
    const p = preloadDealDetailPage()
    expect(typeof p.then).toBe('function')
    const mod = await p
    expect(typeof mod.DealDetailPage).toBe('function')
  }, 20000)

  it('WorkbenchPageLazy 是合法的 React.lazy 组件', () => {
    expect(WorkbenchPageLazy).toBeTruthy()
    // React.lazy 返回带 $$typeof 的对象
    expect((WorkbenchPageLazy as unknown as { $$typeof?: symbol }).$$typeof).toBeTypeOf('symbol')
  })

  it('DealDetailPageLazy 是合法的 React.lazy 组件', () => {
    expect(DealDetailPageLazy).toBeTruthy()
    expect((DealDetailPageLazy as unknown as { $$typeof?: symbol }).$$typeof).toBeTypeOf('symbol')
  })

  it('preloadEditProjectPage 返回 Promise 并能取到 ProjectEditPage', async () => {
    const p = preloadEditProjectPage()
    expect(typeof p.then).toBe('function')
    const mod = await p
    expect(typeof mod.ProjectEditPage).toBe('function')
  })

  it('EditProjectPageLazy 是合法的 React.lazy 组件', () => {
    expect((EditProjectPageLazy as unknown as { $$typeof?: symbol }).$$typeof).toBeTypeOf('symbol')
  })

  it('NewProjectDialog 桶导出是 lazy 组件（不是静态组件）', () => {
    expect(NewProjectDialog).toBe(NewProjectDialogLazy)
    expect((NewProjectDialog as unknown as { $$typeof?: symbol }).$$typeof).toBeTypeOf('symbol')
  })

  it('index 与 ./lazy 的 lazy 组件是同一个引用（预取与加载共用一份 import()）', () => {
    expect(WorkbenchPageLazy).toBe(WorkbenchPageLazyFromLazy)
  })

  /**
   * 入口图不得静态引 feature 桶出口。
   *
   * 入口只要 `from '@/features/workbench'`，桶里的静态值导出（对话框容器、`ui`
   * 原语、`api/*`）就被钉进首屏 chunk，各页面的 `import()` 也拆不出独立 chunk。
   * 所以入口必须走 `./lazy`；这里把这条边界变成会红的断言（照
   * `features/demo/demo-isolation.node.test.ts` 的做法）。
   */
  it('入口图（preload / AppNavbar）不引 workbench 桶出口', () => {
    for (const file of ['app/preload.ts', 'components/shared/AppNavbar.tsx']) {
      const text = readFileSync(resolve(SRC, file), 'utf8')
      expect(text, file).not.toMatch(/from\s+'@\/features\/workbench'/)
      expect(text, file).toMatch(/from\s+'@\/features\/workbench\/lazy'/)
    }
  })

  it('两个加载器复用同一 import()（模块缓存只下载一次）', async () => {
    const a = await preloadWorkbenchPage()
    const b = await preloadWorkbenchPage()
    // 动态 import 命中模块缓存，两次拿到同一个模块对象
    expect(a).toBe(b)
  })
})
