/**
 * 演示数据（随包上线，但**只允许 features/demo 内部引用**）。
 *
 * 每一个公司名、人名、金额都是虚构的；真实页面一个字段都不读。
 * 时间写成常量，跨天可复现。
 */

import type { WorkbenchDeal } from '@/features/workbench'
import type { ServiceItem } from '@/features/workbench'

import type { ActivityFixture, ClientRevision, RevisionFixture } from './types'

export const CLIENT_NAME = '某精密制造（苏州）有限公司'
export const CONTRACT_NAME = '泰国工厂保安服务合同（中英双语）.docx'

/** 顾问项目：非诉详情页的真实数据结构（复用 DetailHeader/AdvisorWorkbench 的入参） */
export const DEMO_DEAL: WorkbenchDeal = {
  id: 9001,
  lit: false,
  caseType: 'advisor',
  client: `${CLIENT_NAME} · 常年法律顾问（泰国工厂）`,
  ctype: '顾问',
  no: 'HT-2026-011',
  amount: 'THB 480,000 / 月',
  amountNum: 480000,
  fee: '固定收费',
  from: '2026-01-08',
  to: '2027-01-31',
  daysLeft: 320,
  status: 'active',
  statusLabel: '在办',
  specified: '',
  isFiled: false,
  filingNo: '',
  oaUrl: '',
  oaGuid: '',
  customTerms: '',
  parties: { client: CLIENT_NAME, other: '曼谷某保安服务有限公司' },
  partiesAll: [
    { name: CLIENT_NAME, role: '委托人', idno: '', legalRep: '', phone: '', address: '泰国罗勇府', ours: true },
    { name: '曼谷某保安服务有限公司', role: '相对方', idno: '', legalRep: '', phone: '', address: '泰国曼谷', ours: false },
  ],
  team: [
    { name: '张律师', primary: true, phone: '', license: '144****', firm: '某某律师事务所' },
    { name: '王律师', primary: false, phone: '', license: '144****', firm: '某某律师事务所' },
  ],
  primaryPhone: '',
  caseCount: 0,
  work: [],
  riskRate: null,
  stages: [],
  primary: '张律师',
  lawFirm: '某某律师事务所',
  totalReceived: null,
  totalInvoiced: null,
  unpaid: null,
  payments: [],
  payRecords: [],
  supps: [],
}

/** 客户法务在上传时写的项目背景 */
export const CLIENT_NOTE =
  '我们泰国工厂要换保安服务商，这是对方发来的中英双语合同。请重点看：外籍保安能不能用、要不要办许可、争议解决能不能在曼谷仲裁。麻烦今天出一版修订。'

/** 顾问工作台/服务事项流用的真实 ServiceItem 结构 */
export const DEMO_SERVICE_ITEMS: ServiceItem[] = [
  { date: '2026-01-08', kind: '来稿', title: '客户上传：保安服务合同（中英双语）', detail: '客户法务 · 待审查', status: 'doing' },
  { date: '2026-01-08', kind: '审查', title: 'AI 初审 + 律师复审', detail: '3 处修订建议', status: 'doing' },
  { date: '2026-01-09', kind: '交付', title: '律师定稿：修订稿已可查看', detail: '原链接 / 项目内查看', status: 'todo' },
  { date: '2026-01-12', kind: '咨询', title: '月度例会：泰国用工合规', detail: '', status: 'todo' },
]

/** AI 自动审查产出的 3 条建议（演示结果；真调 MCP 的是「法源核验」那一幕） */
export const AI_FINDINGS: RevisionFixture[] = [
  {
    id: 'r1',
    title: '外籍保安与经营许可缺失',
    original: '乙方应保证其保安人员具备相应资质。',
    suggested: '乙方应保证其保安人员持有泰国保安服务许可证；聘用外籍保安须符合《外商经营法》第八条。',
    reason: 'Foreign Business Act B.E. 2542 §8：保安服务属受限业务，须取得外商经营许可证。',
    author: 'ai',
    severity: 'high',
    status: 'pending',
  },
  {
    id: 'r2',
    title: '仲裁机构缩写写错：Thai Arbitration Institute 应为 TAI',
    original: '因本合同引起的争议，提交泰国仲裁院仲裁。',
    suggested: '凡因本合同引起或就本合同产生的任何争议，均应提交泰国仲裁院（Thai Arbitration Institute, TAI）按其现行有效的仲裁规则在曼谷仲裁；仲裁庭由一名仲裁员组成，仲裁语言为英语。仲裁裁决是终局的，对双方均有约束力。',
    reason: '中文「泰国仲裁院」= TAI（Thai Arbitration Institute, Office of the Judiciary）；英文却把 Thai Arbitration Institute 的缩写写成 THAC——THAC 是另一家机构 Thailand Arbitration Center（泰国仲裁中心）。机构指向不一致，可能引发仲裁协议效力/管辖争议；同时补仲裁地、语言、人数、终局性。',
    author: 'ai',
    severity: 'high',
    status: 'pending',
  },
  {
    id: 'r3',
    title: '赔偿责任限额偏高',
    original: '责任限额为年度服务费的 100%。',
    suggested: '责任限额为年度服务费的 50%。',
    reason: '保安服务合同的行业惯例为 50%–100%；建议先压到 50%，留谈判空间。',
    author: 'ai',
    severity: 'low',
    status: 'pending',
  },
]

/** 律师最终落笔的那一条（与 docx 第 4 条逐字一致，插件按原文定位） */
export const LAWYER_ORIG = '乙方应保证其保安人员具备相应资质。'
export const LAWYER_SUGGESTED =
  '乙方应保证其保安人员持有泰国保安服务许可证；聘用外籍保安须符合《外商经营法》第八条。'

/** 律师回给客户的话 */
export const LAWYER_MESSAGE =
  '张律师：已完成修订并定稿：第 4 条按《外商经营法》第 8 条补充许可要求，第 7 条把机构缩写改为 TAI 并补齐仲裁地/语言/仲裁员人数，第 5 条责任限额改为 50%。'

/** 客户视角看到的「律师改了什么」（只读） */
export const CLIENT_REVISIONS: ClientRevision[] = [
  {
    id: 'c1',
    clause: '第 4 条 · 保安人员资质与许可',
    original: LAWYER_ORIG,
    suggested: LAWYER_SUGGESTED,
    note: '依据：Foreign Business Act B.E. 2542 §8',
  },
  {
    id: 'c2',
    clause: '第 7 条 · 争议解决',
    original: '因本合同引起的争议，提交泰国仲裁院仲裁。',
    suggested: '凡因本合同引起或就本合同产生的任何争议，均应提交泰国仲裁院（Thai Arbitration Institute, TAI）按其现行有效的仲裁规则在曼谷仲裁；仲裁庭由一名仲裁员组成，仲裁语言为英语。仲裁裁决是终局的，对双方均有约束力。',
    note: '采纳 AI 建议；机构统一为 TAI（THAC 是另一家机构），补仲裁地/语言/人数/终局性',
  },
  {
    id: 'c3',
    clause: '第 5 条 · 责任与赔偿',
    original: '责任限额为年度服务费的 100%。',
    suggested: '责任限额为年度服务费的 50%。',
    note: '行业惯例；为客户保留谈判空间',
  },
]

export const ACTIVITY: ActivityFixture[] = [
  { id: 'a1', actor: 'client', at: '09:12', text: '客户法务上传保安服务合同并留言' },
  { id: 'a2', actor: 'ai', at: '09:13', text: 'AI 初审完成：3 条修订建议' },
  { id: 'a3', actor: 'zhang', at: '09:26', text: '律师复审：改第 4 条、第 7 条（TAI/仲裁地/语言）' },
  { id: 'a4', actor: 'zhang', at: '09:31', text: '律师保存定稿（V2）' },
  { id: 'a5', actor: 'client', at: '09:40', text: '客户打开原链接查看定稿' },
]
