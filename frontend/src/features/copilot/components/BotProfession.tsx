import { useQuery } from '@tanstack/react-query'

import { fetchAgentSkills } from '../skill-api'

const templates = [
  ['合同审查', '先确认我方立场；按风险、原文依据、修改建议逐条列出，区分讨论稿与已落笔修订。'],
  ['诉讼准备', '整理事实时间线、争议焦点、举证责任、证据缺口及对方可能的抗辩。结论逐条附来源。'],
  ['法律研究', '区分现行法、历史版本、裁判观点。核对法律效力和适用时间，明确列出未核验引用。'],
  ['执行与续封', '按每笔财产核对回执、冻结起止和期限，分清文书明示和推算。不一致时先列冲突并暂停出稿。'],
] as const

export function BotProfession({ instructions, skills, onInstructions, onSkills }: {
  instructions: string
  skills: string[]
  onInstructions: (value: string) => void
  onSkills: (value: string[]) => void
}) {
  const query = useQuery({ queryKey: ['agent-skills'], queryFn: () => fetchAgentSkills(), staleTime: 300_000, retry: false })
  const available = query.data?.skills.filter((skill) => skill.enabled && skill.effective) ?? []
  return (
    <section className="space-y-2 border-t border-border pt-3">
      <label htmlFor="bot-instructions" className="text-small font-medium">④ 专业要求（选填）</label>
      <div className="flex flex-wrap gap-1">
        {templates.map(([label, text]) => (
          <button key={label} type="button" className="rounded-ctl border border-border px-2 py-1 text-meta hover:bg-secondary"
            disabled={instructions.includes(text) || instructions.length + text.length + 1 > 4000}
            onClick={() => onInstructions([instructions, text].filter(Boolean).join('\n'))}>{label}</button>
        ))}
      </div>
      <textarea className="min-h-20 w-full resize-y rounded-ctl border border-border bg-background p-2 text-body"
        id="bot-instructions" value={instructions} maxLength={4000}
        placeholder="例如：先列争议焦点，金额与日期附材料出处。"
        onChange={(e) => onInstructions(e.target.value)} />
      <p className="text-meta text-muted-foreground">优先技能 · 仅限当前已启用且生效的版本，最多 12 项。不会扩大操作权限。</p>
      {query.isError && <button type="button" onClick={() => void query.refetch()} className="text-small underline">技能加载失败，重试</button>}
      {query.isPending && <p role="status" className="text-meta text-muted-foreground">正在读取技能…</p>}
      {query.isSuccess && available.length === 0 && <p className="text-meta text-muted-foreground">没有可用技能</p>}
      <div className="grid max-h-32 grid-cols-2 gap-2 overflow-auto">
        {available.map((skill) => {
          const checked = skills.includes(skill.key)
          return <label key={skill.key} className="flex items-center gap-1 text-small" title={skill.description}>
            <input type="checkbox" checked={checked} disabled={!checked && skills.length >= 12}
              onChange={() => onSkills(checked ? skills.filter((key) => key !== skill.key) : [...skills, skill.key])} />
            <span className="truncate">{skill.title || skill.name}</span>
          </label>
        })}
      </div>
    </section>
  )
}
