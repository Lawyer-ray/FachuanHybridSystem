import { useState } from 'react'
import { FileSignature, Stamp } from 'lucide-react'

import { withDownloadTicket } from '@/lib/download-ticket'
import { errMessage } from '@/lib/errors'

import { authorityLetterUrl, OA_STAMP_URL, openExternalTab } from '../../api'
import { ActionGroup, ActionRow } from './ActionRow'
import type { ActionRun } from './use-action-session'

/**
 * 本案级 —— **文书与用印**：生成所函 + 申请所函盖章。
 *
 * ═══ 为什么属于本案、不属于项目 ═══
 * 所函正文写的是「贵院受理的（案号）…一案」，案号与法院都是**案件**属性；
 * 一审出一份、二审换案号要另外出一份。所以这一组跟「一张网立案 / 申请担保」
 * 同属本案级，而不是跟 OA 建卷一起挂在项目上。
 *
 * ═══ 为什么是两个动作、不能合成一个 ═══
 * 顺序是硬的：
 * 1. **生成所函**（本机下载 docx）——套模板出文件，改错字也在这之后；
 * 2. **申请所函盖章**（本机直开 OA 用印登记页）——把出好的函拿去走用印审批。
 * 合成一个按钮就无法「先看再盖」，而所函盖错章要撤销重走审批。
 *
 * ═══ 为什么用印只剩「本机直开」一条路 ═══
 * 曾经还有一个「服务端自动搜案」的备选（服务端登录 → 搜案 → 填表，慢但不用手选）。
 * 但两个按钮并排等于让人当场做一次取舍，而用印页是无参数通用页、进去按案号搜两步就到——
 * 那条慢链路的收益抵不上它占的注意力，已下线（行内也不再写解释性小字）。
 *
 * 两个动作都不产生会话，没有轮询：一个开新标签下载，一个开新标签进 OA。行内只回显一句话。
 */
export function CaseDocumentsGroup({ caseId, caseLabel }: { caseId: number; caseLabel?: string }) {
  const [runs, setRuns] = useState<Record<string, ActionRun>>({})
  const setRun = (key: string, run: ActionRun | null) =>
    setRuns((prev) => {
      if (!run) {
        const next = { ...prev }
        delete next[key]
        return next
      }
      return { ...prev, [key]: run }
    })

  const busy = (key: string) => runs[key]?.running === true

  const downloadLetter = async () => {
    setRun('letter', { text: '正在生成所函…', running: true })
    try {
      // 下载要 JWT：先换一次性票据再开新标签（见 lib/download-ticket）
      window.open(await withDownloadTicket(authorityLetterUrl(caseId)), '_blank', 'noopener')
      setRun('letter', { text: '已生成，新标签页开始下载', running: false })
    } catch (e) {
      setRun('letter', { text: errMessage(e, '生成所函失败'), running: false })
    }
  }

  /** 本机直开：OA 用印登记页是**无参数**的通用页（服务端脚本打开的也是同一页），
   *  进去后自己搜本案案号。省掉「等服务端登录 + 搜案」的几十秒。 */
  const openStampLocal = () => {
    const ok = openExternalTab(OA_STAMP_URL)
    setRun('stamp', {
      text: ok ? '已在新标签页打开用印登记页，进去后搜本案案号' : '用印页地址无效，已阻止打开',
      running: false,
    })
  }

  return (
    <ActionGroup
      title={`本案文书与用印${caseLabel ? `（${caseLabel}）` : ''}`}
      desc="先出函，再去 OA 走用印审批。"
    >
      <ActionRow
        icon={<FileSignature className="size-[14px]" />}
        title="生成所函"
        meta="按本案当事人、法院、案号套模板生成 docx，直接下载"
        dark
        action="下载所函"
        actionTitle="生成本案所函并下载（不会提交到任何外部系统）"
        disabled={busy('letter')}
        run={runs.letter ?? null}
        onAction={() => void downloadLetter()}
      />
      <ActionRow
        icon={<Stamp className="size-[14px]" />}
        title="申请所函盖章"
        action="打开用印页"
        actionTitle="在本机浏览器打开 OA 用印登记页（无参数通用页，秒开；进去后按本案案号搜）"
        run={runs.stamp ?? null}
        onAction={openStampLocal}
      />
    </ActionGroup>
  )
}
