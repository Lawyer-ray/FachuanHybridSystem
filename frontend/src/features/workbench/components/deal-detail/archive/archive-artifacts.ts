import type { ArchiveProducts } from '../../../api'

/**
 * 「生成归档文件夹」的产物。
 *
 * 目录与文件名**都来自后端回包**，前端只做一次字符串拼接 —— 这里不重写命名规则，
 * 免得后端改了命名、界面还拿旧规则拼（拼错的后果是把一个不存在的路径交给 OA 上传）。
 */
export interface ArchiveArtifacts {
  /** 归档文件夹路径（本地绑定是磁盘绝对路径；云存储绑定是 provider 路径） */
  archiveDir: string
  /**
   * 「5-Final案卷材料（合同名）_YYYYMMDD.pdf」的绝对路径。
   * 没有最终卷宗时为 null —— 那种情况不该给出「提交」按钮，也不该给「查看完整卷宗」。
   */
  finalPdfPath: string | null
  /** 最终卷宗的文件名（后端给的原名，界面直接显示，不截断规则） */
  finalPdfName: string | null
  /** 整卷页数：本地存储才算得出来（云端不下载整份数页），读不到为 null */
  finalPdfPageCount: number | null
  finalPdfSizeBytes: number | null
  /** 产物时间（ISO 串，服务端时区）：告诉律师「看的是哪一次生成的」 */
  generatedAt: string | null
  /** 本次/盘上产物份数（1-封面 / 2-登记表 / 3-目录 / 4-案卷材料 / 5-Final） */
  docCount: number
  /**
   * 「生成了，但不完整」的提示（例如案卷材料里某些文件丢了、没能并入）。
   *
   * 必须显示出来：产物在，但**不能就这么入卷**——2026-12-02 项目 10 的实况是
   * 20 份材料丢了 18 份的文件，卷宗只剩 2 页，而回包当时是 success + errors:[]。
   * 这类警告只存在于「本次生成」的回包里（盘上只能看出「有什么」，看不出「谁没并进去」），
   * 所以它由生成动作单独写进状态，不是从产物列表推出来的。
   */
  warnings: string[]
}


/**
 * 把 `/archive/products` 的读盘结果读成界面形状。
 *
 * 这条路径是**工作台一打开就有**的：它回答「上次生成过什么」，而不是「这一次生成了什么」。
 * 生成完也走它（invalidate 后重取），所以界面只有一套渲染逻辑、一个真相源。
 *
 * ⚠️ 文件名与目录**都来自后端**，前端不拼：`5-Final案卷材料（{合同名}）_{YYYYMMDD}` 里的
 * 日期取的是服务端时区（`timezone.localdate()`），合同名带空格与全角括号——本地重算必然
 * 有偏差，而偏差的代价是一个 404 或传错文件。`finalPdfPath` 拼出来只给 OA 提交用
 * （后端按绝对路径反查文件夹绑定再上传）；「查看/下载完整卷宗」走 `/archive/final-pdf`
 * 端点，因为前端拿不到本机文件系统，也不该把磁盘路径当 URL 用。
 */
export function readArchiveProducts(products: ArchiveProducts): ArchiveArtifacts {
  // `has_folder=false` 时后端可能仍然回了「本该在哪」的路径（绑定文件夹下没有「归档文件夹」子目录、
  // 或云端列目录失败）。那种情况界面上不该显示一个不存在的目录，一律当作「还没有」。
  const archiveDir = products.has_folder ? (products.archive_dir ?? '').trim().replace(/\/+$/, '') : ''
  const finalName = products.final_pdf_name
  return {
    archiveDir,
    finalPdfPath: archiveDir && finalName ? `${archiveDir}/${finalName}` : null,
    finalPdfName: finalName,
    finalPdfPageCount: products.final_pdf_page_count ?? null,
    finalPdfSizeBytes: products.final_pdf_size_bytes ?? null,
    generatedAt: products.final_pdf_modified_at ?? null,
    docCount: products.files?.length ?? 0,
    // 盘上读不出「谁没并进卷宗」，这条只由生成动作写入（见 ArchiveArtifacts.warnings）
    warnings: [],
  }
}
