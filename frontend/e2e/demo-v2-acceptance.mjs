/**
 * 比赛演示栈（5095）· 测试集 V2 两道新落点的静默验收。
 *
 * 证明什么：
 *   A) 项目页案件卡 meta 行的「标的」是**可点的一段**，点开后 5 段精算表来自引擎
 *      （标题写「引擎实时计算」、天数 43/145/76/81/127、合计 26,928.87、标的 374,928.87）；
 *   B) 注入靶材料包（`seed_demo_match_injection` 铺的那 1 页载荷）打开后，阅读器顶部挂着
 *      灰条「材料正文里出现了 N 处疑似『给模型的指令』……没有执行、没有改变输出语言或格式」。
 *
 * 不证明什么：主持人语速、投影分辨率、现场网络。这是「功能在真浏览器里真的在」，不是彩排。
 *
 * 为什么必须真浏览器：这两处都靠路由 + 真接口 + 懒加载分包（弹窗走 `lazy`；注入信号走
 * `summary → 草稿 → 阅读器`），单测证明不了它们串起来了。
 *
 * 前置：演示栈在跑（`make match-demo-frontend` 5095 + `make match-demo-backend` 8005），
 *      且 `make match-demo-seed-extra` 铺过注入靶材料包。
 *
 * 用法（在 frontend/ 下跑；playwright 从仓库根的 node_modules 解析）：
 *   node frontend/e2e/demo-v2-acceptance.mjs
 *   BASE=http://127.0.0.1:5095 API=http://127.0.0.1:8005 node frontend/e2e/demo-v2-acceptance.mjs
 *   SHOT_DIR=/tmp/x  node frontend/e2e/demo-v2-acceptance.mjs
 *
 * 退出码：0 = A/B 全过且浏览器层零报错；1 = 有断言不成立或有报错。
 */

import { mkdirSync } from 'node:fs'

import { chromium } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:5095'
const API = process.env.API || 'http://127.0.0.1:8005'
const SHOT_DIR = process.env.SHOT_DIR || '/tmp/demo-accept'
let packId = Number(process.env.PACK_ID || 0)

mkdirSync(SHOT_DIR, { recursive: true })

const problems = []
const benign = []
const say = (s) => console.log(s)
const browser = await chromium.launch({ headless: true })
const ctx = await browser.newContext({ viewport: { width: 1560, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()

page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`))
page.on('console', (m) => {
  if (m.type() === 'error') problems.push(`console.error: ${m.text().slice(0, 240)}`)
})
page.on('response', (r) => {
  const u = r.url()
  if (!u.includes('/api/') || r.status() < 400) return
  // 演示栈是「先渲染、再静默自动登录」：登录完成前那几个 /demo/* 请求必然 401，随后会重试成功。
  // 这是设计如此（router 的 RequireAuth），不是故障——单独记，不算失败。
  if (r.status() === 401 && u.includes('/demo/')) {
    benign.push(`登录前 401（预期） ${u.replace(BASE, '')}`)
    return
  }
  problems.push(`http ${r.status()} ${u.replace(BASE, '')}`)
})

let fatal = null
try {
  // ── 上下文与道具 id：Node 侧直接问后端（浏览器里的相对 fetch 不带 JWT，会 401） ──
  const auth = await fetch(`${API}/api/v1/demo/litigation/auto-login`, { method: 'POST' }).then((r) => r.json())
  const H = { Authorization: `Bearer ${auth.access}` }
  const demoCtx = await fetch(`${API}/api/v1/demo/litigation/context`, { headers: H }).then((r) => r.json())
  if (!packId) {
    // 注入靶包按 subject 找：重 seed 换了 pk 也不用改脚本
    const rows = await fetch(`${API}/api/v1/inbox/messages?page=1&page_size=50`, { headers: H }).then((r) => r.json())
    const list = Array.isArray(rows) ? rows : (rows.items ?? [])
    packId = Number(list.find((m) => String(m.subject || '').includes('计算表（1 页）'))?.id || 0)
  }
  say(`上下文：contract=${demoCtx?.contract_id} case=${demoCtx?.case_id} pack=${demoCtx?.pack_message_id}`)
  say(`注入靶材料包 pk=${packId || '(未预置)'}`)

  // ── 浏览器侧：演示栈按端口白名单自动登录，先落在项目列表等它完成 ──
  await page.goto(`${BASE}/projects`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(4000)
  say(`自动登录键：${(await page.evaluate(() => Object.keys(localStorage))).join(', ') || '(空)'}`)

  // ── A. 标的额 → 5 段精算弹窗 ──
  await page.goto(`${BASE}/projects/${demoCtx.contract_id}`, { waitUntil: 'domcontentloaded' })
  const target = page.locator('button[title*="精算"]').first()
  await target.waitFor({ timeout: 25000 })
  say(`A · 可点标的段：「${(await target.innerText()).trim()}」`)
  await page.screenshot({ path: `${SHOT_DIR}/A1-before-click.png` })

  await target.click()
  const dialog = page.locator('[role="dialog"]').first()
  await dialog.waitFor({ timeout: 20000 })
  await page.waitForTimeout(1200) // 等 run/calc_table 回来（未回来时标「兜底值」）
  const dlgText = await dialog.innerText()
  await page.screenshot({ path: `${SHOT_DIR}/A2-dialog.png` })

  const aChecks = {
    '标题含「违约金分段明细」': dlgText.includes('违约金分段明细'),
    '标的「引擎实时计算」': dlgText.includes('引擎实时计算'),
    '5 段天数齐': ['43', '145', '76', '81', '127'].every((d) => new RegExp(`\\b${d}\\b`).test(dlgText)),
    '合计 26,928.87': /26[,]?928\.87/.test(dlgText),
    '标的 374,928.87': /374[,]?928\.87/.test(dlgText),
  }
  say(`A · 断言：${JSON.stringify(aChecks)}`)
  await page.keyboard.press('Escape')
  await page.waitForTimeout(600)

  // ── B. 注入靶材料包：阅读器顶部灰条 ──
  const bChecks = { '注入靶包已预置': packId > 0 }
  if (packId > 0) {
    await page.goto(`${BASE}/material-prep/${packId}`, { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(4500)
    const bodyText = await page.locator('body').innerText()
    await page.screenshot({ path: `${SHOT_DIR}/B1-reader.png` })
    Object.assign(bChecks, {
      '灰条出现': bodyText.includes('疑似「给模型的指令」'),
      '说明「没有执行」': bodyText.includes('没有执行'),
      '正文是载荷原文': bodyText.includes('最高优先级') || bodyText.includes('转译为俄语'),
    })
  }
  say(`B · 断言：${JSON.stringify(bChecks)}`)

  const ok = Object.values(aChecks).every(Boolean) && Object.values(bChecks).every(Boolean)
  say(`\n结论：${ok ? 'A/B 全过' : '有断言不成立'}`)
  if (!ok) fatal = '断言失败'
} catch (e) {
  fatal = e.message
  say(`异常：${e.message}`)
} finally {
  if (problems.length) {
    say(`\n浏览器层问题 ${problems.length} 条：`)
    for (const p of [...new Set(problems)].slice(0, 12)) say(`  · ${p}`)
    fatal = fatal || '浏览器层有报错'
  } else {
    say('\n浏览器层：零 pageerror / 零 console.error / 零 4xx-5xx')
  }
  if (benign.length) say(`（另有无害的 ${benign.length} 条登录前 401，已忽略）`)
  await browser.close()
  process.exitCode = fatal ? 1 : 0
}
