/**
 * 收件箱卡片墙的列数与断点表 —— **唯一来源**。
 *
 * ═══ 为什么单独一个文件 ═══
 * 列数这件事有两个消费方：CSS（栅格类名）与测试（断言列数上限）。阈值一旦
 * 在类名里写一份、在测试里再抄一份，改卡片最小宽就会静默漂移——本仓库
 * `reader/layout.ts` 与 `deal-detail/DealDocLayout.tsx` 都为这件事留过教训注释
 * （"断点表必须只有一个来源，写死会漂移"）。所以阈值算在这里，类名也从这里出。
 *
 * ═══ 为什么用容器查询而不是 `auto-fill` ═══
 * `grid-cols-[repeat(auto-fill,minmax(300px,1fr))]`（材料包卡片墙现在的写法）
 * 没有任何列数上限：1920px 出 5 列、2560px 出 7 列、3440px 出 11 列。材料包侧
 * 就先这么放着（本文件不碰它），但收件箱的诉求是**2–5 列自适应，最多 5 列**，
 * 所以这里用显式容器断点把顶上那一档钉死。
 *
 * 容器查询的落点必须是「知道自己有多宽」的元素：`InboxList` 的滚动容器加了
 * `@container`，列数就按它自己的净宽算，而不是按视口。这一点在本仓库是硬惯例——
 * Bot 并排面板与分屏窗口都会把内容区压窄而视口依旧很宽（见
 * `features/home/calendar-density.ts` 与 `reader/use-reader-screen.ts` 的同款注释）。
 */

/** 卡片最小可读宽度：低于它，主题两行也装不下几个字，再挤就该退回列表了 */
export const CARD_MIN_WIDTH = 300

/** 卡片间距（与栅格类名里的 `gap-3` 必须一致） */
export const CARD_GAP = 12

/**
 * 栅格自身的左右内边距（`px-4` = 16px × 2）。
 *
 * 必须算进断点：`@container` 挂在不带内边距的滚动容器上，量到的是 W；而卡片是
 * 放在**带 `px-4` 的栅格**里的，实际可用宽只有 W − 32。漏掉这 32px，临界宽度上
 * 卡片会比 `CARD_MIN_WIDTH` 窄一截（实测 284 而非 300）——契约写着「低于 300 就
 * 该退回」，代码却是 284 也算合格，这种偏差不会报错，只会慢慢变难看。
 */
export const CARD_GRID_PAD_X = 16

/** 列数硬上限。再宽也不再加列——一屏 6 列以上，眼睛就要走 Z 字了 */
export const CARD_MAX_COLS = 5

/**
 * 卡片墙是否成立的最小容器净宽。
 *
 * ⚠️ 目前**没有生产调用方**：真正决定列数的是下面的 `INBOX_CARD_GRID_CLASS`
 * （纯 CSS 容器查询，零 JS）。这里保留纯函数是因为它是同一套阈值的**可测模型**
 * ——`view-fit.test.ts` 用它独立复算类名里的数字，改常量忘改类名会当场红。
 * 将来若给收件箱补键盘导航（↑↓ 需要知道列数），直接用它，不要再抄一份。
 */
export const CARD_WALL_MIN_WIDTH = CARD_MIN_WIDTH * 2 + CARD_GAP + CARD_GRID_PAD_X * 2

/**
 * 某个容器净宽下能放几列卡片。
 *
 * 纯函数、无 DOM 依赖，因此可以在默认的 node 环境里直接测边界——这是本仓库
 * 对"布局数学"的一贯做法（`reader/layout.ts` 的 `maxColsAllowed` 同款）。
 */
export function cardColsForWidth(width: number): number {
  // 0 / NaN / 负数 = 还没量到（首帧、jsdom 无布局）。按 1 列返回，调用方据此
  // 判断"不要用这个数做决策"，而不是把它当成"真的很窄"。
  if (!Number.isFinite(width) || width <= 0) return 1
  // 先扣掉栅格左右内边距，再按「卡片最小宽 + 间距」分列
  const usable = width - CARD_GRID_PAD_X * 2
  const cols = Math.floor((usable + CARD_GAP) / (CARD_MIN_WIDTH + CARD_GAP))
  return Math.max(1, Math.min(CARD_MAX_COLS, cols))
}

/**
 * 容器够不够宽摆卡片墙（两列起步）。
 *
 * 不够宽时**不强行改形态**，只由调用方决定退回行列表还是单列卡片——本文件
 * 不替产品做这个决定。
 */
export function fitsCardWall(width: number): boolean {
  if (!Number.isFinite(width) || width <= 0) return false
  return cardColsForWidth(width) >= 2
}

/**
 * 卡片墙的栅格类名。断点由 `CARD_MIN_WIDTH` / `CARD_GAP` 推出，每一档恰好
 * 让卡片宽 ≥ 300px：
 *
 * | 档位 | 触发净宽 | 该档卡片宽 |
 * |:--|:--|:--|
 * | 1 列 | < 644        | 容器全宽 − 32（窄屏，见卡片里的紧凑形态） |
 * | 2 列 | ≥ 644        | (644−32−12)/2  = 300 |
 * | 3 列 | ≥ 956        | (956−32−24)/3  = 300 |
 * | 4 列 | ≥ 1268       | (1268−32−36)/4 = 300 |
 * | 5 列 | ≥ 1580       | (1580−32−48)/5 = 300 |
 *
 * 四个阈值都是 `cols × CARD_MIN_WIDTH + (cols−1) × CARD_GAP + 2 × CARD_GRID_PAD_X`，
 * 与 `cardColsForWidth` 逐位对齐——`view-fit.test.ts` 会同时验函数与类名，改常量
 * 而忘改类名会当场红。
 *
 * 顶档就是 5 列，再宽也不加列（`CARD_MAX_COLS`）。
 *
 * ⚠️ 依赖容器：父级必须有 `@container`（`InboxList` 的滚动容器已加）。
 * `@container` 隐含 `contain: layout style inline-size`，会让该元素成为
 * `position: fixed` 后代的包含块——`InboxList` 里没有 fixed 后代（附件预览走
 * Radix portal 到 body，消息抽屉是它的**兄弟**节点），所以安全。别把这个类挂到
 * `DESK_SURFACE_CLASS` 或页面根节点上。
 */
export const INBOX_CARD_GRID_CLASS =
  'grid gap-3 grid-cols-1 @min-[644px]:grid-cols-2 @min-[956px]:grid-cols-3 @min-[1268px]:grid-cols-4 @min-[1580px]:grid-cols-5'
