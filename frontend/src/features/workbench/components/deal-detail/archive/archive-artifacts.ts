import type { ArchiveFolderResult } from '../../../api'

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
   * 本次生成没产出最终卷宗时为 null —— 那种情况不该给出「提交」按钮。
   */
  finalPdfPath: string | null
  /**
   * 「生成了，但不完整」的提示（例如案卷材料里某些文件丢了、没能并入）。
   *
   * 必须显示出来：产物在，但**不能就这么入卷**——2026-12-02 项目 10 的实况是
   * 20 份材料丢了 18 份的文件，卷宗只剩 2 页，而回包当时是 success + errors:[]。
   */
  warnings: string[]
}

/**
 * 最终卷宗的固定前缀。后端四处同源，改了后端就要同步这里：
 * - `services/archive/generation/folder_builder.py:153` 生成 base 名
 *   `5-Final案卷材料（{contract.name or 未命名合同}）_{YYYYMMDD}`（**无扩展名**）；
 * - 同文件 `:161` 把它原样 append 进回包的 `generated_docs`；
 * - 同文件 `:336` 落盘时才加 `.pdf`；`:386` 用 glob `5-Final案卷材料*.pdf` 反查最新一份。
 *
 * 所以绝对路径 = `archive_dir` + 回包里那一项 + `.pdf`。前端**不要**自己拼合同名与日期：
 * 合同名可能带空格与全角括号，日期取的是**服务端**时区（`timezone.localdate()`），
 * 本地重算必然有偏差，而偏差的代价是一个上传失败或传错文件的自动化动作。
 */
const FINAL_PDF_PREFIX = '5-Final案卷材料'

/** 把 generate-folder 回包读成可展示、可提交的产物。缺键按空值处理（手工构造的 payload 会缺） */
export function readArchiveArtifacts(result: ArchiveFolderResult): ArchiveArtifacts {
  const archiveDir = (result.archive_dir ?? '').trim().replace(/\/+$/, '')
  const finalName = (result.generated_docs ?? []).find((name) => name.startsWith(FINAL_PDF_PREFIX))
  return {
    archiveDir,
    finalPdfPath: archiveDir && finalName ? `${archiveDir}/${finalName}.pdf` : null,
    warnings: result.warnings ?? [],
  }
}
