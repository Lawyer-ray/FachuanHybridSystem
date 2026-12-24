/**
 * 前端触发下载的两个统一入口：本地合成的 Blob，以及后端给出的直链。
 *
 * 此前 5 处手写 `<a href=blob: download>`：全都漏了 URL.revokeObjectURL，
 * 每下载一次泄漏一份 Blob 内存（大文书 + 反复重下 → 页面内存线性上涨）。
 * 这里沿用 lib/pdf.ts 的先例（imageRegionBlob 的 finally 里回收）：
 * 用完即 revoke，且对「点完立刻 revoke」再留一个宏任务缓冲——
 * Firefox 的 a.click() 是异步派发的，同步 revoke 会导致下载取不到内容。
 *
 * Android Web Tab（REVIEW §5「Web Tab（WebView）」）：本地 Blob 下载统一收口在
 * `saveBlob`，检测到原生注入的 `window.nativeDownload` 桥时改发单帧二进制信封，
 * 不再创建 ObjectURL（WebView 的 DownloadListener 无法用 HTTP 栈重下 `blob:` URL）。
 */

/** Android `nativeDownload` 桥（REVIEW §5 双通道分离；与 WebBridgeCodec.kt 的 NATIVE_DOWNLOAD_BRIDGE 同名） */
interface NativeDownloadBridge {
  postMessage(message: ArrayBuffer): void
}

declare global {
  interface Window {
    nativeDownload?: NativeDownloadBridge
  }
}

/** 挂到 body 上点一下再摘下（a 是 inline 且点完立即移除，不参与布局） */
function clickAnchor(href: string, filename?: string): void {
  const a = document.createElement('a')
  a.href = href
  if (filename !== undefined) a.download = filename
  // 直链是跨源时 rel 必须给 noopener，否则新窗口能拿 window.opener 反控本页
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

/**
 * 从 `Content-Disposition` 里取服务端命名的文件名（RFC 5987 `filename*=UTF-8''…` 优先）。
 *
 * 为什么值得单独一个函数：二进制产物（要素式 docx 等）的文件名只有后端知道
 * （它按卷宗命名约定算出来），前端拿不到就必须自己拼一个——拼出来的名字一律是
 * 「要素式文书 (1)」这种谁也分不清的东西。两处调用方（home 工具卡、办案详情面板）
 * 各写一遍正则，早晚一处漏了 `filename*` 的 percent-decode。
 *
 * @param disposition 响应头原值
 * @param fallback 头缺失/解析不出时的兜底名
 */
export function filenameFromDisposition(disposition: string | null | undefined, fallback: string): string {
  const matched = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition ?? '')
  if (!matched?.[1]) return fallback
  try {
    return decodeURIComponent(matched[1])
  } catch {
    // 服务端若直接给了裸中文（未编码），decodeURIComponent 会抛 URIError
    return matched[1]
  }
}

/** 当前环境的 Android `nativeDownload` 桥；普通浏览器 / 未注入时返回 null（REVIEW §5） */
function nativeDownloadBridge(): NativeDownloadBridge | null {
  if (typeof window === 'undefined') return null
  const bridge = window.nativeDownload
  if (!bridge || typeof bridge.postMessage !== 'function') return null
  return bridge
}

/**
 * 把 Blob 字节打成 Android `nativeDownload` 桥的单帧二进制信封（REVIEW §5）：
 * `[4 字节大端 headerLen][UTF-8 JSON {filename,mime,size}][文件字节]`。
 *
 * 与 `native/android/.../WebBridgeCodec.kt` 的 `decodeDownloadEnvelope` 互为编解码：
 * header 走 `JSON.stringify` 自动转义引号/反斜杠/控制字符；`size` 恒等于
 * `bytes.byteLength`，原生会核对声明 size 与剩余字节是否一致。
 */
export function buildNativeDownloadEnvelope(filename: string, mime: string, bytes: Uint8Array): ArrayBuffer {
  const headerBytes = new TextEncoder().encode(JSON.stringify({ filename, mime, size: bytes.byteLength }))
  const envelope = new ArrayBuffer(4 + headerBytes.byteLength + bytes.byteLength)
  new DataView(envelope).setUint32(0, headerBytes.byteLength, false)
  new Uint8Array(envelope, 4, headerBytes.byteLength).set(headerBytes)
  new Uint8Array(envelope, 4 + headerBytes.byteLength).set(bytes)
  return envelope
}

/**
 * 下载内存里的 Blob（前端合成：txt / md / docx 等），文件名显式给。
 *
 * Android Web Tab（REVIEW §5）：`window.nativeDownload` 桥存在时，把 Blob 字节按
 * 单帧二进制信封发给原生（SAF CreateDocument 落盘），不创建 ObjectURL；普通浏览器
 * 保持 ObjectURL + `<a download>` 的既有路径。
 */
export function saveBlob(blob: Blob, filename: string): void {
  const bridge = nativeDownloadBridge()
  if (bridge) {
    void blob.arrayBuffer().then((buffer) => {
      bridge.postMessage(buildNativeDownloadEnvelope(filename, blob.type, new Uint8Array(buffer)))
    })
    return
  }
  const url = URL.createObjectURL(blob)
  clickAnchor(url, filename)
  // 延到下一个宏任务再回收：Firefox 的 a.click() 是异步派发的，
  // 同步 revoke 会让它去取数据时 URL 已失效（下载得到空文件）
  window.setTimeout(() => URL.revokeObjectURL(url), 0)
}

/**
 * 下载一个 URL（通常是带一次性下载票据的后端直链）。
 *
 * filename 省略时不设 download 属性，交给响应头 Content-Disposition 决定
 * （后端 FileResponse 带 as_attachment，文件名已在服务端重命名好）。
 * 此路径不涉及 ObjectURL，无需回收。
 */
export function downloadUrl(url: string, filename?: string): void {
  clickAnchor(url, filename)
}
