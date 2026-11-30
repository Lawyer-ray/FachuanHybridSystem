// @vitest-environment jsdom
/**
 * 照片旋转重编码。
 *
 * 为什么值得单独测：PDF 的旋转由服务端烧进 `/Rotate`，但**照片没有页对象**，
 * 归案时上传的就是这张图的字节——不在这里转，客户收到的证据照片就还是躺着的。
 * 三条底线：0° 原样返回（不重编码）、PNG 保持 PNG（透明通道不能被刷黑）、
 * 90/270 时画布宽高互换。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { rotateImageBlob } from './rotate-image'

let toBlobArgs: Array<[string, number | undefined]> = []
let canvasSize: { width: number; height: number } = { width: 0, height: 0 }

function installCanvas() {
  canvasSize = { width: 0, height: 0 }
  toBlobArgs = []
  const ctx = {
    translate: vi.fn(),
    rotate: vi.fn(),
    drawImage: vi.fn(),
  }
  vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
    if (tag !== 'canvas') return document.createElementNS('http://www.w3.org/1999/xhtml', tag)
    return {
      get width() {
        return canvasSize.width
      },
      set width(v: number) {
        canvasSize.width = v
      },
      get height() {
        return canvasSize.height
      },
      set height(v: number) {
        canvasSize.height = v
      },
      getContext: () => ctx,
      toBlob: (cb: (b: Blob | null) => void, type: string, quality?: number) => {
        toBlobArgs.push([type, quality])
        cb(new Blob(['rotated'], { type }))
      },
    } as unknown as HTMLCanvasElement
  }) as typeof document.createElement)
  return ctx
}

beforeEach(() => {
  vi.stubGlobal(
    'createImageBitmap',
    vi.fn(async () => ({ width: 100, height: 50, close: vi.fn() }) as unknown as ImageBitmap),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('rotateImageBlob', () => {
  it('0° 直接返回原 blob（不重编码、不掉画质）', async () => {
    installCanvas()
    const blob = new Blob(['raw'], { type: 'image/jpeg' })

    expect(await rotateImageBlob(blob, 0)).toBe(blob)
    expect(toBlobArgs).toHaveLength(0)
  })

  it('90°：画布宽高互换，按 JPEG 0.92 编码', async () => {
    const ctx = installCanvas()
    const blob = new Blob(['raw'], { type: 'image/jpeg' })

    const out = await rotateImageBlob(blob, 90)

    expect(out.type).toBe('image/jpeg')
    expect(canvasSize).toEqual({ width: 50, height: 100 })
    expect(ctx.rotate).toHaveBeenCalled()
    expect(toBlobArgs[0]![0]).toBe('image/jpeg')
    expect(toBlobArgs[0]![1]).toBe(0.92)
  })

  it('PNG 保持 PNG（透明通道不能被刷成黑底）', async () => {
    installCanvas()
    const blob = new Blob(['raw'], { type: 'image/png' })

    const out = await rotateImageBlob(blob, 180)

    expect(out.type).toBe('image/png')
    expect(toBlobArgs[0]![0]).toBe('image/png')
    // PNG 不传质量参数
    expect(toBlobArgs[0]![1]).toBeUndefined()
  })

  it('拿不到 2d 上下文时抛错（由调用方决定降级）', async () => {
    vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
      if (tag !== 'canvas') return document.createElementNS('http://www.w3.org/1999/xhtml', tag)
      return { getContext: () => null } as unknown as HTMLCanvasElement
    }) as typeof document.createElement)

    await expect(rotateImageBlob(new Blob(['x'], { type: 'image/jpeg' }), 90)).rejects.toThrow(/canvas/)
  })
})
