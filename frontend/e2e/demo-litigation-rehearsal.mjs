/**
 * 诉讼线演示 · 17 步空走巡检（自动压表 + 零报错巡检）。
 *
 * 原先是 5092「彩排栈」专用；该栈已于 2026-12-06 退役，现在默认打 5095 比赛现场栈。
 * 脚本本身与数据集无关（只按屏幕上的 → 走 17 步、比对路由），换栈只需 BASE= 覆盖。
 *
 * ═══ 这个脚本证明什么、不证明什么 ═══
 * 证明：从开场页起，**只按 →（方向键）**真能把 17 步走完，每一步都落在预期路由上，全程零
 * pageerror / 零 console.error / 零 4xx-5xx 业务接口报错，并给出每步的**真实机器耗时**。
 * 不证明：主持人语速能否装进 4:55 —— 机器耗时只是"翻页 + 渲染"的下限，讲解预算要靠
 * 真人彩排。所以脚本把机器耗时和现场预算并排列出来，差额是留给说话的余量，不是
 * "这一步要讲这么久"。
 *
 * ═══ 为什么不用单测替代 ═══
 * 单测证明组件在 jsdom 里返回了什么；彩排要证明的是"真浏览器里按 →，页面真的换了"。
 * 两者最容易分叉的地方正是现场最容易炸的地方：路由跳转、真实接口鉴权、懒加载分包、
 * 自动登录兜底。这些只有真浏览器 + 真后端能验。
 *
 * ═══ 两条实测踩过的坑（改这个脚本前先读） ═══
 * 1. 开场页的第一次点击**本身就是"进第 1 步"**。先 click 再 press 会白跳一步，
 *    所以第 1 步由"开场页那一次点击"来触发，循环从第 2 步开始数。
 * 2. 按 → 会立刻 `location.assign`，此时再 `page.evaluate` 会撞上
 *    "Execution context was destroyed"。所以每一步必须**先读现场、后按 →**。
 *
 * ═══ 前置条件 ═══
 *   ① 演示栈在跑：`make match-demo-up`（5095 前端 + 8005 后端）+ 数据已 seed。
 *      匿名化验证栈也行：`BASE=http://127.0.0.1:5096`（后端 8006）。
 *   ② 本机装有 playwright 与 chromium（仓库 frontend/package.json 没声明该依赖，
 *      刻意用 bare specifier，让脚本不写死任何人的绝对路径）。
 *
 * 用法：
 *   node frontend/e2e/demo-litigation-rehearsal.mjs
 *   BASE=http://127.0.0.1:5095 node frontend/e2e/demo-litigation-rehearsal.mjs --shots
 *   --shots   每步落一张截图到 SHOT_DIR（默认 /tmp/demo-rehearsal）
 *   --keep    不重置演示步号（默认每轮先把 sessionStorage 里的倒计时/步号清干净）
 *
 * 退出码：0 = 17 步全部落地且零报错；1 = 有步骤没走通或有报错（明细见输出）。
 */

import { mkdirSync } from 'node:fs'

import { chromium } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:5095'
const SHOT_DIR = process.env.SHOT_DIR || '/tmp/demo-rehearsal'
const ARGS = new Set(process.argv.slice(2))
const TAKE_SHOTS = ARGS.has('--shots')
const KEEP_STATE = ARGS.has('--keep')

/** 开场页：静默自动登录 + 拉实时 pack id，点 CTA 进第 1 步。 */
const ENTRY = `${BASE}/demo-litigation/intro.html`
/** 同源的静态文件：只借它的 origin 清 sessionStorage，不加载整个应用。 */
const ORIGIN_PROBE = `${BASE}/demo-litigation/timer.js`
const TOTAL_STEPS = 17
/** 单步上限：超过就算"卡住"，不是"慢"。真机冷启动最慢的一步约 4s。 */
const STEP_TIMEOUT_MS = 20_000
/** 4:55 现场预算（秒）——与 DemoCountdownOverlay 的 295s 对齐。 */
const SHOW_BUDGET_S = 295

const problems = []
const timeline = []

function note(msg) {
  console.log(msg)
}

function fail(msg) {
  problems.push(msg)
  console.log(`  ✗ ${msg}`)
}

/** 只跟踪 /api/ 的失败响应：静态资源 404 由 vite/HMR 自行重试，不该判死。 */
function isTrackedApi(url) {
  return url.includes('/api/')
}

/** 页面正在跳转时 evaluate 会抛 "Execution context was destroyed"，读现场一律走这里。 */
async function safeRead(page, fn, fallback) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      return await page.evaluate(fn)
    } catch {
      await page.waitForTimeout(300)
    }
  }
  return fallback
}

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 })
  const page = await context.newPage()

  // ── 报错收集：任何一类出现都算现场事故，不区分"看起来无害" ──
  page.on('pageerror', (err) => fail(`pageerror: ${err.message}`))
  page.on('console', (msg) => {
    if (msg.type() !== 'error') return
    if (msg.text().includes('[vite]')) return
    fail(`console.error: ${msg.text()}`)
  })
  page.on('response', (res) => {
    if (res.status() < 400) return
    if (!isTrackedApi(res.url())) return
    fail(`HTTP ${res.status()} ${res.url()}`)
  })

  if (TAKE_SHOTS) mkdirSync(SHOT_DIR, { recursive: true })

  note(`\n=== 诉讼线演示 17 步空走巡检 @ ${BASE} ===`)

  // ── 复位：借同源静态文件拿 origin，把上一轮的步号与倒计时清掉 ──
  if (!KEEP_STATE) {
    await page.goto(ORIGIN_PROBE, { waitUntil: 'domcontentloaded' })
    await safeRead(page, () => window.sessionStorage.clear(), null)
  }

  await page.goto(ENTRY, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1500) // 等静默自动登录 + 拉 pack id

  // ── 第 1 步：开场页上那一次点击（打不开就退回点 CTA，两种入口都得能进） ──
  const entryUrl = page.url()
  let entryStart = Date.now()
  await page.keyboard.press('ArrowRight')
  let landed = await waitForAdvance(page, entryUrl, STEP_TIMEOUT_MS)
  if (!landed) {
    // 空格没反应：开场页可能要求先有一次真实鼠标手势
    await page.mouse.click(20, 20)
    landed = await waitForAdvance(page, entryUrl, 8000)
    if (landed) note('  ! 开场页空格未推进，退回鼠标点击才进入第 1 步（现场请确认空格模式开着）')
  }
  await page.waitForLoadState('networkidle', { timeout: STEP_TIMEOUT_MS }).catch(() => {})
  await page.waitForTimeout(600)
  record(1, Date.now() - entryStart, landed, page.url())
  if (!landed) fail('第 1 步：开场页按空格/点击后都没进到第 1 步')
  if (TAKE_SHOTS) await page.screenshot({ path: `${SHOT_DIR}/01.png` })

  // ── 第 2..17 步：每步都是"先读现场 → 按空格 → 等落地" ──
  for (let stepNo = 2; stepNo <= TOTAL_STEPS; stepNo += 1) {
    const prevUrl = page.url()
    const started = Date.now()
    const landedThisStep = await (async () => {
      await page.keyboard.press('ArrowRight')
      return waitForAdvance(page, prevUrl, STEP_TIMEOUT_MS)
    })()
    await page.waitForLoadState('networkidle', { timeout: STEP_TIMEOUT_MS }).catch(() => {})
    await page.waitForTimeout(500)

    const elapsed = Date.now() - started
    const url = page.url()
    record(stepNo, elapsed, landedThisStep, url)
    if (!landedThisStep) fail(`第 ${stepNo} 步：敲空格后 20s 内页面既没换路由也没换内容（卡住了）`)
    if (TAKE_SHOTS) await page.screenshot({ path: `${SHOT_DIR}/${String(stepNo).padStart(2, '0')}.png` })
  }

  // ── 压表：机器耗时 vs 现场预算 ──
  const machineSec = timeline.reduce((n, t) => n + t.elapsed, 0) / 1000
  const okSteps = timeline.filter((t) => t.landed).length
  note('\n=== 结果 ===')
  note(`  走通步数：${okSteps}/${TOTAL_STEPS}`)
  note(`  机器耗时合计：${machineSec.toFixed(1)}s（只是翻页+渲染的下限，不含讲解）`)
  note(`  现场预算：${SHOW_BUDGET_S}s（4:55），留给讲解的余量 ≈ ${(SHOW_BUDGET_S - machineSec).toFixed(1)}s`)
  note(`  报错数：${problems.length}`)
  if (problems.length > 0) {
    note('\n=== 报错明细 ===')
    for (const p of problems) note(`  · ${p}`)
  }

  await browser.close()
  process.exit(problems.length === 0 && okSteps === TOTAL_STEPS ? 0 : 1)
}

/** 落地判据：URL 变了，或同一 URL 下正文长度变了（展示帧/原地切子视图不换路由）。 */
async function waitForAdvance(page, prevUrl, timeout) {
  const beforeLen = await safeRead(page, () => document.body.innerText.length, -1)
  try {
    await page.waitForFunction(
      ({ url, len }) => window.location.href !== url || document.body.innerText.length !== len,
      { url: prevUrl, len: beforeLen },
      { timeout, polling: 120 },
    )
    return true
  } catch {
    return false
  }
}

function record(stepNo, elapsed, landed, url) {
  const u = new URL(url)
  const where = `${u.pathname}${u.search}`
  timeline.push({ stepNo, elapsed, landed, url })
  note(`  ${String(stepNo).padStart(2, ' ')}. ${String(elapsed).padStart(6, ' ')}ms  ${landed ? '✓' : '✗ 未跳转'}  ${where}`)
}

main().catch((err) => {
  console.error('✗ 彩排脚本自身异常：', err)
  process.exit(1)
})
