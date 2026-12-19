// @vitest-environment jsdom
/** loadApiJs（jsdom）：`<script>` 的 onload ≠ `window.DocsAPI` 可用 —— api.js 返回 200
 *  却不是真正的 DS 脚本（反代登录页 / SPA 回退页）时必须 reject 并复位缓存。 */
import { afterEach, expect, it, vi } from 'vitest'

const DOCSERVER = 'http://ds.example.invalid:9980'
const injectedScripts = () => document.head.querySelectorAll('script[src*="documents/api.js"]')

/** apiScriptPromise 是模块级单例：每个用例重新 import 一份干净的 */
async function freshLoadApiJs() {
  vi.resetModules()
  return import('./load-api-js')
}

afterEach(() => {
  delete window.DocsAPI
  injectedScripts().forEach((el) => el.remove())
})

it('onload 但没挂上 window.DocsAPI：reject 并复位缓存，重试可重新注入', async () => {
  const { loadApiJs } = await freshLoadApiJs()
  const first = loadApiJs(DOCSERVER)
  const firstRejects = expect(first).rejects.toThrow('DocsAPI')
  injectedScripts()[0]!.dispatchEvent(new Event('load'))
  await firstRejects
  // 坏脚本节点不留痕：否则每点一次「重试」就在 head 里堆一个僵尸 <script>
  expect(injectedScripts()).toHaveLength(0)
  const second = loadApiJs(DOCSERVER)
  expect(injectedScripts()).toHaveLength(1)
  window.DocsAPI = { DocEditor: class {} }
  injectedScripts()[0]!.dispatchEvent(new Event('load'))
  await second
})

it('onerror 时复位缓存并移除失败节点', async () => {
  const { loadApiJs } = await freshLoadApiJs()
  const first = loadApiJs(DOCSERVER)
  const firstRejects = expect(first).rejects.toThrow('加载失败')
  injectedScripts()[0]!.dispatchEvent(new Event('error'))
  await firstRejects
  expect(injectedScripts()).toHaveLength(0)
  const second = loadApiJs(DOCSERVER)
  expect(injectedScripts()).toHaveLength(1)
  window.DocsAPI = { DocEditor: class {} }
  injectedScripts()[0]!.dispatchEvent(new Event('load'))
  await second
})
