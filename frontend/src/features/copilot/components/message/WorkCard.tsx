import { memo } from 'react'
import type { CitationRef, WorkReport } from '../../types'
import { AttachmentDownload } from '../AttachmentDownload'
import { CitationMark } from '../markdown/CitationMark'

const fields: Record<string, string> = {
  court_name: '法院', execution_number: '执行案号', ruling_date: '裁定日期',
  applicant: '申请人', respondents: '被申请人', measures: '冻结财产',
  id_number: '证件号码', address: '地址', name: '姓名或名称', legal_rep: '法定代表人',
  debtor: '被执行人', account_tail: '账号尾号', institution: '机构', freeze_end: '到期日', phone: '联系电话',
}

function missingLabel(key: string) {
  return key.replace(/[a-z_]+/g, (name) => fields[name] ?? name)
    .replace(/\[(\d+)\]/g, (_, index) => String(Number(index) + 1)).replace('.', ' · ')
}

const labels = { pending: '未取回', received: '已取回', check: '需核对' }

export const WorkCard = memo(function WorkCard({ work, citations }: { work: WorkReport; citations?: CitationRef[] }) {
  const check = work.renewal
  return (
    <section className="my-2 space-y-2 rounded-card border border-border bg-card p-4 text-small" aria-label="本轮工作记录">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <strong className="text-body">{work.topic || (check ? '冻结期限核对' : '本轮成果')}</strong>
        {work.steps.length > 0 && <span className="text-meta text-muted-foreground">{work.resumed ? '续办 · ' : ''}工具回执，不代表已复核</span>}
      </div>
      {work.steps.length > 0 && (
        <ul className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
          {work.steps.map((step) => (
            <li key={step.label} className="flex items-center justify-between gap-2">
              <span>{step.label}</span>
              <span className={step.state === 'check' ? 'text-status-yellow-fg' : 'text-muted-foreground'}>{labels[step.state]}</span>
            </li>
          ))}
        </ul>
      )}
      {check && (
        <div className="space-y-1">
          {check.blocked && <strong className="text-status-yellow-fg">请先补齐材料或核对冲突</strong>}
          {check.degraded && <p className="text-status-yellow-fg">仅规则识别，需逐项核对原件。</p>}
          {check.dates?.map((date) => <p key={date}>冻结止日：{date}</p>)}
          {check.conflicts?.map((item) => <p className="text-destructive" key={item}>{item}</p>)}
          {!!check.missing?.length && <p>待补：{check.missing.map(missingLabel).join('、')}</p>}
          <p className="text-meta text-muted-foreground">冻结止日不等于续封申请截止日。</p>
        </div>
      )}
      {work.quotes.length > 0 && (
        <details>
          <summary className="cursor-pointer">已逐字核对的引文（{work.quotes.length}）</summary>
          {work.quotes.map(({ quote, cite_no: no }) => {
            const ref = citations?.find((item) => item.citeNo === no)
            return <p className="mt-1" key={no + quote}>“{quote}”{ref && <CitationMark citation={ref} citeNo={no} />}</p>
          })}
        </details>
      )}
      {work.artifacts.map((file) => (
        <AttachmentDownload key={file.artifact_id} attachmentId={file.artifact_id}
          label={`下载 ${file.filename} · ${Math.ceil(file.size / 1024)} KB`} />
      ))}
      {work.notice && <p className="text-status-yellow-fg">{work.notice}</p>}
      {work.steps.length > 0 && <p className="text-meta text-muted-foreground">发送「继续办理」可接着本会话最近一份工作单处理。</p>}
    </section>
  )
})
