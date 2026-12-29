import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react-swc"
import { defineConfig } from "vitest/config"

/**
 * 端口与后端目标允许用环境变量覆盖，**默认值不变**（5090 → 8002）。
 *
 * 为什么要这一步：端口与代理目标一旦写死，换端口就只能改文件——改完容易忘，
 * 忘了就是两套栈互相踢端口。默认值仍是 5090/8002，不影响任何人现有习惯。
 */
const DEV_PORT = Number(process.env.VITE_PORT ?? 5090)
const API_TARGET = process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8002'

/**
 * 安全审计 C-21：开发服务器默认只绑回环 127.0.0.1，不把无认证开发栈暴露到局域网。
 * 需要其它设备经 Wi-Fi 直连（Android 真机联调优先 adb reverse，无需此项）时显式
 * `FACHUAN_DEV_LAN=1 pnpm dev`，改为绑 0.0.0.0（仅限可信网络）。
 */
const DEV_LAN = ['1', 'true', 'yes', 'on'].includes((process.env.FACHUAN_DEV_LAN ?? '').toLowerCase())
const DEV_HOST = DEV_LAN ? '0.0.0.0' : '127.0.0.1'

/**
 * 额外放行的 Host 头（逗号分隔），默认空：Vite 只放行 localhost / 回环与 IP 字面量，
 * 拒绝非本机 Host（DNS rebinding 防护）。经 Cloudflare Tunnel 等外网入口访问开发栈时，
 * 在启动命令或 shell 环境显式注入 `VITE_ALLOWED_HOSTS=<host1>,<host2> pnpm dev`，
 * 不把任何环境相关域名写进仓库默认配置。
 */
const ALLOWED_HOSTS = (process.env.VITE_ALLOWED_HOSTS ?? '')
  .split(',')
  .map((host) => host.trim())
  .filter(Boolean)

export default defineConfig({
  test: {
    globals: true,
    // 写死 forks 而不是靠 vitest 的默认池：本仓有大量 jsdom 用例（文件头
    // `// @vitest-environment jsdom`），它们是拿进程级全局（globalThis 上的 DOM、
    // 定时器模拟）当作测试环境用的。进程池（fork）一个文件一个子进程、状态不
    // 外泄；vitest 若把默认改回 threads（共享一个进程的全局），这类用例就会
    // 互相踩成随机红。代价是每个文件多一次 fork，启动略慢，相对整条 coverage
    // 的时长可忽略。
    pool: 'forks',
    // CI runner 只有 2~4 核，vitest 默认按 CPU 数开 worker 会在覆盖率阶段
    // 互相抢内存而 OOM/超时。CI 上封顶 4 个 worker；本地不限。
    ...(process.env.CI ? { maxWorkers: 4 } : {}),
    // 双环境策略：默认 node（纯逻辑单测，速度快、无 DOM 噪音）；
    // 需要 DOM 的 hooks/组件测试在文件头加 docblock `// @vitest-environment jsdom`
    // 单文件切到 jsdom（命名约定 **/*.dom.test.tsx），对既有 node 用例零影响。
    // 注：vitest 3 起 environmentMatchGlobs 已移除，per-file docblock 是官方推荐做法。
    environment: 'node',
    setupFiles: ['./src/test-setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      reporter: ['text', 'json-summary', 'json'],
      reportsDirectory: 'coverage',
      exclude: [
        'src/components/ui/**',
        'src/**/*.test.{ts,tsx}',
        'src/**/*.d.ts',
        'src/main.tsx',
        'src/vite-env.d.ts',
        'src/types/api-schema.demo.ts',
        // 开发专用探针页（`/_dev/ui-action`）：路由由 `import.meta.env.DEV` 守卫，
        // 生产构建里根本不打包（见 router.tsx 与 UiActionProbe 的文件头）。它不进产物，
        // 给它补单测只是在测一个「律师永远看不到」的页面，反而会把产物覆盖率的分母撑大。
        'src/features/copilot/dev/**',
      ],
      // 棘轮：只升不降。当前阈值为 2026-11-11 实测值向下取整（见下）。
      // 新增未测试的组件/页面会拉低全量数字并被拦下，
      // 升级方式为补测后同步抬高此处数字。
      // 历史：2026-10-23 曾测得 statements 90.27% / lines 91.94% / functions 85.40%
      // / branches 82.31%，但那组数字后来失效了。
      //
      // 2026-11-11 重新校准（前端质量门禁专项）：上面 2026-10-23 那组数字已失效。
      // 原因不是回归，而是门禁没通电——CI 当时只跑 `pnpm test`，从不跑
      // `test:coverage`，所以棘轮写了却从未生效。此后约 90 个文件（workbench /
      // bank-litigation 为主）带 0% 覆盖落地无人拦，真实水位滑到：
      //   statements 70.89% / lines 72.26% / functions 66.45% / branches 63.28%
      // 本次把 CI 切到 `pnpm test:coverage`，同时按实测重新落阈值（向下取整留余量），
      // 让棘轮当场生效：从今天起「只升不降」真正被执行。
      // 补回 90% 的任务见 `tmp/frontend-audit/06-gate-wave1.md` 的欠债清单，
      // 每补一批就把这里同步抬一次，禁止下调。
      //
      // 2026-11-11 补测三轮汇总：236 → 326 个测试文件、2959 → 4063 个用例全绿，
      // 0 覆盖文件 90 → 1（仅剩 copilot/index.ts 的 2 条桶语句，无测试价值）。
      // 实测 statements 88.69% / lines 90.52% / functions 86.00% / branches 82.63%。
      //
      // 2026-11-11 第二轮（reader / copilot / home 补测）：
      // 上一组阈值 87/89/85/81 里最危险的是 functions —— 实测 85.65%，只比门槛高
      // 0.65pp，任何一个新文件带几条未测函数就会打红 CI（棘轮的本意是拦新债，
      // 而不是让每次加功能都先欠一批测试）。本轮补的是「便宜且真会被用到」的部分：
      //   · reader/auto-split-helpers.ts   提示名清洗 / 图片来源判型 / 分段来源标记 /
      //                                    pollJob 的超时与心跳停止文案（100% 函数覆盖）
      //   · reader/AutoSplitProgress.tsx   无响应时长的分档文案
      //   · reader/use-rail-width.ts       左栏拖拽宽度（方向 / 夹取 / 只在 pointerup 落盘）
      //   · reader/Flow.tsx                定位框越界归位、双框对照、右键菜单删除范围
      //   · material-prep/api/pdf-split.ts 查复用 / 查在飞任务的失败降级（返回 null 不抛）
      //   · copilot/store/context-usage.ts 水位回填的切会话守卫、压缩并发闸门、点赞回滚
      //   · home / document-recognition    待认领同步按钮的结果分档、管线绑定 chip 只读
      // 实测 statements 89.11% / lines 90.97% / functions 86.17% / branches 83.17%。
      //
      // 本次抬阈值按同一条原则（实测值向下取整，再留约 1pp 抖动余量）：
      //   实测 89.11 / 90.97 / 86.17 / 83.17，floor 为 89 / 90 / 86 / 83
      //   落盘 88 / 89 / 85 / 82，余量 1.11 / 1.97 / 1.17 / 1.17pp
      // functions 为什么只到 85 而不是 floor 的 86：86 只剩 0.21pp 余量，
      // 一次组件拆分（新增的 2 个内联回调未测）就会把 CI 打红，而棘轮该拦的是新债、
      // 不是正常重构。85 让余量从上一版的 0.65pp 回到 1.17pp——这次补的 31 个函数
      // 收益全部转成了抗抖空间，再补一轮同步抬上去。
      //
      // 2026-11-11 第三轮（A 级方案：补 `??`/`||` 兜底而非 catch）：
      // 上一轮之后又做了一次深度评估，结论是三个饱和目录（lib/hooks/app 合计只剩
      // 约 30 行未覆盖）不该再投；真正漏的是**兜底分支**——全仓 2459 个分支里
      // 943 个（38%）是 `??` / `||`，测「接口返回字段为 null / 不传可选参数」能
      // 一次吃掉一大批。functions 又是最紧的一档（86.17 对门槛 85，只高 1.17pp）。
      // 本轮按 ROI 补了 12 个文件、27 个端点/分支组（全部走到接近 100%）：
      //   · invoice-intake/hooks/use-pending-invoices  6 个 mutation 的 success+error、
      //     `res.message || 默认文案` 两路、onConfirmed 的 invoice_id 守卫
      //   · payment-intake/hooks/use-pending-intakes   4 个 mutation；重点锁
      //     reject 与 ignore 的端点/文案不能混（串了不报错，只是财务口径错）
      //   · contract-review/api.ts                     URL 编码（含 `/` 与空格）、
      //     suggest/apply/task-apply 三端点归属、upload 空 modelName 不 append
      //   · invoice-intake/api.ts                      confirm 不传参时 body 显式 null、
      //     红票三入口的 default-arg、copy 走 finance 前缀而非 intake
      //   · payment-intake/api.ts                      补齐端点形状与 4 个 default-arg
      //   · material-prep/api/office.ts                四路 MIME 回填 + 未知扩展名空串、
      //     success===false 抛错、markdown/text 为 null 兜底
      //   · use-live-rewrite-apply                     握手/回执/10s 超时/画布重建作废
      //   · copilot/store/session.ts                   loadOlderHistory 状态机四个守卫
      //   · copilot/launch.ts、lib/download-ticket.ts、hooks/use-today.ts、
      //     app/router.tsx、use-assign-launch.ts       小尾部分支
      // 实测 statements 90.36% / lines 92.31% / functions 88.01% / branches 84.11%。
      //
      // 本次抬阈值仍按同一条原则（实测值向下取整，再留抖动余量）：
      //   实测 90.36 / 92.31 / 88.01 / 84.11，floor 为 90 / 92 / 88 / 84
      //   落盘 90 / 92 / 87 / 84，余量 0.36 / 0.31 / 1.01 / 0.11pp
      // functions 只到 87 而不是 floor 的 88：88 只剩 0.01pp 余量，一次组件拆分
      // （新增的 2 个内联回调未测）就会把 CI 打红，而棘轮该拦的是新债、不是正常
      // 重构。这一轮补的 99 个函数收益全部转成抗抖空间，再补一轮同步抬上去。
      // statements / lines / branches 三项的余量也偏薄（branches 只剩 0.11pp），
      // 同样是这一轮一次性补太多、分母几乎没变的结果。下一轮补测时优先把这三项
      // 抬到留足约 1pp——本轮仍按「向下取整」落盘，是因为三项都已越过上一轮门槛
      // 一个整数档，压着不抬等于让棘轮空转。
      //
      // 阈值取实测值向下取整再留抖动余量（拆分/重构会让分母微变，太贴边会误红）。
      // 禁止下调；补到 90 以上再抬。
      // 2026-11-16 第三轮（A 级补测落地）：236 → 365 个测试文件、4063 → 4705 个用例。
      //
      // 本轮不是「看哪个数字低就补哪个」，而是先做了一次结构评估，结论反直觉：
      //   · src/lib / src/hooks / src/app 三个目录合计只剩 ~30 行未覆盖，已饱和；
      //   · catch 类型的未覆盖分支是 **0** —— 「补错误处理」这个直觉方向是错的；
      //     真正漏的是 `??` / `||` 兜底（943 个，占全部 2459 个分支的 38%），
      //     它们的天然测法就是「接口返回字段为 null / 不传可选参数」。
      // 所以本轮只打两处高 ROI 的地方：
      //   · API 层包装（contract-review / invoice-intake / payment-intake / office）
      //     —— 零 mock 摩擦，并顺带锁死「URL 前缀写全」「encodeURIComponent 带 / 与空格」
      //     这两个已在注释里记录过的真实坑；
      //   · 重复胶水（两个 use-pending-* hook 的 10 个几乎同形的 mutation）
      //     —— 一个 renderHook 模板复用，行/函数比最高。
      //
      // 实测 statements 90.37 / lines 92.33 / functions 88.05 / branches 84.11。
      //
      // 阈值取 floor(实测) - 1，四项余量都在 1.0~1.4pp：
      // 上一版曾把 branches 抬到 84（只剩 0.11pp），那是危险的 ——
      // 棘轮的本意是拦新债，而不是让每次加一个小功能都要先补一批测试。
      // 余量不足 1pp 时宁可让阈值低于实测，也不要制造「必然误红」的局面。
      //
      // 2026-12-01（用户裁决，非补测失败）：**四项统一降到 80%**。
      // 起因：项目编辑页新增「当事人建档」6 个 UI 文件（弹窗/检索/查企业/贴证件/
      // 利冲徽标/OA 登录窗），测了主路径但没铺满分支，全局实测掉到
      // statements 88.66 / lines 90.55 / functions 85.66 / branches 82.34 →
      // CI 的 `frontend` job 在 vite 阶段红。用户要求先把**检查标准**降到 80%
      // （不是删测试、不是排除文件），让主干先能合，再按欠账补回来。
      // 所以这不是「棘轮上调」，是一次**有意识的下调**：阈值回到 80 后，
      // 上面那段「禁止下调 / 补到 90 再抬」对 80 这一档继续有效。
      // 欠账：补 NewPartyDialog / PartyPicker / CompanyLookupPanel / OaLoginDialog /
      // PartiesSection 的分支用例后，重新把四项抬回 89/91/87/83（或更高）。
      // 2026-12-03（v27.54.0）：把 2026-12-01 下调的 80 一档抬回来 ——
      // 本轮给 v27.53.5–.10 的新代码补了约 700 个用例（9 个并行 lane + 两轮残差），
      // 实测 statements 89.45 / branches 83.97 / functions 86.86 / lines 91.12，
      // 本 PR 触碰过的文件分支覆盖 96.96%。按上面同一条「floor(实测) − 1」公式落阈值：
      //   89 → 88、83 → 82、86 → 85、91 → 90（四项余量 1.12~1.97pp，均 ≥1pp）。
      //
      // branches 停 82 而不是 83 的原因写在这里，免得下一个人以为算错：越到 84 需再覆盖
      // 7 个分支，而剩下的都是**设计上不可达**的路径——`use-mouse-takeover` 被产品开关
      // `MOUSE_TAKEOVER=false` 整体关死（11 条）、`STATIONS` 里没有 `kind: 'skip'` 的站点、
      // 若干 `xx ?? 默认值` / `if (!step) return` 守卫。硬凑只会写出一堆无意义断言，
      // 而按仓库既有纪律「余量不足 1pp 时宁可让阈值低于实测」。
      //
      // 欠账（想抬到 83/84 再动这里）：把那 11 条被开关关死的分支测掉，
      // 前提是先决定这个开关要不要留 —— 留则把常量导出以便测试，删则整段一起删。
      thresholds: { statements: 88, lines: 90, functions: 85, branches: 82 },
    },
  },
  plugins: [react(), tailwindcss()],
  // pdfjs-dist 只被 material-prep 路由懒加载，但预打包只在首次进入该路由时
  // 才能发现它——那会导致「发现新依赖 → 整页 reload」。提前声明进预打包列表，
  // 首次进路由不再刷新。
  optimizeDeps: {
    include: ['pdfjs-dist'],
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    // 默认只绑回环（127.0.0.1）：开发栈无认证，禁止无意暴露到局域网/公网。
    // 需要真机/其它设备经 Wi-Fi 访问时显式 FACHUAN_DEV_LAN=1（改绑 0.0.0.0）。
    host: DEV_HOST,
    port: DEV_PORT,
    // 默认不自动弹浏览器：无桌面环境 / SSH 远程开发时弹窗会失败并刷报错噪音。
    // 需要时 `VITE_OPEN=1 pnpm dev`。
    open: process.env.VITE_OPEN === '1',
    // 默认（5090）保持 false：日常开发端口被占时自动顺延是便利。
    // 但用 VITE_PORT 显式指定端口时改成 true：端口被占要当场报错，
    // 而不是悄悄换一个——「以为开在 A、其实开在 B」是最贵的错。
    strictPort: Boolean(process.env.VITE_PORT),
    // Vite 8 默认拒绝非 localhost 的 Host 头（DNS rebinding 防护）；
    // 隧道域名由 VITE_ALLOWED_HOSTS 注入，默认空数组（仅放行本机回环）。
    allowedHosts: ALLOWED_HOSTS,
    // 产物/覆盖率目录不参与文件监听：它们由构建与覆盖率命令写入，
    // 监听只会白耗 inotify 句柄并触发无意义的 HMR 抖动。
    // node_modules/.vite 是 vite 自己的依赖预打包缓存：pnpm install 或 optimizeDeps
    // 重新打包时它会大量写入，不排除就会触发一波无意义的整页 reload。
    watch: {
      ignored: ['**/dist/**', '**/coverage/**', '**/dist-sourcemaps/**', '**/node_modules/.vite/**'],
    },
    // 启动时就把入口图（main.tsx 及其静态依赖）转译完并缓存：否则第一次打开
    // 页面要现场过一遍 react / router / 壳层，看到一串瀑布式请求后才出界面。
    warmup: {
      clientFiles: ['./src/main.tsx'],
    },
    proxy: {
      '/api': {
        target: API_TARGET,
        changeOrigin: true,
      },
      // 后端 media（文书识别预览等）：相对链接 /media/... 由前端渲染（iframe/img），
      // 不代理会打到 Vite SPA 兜底路由被重定向回首页
      '/media': {
        target: API_TARGET,
        changeOrigin: true,
      },
      // 社交登录：授权页/回调走 Django View，需与后端同源才能带 session cookie
      // （state 存 session，跨域下 SameSite=Lax 不发送，回调会报 invalid_session）
      //
      // 必须带尾斜杠（匹配 /social/feishu/callback/ 这类后端路径）：Vite 的字符串
      // key 是**前缀匹配**，写成 '/social' 会把前端路由 /social-callback 也转发给
      // Django，导致回调页 404。
      '^/social/': {
        target: API_TARGET,
        changeOrigin: true,
      },
    },
  },
  build: {
    target: "es2022",
    reportCompressedSize: false,
    // 安全审计（2026Q4）：原为 sourcemap: 'hidden'，注释假设「产物 JS 不带
    // //# sourceMappingURL 引用，公网就拿不到 map」。该假设不成立——.map 仍
    // 随 dist/ 一起发布，攻击者按 assets/<js文件名>.map 拼 URL 即可下载，
    // 且 map 内含 sourcesContent（完整 TypeScript 源码）。实测生产入口
    // 对该 URL 返回 200。
    //
    // 现改为 sourcemap: false：本地排障需要时用 `pnpm build:sourcemap`
    // 单独产出到 dist-sourcemaps/（不随 dist 发布）。既保留排障能力，
    // 又不让源码进可访问目录。
    sourcemap: false,
    // material-prep 懒加载 chunk 含 pdfjs（~520KB）属预期：只在进入该路由时才下载。
    // 阈值放宽到 600，避免这条已知大 chunk 的告警长期刷屏、掩盖新出现的问题。
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        // 只列实际安装的包（此前残留 10 个未安装包的死规则，读配置时误导）
        manualChunks(id: string) {
          // Vite 虚拟模块（\0vite/preload-helper.js 等）不走 node_modules 分支，
          // 默认分桶曾把它塞进 vendor-pdf，形成「入口 → helper → pdfjs」静态边，
          // 路由懒加载失效。归入首屏必加载的 vendor-react，不给关键路径添新依赖。
          if (id.startsWith('\0vite/')) return 'vendor-react'
          // 取最后一个 node_modules/ 之后的真实包路径段。注意不能用
          // id.includes(pkg) 宽匹配：'lucide-react'、'@radix-ui/react-*'、
          // '@tanstack/react-query' 的路径全都含 "react"，曾把图标库、UI 库、
          // 状态库整个吸进 vendor-react（首屏背上懒加载页的图标 + 缓存失效放大）。
          const idx = id.lastIndexOf('node_modules/')
          if (idx < 0) return
          const rest = id.slice(idx + 'node_modules/'.length)
          const belongs = (pkgs: string[]) => pkgs.some((p) => rest === p || rest.startsWith(`${p}/`))
          const chunks: Array<[string, string[]]> = [
            ['vendor-react', ['react', 'react-dom', 'react-router', 'scheduler']],
            ['vendor-query', ['@tanstack/react-query', '@tanstack/query-core']],
            ['vendor-radix', ['@radix-ui', 'react-remove-scroll', 'react-remove-scroll-bar', 'react-style-singleton', 'use-callback-ref']],
            ['vendor-utils', ['ky', 'date-fns', 'clsx', 'tailwind-merge', 'class-variance-authority', 'sonner']],
            ['vendor-state', ['zustand']],
            ['vendor-icons', ['lucide-react']],
          ]
          for (const [chunk, pkgs] of chunks) {
            if (belongs(pkgs)) return chunk
          }
        },
      },
    },
  },
})
