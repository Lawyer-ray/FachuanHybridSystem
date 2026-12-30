import { useState } from 'react'
import { Building2, Globe, ReceiptText, RefreshCw } from 'lucide-react'

import { errMessage } from '@/lib/errors'

import { openArchiveInOA, openExternalTab } from '../../api'
import { BrowserTakeoverDialog } from '@/features/browser-takeover'
import { ActionGroup, ActionRow } from './ActionRow'
import { openInvoiceRequest, resolveOaGuid } from './invoice-oa-open'
import type { ActionRun } from './use-action-session'

/** 与 `CaseActionsSheet` 里的 `listOaFilingConfigs` 同形，单独声明避免循环 import */
export interface OaConfigLike {
  id: string
  oa_system_name: string
  has_credential: boolean
}

/**
 * 项目级 —— **在律所 OA 办理**：建卷 + 开票。
 *
 * 这两件事都按**委托合同**走（一个委托一个 OA 卷；发票按合同金额开），跟审级无关。
 * 它们是「按需办理」里的内容（默认折叠），因为一个项目一辈子各做一次——
 * 抽屉默认只显示「下一步」，这里是被展开时才出现的重跑/补充入口。
 *
 * 开票走无头预填 + 远程接管：`invoice-takeover` 让后端起无头 Chromium 预填
 * 普票/金额/备注（不提交），本页 `BrowserTakeoverDialog` 推流给律师核对并自己点保存。
 * 实现在 `invoice-oa-open.ts` 里维护一份——右栏「收费」节的发票行（`RailFees`）
 * 与其他入口共用，不会漂成两套行为。
 */
export function ProjectOaGroup({
  contractId,
  oaConfig,
  oaPending,
  oaError,
  invoicedAmount,
  oaCaseNumber,
  oaUrl,
  oaGuid,
  oaRun,
  onSubmitOA,
  onImportCaseNo,
}: {
  contractId: number
  oaConfig: OaConfigLike | undefined
  oaPending: boolean
  oaError: boolean
  invoicedAmount?: string | null
  /** 合同上的 OA 卷号（`deal.no`）：非空时「同步 OA 案号」要说清重查会覆盖它 */
  oaCaseNumber?: string | null
  /** 合同上的律所 OA 链接（`deal.oaUrl`）：里面带 `keyid=<GUID>` */
  oaUrl?: string | null
  /** 律所ID（`deal.oaGuid`）：契约字段，比从 URL 抠 keyid 可靠；为空才退回抠 URL */
  oaGuid?: string | null
  /** 建卷会话的运行态（来自抽屉里共享的 `useActionSession`） */
  oaRun: ActionRun | null
  onSubmitOA: () => void
  /** 打开「同步 OA 案号」弹窗（按案号查 OA 并绑到本委托） */
  onImportCaseNo: () => void
}) {
  const [invoiceRun, setInvoiceRun] = useState<ActionRun | null>(null)
  const [archiveRun, setArchiveRun] = useState<ActionRun | null>(null)
  /** 已建好的无头预填接管会话（非空即弹 BrowserTakeoverDialog 让律师接管） */
  const [takeover, setTakeover] = useState<{ sessionId: string; url: string } | null>(null)
  /** 律所ID（`law_firm_oa_guid` 优先，老数据从 OA 链接 `keyid=` 抠）：无时提示去后台补 */
  const guid = resolveOaGuid({ oaGuid, oaUrl })

  const openInvoice = async () => {
    // 无头预填 + 远程接管：后端预填 普票/金额/备注（不提交），弹窗里律师核对后自己点保存
    setInvoiceRun({ text: '正在让服务端无头浏览器准备 OA 开票申请页并预填…', running: true })
    const r = await openInvoiceRequest({ id: contractId, oaGuid, oaUrl })
    setInvoiceRun({ text: r.message, running: false })
    if (r.ok && r.sessionId) setTakeover({ sessionId: r.sessionId, url: r.url })
  }

  const openArchivePage = async () => {
    if (oaUrl && openExternalTab(oaUrl)) {
      setArchiveRun({ text: '已在新标签页打开 OA 归档页', running: false })
      return
    }
    setArchiveRun({ text: '正在让服务端打开 OA 归档页…', running: true })
    try {
      const r = await openArchiveInOA(contractId)
      setArchiveRun({ text: r.message || '已在服务端浏览器打开归档页', running: false })
    } catch (e) {
      setArchiveRun({ text: errMessage(e, '打开 OA 归档页失败'), running: false })
    }
  }

  return (
    <ActionGroup
      title="在律所 OA 办理"
      desc="一个委托只建一个卷，开票按合同走。"
    >
      <ActionRow
        icon={<Building2 className="size-[14px]" />}
        title="OA 立案"
        meta={
          oaPending
            ? '读取中…'
            : oaError
              ? 'OA 配置读取失败'
              : oaConfig
                ? [oaConfig.oa_system_name, oaConfig.has_credential ? '凭证已配' : '缺凭证'].join(' · ')
                : '没有可用的 OA'
        }
        warn={
          oaConfig && !oaConfig.has_credential
            ? `当前账号没有「${oaConfig.oa_system_name}」的登录凭证：去后台「账号凭证」给本律师加一条`
            : undefined
        }
        action="提交 OA"
        actionTitle="在律所 OA 里为这个委托建卷（外部副作用，真的提交）"
        disabled={!oaConfig?.has_credential}
        run={oaRun}
        onAction={onSubmitOA}
      />
      {/* 与「同步一张网案号」成对：那一张网的是**本案**的案号（本案级抽屉），
          这一个 OA 的是**委托**的卷号（这里）。两句话不能混成一句「同步案号」。 */}
      <ActionRow
        icon={<RefreshCw className="size-[14px]" />}
        title="同步 OA 案号"
        meta={
          oaCaseNumber
            ? `当前卷号 ${oaCaseNumber} · 按案号重查会覆盖它`
            : 'OA 里已经建好卷了：按案号把 OA 案件绑到本委托（不用再从本系统建一次）'
        }
        action="同步 OA 案号"
        actionTitle="按 OA 案号查律所 OA，把案号 / 详情链接 / 律所ID 写回本委托"
        onAction={onImportCaseNo}
      />
      <ActionRow
        icon={<ReceiptText className="size-[14px]" />}
        title="申请开票"
        meta={[invoicedAmount ? `已开票 ${invoicedAmount}` : '尚无开票记录', '无头预填 普票/金额/备注，本页接管核对后保存']
          .filter(Boolean)
          .join(' · ')}
        warn={
          guid
            ? undefined
            : '合同上没有律所ID：服务端按案号搜案定位后打开（较慢）。在后台合同页点「查询ID」补上律所ID 可直达开票页'
        }
        action="打开 OA 开票"
        actionTitle="由服务端无头浏览器预填 OA 开票申请页（普票/金额/备注），在本页远程接管核对后点保存"
        disabled={invoiceRun?.running === true}
        run={invoiceRun}
        onAction={() => void openInvoice()}
      />
      <ActionRow
        icon={<Globe className="size-[14px]" />}
        title="打开 OA 归档页"
        meta={
          oaUrl
            ? '本机直开：律所 OA 里这个案件的详情 / 归档页'
            : '合同上没有 OA 链接：改走服务端自动化定位'
        }
        action={oaUrl ? '打开 OA' : '服务端打开'}
        actionTitle={oaUrl ? '在本机浏览器打开律所 OA 的案件详情页' : '由服务端浏览器定位案件后打开'}
        disabled={archiveRun?.running === true}
        run={archiveRun}
        onAction={() => void openArchivePage()}
      />
      {takeover && (
        <BrowserTakeoverDialog
          open={!!takeover}
          url={takeover.url}
          sessionId={takeover.sessionId}
          onClose={() => setTakeover(null)}
        />
      )}
    </ActionGroup>
  )
}
