#!/usr/bin/env node
/**
 * 构建期预压缩：为 frontend/dist 下的文本静态资源生成 .gz 同级文件，
 * 供 nginx `gzip_static on;` 零实时压缩直出（Phase 5 / 2026-12-17）。
 *
 * 为什么不在 nginx 里实时压：每个静态资源首次回源都要 nginx worker 现场 zlib 压缩；
 * 构建期压一次后 gzip_static 直接发 .gz（模块已编译进 homebrew nginx：--with-http_gzip_static_module）。
 *
 * 用法：node scripts/precompress.mjs [distDir]   （默认 frontend/dist）
 * 幂等：每次都重写 .gz（构建产物 hash 名变，旧 .gz 随之被 vite 的 emptyOutDir 清掉）。
 */
import { readdirSync, statSync, readFileSync, writeFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { gzipSync, constants as zlibConstants } from 'node:zlib'

const ROOT = process.argv[2] || join(process.cwd(), 'dist')
const MIN_BYTES = 1024 // 与 nginx gzip_min_length 1024 对齐：太小的文件压了反而更大
const COMPRESSIBLE = /\.(js|mjs|css|html|svg|json|woff2?|txt)$/i

function walk(dir, out = []) {
  let entries
  try {
    entries = readdirSync(dir)
  } catch {
    return out
  }
  for (const name of entries) {
    const full = join(dir, name)
    let st
    try {
      st = statSync(full)
    } catch {
      continue
    }
    if (st.isDirectory()) walk(full, out)
    else out.push(full)
  }
  return out
}

let count = 0
let rawBytes = 0
let gzBytes = 0
for (const file of walk(ROOT)) {
  if (!COMPRESSIBLE.test(file)) continue
  if (file.endsWith('.gz')) continue
  let buf
  try {
    buf = readFileSync(file)
  } catch {
    continue
  }
  if (buf.length < MIN_BYTES) continue
  const gz = gzipSync(buf, { level: zlibConstants.Z_BEST_COMPRESSION })
  writeFileSync(`${file}.gz`, gz)
  count += 1
  rawBytes += buf.length
  gzBytes += gz.length
}

const pct = rawBytes > 0 ? ((gzBytes / rawBytes) * 100).toFixed(1) : '0'
console.log(`precompress: ${count} files → .gz (${(rawBytes / 1024).toFixed(0)}KB → ${(gzBytes / 1024).toFixed(0)}KB, ${pct}%) in ${relative(process.cwd(), ROOT) || '.'}`)
