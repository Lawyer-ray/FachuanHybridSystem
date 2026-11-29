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
import { Link } from 'react-router'

import { OfficeView, type OfficeEditorHandle, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'
import { demoPath } from '@/app/paths'
import { cn } from '@/lib/utils'

import '../demo.css'
import { createDemoSession, fetchDemoEvidence, verifyForeignLaw } from '../api'
import { ACTIVITY, AI_CLAUSE, AI_COMMENT, INITIAL_REVISIONS, PROJECT } from '../fixtures'
import { useDemoPlayer, type DemoMode } from '../engine/use-demo-player'
import type { CursorsApi } from '../engine/cursors'
import type { ActorId, EvidenceItem, ProjectFixture, RevisionFixture, StageActions } from '../types'
import { DEMO_TARGETS } from '../types'
import { CN_TH_SCENARIO } from '../scenarios/cn-th'
import { AssistantPanel, type AssistantMessage } from '../stage/components/AssistantPanel'
import { ContractCard } from '../stage/components/ContractCard'
import { FolderCard } from '../stage/components/FolderCard'
import { ProjectHeader } from '../stage/components/ProjectHeader'
import { RevisionRail } from '../stage/components/RevisionRail'
import { StageStepper } from '../stage/components/StageStepper'
import { VerifyCard, type VerifyCardState } from '../stage/components/VerifyCard'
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

function stageStepsFor(beat: number): ProjectFixture['stageSteps'] {
  const current = beat <= 1 ? 2 : beat <= 4 ? 3 : beat <= 8 ? 4 : 5
  return PROJECT.stageSteps.map((s, i) => ({
    ...s,
    state: i < current ? 'done' : i === current ? 'current' : 'todo',
  }))
}

export function DemoCollabPage() {
  const [mode, setMode] = useState<DemoMode>('auto')
  const [opened, setOpened] = useState(false)
  const [docClosed, setDocClosed] = useState(false)
  const [fallback, setFallback] = useState(false)
  const [sid, setSid] = useState('')
  const [fileUrl, setFileUrl] = useState('')
  const [fileName, setFileName] = useState(FILE_NAME)
  const [editorState, setEditorState] = useState('')
  const [peerOpen, setPeerOpen] = useState(false)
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

  const cursors = useRef<CursorsApi | null>(null)
  const peer = useRef<PeerApi | null>(null)
  const host = useRef<OfficeEditorHandle | null>(null)
  const readyRef = useRef(false)
  const readyResolve = useRef<(() => void) | null>(null)
  const sidRef = useRef('')
  const bootRef = useRef<Promise<void> | null>(null)

  const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms))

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
        } catch {
          setFallback(true)
          setOpened(true)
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
      openContract,
      invitePeer: () => setPeerOpen(true),
      thaiRevision: async () => {
        peer.current?.send('thai-revision')
        await sleep(1200)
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
        host.current?.sendToPlugin('add-comments', undefined, {
          comments: [{ orig: AI_CLAUSE, text: AI_COMMENT }],
        })
      },
      acceptRevision: () => {
        setRevisions((rs) => rs.map((r) => (r.id === 'somchai' ? { ...r, status: 'accepted' } : r)))
        setVersion(2)
      },
      rejectRevision: () => {
        setRevisions((rs) => rs.map((r) => (r.id === 'ai' ? { ...r, status: 'rejected' } : r)))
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
    [input, invoke, openContract],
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

  const onPluginMessage = useCallback((m: PluginBridgeMessage) => {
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
          members={['zhang', 'wang', 'chen', 'somchai']}
          peerOpen={peerOpen}
          onInvitePeer={() => setPeerOpen(true)}
        />

        <div className="mt-4 grid items-start gap-4 lg:grid-cols-[160px_minmax(0,1fr)_360px]">
          <Panel className="px-3 py-3">
            <StageStepper steps={stageStepsFor(player.state.beatIndex)} />
            <div className="mt-3 border-t border-border-light pt-2 text-[10.5px] leading-[1.6] text-muted-foreground">
              服务事项：{PROJECT.serviceItems.filter((i) => !i.done).length} 项待交付
              <br />
              合同收费：{PROJECT.fee}
            </div>
          </Panel>

          <div className="min-w-0 space-y-4">
            {!opened && <FolderCard files={PROJECT.fileRows} onOpen={() => void openContract()} />}
            {opened && (
              <ContractCard fileName={fileName} status={docClosed ? '已定稿 · V2' : '修订中'} saving={saving} onSave={() => void actions.save()}>
                {fallback || docClosed ? (
                  <ContractPreview />
                ) : (
                  <div data-demo="doc-editor" className="h-[62vh] min-h-[420px]">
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
                  if (player.state.status === 'idle' || player.state.status === 'done') void actions.verify()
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
                版本链：V1 客户来稿 → <b>V2 律师编辑版</b>（已定稿）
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
            <ActivityCard />
          </div>
        </div>
      </div>

      <PeerWindow ref={peer} sid={sid} open={peerOpen} onClose={() => setPeerOpen(false)} />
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
        onExit={player.stop}
      />

      {player.state.status === 'idle' && (
        <div className="fixed inset-0 z-[95] grid place-items-center bg-foreground/30 backdrop-blur-[2px]">
          <div className="w-[min(560px,92vw)] rounded-[16px] border border-border bg-card p-6 shadow-xl">
            <div className="text-[11px] font-semibold tracking-[0.12em] text-muted-foreground">演示模式 · 样例数据</div>
            <h2 className="mt-1 text-[20px] font-semibold">中泰跨境顾问 · 全流程</h2>
            <p className="mt-2 text-[12.5px] leading-[1.7] text-muted-foreground">
              10 幕，约 3 分钟。多人协同、法条核验、保存与留痕都是真跑；合同是虚构的中英双语保安服务合同，不写入真实业务库。
            </p>
            <ul className="mt-3 space-y-1 text-[12px] text-muted-foreground">
              <li>· 真 OnlyOffice 画布 + 画中画第二个真实用户</li>
              <li>· 真 MCP 法条核验（不可达时显式标注「离线样例」）</li>
              <li>· 定稿后读落盘 docx，逐条对账作者</li>
            </ul>
            <div className="mt-5 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => begin('auto')}
                className="inline-flex h-9 items-center rounded-[8px] bg-foreground px-4 text-[13px] font-semibold text-background hover:opacity-85"
              >
                播放演示
              </button>
              <button
                type="button"
                onClick={() => begin('guide')}
                className="inline-flex h-9 items-center rounded-[8px] border border-border bg-card px-4 text-[13px] font-semibold text-secondary-foreground hover:bg-secondary"
              >
                引导我操作
              </button>
            </div>
            <p className="mt-2 text-[10.5px] text-muted-foreground">引导模式：引擎只高亮下一步，点击和输入由你完成。</p>
          </div>
        </div>
      )}
    </div>
  )
}

function Panel({ className, children }: { className?: string; children: React.ReactNode }) {
  return <section className={cn('rounded-[12px] border border-border bg-card shadow-sm', className)}>{children}</section>
}

function ActivityCard() {
  return (
    <Panel className="px-3.5 py-3">
      <div className="text-[11.5px] font-semibold">协作动态</div>
      <ul className="mt-2 space-y-1.5">
        {ACTIVITY.map((a) => (
          <li key={a.id} className="flex items-baseline gap-2 text-[11.5px] text-muted-foreground">
            <span className="tabular-nums text-[10.5px] text-muted-foreground/70">{a.at}</span>
            <span className="text-foreground">{a.text}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

function ContractPreview() {
  const clauses = [
    '第 1 条 服务范围 / Scope of Services：为甲方泰国工厂提供 24 小时门卫与巡逻服务。',
    '第 4 条 保安人员资质 / Personnel：乙方应保证其保安人员具备相应资质。',
    '第 7 条 争议解决 / Dispute Resolution：提交泰国仲裁院仲裁。',
  ]
  return (
    <div className="h-[62vh] min-h-[420px] overflow-auto bg-[#f6f6f7] p-6">
      <div className="mx-auto min-h-full w-[min(720px,100%)] bg-white px-10 py-8 shadow-sm">
        <h3 className="text-center text-[16px] font-semibold">保安服务合同 / SECURITY SERVICES AGREEMENT</h3>
        <p className="mt-1 text-center text-[10.5px] text-muted-foreground">演示合同 · 样例 · 中英双语</p>
        <div className="mt-6 space-y-3 text-[13px] leading-[1.9]">
          {clauses.map((c) => (
            <p key={c}>{c}</p>
          ))}
          <p className="text-[11px] text-muted-foreground">（OnlyOffice 不可用时的离线纸面，不参与保存）</p>
        </div>
      </div>
    </div>
  )
}

function EvidencePanel({ items }: { items: EvidenceItem[] }) {
  return (
    <div data-demo={DEMO_TARGETS.evidencePanel} className="rounded-[12px] border border-border bg-card px-3.5 py-3 shadow-sm">
      <div className="flex items-baseline gap-2">
        <span className="text-[12px] font-semibold">落盘证据 · 谁改了什么</span>
        <span className="text-[10.5px] text-muted-foreground">读自 docx 的 w:ins / comments</span>
      </div>
      {items.length === 0 ? (
        <p className="mt-2 text-[11.5px] text-status-yellow">未读到落盘修订：可能保存回调还在路上，或 DS 未连上。</p>
      ) : (
        <ul className="mt-2 space-y-1.5">
          {items.map((it, i) => (
            <li key={`${it.author}-${i}`} className="text-[11.5px] text-muted-foreground">
              <span className="font-semibold text-foreground">{it.author}</span>
              <span className="mx-1 text-muted-foreground/60">{it.kind === 'comment' ? '批注' : it.kind === 'del' ? '删除' : '修订'}</span>
              <span>{it.text}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
