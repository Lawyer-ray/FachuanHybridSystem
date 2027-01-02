import type { TriageBucket, TriageJob } from './types'

export const TRIAGE_TABS: ReadonlyArray<{ key: TriageBucket; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'waiting_human', label: '待拍板' },
  { key: 'outbound', label: '寄出留痕' },
  { key: 'stamped', label: '盖章定稿' },
  { key: 'inbound', label: '收到材料' },
]

export const INTENT_TAG_LABEL: Record<string, string> = {
  anomaly_hybrid: '待拍板',
  unclassified: '待拍板',
  scan_out_mail: '寄出留痕',
  firm_stamped_archive: '盖章定稿',
  scan_in_raw: '仅留底',
  scan_in_filing: '收到材料',
}

export function jobTagLabel(job: TriageJob): string {
  if (job.is_conflict) return '待拍板'
  return INTENT_TAG_LABEL[job.intent] ?? '已分诊'
}

export function jobRouteSummary(job: TriageJob): string {
  if (job.is_conflict) return job.reason || '信号冲突，等你确认去向'
  if (job.intent === 'scan_out_mail') {
    const track = job.tracking_no ? ` · ${job.carrier.toUpperCase() || '快递'}追踪中` : ''
    return `不拆原名 → 邮件往来${track}`
  }
  if (job.intent === 'firm_stamped_archive') {
    const count = job.files.length > 1 ? `拆 ${job.files.length} 份` : '直归'
    return `${count} → 1-律师资料/1-合同`
  }
  if (job.intent === 'scan_in_raw') {
    return '仅存无脑扫描留底'
  }
  if (job.intent === 'scan_in_filing') {
    return '留底无脑扫描 + 拆归案件卷宗'
  }
  return job.reason || job.folder_path || '已处理'
}
