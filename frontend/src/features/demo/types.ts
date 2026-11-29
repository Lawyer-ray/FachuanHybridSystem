/**
 * 中泰全流程演示的**唯一类型契约**（页面 / 引擎 / 剧本 / 测试都引这里）。
 *
 * 新叙事：客户法务上传 → 留言 → AI 自动审查 → 律师复审 → 客户看到修订。
 * 演示数据随包上线，但只允许 features/demo 内部引用；真实页面一个字段都不读。
 */

export type ActorId = 'zhang' | 'wang' | 'chen' | 'somchai' | 'ai' | 'client'

export interface DemoActor {
  id: ActorId
  name: string
  role: string
  /** 头像与光标的颜色（沿用设计系统的语义色） */
  color: string
}

export const DEMO_ACTORS: Record<ActorId, DemoActor> = {
  zhang: { id: 'zhang', name: '张律师', role: '主办律师', color: '#18181b' },
  wang: { id: 'wang', name: '王律师', role: '协办律师', color: '#2563eb' },
  chen: { id: 'chen', name: '陈律师', role: '合伙人', color: '#7c3aed' },
  somchai: { id: 'somchai', name: 'Somchai', role: '泰国顾问', color: '#0d9488' },
  ai: { id: 'ai', name: '法穿AI', role: '审查助手', color: '#71717a' },
  client: { id: 'client', name: '客户法务', role: '客户法务', color: '#b45309' },
}

/** 演示的两个视角：客户法务的收取页 / 我方律师的项目与复审 */
export type DemoRole = 'client' | 'lawyer'

/** 引擎的步骤词汇：语义目标 + 真事件，不接受 CSS 选择器 */
export type Step =
  | { do: 'move'; to: string; actor?: ActorId; ms?: number }
  | { do: 'click'; to?: string; actor?: ActorId }
  | { do: 'type'; to: string; text: string; actor?: ActorId; cps?: number }
  | { do: 'wait'; ms: number }
  | { do: 'say'; text: string; actor?: ActorId }
  | { do: 'do'; action: DemoActionName }

export type DemoActionName =
  | 'openProject'
  | 'clientAttach'
  | 'clientSubmit'
  | 'startReview'
  | 'acceptFinding'
  | 'lawyerEdit'
  | 'verify'
  | 'sendToClient'
  | 'clientConfirm'
  | 'finalize'
  | 'showEvidence'

export interface Beat {
  id: string
  title: string
  steps: Step[]
}

export interface Scenario {
  id: string
  title: string
  beats: Beat[]
}

export interface RevisionFixture {
  id: string
  title: string
  original: string
  suggested: string
  reason: string
  author: ActorId
  severity: 'high' | 'medium' | 'low'
  status: 'pending' | 'accepted' | 'rejected'
}

export interface ActivityFixture {
  id: string
  actor: ActorId
  at: string
  text: string
}

export interface EvidenceItem {
  author: string
  kind: 'ins' | 'del' | 'comment'
  text: string
  at?: string
}

/** 客户视角的「律师改了什么」：只读，不带决策按钮 */
export interface ClientRevision {
  id: string
  clause: string
  original: string
  suggested: string
  note: string
}

/** 舞台对引擎暴露的动作（全部可 async；引擎 await 完再走下一步） */
type MaybeAsync = () => void | Promise<void>

export interface StageActions {
  openProject: MaybeAsync
  clientAttach: MaybeAsync
  clientSubmit: MaybeAsync
  startReview: MaybeAsync
  acceptFinding: MaybeAsync
  lawyerEdit: MaybeAsync
  verify: MaybeAsync
  sendToClient: MaybeAsync
  clientConfirm: MaybeAsync
  finalize: MaybeAsync
  showEvidence: MaybeAsync
}

/** data-demo 目标的固定 id：剧本与 DOM 共用同一份常量，改名必须两边一起改 */
export const DEMO_TARGETS = {
  roleClient: 'role-client',
  roleLawyer: 'role-lawyer',

  clientUpload: 'client-upload-area',
  clientFile: 'client-file',
  clientRemark: 'client-remark',
  clientSubmit: 'client-submit',
  clientStatus: 'client-status',
  clientReview: 'client-review',
  clientRevisions: 'client-revisions',
  clientReply: 'client-reply',
  clientConfirm: 'client-confirm',
  clientProject: 'client-project',

  projectHeader: 'project-header',
  materialCard: 'material-card',
  startReview: 'start-review',
  advisor: 'advisor-workbench',
  serviceStream: 'service-stream',

  reviewRail: 'review-rail',
  contractCard: 'contract-card',
  saveBtn: 'save-btn',
  reviewProgress: 'review-ai-progress',
  reviewDoc: 'review-doc',
  revision1: 'review-item-1',
  revision2: 'review-item-2',
  revision3: 'review-item-3',
  lawyerEdit: 'lawyer-edit',
  verifyBtn: 'verify-btn',
  verifyCard: 'verify-card',
  assistantInput: 'assistant-input',
  assistantSend: 'assistant-send',
  sendClient: 'send-client',

  versionCard: 'version-card',
  evidencePanel: 'evidence-panel',
} as const
