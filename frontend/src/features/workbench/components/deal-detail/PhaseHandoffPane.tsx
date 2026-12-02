import { buildHandoffPrompt } from './phase-handoff-prompt'
import { flattenTree, type PhaseNode } from './special-phase-tree'

/**
 * 「✦ 交给 Bot」页签：**不在这里再造一套对话**。
 *
 * 原先这里是一个自绘的聊天界面 + 300 行确定性规则引擎（`special-design-assistant`），
 * 连 LLM 都没接——把按钮写成「AI 设计」本身就是误导。仓库里已经有一套完整的
 * 助手（`features/copilot`：多模型、多 agent 后端、流式、审批、会话历史、附件），
 * 这里再造一份只会两套都长歪。
 *
 * 所以这页只做一件事：把当前草稿整理成一段话，交给 Bot 面板接着聊——
 * **agent 与模型的选择也归 Bot**（面板里本来就有一套选择器，不在这里抄一份）。
 */
export function PhaseHandoffPane({
  draft,
  title,
  onHandoff,
}: {
  draft: PhaseNode[]
  /** 项目名（写进交给 Bot 的第一句，免得它再问一遍） */
  title: string
  onHandoff: (prompt: string) => void
}) {
  const flat = flattenTree(draft)
  return (
    <div className="flex flex-col gap-3 pb-2">
      <p className="text-[12.5px] leading-[1.7] text-muted-foreground">
        对话交给右侧的 <b className="font-[620] text-foreground">Bot</b> 进行——它有自己的 agent 与模型选择器、
        审批与会话历史，这里不再另做一份。点下面这个按钮会把当前草稿带过去，你在 Bot 里接着说
        「职工安置单独拆一步」这类话即可。
      </p>

      <div className="rounded-[8px] border border-border-light bg-secondary/40 px-3 py-2.5">
        <div className="mb-1 text-[11.5px] font-[650] text-muted-foreground">
          会带过去的草稿（{flat.length} 个阶段）
        </div>
        {flat.length === 0 ? (
          <div className="text-[12.5px] text-muted-foreground">还没有阶段：先聊出骨架，再回左边手工改。</div>
        ) : (
          <ul className="flex flex-col gap-0.5 text-[12.5px] leading-[1.6]">
            {flat.map((item) => (
              <li key={item.node.key} style={{ paddingLeft: (item.depth - 1) * 14 }}>
                <span className="text-muted-foreground tabular-nums">{item.no}</span> {item.node.name || '未命名阶段'}
                {item.node.acceptance && (
                  <span className="text-muted-foreground">｜验收：{item.node.acceptance}</span>
                )}
                {item.node.deliverables.length > 0 && (
                  <span className="text-muted-foreground">
                    ｜交付物：{item.node.deliverables.map((d) => d.name).join('、')}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <button
          type="button"
          onClick={() => onHandoff(buildHandoffPrompt(draft, title))}
          className="inline-flex h-[30px] cursor-pointer items-center rounded-[7px] border border-foreground bg-foreground px-3.5 text-[12px] font-[600] text-background transition-opacity hover:opacity-85"
        >
          把草稿交给 Bot
        </button>
        <span className="ml-2 text-[11.5px] text-muted-foreground">也可以先在左边手工改，改完再交过去。</span>
      </div>
    </div>
  )
}
