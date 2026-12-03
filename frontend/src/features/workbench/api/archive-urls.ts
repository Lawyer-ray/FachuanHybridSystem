/**
 * 归档产物的下载 / 预览地址（纯字符串拼接，零依赖）。
 *
 * 为什么单独一个文件：这三个函数连同注释要 40 行，把 `archive.ts` 顶过 ESLint 的
 * `max-lines: 450`——而它们既不发请求、也不碰类型，抽出来是零风险的减法。
 * `archive.ts` 仍然 re-export 这三个名字，调用方的 `import … from './archive'` 不用改。
 *
 * 共同口径：返回的都是**站点内相对路径**，不能直接 `window.open`——路由要 JWT，
 * 得先经 `withDownloadTicket()` 换 60 秒一次性票据再拼 `?ticket=`（见 `lib/download-ticket`）。
 */

/**
 * 清单项合并后的下载/预览地址（多文件由后端合并成一个 PDF）。
 */
export function archiveItemUrl(contractId: number, itemCode: string, preview = false): string {
  const q = preview ? '?preview=1' : ''
  return `/api/v1/contracts/${contractId}/archive/download-item/${encodeURIComponent(itemCode)}${q}`
}

/** 单条材料的原文件预览地址（同样要换票后打开） */
export function archiveMaterialUrl(contractId: number, materialId: number): string {
  return `/api/v1/contracts/${contractId}/archive/materials/${materialId}/preview`
}

/**
 * 「完整卷宗」——归档文件夹里最新的 `5-Final案卷材料….pdf`。
 *
 * `preview=true` 走 inline（新标签页里直接看整卷），否则 attachment（落盘）。
 * 后端没生成过时返回 404。
 */
export function archiveFinalPdfUrl(contractId: number, preview = false): string {
  const q = preview ? '?preview=1' : ''
  return `/api/v1/contracts/${contractId}/archive/final-pdf${q}`
}
