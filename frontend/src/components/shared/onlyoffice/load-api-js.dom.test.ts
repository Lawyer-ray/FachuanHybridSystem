// @vitest-environment jsdom
/** loadApiJs（jsdom）：`<script>` 注入的 Promise 必须有限时间内 settle —— 请求挂住时
 *  既不 load 也不 error（DS 未就绪 / 反代丢包），无超时兜底则永久停在加载态。 */
import { afterEach, expect, it, vi } from 'vitest'

const DOCSERVER = 'http://ds.example.invalid:9980'
const injectedScripts = () => document.head.querySelectorAll('script[src*="documents/api.js"]')

/** apiScriptPromise 是模块级单例：每个用例重新 import 一份干净的 */
async function freshLoadApiJs() {
  vi.resetModules()
  return import('./load-api-js')
}

afterEach(() => {
  vi.useRealTimers()
  injectedScripts().forEach((el) => el.remove())
})

it('脚本挂起时超时 reject，并让下一次挂载重新注入脚本', async () => {
  vi.useFakeTimers()
  const { loadApiJs, API_JS_TIMEOUT_MS } = await freshLoadApiJs()

  // jsdom 不发真实请求：<script> 既不 load 也不 error，正是挂起
  const first = loadApiJs(DOCSERVER)
  const firstRejects = expect(first).rejects.toThrow('OnlyOffice api.js 加载超时')
  await vi.advanceTimersByTimeAsync(API_JS_TIMEOUT_MS)
  await firstRejects

  // 缓存已清空：重试注入新的 <script>，而不是复用永不 settle 的那个 Promise
  const second = loadApiJs(DOCSERVER)
  expect(injectedScripts()).toHaveLength(2)

  const secondRejects = expect(second).rejects.toThrow('OnlyOffice api.js 加载超时')
  await vi.advanceTimersByTimeAsync(API_JS_TIMEOUT_MS)
  await secondRejects
})
