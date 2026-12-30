import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  // api-schema.d.ts 是 openapi-typescript 生成物（3 万+ 行），不参与 lint；
  // 再生成流程见 src/types/README.md
  // prototype/ 是原型草稿（含一次性 Playwright 脚本与讨论用 plugin.js），
  // 不是产线代码：里面有顶层 return 的脚本片段，按产线语法检查必然报
  // Parsing error。它也不该被 review/门禁拖住，因此整体排除。
  globalIgnores(['dist', 'src/types/api-schema.d.ts', 'prototype']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommendedTypeChecked,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 'latest',
      globals: globals.browser,
      parserOptions: { projectService: true },
    },
    rules: {
      // React Compiler 规则：setState in effect 是常见合法模式（表单重置、路由变化等）
      'react-hooks/set-state-in-effect': 'off',
      'react-hooks/immutability': 'off',
      // 允许 _ 前缀的未使用变量（解构排除模式）
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
      // 依赖数组必须完整：基线为 0 违规，直接上 error 当门禁
      'react-hooks/exhaustive-deps': 'error',
      // 嵌套块深度：实证 max=4 在现有代码上 0 违规（整个仓库干净），基线为绿，
      // 因此直接上 error 当门禁（pnpm lint 带 --max-warnings 0，warn 等于直接挂红）。
      // 降到 3 会冒出 13 条存量告警、要额外做 ratchet，那是重构债不是门禁目标，故取 4。
      // 注意它数的是代码嵌套块（if/for/while 等），与目录层级无关。
      'max-depth': ['error', 4],
    },
  },
  // ===== 文件规模红线（见 docs/harness/frontend/index.md「文件规模红线」） =====
  // 这里只机器强制 >450 行硬红线（error）。为什么没有 350 行那一档：
  // eslint flat config 里同一规则被后出现的 block 匹配时，后块会【整体替换】
  // 前面的 severity+options，而不是两者并存。实测 eslint 10.11：
  //   先 warn@350 再 error@450 → 生效 [2, {max:450}]（后块赢）
  //   先 error@450 再 warn@350 → 生效 [1, {max:350}]（后块赢，硬红线失效）
  // 所以一个文件不可能同时拿到两档阈值；写两档只会留一条永不触发的死规则，
  // 比没有更误导人。结论：350 软红线保留为 review 期的人工判据（docs 已写明），
  // 机器只守 450。另：pnpm lint 跑的是 `eslint . --max-warnings 0`，
  // 意味着这里若配 warn 会直接把门禁挂红，这也是只留 error 的原因之一。
  // 单文件 ≤200 理想 / 200–350 可接受 / >350 拆分的分级判断仍按 docs 人工执行。
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: [
      // 测试文件**不进**这条门禁（2026-11-28 补明：以前只有这三行 ignores、文档从未写过，
      // 属于「配置偷偷豁免、规范照旧全称判定」的漂移）。理由：测试文件长度由**用例数**
      // 决定，不由职责数决定（实测源文件与测试行数比稳定在 2.3–2.5×），拿行数当代理
      // 指标是错的；且按 v27.23.3 的既定口径「拆测试属独立工程」。
      // 测试仍受 tsc -b 类型检查；>450 行的测试单独记台账，不按源码红线拆。
      '**/*.test.*',
      '**/__tests__/**',
      '**/*.d.ts',
      // 2026-11-11：文件规模技术债已全部清账，ratchet 白名单归零，
      // **生产代码**硬红线无条件生效（禁止再往这里加条目——超限就拆，不能豁免）。
      // （上面 test / d.ts 两类不是 ratchet 条目，是适用范围声明，勿混。）
      // 原 7 条的去向：
      //   demo-data.ts(2259) → components/demo-data/（15 模块，最大 357）
      //   demo-nonlit.ts(1583) → deal-detail/demo-nonlit/（9 模块，最大 422）
      //   material-prep/api.ts(588) → material-prep/api/（10 模块，最大 244）
      //   nonlit-workbench.tsx(532) → 50 行分派器 + 3 个页面组件
      //   GapPanel.tsx(699) → stages/gap/（8 模块，最大 132），主件 179 行
      //   DeskPage.tsx(468) → 269 行 + 两个 use-desk-* hook
      //   ReturnedPanel.tsx(805) → stages/returned/（10 模块，最大 189），主件 152 行
    ],
    rules: {
      'max-lines': ['error', { max: 450, skipBlankLines: false, skipComments: false }],
    },
  },
  // ===== 跨 feature 边界（见 docs/harness/frontend/index.md「归属与提权硬规则」） =====
  // 禁止 A feature 直接引 B feature 的内部文件，跨域只能走 `@/features/<name>` 桶出口，
  // 或者把公共部分提到 components/shared、lib、hooks。
  // `@/features/*/*` 只匹配「两段以上」的子路径，`@/features/<name>` 本身不受影响。
  {
    files: ['src/features/**/*.{ts,tsx}', 'src/components/**/*.{ts,tsx}', 'src/app/**/*.{ts,tsx}'],
    ignores: ['**/*.test.*', '**/__tests__/**', '**/*.d.ts'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              // copilot 域有两条被架构决策放行的深路径，用 patterns 的取反语法 `!` 豁免，
              // 避免为它们各开一个 block：
              // - copilot/launch：全局拉起 copilot 的公共事件口；
              // - copilot/ui-tools/contract：**页面侧的轻契约面**（页面状态登记 / 挂起队列 /
              //   两个 hook / 动作类型）。它刻意不引 ui-tools 的桶——桶 → registry →
              //   discover 的 eager `import.meta.glob` 会把使用方页面连同自己 feature 的
              //   ui-actions.ts 拉成「页面 → copilot → 本 feature」的回头路，页面 chunk 因此暴涨。
              // 注意 glob 语义：父目录被排除时子路径的取反**不生效**，所以要先放行 ui-tools
              // 目录本身、再把目录内容禁回去、最后才放行 contract（实测：只加
              // `!@/features/copilot/ui-tools/contract` 一行是无效的，contract 仍被拦）。
              group: [
                '@/features/*/*',
                // `lazy` 出口是入口图（`app/preload.ts` 的页面声明与预取、壳层
                // `AppNavbar`）的公共面：每个 feature 都把它单独摆在一个文件里，
                // 里面只有 React.lazy 与 chunk 加载器。入口一引桶出口，桶里那些
                // 静态值导出（弹窗容器、展示件、api 端点）就被钉进首屏 chunk，
                // 页面 `import()` 也拆不出独立 chunk——所以这一条必须放行。
                '!@/features/*/lazy',
                '!@/features/copilot/launch',
                // material-prep/message-content：首屏小出口（只有收件箱消息内容组件）。
                // 首页收件箱卡是首屏，只能从这里取——桶出口静态 re-export `DeskPage`，
                // 而材料预处理域静态引 `@/lib/pdf`，经桶取会把 pdf.js 436K +
                // material-prep 329K 钉进首页 chunk（首页冷加载 2,385KiB 的主因）。
                '!@/features/material-prep/message-content',
                // tools/tool-dock：首页快捷工具坞轻出口（只有 ToolDock 四张卡）。
                // 首页要恢复四张快捷工具卡，但桶出口静态 re-export 了 ToolsPage 及其
                // 四个重工具块（企业查询 / 身份证合并 / 利冲检查 / GSXT），走桶会整页
                // 拖进首屏 chunk。
                '!@/features/tools/tool-dock',
                '!@/features/copilot/ui-tools',
                '@/features/copilot/ui-tools/*',
                '!@/features/copilot/ui-tools/contract',
              ],
              message:
                '跨 feature 禁止直接 import 其他 feature 的内部文件，请走该 feature 的桶出口 `@/features/<name>`（在其 index.ts re-export）；入口图（app/preload 与壳层）只取 lazy 组件时可走同名 `lazy` 出口；若两块都要用，应上提到 components/shared 或 lib。',
            },
          ],
        },
      ],
    },
  },
  // ===== 设计标尺门禁（见 frontend/DESIGN.md） =====
  // 为什么用 no-restricted-syntax 而不是自己写一条规则：这里要查的只是「字符串里
  // 有没出现某种写法」，不需要 AST 语义，esquery 的 value 正则就够；多一个本地
  // 规则文件就多一份要维护、要测、要跟上 eslint 版本的东西。
  //
  // 为什么是 error 而不是 warn：`pnpm lint` 跑的是 `eslint . --max-warnings 0`，
  // warn 等于直接挂红却不告诉人为什么（同 max-lines 那条注释的踩坑记录）。
  //
  // 为什么只查这四类：字号和圆角的任意值是 3,012 处存量、纯漂移无正当用途，
  // 一刀切掉最划算；状态调色板直取同理（同一个「逾期」在三个页面三种红）。
  // `w-[…]` / `gap-[…]` 不在此列：它们常由真实版面决定，一刀切会逼迫人写
  // 无意义的 eslint-disable，反而降低规范的可信度。
  {
    files: ['src/**/*.{ts,tsx}'],
    rules: {
      'no-restricted-syntax': [
        'error',
        {
          selector:
            'Literal[value=/(^|[^a-z-])text-(xs|sm|base|lg|xl|2xl|3xl)([^a-z0-9-]|$)/]',
          message:
            '禁止 Tailwind 默认字号档（text-xs/sm/base/lg…），它会把标尺外的 4 档重新引回来。用 text-micro/meta/small/body/lead/title/display/hero。',
        },
        {
          selector:
            'TemplateElement[value.raw=/(^|[^a-z-])text-(xs|sm|base|lg|xl|2xl|3xl)([^a-z0-9-]|$)/]',
          message:
            '禁止 Tailwind 默认字号档（text-xs/sm/base/lg…），它会把标尺外的 4 档重新引回来。用 text-micro/meta/small/body/lead/title/display/hero。',
        },
        {
          selector:
            'Literal[value=/(^|[^a-z-])rounded-(xs|sm|md|lg|xl|2xl|3xl)([^a-z0-9-]|$)/]',
          message:
            '禁止 Tailwind 默认圆角档（rounded-sm/md/lg/xl…）。用 rounded-tag/ctl/card/panel/pill。',
        },
        {
          selector:
            'TemplateElement[value.raw=/(^|[^a-z-])rounded-(xs|sm|md|lg|xl|2xl|3xl)([^a-z0-9-]|$)/]',
          message:
            '禁止 Tailwind 默认圆角档（rounded-sm/md/lg/xl…）。用 rounded-tag/ctl/card/panel/pill。',
        },
        {
          selector:
            'Literal[value=/(^|[^a-z-])shadow-(xs|lg|xl|2xl)([^a-z0-9-]|$)/]',
          message: '阴影只有两档：容器 shadow-sm、浮层 shadow-md。删掉 shadow-xs/lg/xl/2xl。',
        },
        {
          selector:
            'TemplateElement[value.raw=/(^|[^a-z-])shadow-(xs|lg|xl|2xl)([^a-z0-9-]|$)/]',
          message: '阴影只有两档：容器 shadow-sm、浮层 shadow-md。删掉 shadow-xs/lg/xl/2xl。',
        },
        {
          selector: 'Literal[value=/text-\\[[0-9.]+(px|rem)\\]/]',
          message:
            '禁止任意字号（text-[…px]）。用 DESIGN.md §1 的 8 档：text-micro/meta/small/body/lead/title/display/hero。',
        },
        {
          selector: 'TemplateElement[value.raw=/text-\\[[0-9.]+(px|rem)\\]/]',
          message:
            '禁止任意字号（text-[…px]）。用 DESIGN.md §1 的 8 档：text-micro/meta/small/body/lead/title/display/hero。',
        },
        {
          selector: 'Literal[value=/rounded-((t|b|l|r|tl|tr|bl|br|s|e)-)?\\[[0-9.]+(px|rem)\\]/]',
          message:
            '禁止任意圆角（rounded-[…px]）。用 DESIGN.md §2 的 5 档：rounded-tag/ctl/card/panel/pill。',
        },
        {
          selector: 'TemplateElement[value.raw=/rounded-((t|b|l|r|tl|tr|bl|br|s|e)-)?\\[[0-9.]+(px|rem)\\]/]',
          message:
            '禁止任意圆角（rounded-[…px]）。用 DESIGN.md §2 的 5 档：rounded-tag/ctl/card/panel/pill。',
        },
        {
          selector: 'Literal[value=/(bg|text|border|ring|fill|stroke|divide)-\\[#/]',
          message:
            '禁止任意 hex 颜色。它是唯一能完全绕过令牌与暗色主题的通道；用语义令牌或先在 DESIGN.md 登记新令牌。',
        },
        {
          selector: 'TemplateElement[value.raw=/(bg|text|border|ring|fill|stroke|divide)-\\[#/]',
          message:
            '禁止任意 hex 颜色。它是唯一能完全绕过令牌与暗色主题的通道；用语义令牌或先在 DESIGN.md 登记新令牌。',
        },
        {
          selector: 'Literal[value=/shadow-\\[/]',
          message:
            '禁止自定义阴影。容器用 shadow-sm，浮层用 shadow-md（DESIGN.md §3）。装饰性阴影不要加。',
        },
        {
          selector: 'TemplateElement[value.raw=/shadow-\\[/]',
          message:
            '禁止自定义阴影。容器用 shadow-sm，浮层用 shadow-md（DESIGN.md §3）。装饰性阴影不要加。',
        },
        {
          selector:
            'Literal[value=/(text|bg|border|ring|fill|stroke)-(red|green|emerald|amber|yellow|blue|indigo|purple|rose|orange|teal|cyan|lime|sky|violet|fuchsia|pink)-[0-9]{2,3}/]',
          message:
            '禁止直取调色板表达状态。用语义令牌：text-status-red / bg-status-green-bg 等（DESIGN.md §3）；状态徽标统一走 StatusBadge。',
        },
        {
          selector:
            'TemplateElement[value.raw=/(text|bg|border|ring|fill|stroke)-(red|green|emerald|amber|yellow|blue|indigo|purple|rose|orange|teal|cyan|lime|sky|violet|fuchsia|pink)-[0-9]{2,3}/]',
          message:
            '禁止直取调色板表达状态。用语义令牌：text-status-red / bg-status-green-bg 等（DESIGN.md §3）；状态徽标统一走 StatusBadge。',
        },
        // ===== 视口高度单位门禁（2026-12-26 平板 WebView 真机事故）=====
        // 平板 Android WebView（159）里 100vh / 100dvh / 100svh / 100lvh 全部解析成 0px，
        // 所有弹窗被压成一条标题栏（「新建项目」只剩标题）。全站改用 JS 实测的
        // `--app-vh`（src/lib/viewport-height.ts）：`calc(var(--app-vh) * N)`。
        // 想用视口高度 → 用 --app-vh，不要再引入 vh 系单位或 screen 具名类。
        {
          selector: 'Literal[value=/(^|[^a-z0-9-])[0-9.]+(dvh|svh|lvh|vh)([^a-z0-9-]|$)/]',
          message:
            '禁止 vh/dvh/svh 单位（Android WebView 里解析成 0px）。用 calc(var(--app-vh) * N)，定义见 src/lib/viewport-height.ts。',
        },
        {
          selector: 'TemplateElement[value.raw=/(^|[^a-z0-9-])[0-9.]+(dvh|svh|lvh|vh)([^a-z0-9-]|$)/]',
          message:
            '禁止 vh/dvh/svh 单位（Android WebView 里解析成 0px）。用 calc(var(--app-vh) * N)，定义见 src/lib/viewport-height.ts。',
        },
        {
          selector:
            'Literal[value=/(^|[^a-z0-9-])(min-h|max-h|h)-(screen|dvh|svh|lvh)([^a-z0-9-]|$)/]',
          message:
            '禁止 min-h-screen / h-screen / *-dvh 等视口高度具名类（Android WebView 里 100vh 解析成 0px）。用 min-h-[calc(var(--app-vh)*100)]。',
        },
        {
          selector:
            'TemplateElement[value.raw=/(^|[^a-z0-9-])(min-h|max-h|h)-(screen|dvh|svh|lvh)([^a-z0-9-]|$)/]',
          message:
            '禁止 min-h-screen / h-screen / *-dvh 等视口高度具名类（Android WebView 里 100vh 解析成 0px）。用 min-h-[calc(var(--app-vh)*100)]。',
        },
      ],
    },
  },
  {
    files: ['**/__tests__/**', '**/*.test.*'],
    rules: {
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-unused-vars': 'off',
      '@typescript-eslint/no-require-imports': 'off',
      '@typescript-eslint/no-unsafe-function-type': 'off',
      '@typescript-eslint/no-this-alias': 'off',
      'no-unused-vars': 'off',
      'no-constant-binary-expression': 'off',
      // 测试文件的 type-checked 降噪：mock（vi.fn() 返回 any）、fire-and-forget
      // 断言、无 await 的 async mock 实现都是测试惯用写法，不按产线口径检查。
      // 生产代码不在此豁免范围，仍走完整 recommendedTypeChecked。
      '@typescript-eslint/unbound-method': 'off',
      '@typescript-eslint/require-await': 'off',
      '@typescript-eslint/no-unnecessary-type-assertion': 'off',
      '@typescript-eslint/no-unsafe-assignment': 'off',
      '@typescript-eslint/no-unsafe-member-access': 'off',
      '@typescript-eslint/no-unsafe-call': 'off',
      '@typescript-eslint/no-unsafe-argument': 'off',
      '@typescript-eslint/no-unsafe-return': 'off',
      '@typescript-eslint/no-floating-promises': 'off',
    },
  },
])
