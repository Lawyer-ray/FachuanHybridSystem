import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { brotliDecompressSync, gunzipSync } from 'node:zlib'

function fixture(t) {
  const root = mkdtempSync(join(import.meta.dirname, '.precompress-'))
  t.after(() => rmSync(root, { recursive: true }))
  const dist = join(root, 'dist')
  mkdirSync(dist)
  const run = () => execFileSync(process.execPath, [join(import.meta.dirname, 'precompress.mjs'), dist])
  return { root, dist, run }
}

test('precompress: 递归压缩 ≥1 KiB 的资源，重跑两种编码都跟随原文更新', (t) => {
  const { dist, run } = fixture(t)
  mkdirSync(join(dist, 'assets'))
  const file = join(dist, 'assets', 'main.js')
  for (const content of [Buffer.alloc(1024, 'a'), Buffer.alloc(1024, 'b')]) {
    writeFileSync(file, content)
    run()
    assert.deepEqual(gunzipSync(readFileSync(`${file}.gz`)), content)
    assert.deepEqual(brotliDecompressSync(readFileSync(`${file}.br`)), content)
  }
  assert.deepEqual(readdirSync(join(dist, 'assets')).sort(), ['main.js', 'main.js.br', 'main.js.gz'])
})

test('precompress: 删除孤儿、过小或压缩无收益的副本，保留其他文件', (t) => {
  const { dist, run } = fixture(t)
  for (const name of ['gone.css', 'tiny.html', 'noise.woff', 'font.woff2', 'archive.tar.gz']) {
    writeFileSync(join(dist, name), Buffer.alloc(2048))
  }
  writeFileSync(join(dist, 'font.woff2.gz'), 'legacy')
  run()
  unlinkSync(join(dist, 'gone.css'))
  writeFileSync(join(dist, 'tiny.html'), Buffer.alloc(1023))
  writeFileSync(join(dist, 'noise.woff'), randomBytes(4096))
  run()
  assert.deepEqual(readdirSync(dist).sort(), ['archive.tar.gz', 'font.woff2', 'noise.woff', 'tiny.html'])
})

test('precompress: 不通过目录链接写入或删除 dist 外的文件', (t) => {
  const { root, dist, run } = fixture(t)
  const other = join(root, 'other')
  mkdirSync(other)
  writeFileSync(join(other, 'file.js'), Buffer.alloc(1024))
  writeFileSync(join(other, 'unrelated.css.gz'), 'keep')
  symlinkSync(other, join(dist, 'link'), 'junction')
  run()
  assert.deepEqual(readdirSync(other).sort(), ['file.js', 'unrelated.css.gz'])
})
