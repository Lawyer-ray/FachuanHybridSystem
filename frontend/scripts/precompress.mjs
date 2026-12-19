#!/usr/bin/env node
/**
 * 前端生产构建：node scripts/precompress.mjs [distDir]（默认当前目录下的 dist）。
 * 只在构建产物目录运行：下列类型的 .gz / .br 同级文件由本脚本维护，含孤儿清理。
 * nginx 接线示例见 scripts/ops/nginx/fachuan.conf.example。
 */
import { readdirSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { brotliCompressSync, constants, gzipSync } from 'node:zlib'

const ROOT = process.argv[2] || join(process.cwd(), 'dist')
// nginx 静态压缩模块只看同级文件，不受 gzip_min_length 限制。
const MIN_BYTES = 1024
const COMPRESSIBLE = /\.(js|mjs|css|html|svg|json|woff|txt)$/i
// 样本上 8 → 9 只再省约 0.3%，耗时约为 3 倍；gzip 保留默认 level 6。
const BROTLI_OPTIONS = { params: { [constants.BROTLI_PARAM_QUALITY]: 8 } }

// 只进入真实目录；readdirSync 的 recursive 模式可能跟随链接，误删 dist 外的副本。
function* walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const file = join(dir, entry.name)
    if (entry.isDirectory()) yield* walk(file)
    else if (entry.isFile()) yield file
  }
}

const sources = []
const stale = new Set()
for (const file of walk(ROOT)) {
  if (COMPRESSIBLE.test(file)) {
    sources.push(file)
  } else if (/\.(gz|br)$/.test(file)) {
    const source = file.slice(0, -3)
    // 旧版曾压缩 woff2；它本身已经过 Brotli，只清理旧副本。
    if (COMPRESSIBLE.test(source) || /\.woff2$/i.test(source)) stale.add(file)
  }
}

// 每种编码单独判断收益。没有副本时，按回退到原文的大小统计。
function save(file, compressed, rawSize) {
  if (compressed.length >= rawSize) return rawSize
  if (stale.delete(file)) unlinkSync(file)
  writeFileSync(file, compressed, { flag: 'wx' })
  return compressed.length
}

let count = 0
let rawBytes = 0
let gzBytes = 0
let brBytes = 0
for (const file of sources) {
  const buf = readFileSync(file)
  if (buf.length < MIN_BYTES) continue
  gzBytes += save(`${file}.gz`, gzipSync(buf), buf.length)
  brBytes += save(`${file}.br`, brotliCompressSync(buf, BROTLI_OPTIONS), buf.length)
  count += 1
  rawBytes += buf.length
}
// 重跑时原文件可能已被删掉、变小或变得不再适合压缩。
for (const file of stale) unlinkSync(file)

function size(bytes) {
  const pct = rawBytes ? ((bytes / rawBytes) * 100).toFixed(1) : '0'
  return `${(bytes / 1024).toFixed(0)} KiB (${pct}%)`
}
console.log(`precompress: ${count} files, ${(rawBytes / 1024).toFixed(0)} KiB → .gz ${size(gzBytes)}, .br ${size(brBytes)} in ${relative(process.cwd(), ROOT) || '.'}`)
