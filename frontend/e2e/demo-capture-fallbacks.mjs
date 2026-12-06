/**
 * 诉讼线演示 · 重抓「3 秒超时兜底截图」。
 *
 * ═══ 这些图是干什么的 ═══
 * `demo-api.ts` 的 `runDemoActionWithFallback` 给每个 `run` 动作设了 3 秒兜底：
 * 超过 3 秒就放弃等待，改显示一张预置终态截图，保证现场永不空屏。截图一旦和当前
 * 界面不一致，兜底反而会让评委看到「另一个版本的产品」——所以它必须跟着界面重抓。
 *
 * ═══ 为什么截图要「真跑一次再截」 ═══
 * 兜底图要长得像**这个动作真做完的样子**。若截一张空面板或只截按钮，超时那一刻
 * 屏幕上就只剩空白。所以脚本先真点一次（后端在本地通常 1–2 秒内返回），等结果条
 * 「真执行完成」出现，再截**那个结果所在的 section**，而不是整页。
 *
 * ═══ 前置条件 ═══
 *   ① 演示栈在跑且数据已 seed：5095 前端 + 8005 后端（`make match-demo-up`）。
 *   ② 本机有 playwright（仓库 frontend/package.json 未声明该依赖，脚本刻意用 bare specifier）。
 *
 * 用法：
 *   node frontend/e2e/demo-capture-fallbacks.mjs
 *   BASE=http://127.0.0.1:5095 OUT=frontend/public/demo-litigation/fallbacks node frontend/e2e/demo-capture-fallbacks.mjs
 *
 * 退出码：0 = 六张全抓到；1 = 有动作没抓到（明细见输出）。
 */

import { chromium } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:5095'
const OUT = process.env.OUT || 'frontend/public/demo-litigation/fallbacks'
const CONSOLE = `${BASE}/demo/litigation`

/**
 * 每个动作：在哪一页（控制台步号，1 起）、点哪个按钮（正则，按钮成功后会改文案，
 * 所以只匹配开头那段稳定文字）、存成什么文件名。
 */
const TARGETS = [
  { action: 'generate_contract', stepNo: 3, button: /自动生成委托代理合同|已生成：/, file: 'generate-contract.png' },
  { action: 'oa_filing', stepNo: 3, button: /派 BOT 去律所 OA 立案|OA 已立项/, file: 'oa-filing.png' },
  { action: 'multi_agent_score', stepNo: 9, button: /重新打分/, file: 'multi-agent-score.png' },
  { action: 'court_inbox_sync', stepNo: 13, button: /同步一张网/, file: 'court-inbox-sync.png' },
  { action: 'court_sms_bridge', stepNo: 13, button: /执行四步桥接/, file: 'court-sms-bridge.png' },
  { action: 'oa_archive_submit', stepNo: 15, button: /一键提交/, file: 'oa-archive-submit.png' },
]

/** 结果到位判据：`RunFallbackBanner` 印「真执行完成」，OA 归档那块印「已提交」（它不是
 *  RunFallbackBanner 的形态，却是同一件「动作真跑完了」的意思）。两个都认。 */
const DONE_TEXT = /真执行完成|已提交/

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 })
  const page = await context.newPage()
  const problems = []

  page.on('pageerror', (err) => problems.push(`pageerror: ${err.message}`))

  console.log(`\n=== 重抓兜底截图 → ${OUT} ===`)

  for (const target of TARGETS) {
    // 每次从「干净的一页」开始：按钮成功后文案会变，复用同一页会让下一次点不到
    await page.goto(`${CONSOLE}?step=${target.stepNo - 1}`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(900)

    const section = page.locator('section').filter({ has: page.getByRole('button', { name: target.button }) }).first()

    // 有些步带 runAction，进页面就自动跑完了：这时已经没有「真执行完成」之外的形态，直接截
    const alreadyDone = (await page.getByText(DONE_TEXT).count()) > 0
    if (!alreadyDone) {
      const button = page.getByRole('button', { name: target.button }).first()
      if ((await button.count()) === 0) {
        problems.push(`${target.action}: 找不到按钮 ${target.button}`)
        console.log(`  ✗ ${target.action}: 找不到按钮`)
        continue
      }
      await button.click()
      try {
        await page.getByText(DONE_TEXT).first().waitFor({ timeout: 25_000 })
      } catch {
        problems.push(`${target.action}: 点了按钮但 25s 内没出现「${DONE_TEXT}」结果条`)
        console.log(`  ✗ ${target.action}: 等结果超时`)
        continue
      }
    }
    await page.waitForTimeout(500)

    const box = (await section.count()) > 0 ? section : page.locator('body')
    const path = `${OUT}/${target.file}`
    await box.first().screenshot({ path })
    console.log(`  ✓ ${target.action} → ${target.file}`)
  }

  if (problems.length > 0) {
    console.log('\n=== 失败明细 ===')
    for (const p of problems) console.log(`  · ${p}`)
  }
  await browser.close()
  process.exit(problems.length === 0 ? 0 : 1)
}

main().catch((err) => {
  console.error('✗ 抓图脚本自身异常：', err)
  process.exit(1)
})
