/**
 * 第 5 步「AI 起草」的演示注入器：在**真实项目页**上唤起**真实的 AI 助手侧栏**，
 * 并把一轮「四个 agent 同题并答 → 合议总结 → 出稿」的对话喂给它。
 *
 * ## 为什么不再自己画一个起草台
 *
 * 之前那版是演示专用的双栏台（`AiDraftingStage`）：左边手绘对话、右边手绘起诉状。
 * 站在台上它一眼就是 PPT——因为产品里真正长这样的是右侧那个常驻 AI 助手面板，
 * 而且面板里本来就有「多 agent 同题并答」和「合成回答」。**演示要展示的能力已经存在，
 * 就该用真的那个**，而不是另画一个像它的。
 *
 * ## 为什么是「喂脚本」而不是真跑模型
 *
 * 面板读的是 `useCopilot.messages`（`MessageList` 直接订阅，不看有没有 session），
 * 所以把一轮消息按真实形状写进 store，面板会用**真实组件**渲染：多栏由 `agentKind`
 * 分栏（`MultiAnswers`）、`synthesis` 那条单独走合成气泡、工具痕迹收成 chip。
 * 现场不需要模型可用、不需要等流式——这是演示，不是评测。
 *
 * 消息形状的三条硬约定（写错了面板会静默渲染成单栏或空白）：
 * 1. 一轮 = 一条 `user` + 若干条 `assistant`（各自不同 `agentKind`）；
 * 2. 总结条 `agentKind` 必须是 `synthesis`，它被 `groupAnswerRuns` 从分组里排除、
 *    单独渲染成「合议」气泡；
 * 3. 各栏按 **400ms 间隔依次到达**——同题并答的观感靠这个节奏，一次全放出去
 *    就又变成「摆好的截图」。
 *
 * ## 边界
 *
 * - 只在 URL 显式带 `?demoCopilot=draft` 时触发；正常办案路径零副作用。
 * - 不写后端、不建会话：`messages` 是纯前端状态，刷新即回到真实面板。
 * - 动态 import（`launch` / `store`）：copilot 是懒 chunk，这里抢静态依赖会把
 *   整个面板拖进壳层的首屏包。
 */

import { useEffect, useRef } from 'react'

import { useLocation, useSearchParams } from 'react-router'

/** 各栏到达间隔：同题并答的节奏 */
const LANE_GAP_MS = 400

/** 四路 agent 的立场（与产品里真实的 agent 分栏同构：业务口径不同，回答自然不同） */
const LANES: ReadonlyArray<{ kind: string; label: string; body: string }> = [
  {
    kind: 'legal-elements',
    label: '要件检索派',
    body: `**诉讼请求已按要件对齐**

- 请求权基础：《民法典》第 595 条（买卖合同）、第 577 条（继续履行）、第 585 条（违约金）
- 管辖：采购合同第八条约定「供方所在地」，即广州市黄埔区人民法院（P5 第 8 条）
- 缺失要件：无——合同、交付、对账、催告四段链条完整

建议诉请写法与律所现用起诉状一致：本金 → 违约金 → 诉讼费负担，三项单列。`,
  },
  {
    kind: 'evidence',
    label: '证据支撑派',
    body: `**14 组证据与事实逐句对应**

- 合同关系：P1–P5 采购合同（证据 1）
- 交付事实：6 张送货单 P10–P15 + 出库单 P16–P17 + 物流签收 P18–P20（证据 4–6）
- 欠款确认：P33 第 6 行「三个结算期一共386,000」（证据 9，双引擎已核定）
- 金额扣减：P38 折让协议 8,000、P40 银行回单 30,000（证据 12、10）

⚠️ 事实与理由里「被告仅支付 30,000 元」必须与 P40 回单日期（2026-06-28）一致，别写成 7 月。`,
  },
  {
    kind: 'amount',
    label: '金额核算派',
    body: `**本息核算（以原件为准）**

| 项目 | 金额 | 依据 |
|---|---|---|
| 对账确认货款 | 386,000.00 | P33 第 6 行 |
| 质量折让 | −8,000.00 | P38 折让协议 |
| 已收款项 | −30,000.00 | P40 银行回单 |
| **欠付本金** | **348,000.00** | — |
| 违约金（暂计） | 26,928.87 | 合同第 4 条 日万分之五 |
| **标的合计** | **374,928.87** | 与保全申请、一张网三处一致 |

三个数字必须在起诉状／计算表／保全申请书里逐字一致，任何一处差一分都会被当庭问到。`,
  },
  {
    kind: 'form',
    label: '形式合规派',
    body: `**出稿格式校验（对照律所现行模板）**

- 首部：原告／被告各带「地址 + 统一社会信用代码」
- 诉讼请求：中文序号「一、二、三、」，末尾单列「以上暂合计」
- 事实与理由：二级标题 + 分段叙述，金额写阿拉伯数字并带千分位
- 尾部：「此致 → 法院全称 → 具状人 → 年月日」

缺项只有一处：原告法定代表人姓名（可在项目页补）。其余可直接出稿。`,
  },
]

/**
 * 律师看完四栏后的第二句：**这一步就是「总结输出的交互」**。
 *
 * 为什么必须再发一句话、而不是直接追加一条 assistant：面板的轮次是按 user 切分的
 * （`groupAnswerRuns`：user 开头新起一组，非 user 并入上一组）。上一组已经有四栏，
 * 直接把合议结论塞进去会变成第五栏；而 `agentKind: 'synthesis'` 那条是被
 * 「评审管线」专用渲染吃掉的（真实流程里合议由 ReviewPanel 出，不走消息气泡），
 * 手工塞进去会被静默丢弃——两个坑都试过。所以让律师说一句「合成、出稿」，
 * 合议结论作为**普通回答**回到单栏气泡里，形状与真实产品一致。
 */
const MERGE_ASK = `四份意见都看了。按要件与金额口径合成一稿，直接出起诉状。`

/** 合议 + 出稿：作为第二轮的普通回答渲染 */
const SYNTHESIS = `四路意见一致，可以出稿。合议结论：

**1）一并出具三份文书**：《民事起诉状》《货款与违约金计算明细表》《财产保全申请书》，
金额口径统一为 374,928.87 元（本金 348,000.00 + 违约金 26,928.87）。

**2）唯一需要人拍板的一处**：违约金暂计天数（合同第 4 条日万分之五，自 2026-06-20 起算）。
计算表按 154 天出，起诉状写「暂计至实际清偿之日」。

**3）已按律所传统起诉状版式出稿**，可直接下载 .docx 再编辑：

- [传统起诉状（恒晟五金诉雅居家具）V1.docx](/api/v1/demo/litigation/draft-doc)  // privacy-allow

证据清单 14 组、明细 45 页已与正文逐句对齐，无需再补。`

/** 律师那句提问（引用预处理坐标，与第 1 步的 P1/P33/P38 对得上） */
const QUESTION = `按预处理材料起草三份文书：民事起诉状、货款与违约金计算明细表、财产保全申请书。
引用坐标：P1–P5 采购合同（月结60天、日万分之五）、P33 第 6 行微信对账 386,000、P38 折让 8,000、P40 银行回单 30,000。
标的 374,928.87，管辖按合同第八条（供方所在地）。`

function projectIdFromPath(pathname: string): number | null {
  const hit = /^\/projects\/(\d+)/.exec(pathname)
  return hit ? Number(hit[1]) : null
}

export function CopilotDraftSeed() {
  const { pathname } = useLocation()
  const [params] = useSearchParams()
  const armed = params.get('demoCopilot') === 'draft'
  /**
   * 幂等判据放在**store 里**而不是组件里（`useRef`）。
   *
   * 坑是这样踩到的：StrictMode 下 effect 会「挂载 → 清理 → 再挂载」跑两遍。
   * 用组件内的 ref 挡重复，第二次挂载一看「演过了」直接返回，而第一次那轮的定时器
   * 已经被清理函数取消——结果是**一句都没送进去**，还不报错（静默失败）。
   * 改成「看 store 里有没有本轮的提问」：重入时会看到已有内容直接跳过，
   * 而第一次那轮的定时器**不取消**（它只有两秒多，写的是演示态）。
   */
  const playingRef = useRef(false)

  useEffect(() => {
    if (!armed || playingRef.current) return
    playingRef.current = true

    const contractId = projectIdFromPath(pathname)

    // 延后一拍再动 store / 派发唤起事件：effect 同步阶段里改状态 + 让壳层挂载面板，
    // React 会报「Attempted to synchronously unmount a root while React was already rendering」。
    window.setTimeout(() => void (async () => {
      const [{ openCopilot }, { useCopilot }] = await Promise.all([
        import('@/features/copilot/launch'),
        import('@/features/copilot/store'),
      ])
      // 已经在演（或上一轮还在）：不再重放，避免插进两遍提问
      if (useCopilot.getState().messages.some((m) => String(m.id ?? '').startsWith('demo-q-'))) {
        openCopilot(contractId ? { origin: 'contract', refId: contractId, title: '恒晟五金诉雅居家具买卖合同纠纷' } : undefined)  // privacy-allow
        return
      }

      const stamp = Date.now()
      const base = {
        role: 'assistant' as const,
        serverId: undefined,
        createdAt: stamp,
      }

      // 先把「律师提问」摆上，再把各栏依次送达——一次全放出去就又是摆好的截图
      useCopilot.setState({
        messages: [{ id: `demo-q-${stamp}`, role: 'user', content: QUESTION, createdAt: stamp }],
        streaming: true,
        lastError: null,
      })
      openCopilot(contractId ? { origin: 'contract', refId: contractId, title: '恒晟五金诉雅居家具买卖合同纠纷' } : undefined)  // privacy-allow

      LANES.forEach((lane, idx) => {
        window.setTimeout(() => {
            const current = useCopilot.getState().messages
            useCopilot.setState({
              messages: [
                ...current,
                {
                  ...base,
                  id: `demo-lane-${lane.kind}-${stamp}`,
                  content: `### ${lane.label}\n\n${lane.body}`,
                  agentKind: lane.kind,
                  createdAt: stamp + (idx + 1) * LANE_GAP_MS,
                },
              ],
            })
          }, (idx + 1) * LANE_GAP_MS)
      })

      // 第二轮：律师要求合议出稿 → 面板以单栏回答给出结论与文书链接
      window.setTimeout(
          () => {
            const current = useCopilot.getState().messages
            useCopilot.setState({
              messages: [
                ...current,
                {
                  id: `demo-q2-${stamp}`,
                  role: 'user',
                  content: MERGE_ASK,
                  createdAt: stamp + (LANES.length + 1) * LANE_GAP_MS,
                },
                {
                  ...base,
                  id: `demo-synthesis-${stamp}`,
                  content: SYNTHESIS,
                  createdAt: stamp + (LANES.length + 2) * LANE_GAP_MS,
                },
              ],
              streaming: false,
            })
            // 面板默认跟随到底部；四栏在窄面板里是竖排的，不滚回本轮开头就只剩尾巴
            window.setTimeout(() => {
              // 本轮是 store 里唯一的一轮（进入页面时 messages 被整轮替换），滚到顶 = 回到提问
              document.querySelector<HTMLElement>('[data-copilot-scroll]')?.scrollTo({ top: 0, behavior: 'smooth' })
            }, 120)
          },
          (LANES.length + 1) * LANE_GAP_MS,
      )
    })(), 0)
  }, [armed, pathname])

  return null
}
