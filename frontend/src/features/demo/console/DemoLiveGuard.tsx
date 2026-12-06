/**
 * Live 模式软闸门（仅在 `getDemoMode() === 'live'` 时激活，绝不阻断合法意图，只防手滑）。
 *
 * 三条软闸门（对应交接说明 §7）：
 * 1. 越界路由（设置 / 编辑 / Bot / Admin）：顶部 3 秒黄条提示，**允许继续**；
 * 2. 写库请求（POST / PUT / PATCH / DELETE，排除鉴权/已读/演示端点）：弹窗二次确认，
 *    明示「仅影响演示库（fachuan_match_demo / fachuan_anon_demo）」，点取消即中止请求、点继续正常执行；
 * 3. 深度提示：超过 1 层时提示可回展厅，但**归档工作台特批到第 2 层**不提醒。
 */

import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router'

import { AlertTriangle, ShieldAlert } from 'lucide-react'

import { registerMutationGuard } from '@/lib/api'

import { DEMO_STATE_EVENT, getDemoMode, setDemoMode, type DemoMode } from './demo-mode'

const OUT_OF_BOUNDS_PATTERNS: readonly RegExp[] = [
  /^\/settings(\/|$)/,
  /^\/projects\/[^/]+\/edit(\/|$)/,
  /^\/bot(\/|$)/,
  /^\/admin(\/|$)/,
]

const SAFE_MUTATION_URL_PATTERNS: readonly RegExp[] = [
  /\/token\//,
  /\/read$/,
  /\/demo\/litigation\//,
  /\/draft$/,
]

interface PendingMutation {
  method: string
  label: string
  path: string
  resolve: (allowed: boolean) => void
}

function describeMutation(request: Request): { skip: boolean; label: string; path: string } {
  const method = request.method.toUpperCase()
  if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') {
    return { skip: true, label: '', path: '' }
  }
  let pathname = request.url
  try {
    pathname = new URL(request.url, window.location.origin).pathname
  } catch {
    // 保留原始字符串
  }
  if (SAFE_MUTATION_URL_PATTERNS.some((re) => re.test(pathname))) {
    return { skip: true, label: '', path: pathname }
  }
  if (pathname.includes('/archive/confirm')) return { skip: false, label: '归档确认（结案封卷）', path: pathname }
  if (pathname.includes('/court-filing/execute')) return { skip: false, label: '提交一张网立案', path: pathname }
  if (pathname.includes('/confirm')) return { skip: false, label: '确认认领并写库', path: pathname }
  if (method === 'DELETE') return { skip: false, label: '删除记录/文件', path: pathname }
  return { skip: false, label: `写库操作（${method}）`, path: pathname }
}

function isOutOfBoundsPath(pathname: string): boolean {
  return OUT_OF_BOUNDS_PATTERNS.some((re) => re.test(pathname))
}

export function DemoLiveGuard() {
  const { pathname, search } = useLocation()
  const [mode, setMode] = useState<DemoMode>(getDemoMode)
  const [banner, setBanner] = useState<string | null>(null)
  const [pending, setPending] = useState<PendingMutation | null>(null)
  const timerRef = useRef<number | null>(null)

  useEffect(() => {
    const sync = () => setMode(getDemoMode())
    window.addEventListener(DEMO_STATE_EVENT, sync)
    return () => window.removeEventListener(DEMO_STATE_EVENT, sync)
  }, [])

  // 写库二次确认拦截器：仅 live 模式挂载
  useEffect(() => {
    if (mode !== 'live') {
      registerMutationGuard(null)
      return
    }
    registerMutationGuard((request: Request) => {
      const info = describeMutation(request)
      if (info.skip) return Promise.resolve(true)
      return new Promise<boolean>((resolve) => {
        setPending({
          method: request.method.toUpperCase(),
          label: info.label,
          path: info.path,
          resolve,
        })
      })
    })
    return () => {
      registerMutationGuard(null)
    }
  }, [mode])

  // 越界路由 3 秒黄条提示（不阻断）
  useEffect(() => {
    if (mode !== 'live') {
      setBanner(null)
      return
    }
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
    const isArchiveDeep = search.includes('demoSection=archive')
    if (isOutOfBoundsPath(pathname) && !isArchiveDeep) {
      setBanner(`演示提示：当前进入边界外页面（${pathname}），可继续查看，随时点右下角回演示台`)
      timerRef.current = window.setTimeout(() => setBanner(null), 3_000)
    } else {
      setBanner(null)
    }
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current)
      }
    }
  }, [mode, pathname, search])

  // Esc 快速回 step 演示台
  useEffect(() => {
    if (mode !== 'live') return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || pending !== null) return
      if (event.target instanceof HTMLElement && ['INPUT', 'TEXTAREA'].includes(event.target.tagName)) return
      setDemoMode('step')
      window.location.assign('/demo/litigation')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [mode, pending])

  if (mode !== 'live') return null

  const settlePending = (allowed: boolean) => {
    const current = pending
    setPending(null)
    current?.resolve(allowed)
  }

  return (
    <>
      {banner ? (
        <div
          role="status"
          className="fixed top-14 left-1/2 z-[115] flex -translate-x-1/2 items-center gap-2 rounded-full border border-status-yellow bg-status-yellow-bg px-4 py-1.5 text-[12px] font-medium text-foreground shadow-lg"
        >
          <AlertTriangle className="size-3.5 shrink-0 text-status-yellow" />
          <span>{banner}</span>
        </div>
      ) : null}

      {pending ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="演示写库二次确认"
          className="fixed inset-0 z-[140] grid place-items-center bg-foreground/40 p-4 backdrop-blur-[2px]"
        >
          <div className="w-full max-w-[400px] rounded-[14px] border border-border bg-card p-5 shadow-2xl">
            <div className="flex items-center gap-2 text-[14px] font-semibold text-foreground">
              <ShieldAlert className="size-4 text-status-yellow" />
              <span>演示防误触确认</span>
            </div>
            <p className="mt-2 text-[12.5px] leading-relaxed text-muted-foreground">
              即将执行 <span className="font-medium text-foreground">{pending.label}</span>（
              <span className="font-mono text-[11px]">{pending.method} {pending.path}</span>）。
              该操作仅写入独立演示库 <span className="font-mono">fachuan_match_demo / fachuan_anon_demo</span>，不碰生产库，确认继续吗？
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => settlePending(false)}
                className="rounded-[8px] border border-border px-3 py-1.5 text-[12px] font-medium text-muted-foreground hover:bg-secondary hover:text-foreground"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => settlePending(true)}
                className="rounded-[8px] bg-foreground px-3.5 py-1.5 text-[12px] font-medium text-background hover:opacity-90"
              >
                确认继续
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  )
}
