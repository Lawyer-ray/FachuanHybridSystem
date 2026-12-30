/**
 * 远程浏览器接管会话生命周期 + 长轮询帧循环。
 *
 * 为什么把逻辑收进 hook 而不是组件里：组件只负责交互（坐标换算 / 键盘映射 / 文字输入），
 * 会话启动、StrictMode 幂等、帧轮询中断、关闭清理都是与视图无关的状态机，放这里
 * 可单独测试也不让弹窗组件膨胀。
 *
 * 两种会话来源：
 * - `url` 模式（默认）：打开时 POST `startTakeoverSession(url)` 新建会话；
 * - `sessionId` 模式：后端已建好会话（如申请开票预填好表单的接管会话），
 *   有值时**不调 `startTakeoverSession`**，直接接该 id 轮询帧与注入输入；
 *   关闭时仍 `closeTakeoverSession(id)`。
 *
 * 生命周期要点：
 * - 只有 `open && (url || sessionId)` 且 `url` / `sessionId` / `restartSeq` 变化时才启动会话；同一 key 的 in-flight
 *   POST 复用同一个 promise（StrictMode 的 setup → cleanup → setup 假卸载不会重复起会话）。
 *   多个代际挂到同一 promise 时用 `settled` 标志保证只有第一个回调消费结果，其余直接退出。
 * - 被放弃的启动（close / restart / 换 url / 卸载）结果落地时若已无人接管，就立刻
 *   `closeTakeoverSession` 掉，避免服务端留下孤儿会话。
 * - 拿到 `session_id` 后进入长轮询：`pollTakeoverFrame(id, seq)` 链式续下一轮（不用
 *   setInterval 叠加）；`status === 'closed'`、出错、effect cleanup 都会停循环。
 * - 测试环境（`import.meta.env.MODE === 'test'`）默认**只轮询一次**（pollIntervalMs=-1），
 *   避免 mock `pollTakeoverFrame` 永远返回同一帧时测试被无限链式轮询拖住；调用方也可
 *   显式传 `pollIntervalMs` 覆盖（负数=单次后停，0=立即续下一轮）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import {
  closeTakeoverSession,
  pollTakeoverFrame,
  sendTakeoverInput,
  startTakeoverSession,
  type TakeoverInput,
  type TakeoverStartResult,
} from '../api'

export type TakeoverState = 'idle' | 'starting' | 'running' | 'failed' | 'closed'

export interface UseTakeoverSessionOptions {
  open: boolean
  url: string
  /** 接管已存在的会话（优先于 url 模式）：有值时不再调 startTakeoverSession */
  sessionId?: string | null
  onTitle?: (title: string) => void
  /** 轮询间隔毫秒：负数=单次后停止，0=立即续下一轮；默认真实环境 0、测试环境 -1 */
  pollIntervalMs?: number
}

export interface UseTakeoverSessionResult {
  state: TakeoverState
  sessionId: string | null
  /** `data:image/jpeg;base64,...`，未收到帧前为 null */
  frameSrc: string | null
  width: number | null
  height: number | null
  title: string
  error: string | null
  sendInput: (input: TakeoverInput) => Promise<void>
  close: () => Promise<void>
  restart: () => void
}

const DEFAULT_POLL_INTERVAL_MS = import.meta.env.MODE === 'test' ? -1 : 0

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

interface InflightStart {
  key: string
  promise: Promise<TakeoverStartResult>
  /** 结果已被某一代 effect 消费（成功或失败），后续代际回调不再重复处理 */
  settled: boolean
}

export function useTakeoverSession({
  open,
  url,
  sessionId: attachedSessionId = null,
  onTitle,
  pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
}: UseTakeoverSessionOptions): UseTakeoverSessionResult {
  const [state, setState] = useState<TakeoverState>('idle')
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [frameSrc, setFrameSrc] = useState<string | null>(null)
  const [width, setWidth] = useState<number | null>(null)
  const [height, setHeight] = useState<number | null>(null)
  const [title, setTitle] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [restartSeq, setRestartSeq] = useState(0)

  const sessionIdRef = useRef<string | null>(null)
  const frameSeqRef = useRef(0)
  const titleRef = useRef('')
  const onTitleRef = useRef(onTitle)
  // 启动 effect 是否仍「在线」：StrictMode 假卸载会 false→true，真卸载/关闭保持 false
  const activeRef = useRef(false)
  const inflightRef = useRef<InflightStart | null>(null)

  useEffect(() => {
    onTitleRef.current = onTitle
  }, [onTitle])

  // ── 启动 / 关闭 ──────────────────────────────────────────────────
  useEffect(() => {
    const attached = (attachedSessionId ?? '').trim()
    if (!open || (!url && !attached)) {
      activeRef.current = false
      setState('idle')
      setSessionId(null)
      setFrameSrc(null)
      setWidth(null)
      setHeight(null)
      setTitle('')
      setError(null)
      titleRef.current = ''
      frameSeqRef.current = 0
      return
    }

    activeRef.current = true
    setError(null)
    setTitle('')
    titleRef.current = ''
    frameSeqRef.current = 0
    setFrameSrc(null)
    setWidth(null)
    setHeight(null)

    if (attached) {
      // 接已存在的会话：不新建，直接进入轮询；关闭由下面 cleanup 负责
      inflightRef.current = null
      sessionIdRef.current = attached
      setSessionId(attached)
      setState('running')
      return () => {
        activeRef.current = false
        const id = sessionIdRef.current
        sessionIdRef.current = null
        if (id) {
          void closeTakeoverSession(id).catch(() => {})
        }
      }
    }

    setState('starting')
    const key = `${url}#${restartSeq}`
    let inflight = inflightRef.current
    if (!inflight || inflight.key !== key) {
      inflight = { key, promise: startTakeoverSession(url), settled: false }
      inflightRef.current = inflight
    }
    const current = inflight

    const stillWanted = () => activeRef.current && inflightRef.current === current

    void current.promise.then(
      (res) => {
        if (current.settled) return
        if (!stillWanted()) {
          current.settled = true
          if (inflightRef.current === current) inflightRef.current = null
          // 已无人接管这个 in-flight：关掉刚建好的会话，别留服务端孤儿
          void closeTakeoverSession(res.session_id).catch(() => {})
          return
        }
        current.settled = true
        inflightRef.current = null
        sessionIdRef.current = res.session_id
        setSessionId(res.session_id)
        setState('running')
      },
      (e: unknown) => {
        if (current.settled) return
        current.settled = true
        // 先判 stillWanted 再清 inflightRef：反过来判会把「还在等的一代」误判成放弃
        const wanted = stillWanted()
        if (inflightRef.current === current) inflightRef.current = null
        if (!wanted) return
        setState('failed')
        setError(errMessage(e, '启动接管失败，请重试'))
      },
    )

    return () => {
      // 注意：不能在这里立刻判死 in-flight（StrictMode 下一行就会重新 setup 并复用它）。
      // 把 activeRef 置 false 即可；放弃的启动在 promise 落地时由 !stillWanted() 关闭。
      activeRef.current = false
      const id = sessionIdRef.current
      sessionIdRef.current = null
      if (id) {
        void closeTakeoverSession(id).catch(() => {})
      }
    }
  }, [open, url, attachedSessionId, restartSeq])

  // ── 帧长轮询循环（拿到 sessionId 后）──────────────────────────────
  useEffect(() => {
    if (!sessionId) return
    let cancelled = false
    const loop = async () => {
      while (!cancelled) {
        let snapshot
        try {
          snapshot = await pollTakeoverFrame(sessionId, frameSeqRef.current)
        } catch (e) {
          if (cancelled) return
          setState('failed')
          setError(errMessage(e, '获取远程浏览器画面失败'))
          return
        }
        if (cancelled) return
        if (snapshot.frame_seq > frameSeqRef.current) {
          frameSeqRef.current = snapshot.frame_seq
        }
        if (snapshot.frame_jpeg_base64) {
          setFrameSrc(`data:image/jpeg;base64,${snapshot.frame_jpeg_base64}`)
        }
        if (snapshot.width != null) setWidth(snapshot.width)
        if (snapshot.height != null) setHeight(snapshot.height)
        if (snapshot.title && snapshot.title !== titleRef.current) {
          titleRef.current = snapshot.title
          setTitle(snapshot.title)
          onTitleRef.current?.(snapshot.title)
        }
        if (snapshot.status === 'closed') {
          setState('closed')
          return
        }
        if (pollIntervalMs < 0) return
        if (pollIntervalMs > 0) await sleep(pollIntervalMs)
        else await Promise.resolve()
      }
    }
    void loop()
    return () => {
      cancelled = true
    }
  }, [sessionId, pollIntervalMs])

  const sendInput = useCallback(async (input: TakeoverInput) => {
    const id = sessionIdRef.current
    if (!id) return
    try {
      await sendTakeoverInput(id, input)
    } catch (e) {
      toast.error(errMessage(e, '操作失败'))
    }
  }, [])

  const close = useCallback(async () => {
    activeRef.current = false
    inflightRef.current = null
    frameSeqRef.current = 0
    setSessionId(null)
    setFrameSrc(null)
    setWidth(null)
    setHeight(null)
    setTitle('')
    titleRef.current = ''
    setError(null)
    setState('closed')
    const id = sessionIdRef.current
    sessionIdRef.current = null
    if (!id) return
    try {
      await closeTakeoverSession(id)
    } catch {
      // 关闭失败不打扰用户（服务端会话自带闲置回收，幂等可重试）
    }
  }, [])

  const restart = useCallback(() => {
    activeRef.current = false
    inflightRef.current = null
    frameSeqRef.current = 0
    setSessionId(null)
    setFrameSrc(null)
    setWidth(null)
    setHeight(null)
    setTitle('')
    titleRef.current = ''
    setError(null)
    setRestartSeq((n) => n + 1)
  }, [])

  return {
    state,
    sessionId,
    frameSrc,
    width,
    height,
    title,
    error,
    sendInput,
    close,
    restart,
  }
}
