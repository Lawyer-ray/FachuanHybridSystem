// @vitest-environment jsdom
/**
 * load-api-js 单测（jsdom）。
 *
 * 钉住 load-api-js.ts 顶部承诺的契约：`window.DocsAPI` 已就绪就直接 resolve、不再
 * 注入 api.js（同页多实例共用一份）；未就绪时只注入一份 `<script>`，重复调用共用
 * 同一个 Promise。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const SELECTOR = 'script[src*="documents/api.js"]'

function injectedScripts() {
  return document.head.querySelectorAll<HTMLScriptElement>(SELECTOR)
}

/** 模块级 apiScriptPromise 跨用例泄漏：每个用例重新加载模块，拿一份干净缓存 */
async function freshLoadApiJs() {
  vi.resetModules()
  const mod = await import('./load-api-js')
  return mod.loadApiJs
}

beforeEach(() => {
  delete window.DocsAPI
})

afterEach(() => {
  delete window.DocsAPI
  injectedScripts().forEach((el) => el.remove())
})

describe('loadApiJs', () => {
  it('DocsAPI 已就绪时直接 resolve，不注入 api.js', async () => {
    window.DocsAPI = { DocEditor: class {} }

    await (await freshLoadApiJs())('http://ds.local')

    expect(injectedScripts().length).toBe(0)
  })

  it('未就绪时只注入一份 api.js，重复调用共用同一个 Promise', async () => {
    const loadApiJs = await freshLoadApiJs()

    const first = loadApiJs('http://ds.local')
    const second = loadApiJs('http://ds.local')

    expect(second).toBe(first)
    const scripts = injectedScripts()
    expect(scripts.length).toBe(1)
    expect(scripts[0]!.src).toBe('http://ds.local/web-apps/apps/api/documents/api.js')
  })
})
