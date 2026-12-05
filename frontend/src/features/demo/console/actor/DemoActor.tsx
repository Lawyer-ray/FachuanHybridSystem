/**
 * 「一幕一个按钮」的挂载点：过场卡 + 胶囊 + 假光标，只在演示栈渲染
 * （判据是 `isDemoStack()`，端口白名单在 `demo-mode.ts` 的 `DEMO_STACK_PORTS`）。
 *
 * 为什么不挂在 AppShell：开场页 `intro.html` 与收尾页 `open-source.html` 是静态 HTML，
 * 不经 React 路由；挂在 router 顶层与倒计时同层，才能覆盖所有 React 页面。
 */

import { isDemoStack } from '../demo-mode'
import { ActCard } from './ActCard'
import { ActsCapsule } from './ActsCapsule'
import { DemoChapterRail } from './DemoChapterRail'
import { ActorCursor } from './ActorCursor'
import { useActor } from './useActor'

export function DemoActor() {
  if (!isDemoStack()) return null
  return <DemoActorInner />
}

function DemoActorInner() {
  const actor = useActor()
  const current = actor.actIdx >= 0 ? actor.acts[actor.actIdx] : undefined
  return (
    <>
      {/* 卡在屏上时把假光标收起来：它会浮在卡面正中间，像卡上多了一个脏点 */}
      <ActorCursor cursor={actor.cursor} hidden={actor.cursorHidden || actor.card !== null} ghost={actor.ghost} />
      {actor.card ? <ActCard spec={actor.card} onDismiss={actor.dismissCard} /> : null}
      <DemoChapterRail playingNo={current?.no} />
      <ActsCapsule
        actNo={current?.no ?? 0}
        total={actor.acts.length}
        title={current?.title ?? ''}
        phase={actor.phase}
        cursorHidden={actor.cursorHidden}
        onNext={actor.next}
        onRestart={actor.restart}
        onToggleCursor={actor.toggleCursor}
      />
    </>
  )
}
