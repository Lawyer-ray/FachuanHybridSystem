/**
 * 中泰演示 · 主页面（新叙事）：客户法务上传 → 留言 → AI 初审 → 律师复审 → 客户看到修订 → 确认 → 定稿。
 *
 * 两个视角共用同一份状态：
 *   · 客户法务 —— 真实客户上传页的版式（ClientPortal）
 *   · 我方律师 —— 真实非诉详情页的组件（ProjectView）+ 真实复审台三栏（ReviewView）
 *
 * 引擎只负责「移光标 / 点击 / 输入 / 字幕」，两种模式（播放 / 引导）共用剧本。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'

import { demoPath } from '@/app/paths'
import type { OfficeEditorHandle, PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'

import { createDemoSession, fetchDemoEvidence, verifyForeignLaw } from '../api'
import { AI_FINDINGS, CONTRACT_NAME } from '../fixtures'
import { useDemoPlayer, type DemoMode } from '../engine/use-demo-player'
import type { CursorsApi } from '../engine/cursors'
import type { ActivityFixture, ActorId, DemoRole, EvidenceItem, RevisionFixture, StageActions } from '../types'
import { DEMO_TARGETS as T } from '../types'
import { CN_TH_SCENARIO } from '../scenarios/cn-th'
import type { AssistantMessage } from '../stage/components/AssistantPanel'
import type { VerifyCardState } from '../stage/components/VerifyCard'
import { ClientPortal } from '../stage/ClientPortal'
import { ProjectView, type AiState } from '../stage/ProjectView'
import { ReviewView } from '../stage/ReviewView'
import { StartOverlay } from '../stage/components/StartOverlay'
import { DemoCursors } from './DemoCursors'
import { DemoHud } from './DemoHud'
import { DemoNarration } from './DemoNarration'
import { DemoWatermark } from './DemoWatermark'
import { GuideOverlay } from './GuideOverlay'

const FBA_CLAIM = '外国公司经营保安服务须取得外商经营许可证'
const OFFLINE_ARTICLE = {
  law: '外商经营法（Foreign Business Act B.E. 2542）',
  article: '第 8 条 / Section 8',
  text: '外国人经营保安服务等受限业务，须取得外商经营许可证（Foreign Business License）。',
  sourceUrl: '',
}

function nowHm(): string {
  const d = new Date()
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export function DemoCollabPage() {
  const navigate = useNavigate()
  const [mode, setMode] = useState<DemoMode>('auto')
  const [role, setRole] = useState<DemoRole>('client')
  const [view, setView] = useState<'project' | 'review'>('project')

  // 客户侧
  const [attached, setAttached] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const [note, setNote] = useState('')
  const [clientProject, setClientProject] = useState(false)

  // 律师侧 / 文档
  const [aiState, setAiState] = useState<AiState>('waiting')
  const [revisions, setRevisions] = useState<RevisionFixture[]>(AI_FINDINGS)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [lawyerEdited, setLawyerEdited] = useState(false)
  const [verify, setVerify] = useState<VerifyCardState>({ status: 'idle' })
  const [evidence, setEvidence] = useState<EvidenceItem[] | null>(null)
  const [version, setVersion] = useState(1)
  const [docClosed, setDocClosed] = useState(false)
  const [fallback, setFallback] = useState(false)
  const [fileUrl, setFileUrl] = useState('')
  const [fileName, setFileName] = useState(CONTRACT_NAME)
  const [editorState, setEditorState] = useState('')

  // 助手 / 字幕 / 动态
  const [messages, setMessages] = useState<AssistantMessage[]>([])
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [narration, setNarration] = useState<{ text: string; actor?: ActorId }>({ text: '' })
  const [activity, setActivity] = useState<ActivityFixture[]>([])

  const cursors = useRef<CursorsApi | null>(null)
  const host = useRef<OfficeEditorHandle | null>(null)
  const hostPluginReady = useRef(false)
  const readyResolve = useRef<(() => void) | null>(null)
  const readyWait = useRef<{ timer: number | null; reject: ((e: Error) => void) | null }>({ timer: null, reject: null })
  const readyRef = useRef(false)
  const sidRef = useRef('')
  const aiStateRef = useRef<AiState>('waiting')
  const fallbackRef = useRef(false)

  const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms))
  const setAi = useCallback((s: AiState) => {
    aiStateRef.current = s
    setAiState(s)
  }, [])
  const pushActivity = useCallback((actor: ActorId, text: string) => {
    setActivity((list) => [...list, { id: `${Date.now()}-${list.length}`, actor, at: nowHm(), text }])
  }, [])

  /** 建演示会话（只建一次）；失败则切离线纸面，视图仍然可走 */
  const ensureSession = useCallback(async () => {
    if (sidRef.current || fallbackRef.current) return
    try {
      const s = await createDemoSession()
      sidRef.current = s.sid
      setFileUrl(s.file_url)
      setFileName(s.file_name || CONTRACT_NAME)
    } catch {
      fallbackRef.current = true
      setFallback(true)
    }
  }, [])

  /** 等 OnlyOffice 画布就绪；离线纸面直接返回，不能干等 60 秒 */
  const waitEditorReady = useCallback(() => {
    if (readyRef.current || fallbackRef.current) return Promise.resolve()
    return new Promise<void>((resolve, reject) => {
      readyResolve.current = resolve
      readyWait.current.reject = reject
      readyWait.current.timer = window.setTimeout(() => resolve(), 60_000)
    })
  }, [])

  // 卸载时清理 60s 就绪定时器并让挂起的等待以错结束（免得卸载后继续 setState）
  useEffect(() => () => {
    window.clearTimeout(readyWait.current.timer ?? undefined)
    readyWait.current.reject?.(new Error('演示已退出'))
    readyResolve.current = readyWait.current.reject = null
  }, [])

  const invoke = useCallback(async (body: { law_name: string; section_number: string; claim?: string }) => {
    setVerify({ status: 'loading' })
    const started = performance.now()
    const res = await verifyForeignLaw(body)
    const elapsedMs = performance.now() - started
    if (!res || !res.ok) {
      setVerify({ status: 'offline', article: { ...OFFLINE_ARTICLE, elapsedMs } })
      return
    }
    setVerify({
      status: 'verified',
      article: {
        law: res.law_title || OFFLINE_ARTICLE.law,
        article: `第 ${res.section_number || body.section_number} 条 / Section ${res.section_number || body.section_number}`,
        text: res.section_text || '（法源未返回原文）',
        sourceUrl: res.source_url || '',
        verdict: res.verdict,
        trace: res.trace,
        elapsedMs,
      },
    })
  }, [])

  const actions: StageActions = useMemo(
    () => ({
      openProject: () => {
        setRole('lawyer')
        setView('project')
      },
      clientAttach: () => setAttached(true),
      clientSubmit: async () => {
        setSubmitted(true)
        pushActivity('client', '上传保安服务合同并留言')
        setAi('running')
        await sleep(2200)
        setAi('done')
        pushActivity('ai', 'AI 初审完成：3 条修订建议')
      },
      startReview: async () => {
        await ensureSession()
        setRole('lawyer')
        setView('review')
        setAi('running')
        await waitEditorReady()
        if (aiStateRef.current !== 'done') {
          await sleep(1800)
          setAi('done')
        }
        setMessages([
          {
            id: 'm1',
            role: 'assistant',
            text: '已初审：3 条建议（外籍保安/经营许可、仲裁机构缩写/仲裁地/语言、责任限额）。第 1、7 条是高危，建议先看 FBA 第 8 条原文再决定。',
          },
        ])
        pushActivity('ai', 'AI 初审完成：3 条修订建议')
      },
      acceptFinding: () => {
        setRevisions((rs) => rs.map((r) => (r.id === 'r1' ? { ...r, status: 'accepted' } : r)))
        pushActivity('zhang', '接受第 1 条：外籍保安与经营许可')
      },
      lawyerEdit: async () => {
        for (let i = 0; i < 20 && !hostPluginReady.current; i += 1) await sleep(250)
        if (hostPluginReady.current) {
          // 逐条落笔（逐条等 500ms：插件是串行命令队列，连发会抢同一个选区）。
          // 第 7 条中英文各一条：英文原文把 Thai Arbitration Institute 的缩写写成 THAC，
          // 这是另一家机构（Thailand Arbitration Center），必须一起改，否则文本仍指向不明。
          const patches = [
            { orig: '乙方应保证其保安人员具备相应资质。', sug: '乙方应保证其保安人员持有泰国保安服务许可证；聘用外籍保安须符合《外商经营法》第八条。' },
            {
              orig: '因本合同引起的争议，提交泰国仲裁院仲裁。',
              sug: '凡因本合同引起或就本合同产生的任何争议，均应提交泰国仲裁院（Thai Arbitration Institute, TAI）按其现行有效的仲裁规则在曼谷仲裁；仲裁庭由一名仲裁员组成，仲裁语言为英语。仲裁裁决是终局的，对双方均有约束力。',
            },
            {
              orig: 'Disputes arising out of this Agreement shall be submitted to the Thai Arbitration Institute (THAC).',
              sug: 'Any dispute arising out of or in connection with this Agreement shall be submitted to the Thai Arbitration Institute (TAI) for arbitration in accordance with its Arbitration Rules in force at the time of submission. The seat of arbitration shall be Bangkok, Thailand; the arbitration shall be conducted in English; the arbitral tribunal shall consist of a sole arbitrator. The award shall be final and binding on the parties.',
            },
            { orig: '责任限额为年度服务费的 100%。', sug: '责任限额为年度服务费的 50%。' },
          ]
          for (const patch of patches) {
            host.current?.sendToPlugin('apply-revision', undefined, patch)
            await sleep(500)
          }
        } else {
          setEditorState('插件未就绪：演示以侧栏修订呈现，未写入画布')
          return
        }
        setRevisions((rs) => rs.map((r) => (r.status === 'rejected' ? r : { ...r, status: 'accepted' })))
        setLawyerEdited(true)
        setMessages((m) => [
          ...m,
          { id: `m-${Date.now()}`, role: 'assistant', text: '已按 FBA §8 改写第 4 条；修订作者是你（张律师），客户看到的也是这一版。' },
        ])
        pushActivity('zhang', '修改第 4 条：外籍保安与经营许可')
        await sleep(900)
      },
      verify: () => invoke({ law_name: '外商经营法', section_number: '8', claim: FBA_CLAIM }),
      finalize: async () => {
        setRole('lawyer')
        setView('review')
        setDocClosed(true)
        await sleep(4500)
        setVersion(2)
        pushActivity('zhang', '保存定稿 · V2')
      },
      showEvidence: async () => {
        const sid = sidRef.current
        if (!sid) return setEvidence([])
        for (let i = 0; i < 3; i += 1) {
          try {
            const items = await fetchDemoEvidence(sid)
            if (items.length) return setEvidence(items)
          } catch { /* 接口失败按离线兜底走到最终空列表 */ }
          await sleep(1200)
        }
        setEvidence([])
      },
    }),
    [ensureSession, invoke, pushActivity, setAi, waitEditorReady],
  )

  const onSay = useCallback((text: string, actor?: string) => {
    setNarration({ text, actor: actor as ActorId | undefined })
  }, [])
  const player = useDemoPlayer({ scenario: CN_TH_SCENARIO, actions, cursors, onSay, mode })
  const beat = CN_TH_SCENARIO.beats[Math.min(player.state.beatIndex, CN_TH_SCENARIO.beats.length - 1)] ?? CN_TH_SCENARIO.beats[0]!

  useEffect(() => {
    if (player.state.status === 'idle') setNarration({ text: '' })
  }, [player.state.status])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'BUTTON' || t.isContentEditable)
      if (e.key === 'Escape') {
        void navigate(demoPath())
        return
      }
      if (e.key === ' ' && !typing) {
        e.preventDefault()
        player.toggle()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [player, navigate])

  const onPluginMessage = useCallback((m: PluginBridgeMessage) => {
    if (m.type === 'ready' || m.type === 'hello') hostPluginReady.current = true
    if (m.type === 'applied') setEditorState(m.result?.ok ? '修订已落笔' : `落笔失败：${m.result?.reason ?? ''}`)
    if (m.type === 'commented') setEditorState(m.result?.ok ? 'AI 批注已写入' : '批注失败')
  }, [])

  const onAssistantSend = () => {
    const text = input.trim()
    if (!text) return
    setMessages((m) => [...m, { id: `u-${Date.now()}`, role: 'user', text }])
    setInput('')
    setStreaming(true)
    window.setTimeout(() => {
      setMessages((m) => [...m, { id: `a-${Date.now()}`, role: 'assistant', text: '已记录你的要求；可直接用「按 FBA §8 改写第 4 条」落修订，或继续在画布上改。' }])
      setStreaming(false)
    }, 700)
  }

  const begin = (next: DemoMode) => {
    setMode(next)
    player.start(next)
  }

  const playing = player.state.status === 'playing'

  return (
    <div className="min-h-screen bg-background">
      <DemoWatermark />
      <RoleSwitch
        role={role}
        onRole={(r) => {
          setClientProject(false)
          setRole(r)
        }}
      />

      {role === 'client' ? (
        clientProject ? (
          <ProjectView
            note={note || '（客户尚未留言）'}
            aiState={aiState}
            findingsCount={AI_FINDINGS.length}
            activity={activity}
            readOnly
            onBack={() => setClientProject(false)}
            onStartReview={() => undefined}
          />
        ) : (
        <div className="fixed inset-0 z-[60] overflow-y-auto bg-background">
          <ClientPortal
            attached={attached}
            submitted={submitted}
            finalized={docClosed}
            note={note}
            onNote={setNote}
            onAttach={() => setAttached(true)}
            onSubmit={() => {
              if (!playing) void actions.clientSubmit()
            }}
            onOpenProject={() => setClientProject(true)}
          />
        </div>
        )
      ) : view === 'review' ? (
        <ReviewView
          aiState={aiState}
          revisions={revisions}
          busyId={busyId}
          onDecide={(id, action) => {
            setBusyId(id)
            setRevisions((rs) => rs.map((r) => (r.id === id ? { ...r, status: action === 'accept' ? 'accepted' : 'rejected' } : r)))
            window.setTimeout(() => setBusyId(null), 400)
          }}
          onLocate={() => undefined}
          fileUrl={fileUrl}
          fileName={fileName}
          fallback={fallback}
          docClosed={docClosed}
          onEditorReady={(h) => {
            host.current = h
            readyRef.current = !!h
            if (!h) return
            window.clearTimeout(readyWait.current.timer ?? undefined)
            readyWait.current.timer = null
            readyResolve.current?.()
          }}
          onPluginMessage={onPluginMessage}
          verify={verify}
          onVerify={() => {
            if (!playing) void actions.verify()
          }}
          onLawyerEdit={() => {
            if (!playing) void actions.lawyerEdit()
          }}
          lawyerEdited={lawyerEdited}
          onBack={() => setView('project')}
          onFinalize={() => {
            if (!playing) void actions.finalize()
          }}
          messages={messages}
          input={input}
          onInput={setInput}
          onSend={onAssistantSend}
          streaming={streaming}
          version={version}
          evidence={evidence}
        />
      ) : (
        <ProjectView
          note={note || '（客户尚未留言）'}
          aiState={aiState}
          findingsCount={AI_FINDINGS.length}
          activity={activity}
          onStartReview={() => {
            if (!playing) void actions.startReview()
          }}
        />
      )}

      {role === 'lawyer' && editorState && (
        <div className="fixed bottom-20 left-1/2 z-[85] -translate-x-1/2 rounded-ctl bg-foreground px-2 py-1 text-micro text-background">{editorState}</div>
      )}

      <DemoNarration text={narration.text} actor={narration.actor} />
      <GuideOverlay guide={player.guide} onSkip={player.guideSkip} onFill={player.guideFillNow} />
      <DemoCursors ref={cursors} actors={['zhang', 'client']} />
      <DemoHud
        status={player.state.status}
        mode={mode}
        beatTitle={beat.title}
        beatIndex={player.state.beatIndex}
        totalBeats={CN_TH_SCENARIO.beats.length}
        progress={player.state.progress}
        speed={player.state.speed}
        error={player.state.error}
        onToggle={player.toggle}
        onSpeed={player.setSpeed}
        onSkip={() => { player.skipBeat(); window.clearTimeout(readyWait.current.timer ?? undefined); readyResolve.current?.() }}
        onExit={() => {
          void navigate(demoPath())
        }}
        onRestart={() => window.location.reload()}
      />

      {player.state.status === 'idle' && <StartOverlay onStart={begin} />}
    </div>
  )
}

function RoleSwitch({ role, onRole }: { role: DemoRole; onRole: (r: DemoRole) => void }) {
  return (
    <div className="fixed bottom-4 left-4 z-[80] flex items-center gap-1 rounded-pill border border-border bg-card p-1 shadow-sm">
      <button
        type="button"
        data-demo={T.roleClient}
        onClick={() => onRole('client')}
        className={role === 'client' ? 'rounded-pill bg-foreground px-2.5 py-1 text-meta font-semibold text-background' : 'rounded-pill px-2.5 py-1 text-meta text-muted-foreground hover:text-foreground'}
      >
        客户法务
      </button>
      <button
        type="button"
        data-demo={T.roleLawyer}
        onClick={() => onRole('lawyer')}
        className={role === 'lawyer' ? 'rounded-pill bg-foreground px-2.5 py-1 text-meta font-semibold text-background' : 'rounded-pill px-2.5 py-1 text-meta text-muted-foreground hover:text-foreground'}
      >
        我方律师
      </button>
    </div>
  )
}
