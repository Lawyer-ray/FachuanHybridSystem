// @vitest-environment jsdom
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Link, useLocation } from 'react-router'

import { BrandMark } from './BrandMark'
import { SquirrelPet } from './SquirrelPet'
import sheet from './squirrel-layers.svg?raw'

function motion(allowed: boolean) {
  const query = Object.assign(new EventTarget(), { matches: allowed })
  vi.stubGlobal('matchMedia', vi.fn(() => query))
  return (value: boolean) => {
    query.matches = value
    query.dispatchEvent(new Event('change'))
  }
}

function WithHomeLink() {
  const location = useLocation()
  return <><Link to="/"><BrandMark pet /></Link><output>{location.pathname}</output></>
}

afterEach(() => vi.unstubAllGlobals())

describe('左上角松鼠', () => {
  it('看向图标内的指针，按下蹦跳，不拦截首页链接', () => {
    motion(true)
    render(<MemoryRouter initialEntries={['/Projects']}><WithHomeLink /></MemoryRouter>)
    const brand = screen.getByRole('link', { name: '法穿SI Copilot' })
    const pet = brand.querySelector<HTMLElement>('.fc-pet')!
    const sprite = pet.querySelector<HTMLElement>('.fc-pet__sprite')!
    expect(pet.style.width).toBe('24px')
    expect(screen.queryByRole('button')).toBeNull()
    sprite.animate = vi.fn()
    fireEvent.pointerMove(pet, { pointerType: 'mouse', clientX: 21, clientY: 4 })
    expect(sprite.hasAttribute('data-curious')).toBe(true)
    expect(parseFloat(sprite.style.getPropertyValue('--pet-x'))).toBeGreaterThan(0)
    expect(parseFloat(sprite.style.getPropertyValue('--pet-y'))).toBeLessThan(0)
    fireEvent.pointerLeave(pet)
    expect(sprite.hasAttribute('data-curious')).toBe(false)
    fireEvent.pointerDown(pet, { button: 0, pointerType: 'touch' })
    expect(sprite.animate).toHaveBeenCalledOnce()
    fireEvent.click(pet)
    expect(screen.getByRole('status').textContent).toBe('/')
  })

  it('运行中切换减少动态效果，恢复同尺寸、空替代文本的母版', () => {
    const change = motion(false)
    const { container } = render(<SquirrelPet size={32} />)
    const icon = () => container.querySelector('img[src="/fachuan.svg"][alt=""][width="32"][height="32"]')
    expect(icon()).not.toBeNull()
    expect(container.querySelector('.fc-pet__sprite')).toBeNull()
    act(() => change(true))
    expect(container.querySelector('.fc-pet__head')).not.toBeNull()
    act(() => change(false))
    expect(icon()).not.toBeNull()
    expect(container.querySelector('.fc-pet__sprite')).toBeNull()
  })

  it('对外品牌默认静态，触屏不会卡在好奇表情', () => {
    motion(true)
    const { container } = render(<><BrandMark size="lg" /><SquirrelPet size={24} /></>)
    expect(container.querySelector('img[src="/fachuan.svg"][alt=""][width="28"]')).not.toBeNull()
    const pet = container.querySelector('.fc-pet')!
    const tail = pet.querySelector<HTMLElement>('.fc-pet__tail')!
    tail.animate = vi.fn()
    fireEvent.pointerMove(pet, { pointerType: 'touch', clientX: 8, clientY: 8 })
    fireEvent.pointerDown(pet, { pointerType: 'touch', button: 0 })
    expect(tail.animate).toHaveBeenCalledWith([
      { '--fc-pet-frame': '0' },
      expect.objectContaining({ '--fc-pet-frame': '8' }),
      { '--fc-pet-frame': '0' },
    ], expect.anything())
    expect(pet.querySelector('[data-curious]')).toBeNull()
  })

  it('尾巴外形、内纹和高光各有九个不同的帧，防止生成时覆盖首帧', () => {
    const svg = new DOMParser().parseFromString(sheet, 'image/svg+xml').documentElement
    const frames = Array.from(svg.children).filter(node => node.getAttribute('transform')?.startsWith('translate(0 '))
    expect(frames).toHaveLength(9)
    for (const index of [0, 1, 2]) {
      const paths = frames.map(frame => frame.children.item(index)?.getAttribute('d'))
      expect(paths.every(Boolean)).toBe(true)
      expect(new Set(paths).size).toBe(9)
    }
  })
})
