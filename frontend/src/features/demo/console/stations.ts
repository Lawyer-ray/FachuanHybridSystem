/**
 * 诉讼线演示的**站表**——全场唯一节奏来源。
 *
 * ## 为什么 station 带真实路径
 *
 * 这次演示的形态是「真机演示」：除了 4 个产品里没有的展示帧和 3 个外部系统
 * mock 页，其余各站都是**真路由 + 真组件**。所以每一站除了讲稿与预算，
 * 还要带上「去哪个真页面」——遥控条按 path 直接 window.location.assign 过去。
 *
 * ## 时间口径
 *
 * `seconds` 是**讲解预算**，不是播放时长：站内动效一律秒级，剩下的时间留给人讲。
 * 合计 215 秒；加上开场页 15 秒与收尾页 20 秒，全场 250 秒 ≈ 4:10，
 * 到 4:30 收口还剩 20 秒冗余（5 分钟的场次留 50 秒）。
 */

export type StationKind = 'scene' | 'skip'

export interface Station {
  id: string
  /** 站号与名字，如 `① 读纸` */
  label: string
  /** 一句话说这一站在演什么 */
  caption: string
  /** 主持人要讲的稿（≤40 字；只显示，不朗读） */
  cue: string
  /** 讲解预算（秒） */
  seconds: number
  /** 真页面路由；null = 这一站没有独立页面（首页弹窗 / 时间跳板） */
  path: string | null
  kind: StationKind
}

/** 素材包里的案件 id 占位：演示库 seed 会把恒晟五金建在 1 号 */  // privacy-allow
export const DEMO_CONTRACT_ID = '1'
export const DEMO_CASE_ID = '1'

export const STATIONS: Station[] = [
  {
    id: 'prep',
    label: '① 读纸',
    caption: '45 页混装 → 15 类 33 份 · 双引擎 · 行级核验',
    cue: '45 页混装拆成 33 份；两个引擎读得不一样的地方，它自己标出来。',
    seconds: 38,
    path: `/material-prep/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'project',
    label: '② 写纸',
    caption: '抽 12 项要素建案 · 利冲预检 · 半风险收费',
    cue: '案子是抽出来的，利冲先过闸，合同是生成的。',
    seconds: 28,
    path: null,
    kind: 'scene',
  },
  {
    id: 'backoffice',
    label: '②b 后台',
    caption: '所函送用印 · 邮箱到账扫描 · 申请开票',
    cue: '手续和钱，后台自己跑。',
    seconds: 22,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'evidence',
    label: '③ 回源',
    caption: '证据 14 组 · 锚点回到原件第几页第几行',
    cue: '它说的每一句，都能指回原件第几页第几行。',
    seconds: 14,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'verify',
    label: '④ 验纸',
    caption: '回传 14 页 vs 发出 15 页 · 6 处缺陷 · 多 agent 处置',
    cue: '客户只改了一处，还有两处没改；退不退、退几份，四个模型各给一套。',
    seconds: 42,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'court',
    label: '⑤ 递纸',
    caption: '一张网 21 字段全部填报 · 停在预览页',
    cue: '21 个字段都填好了，就差他点那一下——我们不代点。',
    seconds: 14,
    path: `/bank-litigation/${DEMO_CASE_ID}`,
    kind: 'scene',
  },
  {
    id: 'skip-served',
    label: '⏭ 受理',
    caption: '第 3 天 · 法院受理并短信送达',
    cue: '',
    seconds: 3,
    path: null,
    kind: 'skip',
  },
  {
    id: 'delivery',
    label: '⑥ 送达',
    caption: '一张网抓取中 → 收件箱 → 四步/五步流程 → 微信 → 转发',
    cue: '法院的东西自己进案卷，自己推到律师微信。',
    seconds: 33,
    path: '/material-prep',
    kind: 'scene',
  },
  {
    id: 'skip-closed',
    label: '⏭ 结案',
    caption: '两个月后 · 调解结案',
    cue: '',
    seconds: 3,
    path: null,
    kind: 'skip',
  },
  {
    id: 'archive',
    label: '⑦ 归档',
    caption: '5 类产物一次成型 · 20 项清单 · 停在交 OA 前',
    cue: '卷宗是长出来的，不是拼出来的。',
    seconds: 18,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
]

/** 讲解预算合计（秒） */
export const TOTAL_SECONDS = STATIONS.reduce((n, s) => n + s.seconds, 0)
