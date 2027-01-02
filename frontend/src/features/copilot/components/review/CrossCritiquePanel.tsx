/**
 * 受控 1 轮交叉质证面板（位于多栏生产答案与独立评审/综合之间）。
 *
 * 使用局部状态 + useEffect（与 `use-review-actions` 同口径，不依赖外部 QueryClientProvider）。
 */

import { useEffect, useState } from 'react'
import { MessageSquareDiff } from 'lucide-react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import { fetchCrossCritique, runCrossCritique, type CrossCritiqueOut } from '../../critique-api'

export function CrossCritiquePanel({
  sessionId,
  turn,
  agents,
}: {
  sessionId: string
  turn: number
  agents: readonly string[]
}) {
  const [focus, setFocus] = useState('')
  const [critique, setCritique] = useState<CrossCritiqueOut | null>(null)
  const [running, setRunning] = useState(false)

  useEffect(() => {
    let cancelled = false
    void fetchCrossCritique(sessionId, turn)
      .then((data) => {
        if (!cancelled) setCritique(data)
      })
      .catch(() => {
        // 历史未跑过或接口暂不可用：保持 null，不打扰主流程
      })
    return () => {
      cancelled = true
    }
  }, [sessionId, turn])

  if (agents.length < 2) return null

  const handleRun = async () => {
    if (running) return
    setRunning(true)
    try {
      const data = await runCrossCritique(sessionId, {
        turn,
        agents: [...agents],
        ...(focus.trim() ? { round_focus: focus.trim() } : {}),
      })
      setCritique(data)
      toast.success('已完成 1 轮匿名交叉质证')
    } catch (e) {
      toast.error(errMessage(e, '交叉质证执行失败'))
    } finally {
      setRunning(false)
    }
  }

  return (
    <div
      className="space-y-2 rounded-panel border border-border/60 bg-background/60 p-2.5"
      data-testid="cross-critique-panel"
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={running}
          onClick={() => void handleRun()}
          className="inline-flex flex-none items-center gap-1.5 rounded-card border border-foreground/30 bg-card px-2.5 py-1 text-small font-medium text-foreground transition-colors hover:bg-secondary disabled:opacity-50"
          data-testid="cross-critique-run"
        >
          <MessageSquareDiff className="h-3.5 w-3.5" />
          {running ? '交叉质证中（1 轮）…' : critique ? '重跑交叉质证' : '发起交叉质证（1 轮讨论）'}
        </button>
        <input
          type="text"
          className="h-7 min-w-[160px] flex-1 rounded-ctl border border-border bg-background px-2 text-meta text-foreground"
          placeholder="可选：指定质证焦点（如：重点核查违约金与诉讼时效分歧）"
          value={focus}
          disabled={running}
          onChange={(e) => setFocus(e.target.value)}
        />
      </div>

      {critique && (
        <div className="space-y-2 pt-1">
          <div className="text-meta text-muted-foreground">{critique.summary}</div>
          <div className="grid grid-cols-1 gap-2 @xl:grid-cols-2">
            {critique.entries.map((entry) => (
              <div
                key={entry.lane}
                className="space-y-1.5 rounded-card border border-border bg-card p-2 text-meta"
              >
                <div className="flex items-center justify-between gap-1 border-b border-border/60 pb-1">
                  <span className="truncate font-medium text-foreground">{entry.label}</span>
                  {entry.model && <span className="truncate text-micro text-muted-foreground">{entry.model}</span>}
                </div>
                {entry.error ? (
                  <p className="text-destructive">{entry.error}</p>
                ) : (
                  <>
                    {entry.consensus && (
                      <div>
                        <span className="font-medium text-foreground">共识认可：</span>
                        <span className="text-muted-foreground">{entry.consensus}</span>
                      </div>
                    )}
                    {entry.objections && (
                      <div>
                        <span className="font-medium text-foreground">异议质证：</span>
                        <span className="text-muted-foreground">{entry.objections}</span>
                      </div>
                    )}
                    {entry.revision && (
                      <div>
                        <span className="font-medium text-foreground">本方修正：</span>
                        <span className="text-muted-foreground">{entry.revision}</span>
                      </div>
                    )}
                  </>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
