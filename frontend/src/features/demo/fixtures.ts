/**
 * 演示数据（随包上线，但**只允许 features/demo 内部引用**）。
 *
 * 这里的每一个人名、公司名、金额都是虚构的；真实页面一个字段都不读。
 * 时间统一写成常量，不用 `new Date()`——演示要可复现，跨天不能变。
 */

import type { ActivityFixture, ProjectFixture, RevisionFixture } from './types'

export const PROJECT: ProjectFixture = {
  client: '某精密制造（苏州）有限公司',
  projectName: '泰国罗勇厂房租赁及常年法律顾问',
  contractName: '泰国罗勇厂房租赁及顾问服务合同.docx',
  term: '2026-01-01 → 2026-12-31',
  fee: '¥480,000 / 年',
  stageSteps: [
    { key: 'intake', label: '立项', state: 'done' },
    { key: 'files', label: '来稿归位', state: 'done' },
    { key: 'collab', label: '多人协作', state: 'current' },
    { key: 'verify', label: '域外法核验', state: 'todo' },
    { key: 'final', label: '定稿', state: 'todo' },
    { key: 'deliver', label: '交付归档', state: 'todo' },
  ],
  fileRows: [
    { id: 'contract', name: '泰国罗勇厂房租赁及顾问服务合同.docx', meta: '客户来稿 · 11-26', kind: 'docx' },
    { id: 'annex', name: '附件一 厂房平面图.pdf', meta: '附件 · 11-26', kind: 'pdf' },
    { id: 'mail', name: '客户邮件 往来记录.pdf', meta: '往来 · 11-27', kind: 'pdf' },
  ],
  serviceItems: [
    { id: 's1', title: '审阅厂房租赁合同（中英）', at: '11-26', done: true },
    { id: 's2', title: '泰国法域合规核查', at: '11-27', done: false },
    { id: 's3', title: '与泰方顾问联席评审', at: '11-28', done: false },
    { id: 's4', title: '出具修订稿并交付客户', at: '11-30', done: false },
    { id: 's5', title: '年度顾问月度例会', at: '12-05', done: false },
  ],
}

export const INITIAL_REVISIONS: RevisionFixture[] = [
  {
    id: 'somchai',
    title: '租赁期限超过泰国法定上限',
    original: '自交付日起三十年。',
    suggested: '自交付日起三十年，可续约一次，每次不超过三十年。',
    reason: 'ป.พ.พ. มาตรา 540：租赁不得超过三十年；续约亦受同限。',
    author: 'somchai',
    severity: 'high',
    status: 'pending',
  },
  {
    id: 'ai',
    title: '争议解决条款建议补充仲裁地',
    original: '提交泰国仲裁院仲裁。',
    suggested: '提交泰国仲裁院（THAC）仲裁，仲裁地为曼谷，语言为英语。',
    reason: 'AI 依据同批跨境合同惯例提出；需律师确认客户是否接受。',
    author: 'ai',
    severity: 'medium',
    status: 'pending',
  },
]

export const ACTIVITY: ActivityFixture[] = [
  { id: 'a1', actor: 'zhang', at: '09:12', text: '打开合同，开启修订模式' },
  { id: 'a2', actor: 'somchai', at: '10:20', text: '加入协作 · 曼谷' },
  { id: 'a3', actor: 'somchai', at: '10:24', text: '修改第 5 条：租赁期限' },
  { id: 'a4', actor: 'ai', at: '10:31', text: '给出第 9 条仲裁地补全建议' },
  { id: 'a5', actor: 'wang', at: '10:36', text: '驳回 AI 建议：客户要 3+27 结构' },
  { id: 'a6', actor: 'chen', at: '10:41', text: '接受第 5 条修订 · 定稿' },
]

export const THAI_CLAUSE = '三十年'
export const THAI_SUGGESTED = '三十年，可续约一次，每次不超过三十年'
export const AI_CLAUSE = '提交泰国仲裁院仲裁'
export const AI_COMMENT = '建议补充仲裁地与语言；依据同批跨境合同惯例，需客户确认。'
