/**
 * 中泰全流程演示的**唯一类型契约**（页面 / 引擎 / 剧本 / 测试都引这里）。
 *
 * 演示数据随包上线，但只允许 features/demo 内部引用；真实页面一个字段都不读。
 */

export type ActorId = 'zhang' | 'wang' | 'chen' | 'somchai' | 'ai'

export interface DemoActor {
  id: ActorId
  name: string
  role: string
  /** 头像与光标的颜色（沿用设计系统的语义色） */
  color: string
}

export const DEMO_ACTORS: Record<ActorId, DemoActor> = {
  zhang: { id: 'zhang', name: '张伟', role: '主办律师', color: '#18181b' },
  wang: { id: 'wang', name: '王敏', role: '协办律师', color: '#2563eb' },
  chen: { id: 'chen', name: '陈立', role: '合伙人', color: '#7c3aed' },
  somchai: { id: 'somchai', name: 'Somchai', role: '泰国顾问', color: '#0d9488' },
  ai: { id: 'ai', name: '法穿AI', role: '助手', color: '#71717a' },
}

/** 引擎的步骤词汇：语义目标 + 真事件，不接受 CSS 选择器 */
export type Step =
  | { do: 'move'; to: string; actor?: ActorId; ms?: number }
  | { do: 'click'; to?: string; actor?: ActorId }
  | { do: 'type'; to: string; text: string; actor?: ActorId; cps?: number }
  | { do: 'wait'; ms: number }
  | { do: 'say'; text: string; actor?: ActorId }
  | { do: 'do'; action: DemoActionName }

export type DemoActionName =
  | 'openContract'
  | 'invitePeer'
  | 'thaiRevision'
  | 'verify'
  | 'aiReply'
  | 'acceptRevision'
  | 'rejectRevision'
  | 'save'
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

/** 项目页 fixture（只用于演示） */
export interface ProjectFixture {
  client: string
  projectName: string
  contractName: string
  term: string
  fee: string
  stageSteps: { key: string; label: string; state: 'done' | 'current' | 'todo' }[]
  fileRows: { id: string; name: string; meta: string; kind: 'docx' | 'pdf' }[]
  serviceItems: { id: string; title: string; at: string; done: boolean }[]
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

/** 舞台对引擎暴露的动作（全部可 async；引擎 await 完再走下一步） */
export interface StageActions {
  openContract: () => Promise<void>
  invitePeer: () => void
  thaiRevision: () => Promise<void>
  verify: () => Promise<void>
  aiReply: () => Promise<void>
  acceptRevision: () => void
  rejectRevision: () => void
  save: () => Promise<void>
  showEvidence: () => Promise<void>
}

/** data-demo 目标的固定 id：剧本与 DOM 共用同一份常量，改名必须两边一起改 */
export const DEMO_TARGETS = {
  projectHeader: 'project-header',
  stepList: 'step-list',
  folderRow: 'folder-row-contract',
  contractCard: 'contract-card',
  invitePeer: 'invite-peer',
  peerWindow: 'peer-window',
  verifyBtn: 'verify-btn',
  verifyCard: 'verify-card',
  revisionRail: 'revision-rail',
  revisionSomchai: 'revision-item-somchai',
  revisionAi: 'revision-item-ai',
  rejectBtn: 'reject-btn',
  acceptBtn: 'accept-btn',
  assistantInput: 'assistant-input',
  assistantSend: 'assistant-send',
  saveBtn: 'save-btn',
  versionCard: 'version-card',
  evidencePanel: 'evidence-panel',
} as const
