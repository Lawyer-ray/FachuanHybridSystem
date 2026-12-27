import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

/**
 * 对比度契约：`index.css` 的语义 token 对必须满足 WCAG AA 的最低比例。
 *
 * 为什么要有它：DESIGN.md §3 写了「文字 ≥4.5:1、图形/描边 ≥3:1」「`-fg` 档对比度归规范管，
 * 不归页面管」，但此前只有字号标尺有单测（`design-tokens.test.ts`），颜色这一层纯靠人眼。
 * 实测过的两次翻车都是**静默**的：暗色 `--border-light` 与 `--card` 同值（1.00:1，发丝线
 * 消失）、暗色 `--muted-foreground` 0.60 在 card 上只有 4.39:1。这类漂移在构建/lint/tsc
 * 里全绿，只有逐对算比例才拦得住。
 *
 * 本文件只读 `src/index.css` 文本（不跑浏览器、无新依赖），解析 `:root`（浅色）与 `.dark`
 * （暗色）两块里的颜色声明，按 WCAG 2.x 相对亮度算对比比例。支持 `#rgb` / `#rrggbb` /
 * `oklch(L C H)`（OKLab → 线性 sRGB → gamma 编码，逐行对齐 Ottosson 的官方矩阵）。
 * 遇到不认识的写法**直接抛错**，不静默跳过——跳过等于伪造通过。
 *
 * 白名单（`ALLOWLIST`）规则：
 * - 只允许记**现状已不达标**的对，写清实测比例与原因；
 * - **只减不增**：修好比例后必须把对应的行删掉，否则下面的「白名单里每一条现在都必须真的不达标」
 *   用例会挂红（这是棘轮，反向也锁住）；
 * - 新增条目只能在 review 里被质疑，不能顺手加进来。
 */

const CSS_PATH = resolve(__dirname, '../index.css')
const css = readFileSync(CSS_PATH, 'utf8')

type RGB = readonly [number, number, number]

/** 去掉 `/* … *\/` 注释（保留长度无关），避免注释里的字面花括号干扰下面的块级配对。 */
function stripComments(input: string): string {
  return input.replace(/\/\*[\s\S]*?\*\//g, '')
}

/** 取「选择器 `{` … 配对 `}`」的块体；选择器必须出现在行首（`^selector\s*{`）。 */
function extractBlock(source: string, selector: string): string {
  const header = new RegExp(`^${selector}\\s*\\{`, 'm')
  const match = header.exec(source)
  if (!match) throw new Error(`index.css 里没找到 ${selector} 块`)
  const start = source.indexOf('{', match.index) + 1
  let depth = 1
  for (let i = start; i < source.length; i += 1) {
    const ch = source[i]
    if (ch === '{') depth += 1
    else if (ch === '}') {
      depth -= 1
      if (depth === 0) return source.slice(start, i)
    }
  }
  throw new Error(`${selector} 块的花括号没有配对`)
}

/** 把块体解析成 `--name → 原始值`（`--text-meta: 11px` 这类非颜色声明也在里面，用不到就忽略）。 */
function parseDeclarations(block: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const raw of block.split(';')) {
    const decl = raw.trim()
    if (!decl.startsWith('--')) continue
    const colon = decl.indexOf(':')
    if (colon < 0) continue
    out[decl.slice(2, colon).trim()] = decl.slice(colon + 1).trim()
  }
  return out
}

function hexToRgb(hex: string): RGB | null {
  const body = hex.slice(1)
  if (!/^[0-9a-fA-F]+$/.test(body)) return null
  if (body.length !== 3 && body.length !== 6) return null
  // `#rgb` 展开成 `#rrggbb`（`"a".repeat` 而不是 `body[0] + body[0]`：后者在
  // noUncheckedIndexedAccess 下是 `string | undefined`，tsc -b 会报 TS2532）。
  const full =
    body.length === 3
      ? [...body].map((ch) => ch.repeat(2)).join('')
      : body
  const r = Number.parseInt(full.slice(0, 2), 16)
  const g = Number.parseInt(full.slice(2, 4), 16)
  const b = Number.parseInt(full.slice(4, 6), 16)
  return [r, g, b]
}

/**
 * OKLCH → sRGB（D65，Ottosson OKLab 公式）。
 * 步骤：OKLCH(L C H) → OKLab(a b) → LMS'（立方前的三次方）→ 线性 sRGB → sRGB gamma 编码。
 * 越界分量夹到 [0,1]（这几套 token 都在色域内，夹紧只是兜底）。
 */
function oklchToRgb(inner: string): RGB | null {
  const parts = inner.trim().split(/\s+/)
  if (parts.length < 3) return null
  const L = Number(parts[0])
  const C = Number(parts[1])
  const H = Number(parts[2])
  if (![L, C, H].every((n) => Number.isFinite(n))) return null
  const hRad = (H * Math.PI) / 180
  const a = C * Math.cos(hRad)
  const b = C * Math.sin(hRad)
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b
  const s_ = L - 0.0894841775 * a - 1.291485548 * b
  const l = l_ ** 3
  const m = m_ ** 3
  const s = s_ ** 3
  const lin = [
    +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ]
  const encode = (x: number): number => {
    const clamped = Math.min(1, Math.max(0, x))
    const gamma = clamped <= 0.0031308 ? 12.92 * clamped : 1.055 * clamped ** (1 / 2.4) - 0.055
    return Math.round(gamma * 255)
  }
  return [encode(lin[0] as number), encode(lin[1] as number), encode(lin[2] as number)]
}

/** 解析一个颜色声明值。认不出就抛错（绝不返回假值让断言蒙混过关）。 */
function parseColor(name: string, raw: string): RGB {
  const value = raw.trim()
  if (value.startsWith('#')) {
    const rgb = hexToRgb(value)
    if (rgb) return rgb
  }
  if (value.startsWith('oklch(') && value.endsWith(')')) {
    const rgb = oklchToRgb(value.slice('oklch('.length, -1))
    if (rgb) return rgb
  }
  throw new Error(`--${name} 的颜色值无法解析：${value}`)
}

function srgbToLinear(channel: number): number {
  const c = channel / 255
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}

/** WCAG 2.x 相对亮度。 */
function luminance(rgb: RGB): number {
  return 0.2126 * srgbToLinear(rgb[0]) + 0.7152 * srgbToLinear(rgb[1]) + 0.0722 * srgbToLinear(rgb[2])
}

/** WCAG 2.x 对比比例（(L1+0.05)/(L2+0.05)，亮者在上）。 */
function contrastRatio(fg: RGB, bg: RGB): number {
  const l1 = luminance(fg)
  const l2 = luminance(bg)
  const hi = Math.max(l1, l2)
  const lo = Math.min(l1, l2)
  return (hi + 0.05) / (lo + 0.05)
}

const cleanCss = stripComments(css)
const themes = {
  light: parseDeclarations(extractBlock(cleanCss, ':root')),
  dark: parseDeclarations(extractBlock(cleanCss, '\\.dark')),
} as const

type Mode = keyof typeof themes

/** 一条契约：前景 token、底色 token、最低比例。 */
type PairSpec = {
  fg: string
  bg: string
  /** 门槛来源：文字 4.5（WCAG AA 1.4.3 / DESIGN.md §3）；图形描边 3（1.4.11）；发丝线 1.3（DESIGN.md §3 登记值） */
  min: number
  why: string
}

const TEXT_MIN = 4.5
const GRAPHIC_MIN = 3
/** 发丝线（`--border-light`）不是文字也不是控件边框，按 DESIGN.md §3 登记的口径 ≥1.3:1 起算。 */
const HAIRLINE_MIN = 1.3

const PAIRS: readonly PairSpec[] = [
  // ── 正文 / 次级文字（≥4.5） ──
  { fg: 'muted-foreground', bg: 'card', min: TEXT_MIN, why: '卡片里的副行文字（全站主力辅助字色）' },
  { fg: 'muted-foreground', bg: 'background', min: TEXT_MIN, why: '页面底上的次级文字' },
  { fg: 'muted-foreground', bg: 'muted', min: TEXT_MIN, why: 'bg-muted 底上的次级文字（PhotoPageView 占位等）' },
  { fg: 'foreground', bg: 'card', min: TEXT_MIN, why: '卡片正文' },
  { fg: 'foreground', bg: 'background', min: TEXT_MIN, why: '页面正文' },
  { fg: 'secondary-foreground', bg: 'card', min: TEXT_MIN, why: '卡片里强调正文（非手写体的二级正文）' },
  // ── 状态文字（-fg 档，全站 StatusBadge / 错误文案） ──
  { fg: 'status-red-fg', bg: 'card', min: TEXT_MIN, why: '危险 / 逾期文字' },
  { fg: 'status-green-fg', bg: 'card', min: TEXT_MIN, why: '成功 / 完成文字' },
  { fg: 'status-yellow-fg', bg: 'card', min: TEXT_MIN, why: '提醒 / 待办文字' },
  { fg: 'status-blue', bg: 'card', min: TEXT_MIN, why: '信息 / 进行中文字（blue 主色本身当字用，DESIGN.md §3 不设 -fg）' },
  { fg: 'status-purple', bg: 'card', min: TEXT_MIN, why: '特殊 / 已归档文字' },
  { fg: 'status-red-fg', bg: 'status-red-bg', min: TEXT_MIN, why: 'StatusBadge red 档文字贴在自家浅底' },
  { fg: 'status-green-fg', bg: 'status-green-bg', min: TEXT_MIN, why: 'StatusBadge green 档' },
  { fg: 'status-yellow-fg', bg: 'status-yellow-bg', min: TEXT_MIN, why: 'StatusBadge yellow 档' },
  { fg: 'status-blue', bg: 'status-blue-bg', min: TEXT_MIN, why: 'StatusBadge blue 档' },
  { fg: 'status-purple', bg: 'status-purple-bg', min: TEXT_MIN, why: 'StatusBadge purple 档' },
  { fg: 'status-red-fg', bg: 'muted', min: TEXT_MIN, why: 'hover:bg-secondary 时的危险动作文字' },
  { fg: 'status-yellow-fg', bg: 'muted', min: TEXT_MIN, why: 'hover:bg-secondary 时的提醒文字' },
  { fg: 'destructive', bg: 'card', min: TEXT_MIN, why: 'text-destructive 错误文案（73 个文件在用）' },
  // ── 主按钮对比 ──
  { fg: 'primary-foreground', bg: 'primary', min: TEXT_MIN, why: '深色实底主按钮的字' },
  // ── 图形 / 焦点环 / 发丝线 ──
  { fg: 'ring', bg: 'card', min: GRAPHIC_MIN, why: 'focus-visible:ring-ring 焦点环在卡片上（1.4.11 需 3:1）' },
  { fg: 'ring', bg: 'background', min: GRAPHIC_MIN, why: '焦点环在页面底上' },
  { fg: 'border-light', bg: 'card', min: HAIRLINE_MIN, why: '节间发丝线（DESIGN.md §3 登记 ≥1.3:1）' },
] as const

/** 契约对的身份键：`<fg> on <bg> [<mode>]`；白名单与断言消息都用它。 */
function pairKey(pair: PairSpec, mode: Mode): string {
  return `${pair.fg} on ${pair.bg} [${mode}]`
}

/**
 * 白名单：**现状已不达标、已登记待办**的对。**只减不增。**
 * 每一条都必须写明实测比例与「为什么不在这条 PR 里改」。
 * 修好之后必须删除对应行——下面有反向断言，留着旧行会挂红。
 */
const ALLOWLIST: readonly string[] = [
  // 4.40:1（浅色）。`--muted` #f4f4f5 比 `--card` 白更暗一点，4.83 → 4.40 掉到线下。
  // 实际用途极少（全仓仅 PhotoPageView 一处 bg-muted 底上的灰字），改令牌或改底都会动到
  // 其它页面的观感，留给 §8 中性色批次一起做（改令牌不归页面管）。
  'muted-foreground on muted [light]',
  // 4.48:1（浅色）。仅 `hover:bg-secondary` 的过渡态（ArchiveOASubmit 等），差 0.02。
  // 与上一条同因（muted/secondary 同值 #f4f4f5），一并等令牌调值。
  'status-yellow-fg on muted [light]',
  // 3.76:1（浅色）。`text-destructive` 在卡片上不足 4.5（暗色 6.50 达标）。
  // DESIGN.md §3 说「-fg 档对比度归规范管，不归页面管」——即改 `--destructive` 令牌本身，
  // 但浅色 `#ef4444` 同时是 `--status-red` 与填充色，换值波及全站红字/红底，不属本 PR。
  'destructive on card [light]',
  // 1.10:1（浅色）。DESIGN.md §3 写的「与 --card 对比 ≥1.3:1」只对暗色 oklch(0.31)（1.32）成立，
  // 浅色 `#f4f4f5` 对白实算 1.10——发丝线在浅色下本来就该极淡（它靠明暗差而非线条存在）。
  // 要达标得把浅色改深到 zinc-200 附近（#e4e4e7 ≈ 1.27 仍差一点，zinc-300 #d4d4d8 ≈ 1.48），
  // 这是视觉决策，留给设计侧拍板。
  'border-light on card [light]',
] as const

/** 每对在每个主题下算一次，供「达标」与「白名单」两组用例共用（只算一次，几毫秒）。 */
type Measurement = { key: string; spec: PairSpec; mode: Mode; ratio: number }

const measurements: Measurement[] = []
for (const mode of ['light', 'dark'] as const) {
  const tokens = themes[mode]
  for (const spec of PAIRS) {
    const rawFg = tokens[spec.fg]
    const rawBg = tokens[spec.bg]
    // 缺 token 直接挂红：token 改名/删除时不能静默跳过这一对。
    expect(rawFg, `index.css 的 ${mode} 块缺 --${spec.fg}`).toBeTypeOf('string')
    expect(rawBg, `index.css 的 ${mode} 块缺 --${spec.bg}`).toBeTypeOf('string')
    const ratio = contrastRatio(parseColor(spec.fg, rawFg as string), parseColor(spec.bg, rawBg as string))
    measurements.push({ key: pairKey(spec, mode), spec, mode, ratio })
  }
}

describe('对比度契约：index.css 语义 token 对（浅色 :root + 暗色 .dark）', () => {
  it('解析器自身：已知色值算出的比例与手算一致（防换算写错却全绿）', () => {
    // #71717a on #ffffff 手算 4.83:1（DESIGN.md §3 也记过这对）；#18181b on #ffffff = 17.72。
    expect(contrastRatio(parseColor('muted-foreground', '#71717a'), parseColor('card', '#ffffff'))).toBeCloseTo(4.83, 2)
    expect(contrastRatio(parseColor('primary', '#18181b'), parseColor('primary-foreground', '#ffffff'))).toBeCloseTo(17.72, 1)
    // oklch 换算：oklch(0.31 0.015 270) 对 oklch(0.22 0.015 270) 在 DESIGN.md/changelog 记作 1.32:1。
    expect(contrastRatio(parseColor('a', 'oklch(0.31 0.015 270)'), parseColor('b', 'oklch(0.22 0.015 270)'))).toBeCloseTo(1.32, 2)
  })

  it('每个 :root / .dark 块都解析到了 required token', () => {
    const required = ['card', 'background', 'muted', 'muted-foreground', 'border-light', 'primary', 'primary-foreground', 'status-red-fg', 'status-green-fg', 'status-yellow-fg', 'ring']
    for (const mode of ['light', 'dark'] as const) {
      for (const token of required) {
        expect(themes[mode][token], `${mode} 块缺 --${token}`).toBeTypeOf('string')
      }
    }
  })

  it('不在白名单里的对全部达标（文字 ≥4.5 / 图形 ≥3 / 发丝线 ≥1.3）', () => {
    const failures: string[] = []
    for (const m of measurements) {
      if (ALLOWLIST.includes(m.key)) continue
      if (m.ratio + 1e-9 < m.spec.min) {
        failures.push(`${m.key} = ${m.ratio.toFixed(2)}:1 < ${m.spec.min}（${m.spec.why}）`)
      }
    }
    expect(failures, `以下对比度契约未达标，且不在 ALLOWLIST 里：\n${failures.join('\n')}`).toEqual([])
  })

  it('白名单里每一条现在都真的不达标（棘轮：修好后必须删行，白名单只减不增）', () => {
    const stale: string[] = []
    const known = new Set(measurements.map((m) => m.key))
    for (const entry of ALLOWLIST) {
      if (!known.has(entry)) {
        stale.push(`${entry}：不是契约对（名字写错了，或该对已从 PAIRS 删掉）`)
        continue
      }
      const m = measurements.find((x) => x.key === entry)
      if (m && m.ratio + 1e-9 >= m.spec.min) {
        stale.push(`${entry}：现已达标 ${m.ratio.toFixed(2)}:1 ≥ ${m.spec.min}，请从 ALLOWLIST 删掉这一行`)
      }
    }
    expect(stale, `ALLOWLIST 里有过期条目（只减不增）：\n${stale.join('\n')}`).toEqual([])
  })

  it('白名单条目都写明了主题（[light] / [dark]）', () => {
    for (const entry of ALLOWLIST) {
      expect(entry, `白名单条目缺主题：${entry}`).toMatch(/\[(light|dark)\]$/)
    }
  })
})
