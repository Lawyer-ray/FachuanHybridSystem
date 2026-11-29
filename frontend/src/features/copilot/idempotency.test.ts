/**
 * 幂等键生成（`newIdempotencyKey`）。
 *
 * 这一层只有两个约束：
 * - **每次调用都不同**（同键 = 后端判定「重复提交」，律师的第二句话直接不执行）；
 * - 真机 Safari 走局域网 http 时 `crypto.randomUUID` 不存在，回退也不能炸
 *   （炸了就是「点发送没反应」，最难查的一类现场问题）。
 */

import { afterEach, describe, expect, it, vi } from 'vitest'

import { newIdempotencyKey } from './idempotency'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('newIdempotencyKey', () => {
  it('连续两次不同（同键会让第二次发送被判成重复提交）', () => {
    expect(newIdempotencyKey()).not.toBe(newIdempotencyKey())
  })

  it('长度不超后端上限，且字符落在后端接受的集合里', () => {
    // 不断言 UUID 形状：`crypto.randomUUID` 不是唯一分支——非 secure context（真机
    // Safari 走局域网 http）会回落成 36 进制手拼键，里面有 `g-z`。断言 UUID 形状的
    // 那一天起，这条用例就只在「有 randomUUID 的 Node」上绿，回退分支一跑就红。
    //
    // 真正该钉的是**后端契约**：`[A-Za-z0-9._:-]{1,64}`（超出上限后端会把它归一成
    // 空串 = 不去重，等于幂等键白做）。
    for (const key of [newIdempotencyKey(), newIdempotencyKey()]) {
      expect(key).toMatch(/^[A-Za-z0-9._:-]{1,64}$/)
      expect(key.length).toBeLessThanOrEqual(64)
    }
  })

  it('crypto.randomUUID 不存在时回退（非 secure context：真机 Safari 走局域网 http）', () => {
    // 只留一个没有 randomUUID 的 crypto：直接调会抛 TypeError，把整条发送链路打断
    vi.stubGlobal('crypto', {})
    const key = newIdempotencyKey()
    expect(key).toMatch(/^[a-z0-9]+-[a-z0-9]+-[a-z0-9]+$/)
    expect(key.length).toBeLessThanOrEqual(64)
    expect(newIdempotencyKey()).not.toBe(key)
  })
})
