/**
 * api-rows.ts 的「本地扩展」必须真有后端来源（node，直接读源码）。
 *
 * 事故现场（全仓审计 f-0076-f9）：`ClientHit` 曾在生成物 `PartyListOut` 上追加
 * `client_type?: string | null`，注释还写着「schema 未声明的额外字段」。但该类型的唯一
 * 端点 GET /client/parties/search 只构造 id/name/phone/is_our_client 四个字段再
 * model_dump()（`backend/apps/client/api/client_api.py`），响应结构里不可能有
 * client_type —— 读它的调用方只会静默拿到 undefined，类型却在鼓励这么写。
 * 类型层漂移运行时抓不到，所以这里对源码钉死：ClientHit 不许再补后端不返回的键。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const SOURCE = readFileSync(resolve(__dirname, 'api-rows.ts'), 'utf8')

/** `export type ClientHit` 这一条声明（到空行为止） */
function clientHitBlock(): string {
  const start = SOURCE.indexOf('export type ClientHit')
  expect(start, 'api-rows.ts 必须导出 ClientHit').toBeGreaterThanOrEqual(0)
  return SOURCE.slice(start).split(/\n\s*\n/)[0] ?? ''
}

describe('ClientHit 与后端 /client/parties/search 同形', () => {
  it('不得补后端不返回的字段（client_type 属 /clients/paged 的 ClientListItemOut）', () => {
    expect(clientHitBlock()).not.toContain('client_type')
  })

  it('形状直接取自生成物 PartyListOut', () => {
    expect(clientHitBlock()).toContain("components['schemas']['PartyListOut']")
  })
})
