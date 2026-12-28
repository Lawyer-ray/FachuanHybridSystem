/**
 * stream-frame 纯函数测试（node 环境，无 React / 无定时器）。
 *
 * 压在这里的不变量：
 * - 一帧里同一气泡的多段 delta 合成一段，长度/顺序都等于逐段追加（markdown
 *   前缀稳定的前提，见 `hooks/use-smooth-stream-text.ts` 的硬不变量）；
 * - 正文与思考分通道累加，互不污染；
 * - 空增量返回同一引用（接线层据此跳过写 store）；
 * - 一帧的补丁数 = 几个气泡，与 delta 段数无关——合帧的收益就在这一条。
 */
import { describe, expect, it } from 'vitest'

import {
  EMPTY_STREAM_FRAME,
  STREAM_FRAME_MS,
  pushStreamChunk,
} from './stream-frame'

describe('STREAM_FRAME_MS：合帧节拍', () => {
  it('钉在 33ms：与四端原生同口径，改它就是改观感', () => {
    expect(STREAM_FRAME_MS).toBe(33)
  })
})

describe('pushStreamChunk：帧内合帧', () => {
  it('空增量是无操作：返回同一个缓冲引用', () => {
    const buffer = pushStreamChunk(EMPTY_STREAM_FRAME, 'a1', 'content', '正文')
    expect(pushStreamChunk(buffer, 'a1', 'content', '')).toBe(buffer)
    expect(pushStreamChunk(EMPTY_STREAM_FRAME, 'a1', 'thinking', '')).toBe(EMPTY_STREAM_FRAME)
  })

  it('同一气泡的多段正文合成一段，顺序 = 到达顺序', () => {
    const chunks = ['第一段', '，第二段', '\n\n| a | b |\n', '| - | - |\n']
    let buffer = EMPTY_STREAM_FRAME
    for (const chunk of chunks) buffer = pushStreamChunk(buffer, 'a1', 'content', chunk)
    expect(buffer).toHaveLength(1)
    // 等价于逐段追加：合帧不能改内容，只能改写入次数
    expect(buffer[0]?.content).toBe(chunks.join(''))
    expect(buffer[0]?.thinking).toBe('')
  })

  it('正文与思考分通道：思考增量不带正文，也不把正文并进来', () => {
    let buffer = pushStreamChunk(EMPTY_STREAM_FRAME, 'a1', 'thinking', '先想')
    buffer = pushStreamChunk(buffer, 'a1', 'content', '再答')
    buffer = pushStreamChunk(buffer, 'a1', 'thinking', '再想')
    expect(buffer).toHaveLength(1)
    expect(buffer[0]).toMatchObject({ targetId: 'a1', content: '再答', thinking: '先想再想' })
  })

  it('只有思考、没有正文的帧：content 留空（thinkingDone 不得被带过）', () => {
    const buffer = pushStreamChunk(EMPTY_STREAM_FRAME, 'a1', 'thinking', '思考')
    expect(buffer[0]?.content).toBe('')
    expect(buffer[0]?.thinking).toBe('思考')
  })

  it('多答（两栏交错到达）：每栏各一段，顺序取首次出现', () => {
    let buffer = pushStreamChunk(EMPTY_STREAM_FRAME, 'dsh-1', 'content', 'B1')
    buffer = pushStreamChunk(buffer, 'pi-1', 'content', 'A1')
    buffer = pushStreamChunk(buffer, 'dsh-1', 'content', 'B2')
    buffer = pushStreamChunk(buffer, 'pi-1', 'content', 'A2')
    expect(buffer.map((p) => p.targetId)).toEqual(['dsh-1', 'pi-1'])
    expect(buffer.map((p) => p.content)).toEqual(['B1B2', 'A1A2'])
  })

  it('写入次数按气泡计：4 段 delta（单栏）只产出 1 个补丁', () => {
    const chunks = Array.from({ length: 4 }, (_, i) => `片段${i}`)
    const frame = chunks.reduce(
      (buf, chunk) => pushStreamChunk(buf, 'a1', 'content', chunk),
      EMPTY_STREAM_FRAME,
    )
    expect(chunks).toHaveLength(4)
    expect(frame).toHaveLength(1)
    expect(frame[0]?.content).toBe('片段0片段1片段2片段3')
  })

  it('不改原缓冲：flush 前的快照照样可用（纯函数，可安全留在 React state 里）', () => {
    const before = pushStreamChunk(EMPTY_STREAM_FRAME, 'a1', 'content', 'A')
    const after = pushStreamChunk(before, 'a1', 'content', 'B')
    expect(before[0]?.content).toBe('A')
    expect(after[0]?.content).toBe('AB')
    // flush 之后回到空缓冲，下一帧从零累
    expect(EMPTY_STREAM_FRAME).toHaveLength(0)
  })

  it('换行与首尾空白原样保留（表格/缩进依赖它们）', () => {
    let buffer = pushStreamChunk(EMPTY_STREAM_FRAME, 'a1', 'content', '  - 条目\n')
    buffer = pushStreamChunk(buffer, 'a1', 'content', '    续行\n')
    expect(buffer[0]?.content).toBe('  - 条目\n    续行\n')
  })
})
