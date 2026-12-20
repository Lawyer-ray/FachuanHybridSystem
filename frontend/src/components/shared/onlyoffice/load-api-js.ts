/**
 * 加载 OnlyOffice Document Server 的 `api.js`（全页只该加载一次）。
 *
 * 与 `OfficeView.tsx` 拆开的原因：这段是**进程级单例**（`apiScriptPromise` 让并发
 * 挂载共用一次 `<script>` 注入），与组件实例、props、渲染都无关。放在组件文件里时，
 * 读代码的人会以为它是某次渲染的一部分。
 *
 * 语义一个字都没改：`window.DocsAPI` 已在就直接 resolve；失败时把 Promise 置空，
 * 让下一次挂载能重试（不置空会让一次网络抖动永久卡死后继所有打开）。
 *
 * 「加载完」≠「可用」：`onload` 也要复核 `window.DocsAPI`，缺了就当失败（复位缓存 + 卸载节点）。
 */

const API_JS = '/web-apps/apps/api/documents/api.js'

/** 脚本注入的兜底超时：DS 未就绪 / 反代挂住时 `<script>` 既不 load 也不 error */
export const API_JS_TIMEOUT_MS = 15_000


/** DS 的 api.js 全局只该加载一次：并发挂载时共用一个 Promise */
let apiScriptPromise: Promise<void> | null = null

export function loadApiJs(docserverUrl: string): Promise<void> {
  if (window.DocsAPI) return Promise.resolve()
  if (apiScriptPromise) return apiScriptPromise
  const pending = new Promise<void>((resolve, reject) => {
    const el = document.createElement('script')
    const fail = (message: string) => {
      clearTimeout(timer)
      apiScriptPromise = null
      reject(new Error(message))
    }
    const timer = setTimeout(() => fail('OnlyOffice api.js 加载超时'), API_JS_TIMEOUT_MS)
    el.src = `${docserverUrl.replace(/\/$/, '')}${API_JS}`
    el.async = true
    el.onload = () => {
      if (!window.DocsAPI) {
        el.remove()
        fail('OnlyOffice api.js 未提供 DocsAPI')
        return
      }
      clearTimeout(timer)
      resolve()
    }
    el.onerror = () => {
      el.remove()
      fail('OnlyOffice api.js 加载失败')
    }
    document.head.appendChild(el)
  })
  apiScriptPromise = pending
  return pending
}
