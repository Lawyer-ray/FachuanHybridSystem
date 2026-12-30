// pdfjs-dist 6.x 的 legacy build 没有为 worker 包提供 .d.mts 声明（`legacy/build/pdf.d.mts`
// 只覆盖 `legacy/build/pdf.mjs`，内容是 `export * from "pdfjs-dist"`），而 worker 入口
// `src/lib/pdf/pdf.worker.entry.ts` 需要以副作用方式 import 它。这里补一条空声明让
// `tsc -b` 在 `noUncheckedSideEffectImports` 下通过。
declare module 'pdfjs-dist/legacy/build/pdf.worker.min.mjs'
