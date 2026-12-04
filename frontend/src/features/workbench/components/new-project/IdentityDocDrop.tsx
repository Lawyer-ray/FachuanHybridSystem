import { IdentityDocScan } from '@/components/shared/IdentityDocScan'
import type { PartyFromIdDoc } from '@/lib/identity-doc'

/**
 * 新建项目建档面板里的「粘贴证件照片 → 自动填表」入口（紧凑尺度）。
 *
 * **行为一行都不在这里**：粘贴 / 拖入 / 选图三条入口、证件类型中文名、超时文案、
 * 掐掉在途请求、失败原因就地显示，全部在 `components/shared/IdentityDocScan`。
 * 此前它与办案工作台的新增当事人弹窗各写一份，同一个「贴照片填表」在两个入口里的
 * 表现并不一样（一个接住了粘贴、另一个只接了文件选择）。这里只剩「本面板用紧凑格子」
 * 这一条局部选择。
 */
export function IdentityDocDrop({
  hint,
  onRecognized,
}: {
  /** 没图时的提示：按当前建档类型说清该贴哪张证件 */
  hint: string
  /** 识别出可填字段时回填；失败不回调，原因显示在面板里 */
  onRecognized: (mapped: PartyFromIdDoc) => void
}) {
  return <IdentityDocScan hint={hint} onRecognized={onRecognized} compact />
}
