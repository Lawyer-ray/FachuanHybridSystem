import type { Metric } from 'web-vitals'

type Snapshot = Partial<Record<Metric['name'], number>>

declare global {
  interface Window {
    __fachuanWebVitals?: () => Snapshot
  }
}

/**
 * 本标签页调试：sessionStorage.setItem('fachuan:web-vitals', '1') 后刷新；
 * window.__fachuanWebVitals() 读取当前页面最新值（CLS 无量纲，其余 ms，未测得则缺席）。
 * sessionStorage.removeItem('fachuan:web-vitals') 后刷新关闭，指标不落盘、不上报。
 */
export async function setupWebVitals(): Promise<void> {
  if (typeof window === 'undefined') return
  try {
    if (window.sessionStorage.getItem('fachuan:web-vitals') !== '1') return
    const { onCLS, onFCP, onINP, onLCP, onTTFB } = await import('web-vitals')
    // 等待加载后再判重，覆盖并发初始化和热更新。订阅与文档同寿命。
    if (window.__fachuanWebVitals) return

    let snapshot: Snapshot = {}
    window.__fachuanWebVitals = () => ({ ...snapshot })
    // BFCache 恢复是新一轮测量，先清掉上一轮尚未被新值覆盖的指标。
    window.addEventListener('pageshow', (event) => {
      if (event.persisted) snapshot = {}
    }, true)

    // 只取标准名称和数值，原始 metric 可能含 URL、DOM、标识符。
    const record = ({ name, value }: Metric) => {
      snapshot[name] = value
    }
    for (const subscribe of [onCLS, onFCP, onINP, onLCP, onTTFB]) {
      subscribe(record, { reportAllChanges: true })
    }
  } catch {
    // 存储受限或探针加载失败时静默降级，不影响应用启动和全局错误日志。
  }
}
