/**
 * 中泰全流程演示 · 主页面。
 *
 * 它把三件事拼在一起：
 *   1. 舞台（项目页 / 合同卡 / 修订栏 / 助手）—— 组件是真的，数据是演示 fixture；
 *   2. 真链路（OnlyOffice demo 会话、画中画第二个用户、法条核验、保存、证据）；
 *   3. 播放器（合成光标 + 字幕 + HUD）—— 只驱动我们自己的界面。
 *
 * 任何一个真实接口失败都不静默：要么显式降级（离线样例），要么在 HUD 上报错暂停。
 */

import { useCallback, useMemo, useRef, useState } from 'react'

import '../demo.css'
import { Link } from 'react-router'

import { OfficeView, type OfficeEditorHandle, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'
import { demoPath } from '@/app/paths'
import { cn } from '@/lib/utils'

import { createDemoSession, fetchDemoEvidence, verifyForeignLaw } from '../api'
import { ACTIVITY, AI_CLAUSE, AI_COMMENT, INITIAL_REVISIONS, PROJECT } from '../fixtures'
import { useDemoPlayer } from '../engine/use-demo-player'
import type { CursorsApi } from '../engine/cursors'
import type { ActorId, EvidenceItem, ProjectFixture, RevisionFixture, StageActions } from '../types'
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
import { PeerWindow, type PeerApi } from './PeerWindow'

const FILE_NAME = '中泰跨境顾问合同（演示）.docx'

const OFFLINE_ARTICLE = {
  law: '泰国民商法典（CCC）',
  article: '第 540 条',
  text: '租赁不得超过三十年；约定更长期限者，减为三十年。续约亦受同一上限限制。',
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
  const openedRef = useRef(false)

  const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms))

  const openContract = useCallback(async () => {
    if (openedRef.current) return
    openedRef.current = true
    try {
      const s = await createDemoSession()
      sidRef.current = s.sid
      setSid(s.sid)
      setFileUrl(s.file_url)
      setFileName(s.file_name || FILE_NAME)
      setOpened(true)
    } catch {
      // 后端没起 / 演示域未上线：降级成静态纸面，并在 HUD 上说明是离线
      setFallback(true)
      setOpened(true)
      return
    }
    await new Promise<void>((resolve) => {
      if (readyRef.current) return resolve()
      readyResolve.current = resolve
      window.setTimeout(resolve, 60_000)
    })
  }, [])

  const invoke = useCallback(async (body: { law_name: string; section_number: string; claim?: string }) => {
    setVerify({ status: 'loading' })
    const res = await verifyForeignLaw(body)
    if (!res || !res.ok) {
      setVerify({ status: 'offline', article: OFFLINE_ARTICLE })
      return
    }
    setVerify({
      status: 'verified',
      article: {
        law: res.law_title || '泰国民商法典（CCC）',
        article: `第 ${res.section_number || body.section_number} 条`,
        text: res.section_text || '（法源未返回原文）',
        sourceUrl: res.source_url || '',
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
      verify: () => invoke({ law_name: '民商法典', section_number: '540', claim: '租赁期限不得超过三十年' }),
      aiReply: async () => {
        const text = input.trim() || '按泰国法 540 条改第 5 条，并给第 9 条补仲裁地和语言'
        setMessages((m) => [...m, { id: `u-${Date.now()}`, role: 'user', text }])
        setInput('')
        setStreaming(true)
        await sleep(700)
        const reply =
          '已按 CCC 540 核对：第 5 条保持三十年并允许续约一次（每次不超过三十年）；第 9 条建议补「仲裁地为曼谷、语言为英语」。' +
          '我没有直接改你的稿子，先在文档里留了一条批注，采纳与否由你决定。'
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

  const player = useDemoPlayer({ scenario: CN_TH_SCENARIO, actions, cursors, onSay })
  const beat = CN_TH_SCENARIO.beats[Math.min(player.state.beatIndex, CN_TH_SCENARIO.beats.length - 1)] ?? CN_TH_SCENARIO.beats[0]!

  const onPluginMessage = useCallback((m: PluginBridgeMessage) => {
    if (m.type === 'applied') setEditorState(m.result?.ok ? '修订已落笔' : `落笔失败：${m.result?.reason ?? ''}`)
    if (m.type === 'commented') setEditorState(m.result?.ok ? 'AI 批注已写入' : '批注失败')
  }, [])

  return (
    <div className="min-h-[calc(100vh-var(--app-navbar-h))] bg-background pb-28">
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
            <VerifyCard state={verify} />
            {version >= 2 && (
              <div data-demo="version-card" className="rounded-[12px] border border-status-green/30 bg-status-green-bg px-3.5 py-2.5 text-[12px] text-status-green">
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
      <DemoCursors ref={cursors} actors={['zhang', 'wang', 'chen']} />
      <DemoHud
        status={player.state.status}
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
          <div className="w-[min(520px,92vw)] rounded-[16px] border border-border bg-card p-6 shadow-xl">
            <div className="text-[11px] font-semibold tracking-[0.12em] text-muted-foreground">演示模式 · 样例数据</div>
            <h2 className="mt-1 text-[20px] font-semibold">中泰跨境顾问 · 全流程</h2>
            <p className="mt-2 text-[12.5px] leading-[1.7] text-muted-foreground">
              10 幕，约 3 分钟。多人协同、法条核验、保存与留痕都是真跑；项目名、人员、服务事项为虚构样例，不写入真实业务库。
            </p>
            <ul className="mt-3 space-y-1 text-[12px] text-muted-foreground">
              <li>· 真 OnlyOffice 画布 + 画中画第二个真实用户</li>
              <li>· 真 BARLC 法条核验（不可达时显式标注「离线样例」）</li>
              <li>· 定稿后读落盘 docx，逐条对账作者</li>
            </ul>
            <button
              type="button"
              onClick={player.start}
              className="mt-5 inline-flex h-9 items-center rounded-[8px] bg-foreground px-4 text-[13px] font-semibold text-background hover:opacity-85"
            >
              开始演示
            </button>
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
    '第1条 租赁标的：泰国罗勇府工业园 A-12 厂房。',
    '第5条 租赁期限：自交付日起三十年。',
    '第9条 争议解决：提交泰国仲裁院仲裁。',
  ]
  return (
    <div className="h-[62vh] min-h-[420px] overflow-auto bg-[#f6f6f7] p-6">
      <div className="mx-auto min-h-full w-[min(680px,100%)] bg-white px-10 py-8 shadow-sm">
        <h3 className="text-center text-[16px] font-semibold">泰国罗勇厂房租赁及顾问服务合同</h3>
        <p className="mt-1 text-center text-[10.5px] text-muted-foreground">演示合同 · 样例</p>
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
    <div data-demo="evidence-panel" className={cn('rounded-[12px] border border-border bg-card px-3.5 py-3 shadow-sm')}>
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
