# 前端设计规范（DESIGN.md）

> **这份文件的地位**：与「文件 >450 行禁止」同级的前端硬规范。
> 机器可检的部分由 `pnpm lint` 强制（见 §6），人工判据由 review 守。
> 令牌定义在 `src/index.css` 的 `@theme`，**改标尺 = 改这份文件 + 改 `@theme`，两处必须同一次提交**。

## 0. 为什么会有这份文件

改造前实测：`text-[…px]` **2,222 处**、`rounded-[…px]` **790 处**、44 个文件直接硬编码
`text-red-600` / `bg-emerald-50` 这类状态色。字号出现 **22 种**取值，其中 94% 挤在
10–13px 之间、彼此相差 0.5px。

那不是设计，是**逐次手调的残留**：每个页面各自发明一次，翻两页就能看出不是一个人做的。
一致性不是审美问题——同一个「逾期」在三个页面是三种红，用户不会说"配色不一致"，
只会说"看着不专业"。

所以规范解决的不是"好不好看"，是**"同一个东西只有一个写法"**。

## 1. 字号：8 档，不许有第九档

> **选值口径（2026-12-06 第三次校准，以此为准）**：每一档都 **≤ main 的对应值**。
> main 的实测骨架是 10.5 / 11 / 11.5 / 12 / 12.5（合计 78%），半档一律向下取整，
> 所以全站最多比 main 小 0.5px、绝不会更大。**不要为了"统一"再把大字档往上取整**——
> 第一版这么干过，页面标题 +2、项目名 +1.5、金额 +1.5，体感立刻变成"字号整体变大"。
>
> **不做乘法密度开关**：`calc(13px * var(--x))` 一旦变量缺失，font-size 整条失效并
> 回退 16px，全站文字同时放大且无报错。要整体缩放就改这 8 个字面值。
>
> **归并口径（2026-12-06 修正一次）**：区间取**众数**，不取上界。
> 第一版把 21/22/23 归到 23、14.5–17 归到 16，结果全站总量小了 592px，
> 但**页面标题 +2、项目名 +1.5、金额 +1.5** —— 恰好是最显眼的三个元素，
> 体感就成了"字号整体变大"。大字号档宁可偏小，因为它们的放大效应是乘性的。

| 类名 | 值 | 用途 | 存量对应（改造时自动映射） |
|---|---|---|---|
| `text-micro` | 10px | 徽标、角标、极小注脚 | 8.5 / 9 / 9.5 / 10 / 10.5 |
| `text-meta` | 11px | **元信息主力档**：标签、时间、副行 | 11 / 11.5 |
| `text-small` | 12px | 次要正文、紧凑列表 | 12 / 12.5 |
| `text-body` | 13px | 正文默认档 | 13 / 13.5 / 14 |
| `text-lead` | 14px | 段落引导、卡片标题、项目名 | 14.5 / 15 / 15.5 / 16 / 17 |
| `text-title` | 18px | 区块标题 | 18 / 19 |
| `text-display` | 21px | 页面标题 | 21 / 22 / 23 |
| `text-hero` | 26px | 首屏大标题（全站个位数） | 24+ |

**规则**

1. 禁止 `text-[Npx]`（含 `text-[1.05rem]`）。需要第九档 → 先改这份文件，讲清为什么现有 8 档不够。
2. 字重、行高**不在标尺内**，由使用处显式写 `font-medium` / `leading-relaxed`。
3. 同一个列表里，主行与副行的字号只能取 `body / small`、`body / meta` 两种配对，不许出现第三种。

## 2. 圆角：5 档

| 类名 | 值 | 用途 |
|---|---|---|
| `rounded-tag` | 4px | 标签、徽标、代码块 |
| `rounded-ctl` | 6px | **控件**：按钮、输入框、下拉触发器 |
| `rounded-card` | 8px | **卡片**：列表行容器、信息卡 |
| `rounded-panel` | 12px | 面板：弹窗、抽屉、侧栏容器 |
| `rounded-pill` | 999px | 药丸：状态徽标、分段控件 |

**规则**：禁止 `rounded-[Npx]`。嵌套时**内层等于外层减 2px 的规则不成立**——内层直接取它自己那一档（视觉越深越小是错觉，越深越乱才是真的）。

## 3. 颜色：只准用语义令牌

已有令牌（`src/index.css`）：`background` `foreground` `card` `muted` `border` `primary`
`destructive`，状态色五对：

| 用途 | 文字（小字必须用这列） | 底色 | 图标 / 描边 / 填充 |
|---|---|---|---|
| 成功 / 完成 | `text-status-green-fg` | `bg-status-green-bg` | `text-status-green` / `border-status-green` |
| 提醒 / 待办 | `text-status-yellow-fg` | `bg-status-yellow-bg` | `text-status-yellow` / `border-status-yellow` |
| 危险 / 逾期 | `text-status-red-fg` | `bg-status-red-bg` | `text-status-red` / `border-status-red` |
| 信息 / 进行中 | `text-status-blue` | `bg-status-blue-bg` | `text-status-blue` / `border-status-blue` |
| 特殊 / 已归档 | `text-status-purple` | `bg-status-purple-bg` | `text-status-purple` / `border-status-purple` |

**为什么文字要单独一档（`-fg`）**：主色是给图标和描边的，不是给小字的。
实测 `#eab308` 在**白底上只有 1.92:1**、`#22c55e` 2.28:1、`#ef4444` 3.76:1，都低于
WCAG AA 的 4.5:1；而这三个色原本是对应 `amber-700 / emerald-700 / red-700` 的用途。
第一版规范直接写「`text-status-yellow` 当提醒文字」，把全站 136 处 10–12px 小字压到
看不清——**这是规范自己的缺陷，不是执行走样**。现在 `-fg` 档分别取
`#9c5d07 / #15803d / #b91c1c`，暗色下反向提亮（`status-yellow-fg` 2026-12-28 从 `#a16207`
加深到 `#9c5d07`：原值在 `--muted` 上只有 4.48:1，新值 `--muted` 4.80 / 白卡 5.27 / `--status-yellow-bg` 5.10:1）。
`muted-foreground` 2026-12-28 从 `#71717a` 加深到 `#6b6b73`：on `--muted` 4.40 → 4.81:1、
on `--card` 4.83 → 5.28:1；`destructive` 从 `#ef4444` 加深到 `#dc2626`：on `--card` 3.76 → 4.83:1
（`--status-red` 是独立令牌，仍为 `#ef4444` 未动）。
blue / purple 主色本身 5.17 / 5.70:1 已达标，不设 `-fg`，避免多出一档没必要的分叉。

发丝线令牌 `border-light`：浅色 `#d4d4d8`（zinc-300，对白卡 1.48:1 ≥1.3；原 `#f4f4f5` 只有
1.10:1，2026-12-28 按对比度契约调深）、暗色 `oklch(0.31 0.015 270)`（暗色与 `--card` 实算
1.32:1 ≥1.3；此前暗色与 card 同为 0.22，所有 `border-t border-border-light` 节间线在深色下消失）。
**取舍**：浅色下 `border-light`（1.48:1）因此比 `--border`（`#e4e4e7`，1.27:1）深一档——这是把发丝线
抬到 ≥1.3 的代价；普通描边继续用 `--border`，`border-light` 只用于节间发丝分隔。

### 对比度契约

`src/lib/contrast-contract.test.ts` 逐对算 `src/index.css` 里 `:root`（浅色）与 `.dark`（暗色）两块
语义 token 的 WCAG 2.x 对比比例（hex 与 `oklch(...)` 都换算，**认不出的写法直接挂红，不跳过**）：

- **文字 ≥4.5:1**：`muted-foreground` on `card` / `background` / `muted`、`foreground`、
  `secondary-foreground`、`status-red-fg` / `status-green-fg` / `status-yellow-fg` / `status-blue` /
  `status-purple` on `card` 与各自 `*-bg`、`destructive` on `card`、`primary-foreground` on `primary`。
- **图形 ≥3:1**：`ring`（focus-visible 焦点环）on `card` / `background`。
- **发丝线 ≥1.3:1**：`border-light` on `card`。

**白名单（`ALLOWLIST`，只减不增）**：现状已不达标、且本 PR 不动的对，必须逐条写进测试文件里的
`ALLOWLIST` 数组并注明实测比例与原因。**修好后必须删掉对应行**——测试里有一条反向断言，白名单里
如果留着已达标（或写错名字）的条目会挂红，所以它既挡新增漂移也逼人清账。
**2026-12-28 已清零（空数组）**：原先记名的 4 条浅色对全部通过调 `index.css` 浅色令牌修复——
`muted-foreground on muted [light]` 4.40 → 4.81（`--muted-foreground` `#71717a` → `#6b6b73`）、
`status-yellow-fg on muted [light]` 4.48 → 4.80（`--status-yellow-fg` `#a16207` → `#9c5d07`）、
`destructive on card [light]` 3.76 → 4.83（`--destructive` `#ef4444` → `#dc2626`）、
`border-light on card [light]` 1.10 → 1.48（`--border-light` `#f4f4f5` → `#d4d4d8`）。
**不要靠加白名单过关**：调令牌（`index.css`）而不是在页面里换颜色（规则 1c）。

**规则**

1. **禁止** `text-red-600` / `bg-emerald-50` / `text-amber-700` 这类调色板直取。
1b. **禁止** `bg-[#…]` / `text-[#…]` 任意 hex 颜色：它是唯一能完全绕过令牌与暗色主题的通道。
1c. 文字的对比度归规范管，不归页面管：看到某个状态色小字读不清，改令牌，不要在页面里换颜色。
2. 状态徽标**只能**用 `components/shared/StatusBadge.tsx`。需要新状态 → 在它里面加一个变体，不许在页面里手写一对红绿。
3. 阴影只剩两档：容器用 `shadow-sm`，浮层用 `shadow-md`。禁止 `shadow-[…]` 自定义阴影（贴边高光这类装饰一律砍掉）。
4. 新颜色 = 新令牌，必须先在 `DESIGN.md` 登记用途。**没有用途的颜色不加。**

## 4. 同一类结构只有一个写法

同样的东西出现第二次，就必须提成组件（放 `components/shared/`）。以下五种是当前最高频、也最该被抽的：

| 结构 | 唯一写法 | 现状 |
|---|---|---|
| 列表行（左信息 + 右操作） | `QueueRow` 形状：`grid + gap-3 + py-3 + border-b` | 各 feature 自写，间距 8/10/12/14 混用 |
| 文件/文书行 | `DocRow`：`[图标 26px] [两行文字] [hover 才出现的操作]` | 至少 4 套实现 |
| 下一步/主行动卡 | `NextActionCard`：一句标题 + 一句为什么 + 一个主按钮 | 藏在抽屉里，各页面各写 |
| 区块标题 | `SectionHead`：`text-meta uppercase 灰 + 右侧计数` | 五行内联写死 |
| 空态 / 加载 / 错误 | `components/shared/AsyncState.tsx`（已有，不许绕开） | 已有 63 处调用，仍有人手写 spinner |

**硬规则**：跨 feature 复用一律上提 `components/shared/`（与 `CLAUDE.md` 红线 2 同源）。
**禁止**在 feature 里复制一个"只改了两个类名"的孪生组件。

## 5. 间距与栅格

Tailwind 默认 4px 阶（`1=4px 2=8 3=12 4=16 6=24 8=32`）**已经够用，它就是标尺**。
`gap-[14px]` / `px-[11px]` 这类一次性微调原则上不许出现；真有版面原因，写注释说明
为什么 12 和 16 都不行。

页面容器统一 `px-6 py-6`（≥1280px 时 `px-8`）；卡片内边距 `p-4`；列表行 `py-3`。

## 6. 怎么被强制

| 层 | 手段 |
|---|---|
| `pnpm lint` | `no-restricted-syntax`：`text-[…]` / `rounded-[…]` / `shadow-[…]` / 调色板直取状态色 → **error**，`--max-warnings 0` 下即是门禁 |
| 存量治理 | `node scripts/codemod-design-tokens.mjs --write`（映射表写死在脚本里，与 §1/§2 同源） |
| 新增豁免 | 只允许 `// eslint-disable-next-line … -- <一句话理由>`，理由必须能过 review |
| `cn()` | **8 个字号令牌必须注册进 `tailwind-merge` 的 `font-size` 组**（`src/lib/utils.ts`）。不注册的话，`cn('text-meta', 'text-muted-foreground')` 会把 `text-meta` 当颜色类判冲突并**丢掉**，整页回退 16px 且无任何报错——2026-12-06 真机事故，护栏见 `src/lib/utils.test.ts` |
| 对比度契约 | `pnpm exec vitest run src/lib/contrast-contract.test.ts`：读 `index.css` 的 `:root`/`.dark` 语义 token 逐对算 WCAG 比例（文字 ≥4.5 / 图形 ≥3 / 发丝线 ≥1.3），不达标的存量对必须在测试的 `ALLOWLIST` 里记名（只减不增），见 §3「对比度契约」 |
| review | `DESIGN.md` 与 `CLAUDE.md` 同时被引用；违反者按"功能缺陷"处理，不按"风格意见"处理 |

**为什么不做视觉回归测试**：这套仓库还没有截图基线设施，先补加一条截图 CI 属于独立工程。
当前阶段用"禁用任意值"这一条静态规则挡住 90% 的漂移——它便宜、可执行、不误报。

## 7. 与既有规范的关系

- 加载态 / 骨架屏：见 `CLAUDE.md`「加载态约定」，本条规范不覆盖它（唯一例外：骨架占位块里的
  `text-[14.5px]` 已改为 `text-lead`）。
- 文件规模红线、feature 边界、OpenAPI 纪律：见 `CLAUDE.md` 与 `docs/harness/frontend/index.md`。
- 本文与其他文件冲突时：**字号/圆角/颜色/结构写法以本文为准**，其余以 `CLAUDE.md` 为准。

## 8. 剩余批次（2026-12-06 体检实测，按「处数 × 风险」排序）

已经清零的（门禁覆盖，新增即红）：任意字号/圆角/阴影、Tailwind 默认档、方向圆角、
任意 hex 颜色、调色板状态色、状态色文字档、**对比度契约白名单**（2026-12-28：4 条浅色
不达标对全部调令牌修复，`contrast-contract.test.ts` 的 `ALLOWLIST` 清零，vitest 门禁在跑）。

**还没进门禁的，按这个顺序消化，不要跳序**：

| # | 批次 | 处数 | 命令 | 为什么排这里 |
|---|---|---|---|---|
| 1 | 中性色直取（`bg-white` / `border-zinc-300` / `bg-zinc-200`…） | 131 / 58 文件 | `grep -rEo '(bg\|text\|border\|ring\|divide)-(white\|black\|zinc\|gray\|neutral)(/[0-9]+)?' src \| wc -l` | 暗色主题下的真 bug；但需先分流「PDF 纸面白」等正当用法，不能一把梭 |
| 2 | 分类色与状态色撞色（`constants.ts` 的 `SEG_COLORS` 与 status 五色逐位相同） | 6 值 / 3 消费点 | `grep -rn 'SEG_COLORS\|ENGINE_BOX_COLORS' src` | 分类色被读成告警色，属语义污染；需新登记一组 `--seg-*` 令牌 |
| 3 | 行高/字距任意值（`leading-[1.7]` / `tracking-[0.09em]`） | 290 / 131 文件 | `grep -rEo '(leading\|tracking)-\[[^]]+\]' src \| wc -l` | 与字号同性质的手调残留，但这层原本没漂移，收益低于前两项 |
| 4 | 聚焦可见性（`focus:border-ring/40` 只有 2.52:1，低于 1.4.11 的 3:1） | 13 | `grep -rEo 'focus:border-ring/[0-9]+' src \| wc -l` | 无障碍缺口；补 `focus-visible:ring-2` 即可，仓里已有 39 处可作标尺 |
| 5 | 任意间距（`gap-[7px]` / `py-[1px]` …） | 1,233 / 281 文件 | `grep -rEo '\b(p\|px\|py\|m\|mt\|gap\|w\|h|min-w\|max-w)-\[[^]]+\]' src \| wc -l` | **不要批量扫**：`h-[27px]` 这类是实测像素对齐，改会错行。只做 ratchet 冻结 + 触碰时消化 |
| 6 | 结构上提（`QueueRow` / `DocRow` / `NextActionCard` / `SectionHead`） | 见 §4 | — | 需要设计决策，不是机械替换；按「触碰即上提」推进 |
| 7 | 文字透明度档 `text-muted-foreground/NN`（白底上 `muted-foreground` 已 4.83，乘 0.5–0.85 立刻跌到 1.9–4.4，全在 AA 线下） | 49 / 39 文件（2026-12-27 晚 v27.95.6 实测；v27.91.4 已清 workbench 9 文件 44 处，v27.95.6 清 workbench/components 43 文件 80 处——该目录清零） | `rg -o 'text-muted-foreground/[0-9]+' src \| wc -l` | 机械替换：文字层 `/NN` → 纯 `text-muted-foreground`（`bg-`/`border-`/`decoration-` 装饰用途保留）；沿用 #907 在 `CaseSection`/`ui.tsx`/`CaseVerifyCard` 的清零口径，按目录分批消化 |

**判据**：只有当某一批的处数降到一个工作日内能改完、且能用一条命令验收时，才把它加进门禁。
先加门禁再改存量 = 全仓挂红 = 大家开始写 `eslint-disable`（本仓库已经踩过 `max-lines` 两档阈值的坑）。
