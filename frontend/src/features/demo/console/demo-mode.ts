/**
 * 演示模式开关 —— 全局演示遥控条（DemoCuebar）的唯一闸门。
 *
 * ## 这个文件管什么
 *
 * 只回答一个问题：当前标签页是不是「演示中」。三个函数的职责边界都很窄：
 * 演示入口调 `enableDemoMode()` 再刷新/跳转，遥控条靠 `isDemoMode()` 决定整条渲染与否，
 * 退出按钮调 `disableDemoMode()` 再刷新。**它不认识站表、不记当前站、不碰计时**——
 * 那些属于遥控条自己（见 `DemoCuebar.tsx` 的 sessionStorage 说明），混进来会让
 * 「开关」和「进度」两件事互相牵制。
 *
 * ## 为什么是 sessionStorage 而不是 localStorage
 *
 * 演示开关只活在一个标签页：同一台机器上另开一个标签页给客户看真数据时，
 * 不能被演示模式污染；关掉标签页即自动失效，也不会第二天打开浏览器还挂着演示条。
 *
 * ## 为什么每处都要 SSR / 存储异常兜底
 *
 * `isDemoMode()` 在渲染期被调用：只要它抛一次，整棵渲染树白屏。所以先判
 * `typeof window === 'undefined'`（SSR、node 环境的测试、构建期预渲染都会命中），
 * 再把 sessionStorage 的读写包进 try/catch（少数隐私模式/禁用存储的上下文里，
 * 存取本身就会抛）。读不到、存不进，一律按「非演示」处理——宁可没有演示条，
 * 也不要为了演示把正常页面拖崩。
 */

/** 演示模式标记的存储键；值固定为 `'1'`（存在即演示，不存 JSON，省掉解析分支）。 */
const DEMO_MODE_KEY = 'fachuan.demo'

/** 当前标签页是否处于演示模式。无 DOM、存储不可用时返回 false。 */
export function isDemoMode(): boolean {
  if (typeof window === 'undefined') return false
  try {
    return window.sessionStorage.getItem(DEMO_MODE_KEY) === '1'
  } catch {
    return false
  }
}

/** 打开演示模式（只写标记，不跳路由：从哪一页进入由调用方决定）。 */
export function enableDemoMode(): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.setItem(DEMO_MODE_KEY, '1')
  } catch {
    // 存不进去就等于没开：调用方刷新后 isDemoMode() 仍是 false，不会出现半开状态
  }
}

/** 关闭演示模式（只删标记；遥控条自己的站号/计时键由遥控条在退出时清）。 */
export function disableDemoMode(): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.removeItem(DEMO_MODE_KEY)
  } catch {
    // 同上：删不掉也不抛，避免退出按钮把页面打崩
  }
}
