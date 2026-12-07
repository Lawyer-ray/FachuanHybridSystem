import { DEMO_ACTORS, type ActorId } from '../types'

export function DemoNarration({ text, actor }: { text: string; actor?: ActorId }) {
  if (!text) return null
  const a = actor ? DEMO_ACTORS[actor] : null
  return (
    <div className="pointer-events-none fixed bottom-[74px] left-6 z-[85] max-w-[440px] animate-in fade-in slide-in-from-bottom-1 duration-200">
      <div className="rounded-panel border border-border bg-card/95 px-4 py-3 shadow-md backdrop-blur">
        <div className="flex items-center gap-2">
          {a && (
            <span
              className="grid size-5 place-items-center rounded-full text-micro font-bold text-white"
              style={{ backgroundColor: a.color }}
            >
              {a.name.slice(0, 1)}
            </span>
          )}
          <span className="text-meta font-semibold text-muted-foreground">{a ? `${a.name} · ${a.role}` : '旁白'}</span>
        </div>
        <p className="mt-1 text-body leading-[1.6] text-foreground">{text}</p>
      </div>
    </div>
  )
}
