#!/usr/bin/env node
/**
 * 把散落的任意值收敛到设计标尺（`frontend/DESIGN.md`）。
 *
 * 只做两类机械替换，**不含判断**：
 *   1. `text-[11.5px]` → `text-meta`（字号 8 档）
 *   2. `rounded-[7px]` → `rounded-ctl`（圆角 5 档）
 *
 * 为什么必须写成脚本而不是手工改：存量 3,000+ 处，手改必然漏、必然带进新偏差。
 * 为什么映射表写死在文件里而不是「就近取整」：就近取整会让同一个视觉层级在不同
 * 文件里落到不同档（8.5 取 8、10.5 取 11），那正是本规范要消灭的漂移。映射表是
 * 规范的一部分，改它等于改规范 —— 改前先改 DESIGN.md。
 *
 * 用法：
 *   node scripts/codemod-design-tokens.mjs            # 干跑，只打印统计
 *   node scripts/codemod-design-tokens.mjs --write    # 落盘
 *   node scripts/codemod-design-tokens.mjs --write --only src/features/home
 */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { join, relative } from 'node:path'

const ROOT = new URL('..', import.meta.url).pathname
const SRC = join(ROOT, 'src')

/** 字号标尺：px → 语义类名。键是**存量实测值**，值是 DESIGN.md 的 8 档。 */
const FONT = new Map(
  Object.entries({
    '8.5': 'micro', '9': 'micro', '9.5': 'micro', '10': 'micro', '10.5': 'micro',
    '11': 'meta', '11.5': 'meta',
    '12': 'small', '12.5': 'small',
    '13': 'body', '13.5': 'body', '14': 'body',
    '14.5': 'lead', '15': 'lead', '15.5': 'lead', '16': 'lead', '17': 'lead',
    '18': 'title', '19': 'title',
    '21': 'display', '22': 'display', '23': 'display',
    '24': 'hero', '26': 'hero', '28': 'hero', '30': 'hero',
  }),
)

/** 圆角标尺：px → 语义类名。1–5 都是「小标签」，6–7 是「控件」，8–10 是「卡片」。 */
const RADIUS = new Map(
  Object.entries({
    '0': 'tag', '1': 'tag', '2': 'tag', '3': 'tag', '4': 'tag', '5': 'tag',
    '6': 'ctl', '7': 'ctl',
    '8': 'card', '9': 'card', '10': 'card',
    '11': 'panel', '12': 'panel', '13': 'panel', '14': 'panel', '16': 'panel',
    '99': 'pill', '999': 'pill',
  }),
)

const args = process.argv.slice(2)
const write = args.includes('--write')
const onlyIdx = args.indexOf('--only')
const only = onlyIdx >= 0 ? args[onlyIdx + 1] : ''

/** 递归收集 .ts/.tsx（跳过生成物与 node_modules）。 */
function walk(dir) {
  const out = []
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === 'dist') continue
    const full = join(dir, name)
    const st = statSync(full)
    if (st.isDirectory()) out.push(...walk(full))
    else if (/\.(ts|tsx)$/.test(name) && name !== 'api-schema.d.ts') out.push(full)
  }
  return out
}

const files = walk(only ? join(ROOT, only) : SRC)
const stats = { files: 0, font: 0, radius: 0, fontSkipped: 0, radiusSkipped: 0, details: new Map() }

/** 记录「原值 → 目标」的分布，用于汇报与 DESIGN.md 的追认。 */
function bump(kind, from, to) {
  const key = `${kind}:${from} → ${to}`
  stats.details.set(key, (stats.details.get(key) ?? 0) + 1)
}

for (const file of files) {
  const src = readFileSync(file, 'utf8')
  let next = src

  next = next.replace(/text-\[([0-9]*\.?[0-9]+)px\]/g, (whole, px) => {
    const hit = FONT.get(px)
    if (!hit) {
      stats.fontSkipped += 1
      return whole
    }
    stats.font += 1
    bump('font', whole, `text-${hit}`)
    return `text-${hit}`
  })

  next = next.replace(/rounded-\[([0-9]*\.?[0-9]+)(px|%)\]/g, (whole, n, unit) => {
    const hit = unit === '%' && n === '50' ? 'full' : RADIUS.get(n)
    if (!hit) {
      stats.radiusSkipped += 1
      return whole
    }
    stats.radius += 1
    bump('radius', whole, `rounded-${hit}`)
    return `rounded-${hit}`
  })

  if (next !== src) {
    stats.files += 1
    if (write) writeFileSync(file, next)
  }
}

const mode = write ? '已写入' : '干跑（加 --write 落盘）'
console.log(`\n[${mode}] 扫描 ${files.length} 个文件，命中 ${stats.files} 个`)
console.log(`  字号  ${stats.font} 处替换，${stats.fontSkipped} 处未在标尺内（保留原值，需人工判定）`)
console.log(`  圆角  ${stats.radius} 处替换，${stats.radiusSkipped} 处未在标尺内`)
console.log('\n映射明细：')
for (const [k, v] of [...stats.details].sort((a, b) => b[1] - a[1])) {
  console.log(`  ${String(v).padStart(4)}  ${k}`)
}
if (stats.fontSkipped || stats.radiusSkipped) {
  console.log('\n未命中项请用以下命令定位，逐个人工判定：')
  console.log("  grep -rn 'text-\\[[0-9.]*px\\]\\|rounded-\\[[0-9.]*px\\]' src --include=*.tsx\n")
}
