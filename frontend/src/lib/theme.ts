import { create } from 'zustand'

/**
 * 外观主题：浅色 / 深色 / 跟随系统。
 *
 * ## 为什么用 `.dark` class 而不是纯 `prefers-color-scheme`
 * - 令牌在 `index.css` 里已经按 `.dark` 定义好了（`@custom-variant dark (&:is(.dark *))`），
 *   接入开关只需要把 class 挂到 `<html>` 上；
 * - 「跟随系统」与「用户显式选浅色」必须区分：系统深色但用户选了浅色时不能再覆盖。
 *
 * ## 为什么三态而不是布尔
 * 只有开/关的话，「跟随系统」就丢了——用户换系统主题时页面不会跟着变，只能手动再切一次。
 * 三态（`light` / `dark` / `system`）是这一层的最小完备集。
 *
 * ## 首屏防闪（FOUC）
 * `index.html` 里有一段同步内联脚本，在 React 挂载前就按 `localStorage` / 系统偏好挂好
 * `.dark`，否则深色用户每次刷新都会先闪一帧白屏。这里只负责运行期切换与订阅。
 *
 * 存储键 `fachuan:theme` 与内联脚本里的键名**必须一致**（两处各写一份，改一处要改两处）。
 */
export type ThemeMode = 'light' | 'dark' | 'system'

export const THEME_STORAGE_KEY = 'fachuan:theme'

/** 解析出实际生效的主题（`system` 取决于操作系统当前偏好） */
export function resolveTheme(mode: ThemeMode): 'light' | 'dark' {
  if (mode === 'dark') return 'dark'
  if (mode === 'light') return 'light'
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return 'light'
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function readStoredMode(): ThemeMode {
  if (typeof localStorage === 'undefined') return 'system'
  try {
    const v = localStorage.getItem(THEME_STORAGE_KEY)
    if (v === 'light' || v === 'dark' || v === 'system') return v
  } catch {
    /* 隐私模式 / 配额满：按默认「跟随系统」 */
  }
  return 'system'
}

/** 把主题写到 `<html>`：挂/摘 `.dark` 与 `color-scheme`（原生滚动条/表单控件跟着变） */
export function applyTheme(mode: ThemeMode): 'light' | 'dark' {
  const resolved = resolveTheme(mode)
  if (typeof document !== 'undefined') {
    const root = document.documentElement
    root.classList.toggle('dark', resolved === 'dark')
    root.style.colorScheme = resolved
  }
  return resolved
}

interface ThemeState {
  mode: ThemeMode
  /** 实际生效的主题（system 已解析） */
  resolved: 'light' | 'dark'
  setMode: (mode: ThemeMode) => void
  /** 系统 color-scheme 变化或跨 tab 存储变动时重算（应用启动调一次） */
  sync: () => void
}

export const useTheme = create<ThemeState>((set, get) => ({
  mode: readStoredMode(),
  resolved: resolveTheme(readStoredMode()),
  setMode: (mode) => {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, mode)
    } catch {
      /* 写失败不影响本次切换 */
    }
    const resolved = applyTheme(mode)
    set({ mode, resolved })
  },
  sync: () => {
    const mode = get().mode
    const resolved = applyTheme(mode)
    if (resolved !== get().resolved) set({ resolved })
  },
}))

/**
 * 应用启动时安装主题同步：订阅系统 `prefers-color-scheme` 变化与其它 tab 的存储写入。
 * 返回卸载函数（测试用）。
 */
export function installThemeSync(): () => void {
  if (typeof window === 'undefined') return () => {}
  // 启动：把已存模式真正应用到 <html>（内联脚本已经做过一次，这里保证 SPA 内 HMR / 测试也生效）
  useTheme.getState().sync()

  const mq =
    typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-color-scheme: dark)') : null
  const onSystem = () => {
    if (useTheme.getState().mode === 'system') useTheme.getState().sync()
  }
  mq?.addEventListener?.('change', onSystem)

  const onStorage = (e: StorageEvent) => {
    if (e.key !== THEME_STORAGE_KEY) return
    const next: ThemeMode = e.newValue === 'light' || e.newValue === 'dark' ? e.newValue : 'system'
    useTheme.setState({ mode: next, resolved: applyTheme(next) })
  }
  window.addEventListener('storage', onStorage)

  return () => {
    mq?.removeEventListener?.('change', onSystem)
    window.removeEventListener('storage', onStorage)
  }
}
