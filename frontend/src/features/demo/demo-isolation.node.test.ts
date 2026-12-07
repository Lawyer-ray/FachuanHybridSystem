/**
 * 演示数据的隔离门禁：`features/demo/fixtures.ts` 只允许演示目录自己引用。
 *
 * 为什么用测试而不是注释：仓库里 `bank-litigation/demo-data` 被 50 个生产文件
 * 直接 import，`HistoryBlock` 甚至在「接口返回空」时铺假记录。演示数据随包上线
 * 本身没问题，**被真实页面读到**才是事故。这里把边界变成会红的断言。
 */

import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import { ROUTES } from '@/app/paths'
import { pathForNavigate } from '@/features/copilot/ui-tools/routes'

const SRC = resolve(__dirname, '../..')
const DEMO_DIR = resolve(__dirname, '..')
const FIXTURES = resolve(DEMO_DIR, 'fixtures.ts')

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) walk(full, out)
    else if (/\.(ts|tsx)$/.test(name) && !/\.test\./.test(name)) out.push(full)
  }
  return out
}

const IMPORT_RE = /(?:from\s+|import\s*\(\s*)['"]([^'"]+)['"]/g

function importsOf(file: string): string[] {
  const text = readFileSync(file, 'utf8')
  const out: string[] = []
  for (const m of text.matchAll(IMPORT_RE)) {
    const spec = m[1]
    if (spec) out.push(spec)
  }
  return out
}

function resolvesToFixtures(importer: string, spec: string): boolean {
  let target: string
  if (spec.startsWith('@/')) target = resolve(SRC, spec.slice(2))
  else if (spec.startsWith('.')) target = resolve(dirname(importer), spec)
  else return false
  return target === FIXTURES || target === FIXTURES.replace(/\.ts$/, '')
}

describe('演示数据隔离', () => {
  it('fixtures 只被 features/demo 内部引用', () => {
    const offenders = walk(SRC)
      .filter((file) => !file.startsWith(DEMO_DIR))
      .flatMap((file) => importsOf(file).filter((s) => resolvesToFixtures(file, s)).map((s) => `${relative(SRC, file)} → ${s}`))
    expect(offenders).toEqual([])
  })

  it('演示路由不会被 AI 导航打开', () => {
    // 只列**本分支实际存在**的演示路由：诉讼线（demoLitigation / demoLive）随
    // `d9fffd9d0` 下线，恢复非诉线时没有把它们带回来。
    for (const path of [ROUTES.demo, ROUTES.demoCollab]) {
      expect(pathForNavigate(path), path).toBeNull()
    }
  })
})
