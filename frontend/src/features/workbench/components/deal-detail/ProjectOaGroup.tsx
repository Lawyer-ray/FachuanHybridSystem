import { useState } from 'react'
import { Building2, Globe, ReceiptText } from 'lucide-react'

import { errMessage } from '@/lib/errors'

import { openArchiveInOA, openInvoiceInOA, oaGuidFromUrl, oaInvoiceUrl, openExternalTab } from '../../api'
import { ActionGroup, ActionRow } from './ActionRow'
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
 * 开票在 admin 里有两条链路：有律所ID 时本机浏览器直拼 OA 地址、否则服务端 Playwright。
 * `law_firm_oa_guid` 不在 REST 契约里，前端只能走后者（见 `api/archive.ts` 的注释）。
 */
export function ProjectOaGroup({
  contractId,
  oaConfig,
  oaPending,
  oaError,
  invoicedAmount,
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
  /** 合同上的律所 OA 链接（`deal.oaUrl`）：里面带 `keyid=<GUID>` */
  oaUrl?: string | null
  /** 律所ID（`deal.oaGuid`）：契约字段，比从 URL 抠 keyid 可靠；为空才退回抠 URL */
  oaGuid?: string | null
  /** 建卷会话的运行态（来自抽屉里共享的 `useActionSession`） */
  oaRun: ActionRun | null
  onSubmitOA: () => void
  /** 打开「OA 里已经建好卷了，导入案号」弹窗 */
  onImportCaseNo: () => void
}) {
  const [invoiceRun, setInvoiceRun] = useState<ActionRun | null>(null)
  const [archiveRun, setArchiveRun] = useState<ActionRun | null>(null)
  /**
   * 律所ID：先用契约字段（`law_firm_oa_guid`），没有才从 OA 链接的 `keyid=` 里抠。
   * 两者都没有 → 只能走服务端链路（并在行内提示去后台补「查询ID」）。
   */
  const guid = (oaGuid ?? '').trim() || oaGuidFromUrl(oaUrl)

  const openInvoice = async () => {
    if (guid) {
      // 本机直开：律师浏览器自带网关会话，秒开，且不用等后端登录 + 查案号
      const ok = openExternalTab(oaInvoiceUrl(guid))
      setInvoiceRun({ text: ok ? '已在新标签页打开 OA 开票申请页' : 'OA 链接不是 http(s)，已阻止打开', running: false })
      return
    }
    setInvoiceRun({ text: '合同上没有律所ID，正在让服务端自动定位案件…', running: true })
    try {
      const r = await openInvoiceInOA(contractId)
      setInvoiceRun({ text: r.message || '已在服务端浏览器打开开票页', running: false })
    } catch (e) {
      setInvoiceRun({ text: errMessage(e, '打开开票页失败'), running: false })
    }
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
      scope="项目级"
      title="在律所 OA 办理"
      desc="一个委托只建一个卷、开票按合同走；建错了可以在这里重跑。"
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
        secondary={{
          text: 'OA 里已经建好卷了？导入案号',
          onAction: onImportCaseNo,
        }}
        onAction={onSubmitOA}
      />
      <ActionRow
        icon={<ReceiptText className="size-[14px]" />}
        title="申请开票"
        meta={[invoicedAmount ? `已开票 ${invoicedAmount}` : '尚无开票记录', '在 OA 里跳开票申请页']
          .filter(Boolean)
          .join(' · ')}
        warn={
          guid
            ? undefined
            : '合同上没有律所ID：只能走服务端自动化（较慢）。在后台合同页点「查询ID」补上律所ID 后即可本机秒开'
        }
        action={guid ? '打开 OA 开票' : '服务端打开'}
        actionTitle={
          guid
            ? '在本机浏览器直接打开 OA 开票申请页（律所ID 直达，秒开）'
            : '合同缺律所ID：由服务端浏览器登录 → 查案号 → 定位案件后打开开票页'
        }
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
    </ActionGroup>
  )
}
