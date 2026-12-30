/**
 * pdf.js worker 线程入口（旧内核 polyfill 注入点）。
 *
 * 为什么需要这一层：pdf.js 的 worker 跑在独立 Worker 上下文，拿不到主线程
 * `main.tsx` 首行 import 的 `../polyfills`。即使换用 pdfjs-dist 的 legacy build
 * （自带 core-js：`Promise.try` / `Uint8Array.fromBase64` / Iterator helpers），
 * worker 包里仍直接调用 `Promise.withResolvers()`（Chrome 119+，core-js 未打包该
 * 补丁，实测 legacy worker 里有 14 处），<119 内核上 `getDocument` 一启动就在
 * `WorkerTask` 类字段初始化处抛 `TypeError: Promise.withResolvers is not a function`。
 *
 * 关键：ES 模块按 import 声明顺序求值——`../polyfills` 顶层先执行
 * `installLegacyPolyfills()` 补齐全局 API，之后才求值 pdf.js worker bundle
 * （它的类字段初始化立刻要用 `Promise.withResolvers`）。两个 import 顺序不能换，
 * 也不能改成提升后执行的写法。
 */
import '../polyfills'
import 'pdfjs-dist/legacy/build/pdf.worker.min.mjs'
