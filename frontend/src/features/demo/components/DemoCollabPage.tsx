/**
 * 中泰全流程演示 · 主页面。
 *
 * 它把三件事拼在一起：
 *   1. 舞台（项目页 / 合同卡 / 修订栏 / 助手）—— 组件是真的，数据是演示 fixture；
 *   2. 真链路（OnlyOffice demo 会话、画中画第二个用户、法条核验、保存、证据）；
 *   3. 两种模式：**播放**（引擎自己点）与**引导**（引擎只高亮，用户自己点）。
 *
 * 任何一个真实接口失败都不静默：要么显式降级（离线样例），要么在 HUD 上报错暂停。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { OfficeView, type OfficeEditorHandle, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'
import { demoPath } from '@/app/paths'

import '../demo.css'
import { createDemoSession, fetchDemoEvidence, verifyForeignLaw } from '../api'
import { AI_CLAUSE, AI_COMMENT, INITIAL_REVISIONS, PROJECT } from '../fixtures'
import { useDemoPlayer, type DemoMode } from '../engine/use-demo-player'
import type { CursorsApi } from '../engine/cursors'
import type { ActorId, ActivityFixture, EvidenceItem, RevisionFixture, StageActions } from '../types'
import { DEMO_TARGETS } from '../types'
import { CN_TH_SCENARIO } from '../scenarios/cn-th'
import { AssistantPanel, type AssistantMessage } from '../stage/components/AssistantPanel'
import { ContractCard } from '../stage/components/ContractCard'
import { FolderCard } from '../stage/components/FolderCard'
import { ProjectHeader } from '../stage/components/ProjectHeader'
import { RevisionRail } from '../stage/components/RevisionRail'
import { StageStepper } from '../stage/components/StageStepper'
import { VerifyCard, type VerifyCardState } from '../stage/components/VerifyCard'
import { ActivityPanel } from '../stage/components/ActivityPanel'
import { ContractPreview } from '../stage/components/ContractPreview'
import { EvidencePanel } from '../stage/components/EvidencePanel'
import { Panel } from '../stage/components/Panel'
import { nowHm, stageStepsFor } from '../domain'
import { StartOverlay } from '../stage/components/StartOverlay'
import { DemoCursors } from './DemoCursors'
import { DemoHud } from './DemoHud'
import { DemoNarration } from './DemoNarration'
import { DemoWatermark } from './DemoWatermark'
import { GuideOverlay } from './GuideOverlay'
import { PeerWindow, type PeerApi } from './PeerWindow'

/** 演示合同与离线兜底原文（中英双语保安服务合同） */
const FILE_NAME = '泰国工厂保安服务合同（中英双语）.docx'
const FBA_CLAIM = '外国公司经营保安服务须取得外商经营许可证'
const OFFLINE_ARTICLE = {
  law: '外商经营法（Foreign Business Act B.E. 2542）',
  article: '第 8 条 / Section 8',
  text: '外国人经营保安服务等受限业务，须取得外商经营许可证（Foreign Business License）。',
  sourceUrl: '',
}

export function DemoCollabPage() {
  const navigate = useNavigate()
  const [mode, setMode] = useState<DemoMode>('auto')
  const [opened, setOpened] = useState(false)
  const [docClosed, setDocClosed] = useState(false)
  const [fallback, setFallback] = useState(false)
  const [sid, setSid] = useState('')
  const [fileUrl, setFileUrl] = useState('')
  const [fileName, setFileName] = useState(FILE_NAME)
  const [editorState, setEditorState] = useState('')
  const [peerOpen, setPeerOpen] = useState(false)
  /** 泰方正在改第 4 条：DS 协同光标不一定在宿主画布可见，用一条状态条兜住 */
  const [peerBusy, setPeerBusy] = useState(false)
  const [verify, setVerify] = useState<VerifyCardState>({ status: 'idle' })
  const [revisions, setRevisions] = useState<RevisionFixture[]>(INITIAL_REVISIONS)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [messages, setMessages] = useState<AssistantMessage[]>([])
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [saving, setSaving] = useState(false)
  const [version, setVersion] = useState(1)
  const [evidence, setEvidence] = useState<EvidenceItem[] | null>(null)
  const [narration, setNarration] = useState<{ text: string; actor?: ActorId }>({ text: '' })
  const [activity, setActivity] = useState<ActivityFixture[]>([])
  const peerOpened = useRef(false)

  const cursors = useRef<CursorsApi | null>(null)
  const peer = useRef<PeerApi | null>(null)
  const host = useRef<OfficeEditorHandle | null>(null)
  const readyRef = useRef(false)
  const readyResolve = useRef<(() => void) | null>(null)
  const sidRef = useRef('')
  const bootRef = useRef<Promise<void> | null>(null)
  /** 泰方画中画的插件是否握手完成（宿主只等编辑器 ready 会丢落笔指令） */
  const peerReady = useRef(false)
  /** 本端插件是否握手完成（AI 批注同样不能盲发） */
  const hostPluginReady = useRef(false)

  const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms))

  /** 协作动态按真实动作追加（不是一份静态列表），收尾时才对得上证据面板 */
  const pushActivity = useCallback((actor: ActorId, text: string) => {
    setActivity((list) => [...list, { id: `${Date.now()}-${list.length}`, actor, at: nowHm(), text }])
  }, [])

  /**
   * 打开演示合同：只建一次会话，但**可以被重复 await**。
   * 剧本里「点击文件夹」和紧随其后的 `do openContract` 会各调一次。
   */
  const openContract = useCallback(() => {
    if (!bootRef.current) {
      bootRef.current = (async () => {
        try {
          const s = await createDemoSession()
          sidRef.current = s.sid
          setSid(s.sid)
          setFileUrl(s.file_url)
          setFileName(s.file_name || FILE_NAME)
          setOpened(true)
          pushActivity('zhang', '打开合同，开启修订模式')
        } catch {
          setFallback(true)
          setOpened(true)
          pushActivity('zhang', 'OnlyOffice 不可用，已切离线纸面')
          return
        }
        await new Promise<void>((resolve) => {
          if (readyRef.current) return resolve()
          readyResolve.current = resolve
          window.setTimeout(resolve, 60_000)
        })
      })()
    }
    return bootRef.current
  }, [pushActivity])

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
      openContract,
      invitePeer: async () => {
        if (peerOpened.current) return
        await openContract()
        if (!sidRef.current) {
          setNarration({ text: '离线模式：没有演示会话，画中画不可用。', actor: 'zhang' })
          return
        }
        peerOpened.current = true
        setPeerOpen(true)
        pushActivity('somchai', '加入协作 · 曼谷')
      },
      thaiRevision: async () => {
        for (let i = 0; i < 50 && !peerReady.current; i += 1) await sleep(300)
        if (!peerReady.current) {
          setNarration({ text: '泰方连接超时：画中画未就绪，这一步先跳过。', actor: 'zhang' })
          return
        }
        setPeerBusy(true)
        peer.current?.send('thai-revision')
        pushActivity('somchai', '修改第 4 条：外籍保安与经营许可')
        await sleep(2600)
        setPeerBusy(false)
      },
      verify: () => invoke({ law_name: '外商经营法', section_number: '8', claim: FBA_CLAIM }),
      aiReply: async () => {
        const text = input.trim() || '按《外商经营法》第 8 条改第 4 条，并给第 7 条补仲裁地和语言'
        setMessages((m) => [...m, { id: `u-${Date.now()}`, role: 'user', text }])
        setInput('')
        setStreaming(true)
        await sleep(700)
        const reply =
          '已按《外商经营法》第 8 条核对：第 4 条应补「保安服务许可证 + 外籍保安须符合 FBA」；' +
          '第 7 条建议补「仲裁地为曼谷、语言为英语」。我没有直接改你的稿子，先在文档里留了一条批注，采纳与否由你决定。'
        setMessages((m) => [...m, { id: `a-${Date.now()}`, role: 'assistant', text: reply }])
        setStreaming(false)
        pushActivity('ai', '给出第 4/7 条修订与批注建议')
        for (let i = 0; i < 20 && !hostPluginReady.current; i += 1) await sleep(250)
        if (!hostPluginReady.current) {
          setEditorState('插件未就绪：AI 批注未写入文档')
          return
        }
        host.current?.sendToPlugin('add-comments', undefined, {
          comments: [{ orig: AI_CLAUSE, text: AI_COMMENT }],
        })
      },
      acceptRevision: () => {
        setRevisions((rs) => rs.map((r) => (r.id === 'somchai' ? { ...r, status: 'accepted' } : r)))
        setVersion(2)
        pushActivity('chen', '接受第 4 条修订 · 定稿')
      },
      rejectRevision: () => {
        setRevisions((rs) => rs.map((r) => (r.id === 'ai' ? { ...r, status: 'rejected' } : r)))
        pushActivity('wang', '驳回 AI 建议：客户要 3+27 结构')
      },
      save: async () => {
        setSaving(true)
        host.current?.requestSave()
        // F1：程序化 forcesave 在 DS 9.4 上可能不回 status=6；关闭最后一个客户端
        // 一定会触发 status=2 落盘（已真机验证），所以演示以「关闭定稿」兜底。
        setPeerOpen(false)
        await sleep(900)
        setDocClosed(true)
        await sleep(4200)
        setSaving(false)
        setVersion(2)
        pushActivity('zhang', '保存定稿 · V2')
      },
      showEvidence: async () => {
        for (let i = 0; i < 3; i += 1) {
          const items = await fetchDemoEvidence(sidRef.current)
          if (items.length) {
            setEvidence(items)
            return
          }
          await sleep(1600)
        }
        setEvidence([])
      },
    }),
    [input, invoke, openContract, pushActivity],
  )

  const onSay = useCallback((text: string, actor?: string) => {
    setNarration({ text, actor: actor as ActorId | undefined })
  }, [])

  const player = useDemoPlayer({ scenario: CN_TH_SCENARIO, actions, cursors, onSay, mode })
  const beat = CN_TH_SCENARIO.beats[Math.min(player.state.beatIndex, CN_TH_SCENARIO.beats.length - 1)] ?? CN_TH_SCENARIO.beats[0]!

  // 章节切换时清掉上一条字幕，避免「上一幕的话」挂在新一幕上
  useEffect(() => {
    if (player.state.status === 'idle') setNarration({ text: '' })
  }, [player.state.status])

  // 空格暂停 / Esc 退出：演示是「可停止的」，不是一段无法打断的动画（WCAG 2.2.2）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)
      if (e.key === 'Escape') {
        // 退出演示回片单；**不要**只 stop——页面状态（已打开的合同/画中画）还在，
        // 原地再 start 会因为 folder-row 目标已消失而中断。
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

  const begin = (next: DemoMode) => {
    setMode(next)
    player.start(next)
  }

  return (
    <div className="min-h-screen bg-background pb-28">
      <DemoWatermark />
      <div className="mx-auto max-w-[1500px] px-5 py-4">
        <div className="mb-3 flex items-center gap-2 text-[11.5px] text-muted-foreground">
          <Link to={demoPath()} className="hover:text-foreground">
            演示空间
          </Link>
          <span>/</span>
          <span>中泰跨境顾问 · 全流程</span>
          {editorState && <span className="ml-auto text-status-blue">{editorState}</span>}
        </div>

        <ProjectHeader
          projectName={PROJECT.projectName}
          client={PROJECT.client}
          term={PROJECT.term}
          members={peerOpen ? ['zhang', 'wang', 'chen', 'somchai'] : ['zhang', 'wang', 'chen']}
          peerOpen={peerOpen}
          onInvitePeer={() => void actions.invitePeer()}
        />

        <div className="mt-4 grid items-start gap-4 lg:grid-cols-[160px_minmax(0,1fr)_360px]">
          <Panel className="px-3 py-3">
            <StageStepper steps={stageStepsFor(PROJECT, player.state.beatIndex)} />
            <div className="mt-3 border-t border-border-light pt-2 text-[10.5px] leading-[1.6] text-muted-foreground">
              服务事项：{PROJECT.serviceItems.filter((i) => !i.done).length} 项待交付
              <br />
              合同收费：{PROJECT.fee}
            </div>
          </Panel>

          <div className="min-w-0 space-y-4">
            {!opened && <FolderCard files={PROJECT.fileRows} onOpen={() => void openContract()} />}
            {opened && (
              <ContractCard fileName={fileName} status={docClosed ? '已定稿 · V2' : '修订中'} saving={saving} onSave={() => {
                  // 播放/引导中由剧本的 do save 负责，避免按钮和剧本各存一次
                  if (player.state.status !== 'playing') void actions.save()
                }}>
                {fallback || docClosed ? (
                  <ContractPreview />
                ) : (
                  <div data-demo="doc-editor" className="relative h-[62vh] min-h-[420px]">
                    {peerBusy && (
                      <div className="pointer-events-none absolute right-3 top-3 z-[2] flex items-center gap-1.5 rounded-[999px] border border-status-blue/40 bg-card px-2.5 py-1 text-[11px] font-semibold text-status-blue shadow-sm">
                        <span className="size-1.5 animate-pulse rounded-full bg-status-blue" />
                        Somchai 正在修改第 4 条
                      </div>
                    )}
                    <OfficeView
                      fileUrl={fileUrl}
                      fileName={fileName}
                      mode="edit"
                      demoActor="zhang"
                      onEditorReady={(h) => {
                        host.current = h
                        readyRef.current = !!h
                        if (h) readyResolve.current?.()
                      }}
                      onPluginMessage={onPluginMessage}
                    />
                  </div>
                )}
              </ContractCard>
            )}

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-demo={DEMO_TARGETS.verifyBtn}
                onClick={() => {
                  // 播放中由剧本的 do verify 负责；暂停/手动看的时候按钮要能点
                  if (player.state.status !== 'playing') void actions.verify()
                }}
                className="inline-flex h-8 items-center gap-1.5 rounded-[8px] border border-border bg-card px-3 text-[12px] font-semibold text-secondary-foreground transition-colors hover:bg-secondary"
              >
                核验《外商经营法》第 8 条
              </button>
              <span className="text-[10.5px] text-muted-foreground">MCP · asean_law_verify</span>
            </div>
            <VerifyCard state={verify} />

            {version >= 2 && (
              <div data-demo={DEMO_TARGETS.versionCard} className="rounded-[12px] border border-status-green/30 bg-status-green-bg px-3.5 py-2.5 text-[12px] text-status-green">
                版本链：V1 客户来稿 → <b>V2 律师编辑版</b>（{docClosed ? '已定稿' : '待保存'}）
              </div>
            )}
            {evidence && <EvidencePanel items={evidence} />}
          </div>

          <div className="min-w-0 space-y-4">
            <div className="h-[420px]">
              <RevisionRail
                revisions={revisions}
                busyId={busyId}
                onDecide={(id, action) => {
                  setBusyId(id)
                  setRevisions((rs) => rs.map((r) => (r.id === id ? { ...r, status: action === 'accept' ? 'accepted' : 'rejected' } : r)))
                  if (action === 'accept') setVersion(2)
                  window.setTimeout(() => setBusyId(null), 400)
                }}
                onLocate={() => undefined}
              />
            </div>
            <AssistantPanel
              messages={messages}
              value={input}
              onChange={setInput}
              onSend={() => void actions.aiReply()}
              streaming={streaming}
            />
            <ActivityPanel items={activity} />
          </div>
        </div>
      </div>

      <PeerWindow
        ref={peer}
        sid={sid}
        open={peerOpen}
        onClose={() => setPeerOpen(false)}
        onReady={() => {
          peerReady.current = true
        }}
        onError={() => {
          peerReady.current = false
        }}
      />
      <DemoNarration text={narration.text} actor={narration.actor} />
      <GuideOverlay guide={player.guide} onSkip={player.guideSkip} onFill={player.guideFillNow} />
      <DemoCursors ref={cursors} actors={['zhang', 'wang', 'chen']} />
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
        onSkip={player.skipBeat}
        onExit={() => {
          void navigate(demoPath())
        }}
        onRestart={() => window.location.reload()}
      />

      {player.state.status === 'idle' && <StartOverlay onStart={begin} />}

    </div>
  )
}
