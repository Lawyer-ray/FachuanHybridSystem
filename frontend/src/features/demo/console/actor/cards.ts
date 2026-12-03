/**
 * 幕前过场卡（title card）的数据表——**一声明就生效，删掉这一条就回到今天的行为**。
 *
 * ## 它是什么
 *
 * 按 ▶ 播一幕时，先在全屏亮一张**静止**的卡（一张旧工具的图 + 一句话 + 一对「以前 / 现在」），
 * 同时幕首路由已经在卡背后开始加载。主持人讲完、点一下，卡散场，真页面已经画好了。
 *
 * ## 每张卡只讲一件事：问题 → 这一幕当场解决
 *
 * 卡的结构是固定的一拍：
 *
 * ```
 * 以前  ✕  点开、旋转、改名、再转成字      ← 执业律师真干过的那一步
 * 现在  ✓  点一次自动分段，歪的自己正      ← 紧接着播放的动画就演这个
 * ```
 *
 * `after` **必须与这一幕的动作对得上**（cue 里点了哪个按钮、屏幕上会出现什么）。
 * 卡上说完「现在点一次就自正」，紧接着动画里光标就得真的去点那一下——观众不会记得
 * 卡片上的句子，但会记得「说的」和「演的」对不对。
 *
 * ## 它不是什么（这三条决定它会不会被判成 PPT）
 *
 * 1. **不是幻灯片**：卡上只有「一张图 + 一句话 + 一对以前/现在」，**不许出现条目列表**。
 *    以前/现在 是**一对**（一苦一解），不是三点清单；变成「三点 + 配图」就是被禁的那个东西。
 * 2. **不是动画片**：卡没有任何时间线、不自己前进、不耗时——站多久由主持人讲多久决定。
 * 3. **不是独立页面**：必须是 SPA 浮层。做成 `/demo-litigation/act-1.html` 那种静态页的话，
 *    点「开始」要先导航一次，空白屏不是消失了、而是从卡前面挪到了卡后面。
 *
 * ## 内容纪律
 *
 * - `headline` 写**过去的状态**，不写「我」：这是产品的口吻，不是个人忏悔录。
 *   「以前这一叠纸，是一页页转正的」比「我以前…」更稳——现场是由团队讲产品，不是讲自己多苦。
 * - `after` 不许把**已经自动化**的能力写成手工动作。第 4 幕法院短信就是全自动的：
 *   写成「贴进那一栏」既不是产品做的事，也会让评委以为是人在贴。
 * - **正文里不许出现具体数字**（`45 页` / `3 小时` / `6 处`）：编一个凑巧好看的数字，
 *   评委追问一句「怎么算的」就全崩；屏幕上真有的数字留给产品页面自己去说。
 *   `ActCard.dom.test.tsx` 里有一条守着这件事，别绕过它。
 * - `art` 只允许纯 SVG（见 `ActCardArt.tsx`），不许外链图片、不许动图；**画旧工具的现场**，
 *   不画流程图、不画「图标 + 箭头 + 短语」的信息图。
 */

export interface ActCardContrast {
  /** 以前的麻烦：一句，≤ 18 字，写具体动作（点开 / 改名 / 抄一遍），不写抽象名词 */
  before: string
  /** 这一幕怎么解决：一句，≤ 18 字，必须与紧接播放的动画对得上 */
  after: string
}

/** 插图键（`ActCardArt.tsx` 一一对应） */
export type ActCardArtKey =
  | 'paper-stack'
  | 'repeat-typing'
  | 'returned-check'
  | 'sms-copy'
  | 'empty-archive'
  | 'deadline-calendar'

export interface ActCardSpec {
  /** 挂在 `Act.id` 上（见 `acts.ts`） */
  actId: string
  /** mono 小字：第几幕 · 叫什么 */
  eyebrow: string
  /** 一句话，第一人称。**行内可以写 `\n`**：投影上折在哪一行是设计好的，不交给浏览器按宽度猜 */
  headline: string
  /** 一苦一解，就两行 */
  contrast: ActCardContrast
  /** 底部旁白，可选（也要按「不许数字」的规矩写） */
  footnote?: string
  /** 静态插图 */
  art: ActCardArtKey
  /** 「开始」旁边那行小字 */
  hint: string
}

/** 幕前过场卡注册表：六幕各一张，**顺序与 `acts.ts` 一致**（读数的人不用来回跳）。 */
export const ACT_CARDS: readonly ActCardSpec[] = [
  {
    actId: 'preprocess',
    eyebrow: '第一幕 · 材料预处理',
    headline: '以前这一叠纸，\n是一页页转正、改名的',
    contrast: {
      before: '点开、旋转、改名、再转成能用的字',
      after: '点一次自动分段，歪的自己就正了',
    },
    footnote: '切错一段，还得回头翻回原纸去对。',
    art: 'paper-stack',
    hint: '点任意处，或按 ▶',
  },
  {
    actId: 'intake-oa',
    eyebrow: '第二幕 · 立案与委托',
    // 投影上每行控制在 12 个汉字（见 ActCard.tsx 的 68px 注释）：这一句原写到 13 字会被
    // 浏览器自己折成「……各 / 打一遍」，所以在这里按语义断成三行。
    headline: '同一个当事人，\n以前要在三个地方\n各打一遍',
    contrast: {
      before: '利冲靠记性，挨个问一圈才敢说不冲突',
      after: '案子名打进去，当事人与利冲当场给结论',
    },
    footnote: '命中会连案号、负责人一起指出来，接不接由人定。',
    art: 'repeat-typing',
    hint: '点任意处，或按 ▶',
  },
  {
    actId: 'seal-court',
    eyebrow: '第三幕 · 回传与立案',
    headline: '客户盖章回传的那一叠，\n以前得一张张翻着核',
    contrast: {
      before: '缺页、盖歪、金额对不上，全凭眼睛',
      after: '它先核一遍，改在哪、改了多少并排摊开',
    },
    footnote: '提交那一下仍然留给人——机器不代点。',
    art: 'returned-check',
    hint: '点任意处，或按 ▶',
  },
  {
    actId: 'court-sms',
    eyebrow: '第四幕 · 法院送达',
    headline: '法院短信一到，\n以前的活就得先停下',
    contrast: {
      before: '抄案号、下文书、改名，再转发一遍',
      after: '短信一到就自己落卷，不用人动手',
    },
    footnote: '解析、抓文书、进案卷、推客户，都是它自己走完。',
    art: 'sms-copy',
    hint: '点任意处，或按 ▶',
  },
  {
    actId: 'archive',
    eyebrow: '第五幕 · 结案归档',
    headline: '归档这件事，\n以前总拖到最后一刻',
    contrast: {
      before: '文件夹里有什么、缺了哪页，全靠猜',
      after: '扫一遍就知道缺什么、该归到哪一格',
    },
    footnote: '卷宗与模板文书一起出，不用再拼一遍。',
    art: 'empty-archive',
    hint: '点任意处，或按 ▶',
  },
  {
    actId: 'renewal',
    eyebrow: '第六幕 · 保全续封',
    headline: '保全到期日，\n以前是记在自己的日历上',
    contrast: {
      before: '一忙就忘，忘了那一次保全就白做',
      after: '到期前把稿子写好，要素已经填上',
    },
    footnote: '机器只出稿；签不签、怎么递，还是人定。',
    art: 'deadline-calendar',
    hint: '点任意处，或按 ▶',
  },
]

/** 取这一幕的过场卡；没登记返回 null（= 照今天的方式直接开演） */
export function cardForAct(actId: string): ActCardSpec | null {
  return ACT_CARDS.find((card) => card.actId === actId) ?? null
}
