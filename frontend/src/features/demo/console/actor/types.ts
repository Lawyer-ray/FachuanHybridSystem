/**
 * 「一幕一个按钮」的剧本类型：每一幕 = 若干**分镜（cue）**，按顺序自动播放。
 *
 * 设计底线（改这里之前先读）：
 * 1. **每一拍都必须可缺省**：页面结构随时会变，某个选择器找不到时只能记一条 note 然后继续，
 *    绝不能让演示卡死。所以 cue 的 `target` 允许同时给 selector 与中文文案兜底。
 * 2. **不搬业务逻辑**：cue 只做「移过去 / 点一下 / 打几个字 / 等一会儿 / 调一次演示接口」，
 *    真实结果一律由页面自己去请求后端产生——演示要证明的是「系统能做」，不是「脚本能演」。
 * 3. **等待要能被打断**：所有 `wait` 都走带令牌的 sleep，用户按胶囊或动真鼠标即刻作废。
 */

import type { DemoRunAction } from '../stations'

/** 目标定位：优先 selector，其次按可见文案（比 nth-of-type 稳，中文界面里文案就是最好的钩子）。 */
export interface CueTarget {
  /** CSS 选择器；给了就先用它 */
  selector?: string
  /** 按可见文案找元素（button / [role=button] / a 里包含这段文字） */
  text?: string
  /** 命中多个时取第几个（默认 0） */
  nth?: number
}

export type Cue =
  /** 跳到某一幕的落地路由（在幕首几乎总有一条） */
  | { kind: 'goto'; path: string | ((ids: ActRouteIds) => string); note: string }
  /**
   * 光标飞过去点一下（真实 DOM click，会触发 React 处理器与真接口）。
   *
   * 两个只给「开关型按钮」的保险：
   * - `skipIfExpanded`：目标已经是 `aria-expanded=true` 就不点。现场重演同一幕时，
   *   上一次留下的展开态会让这一下把它**收起来**（演成了「点开」的反面）。
   * - `optional`：找不到目标就静默往下走（不写「没找到目标，跳过」），并且只等 1.5s。
   *   用在「上一次已经点过、这次可能已经不存在」的那一拍（比如展开全部的按钮）。
   */
  | {
      kind: 'click'
      target: CueTarget
      note: string
      settle?: number
      skipIfExpanded?: boolean
      optional?: boolean
    }
  /** 往输入框里逐字打字（走原生 setter，React 受控组件才认） */
  | { kind: 'type'; target: CueTarget; text: string; note: string }
  /** 原地等（页面正在真跑：生成卷宗 / 解析短信 / 归档 …） */
  | { kind: 'wait'; ms: number; note: string }
  /** 直接调演示接口（仅限「本来就要等 20–40s」的三处：自动分段 / 归档生成 / 短信提交） */
  | { kind: 'call'; action: DemoRunAction; note: string }
  /** 把某个区域滚到视野中间（讲「机器人说了什么」之前必备） */
  | { kind: 'scroll'; target: CueTarget; note: string }
  /** 敲一个键（Escape 关弹窗：演完一幕要留给下一幕一个干净的页面） */
  | { kind: 'press'; key: string; note: string }
  /**
   * 拖一份文件进材料区。两种落地方式：
   *
   * - `reusePack: true`（**现在第 1 幕用的**）：只演拖拽，不真上传，松手后直接进
   *   `ids.packId`（种子包）。真上传每跑一遍就往收件箱里多一封同名消息（彩排 12 次 = 12 封，
   *   包 id 一路涨到 86），而"秒出结果"靠的是拆分任务复用，跟这条新消息毫无关系。
   *   开演前 `reset` 已把种子包草稿清回「未切分」，所以画面依然是"刚拖进来的原件"。
   * - 不给 `reusePack`：**真上传**（fetch 取字节 → POST /api/v1/inbox/messages/upload），
   *   成功后就地跳到返回的材料包。fileUrl 用后端 /media 下那份 45 页扫描件，保证与
   *   已算好的拆分任务同名同页数，点「自动分段」时能命中复用。
   */
  | { kind: 'drag'; filename: string; note: string; fileUrl?: string; subject?: string; reusePack?: boolean }

export interface Act {
  /** 幕号（1 起，显示成 3/9） */
  no: number
  id: string
  /** 胶囊上的一句话标题 */
  title: string
  /** 幕首落地路由（可以是函数：要用运行时拿到的 contractId / packId） */
  route: (ids: ActRouteIds) => string
  cues: Cue[]
}

export interface ActRouteIds {
  contractId: number | string
  packId: number | string
  caseId: number | string
}

export interface ActorCursorState {
  x: number
  y: number
  /** 点击涟漪的触发序号：每次真点 +1，光标组件据此重放动画 */
  pulse: number
}
