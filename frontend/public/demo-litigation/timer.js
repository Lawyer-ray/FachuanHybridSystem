/**
 * 静态开场/收尾页共用的 4:55 右下角悬浮倒计时脚本。
 *
 * 起表方式：表未跑时**不写任何提示文案**，只画一枚「开始」按钮（▶），点一下就地起表。
 * 以前这里是「进演示页点「开始」计时」的文字，主持人得先进控制台才能起表，现场多一步。
 *
 * 与 React 端 DemoCountdownOverlay 共享完全一致的 localStorage 键：
 *   - fachuan.demo.timer.startedAt
 *   - fachuan.demo.timer.hidden
 *   - fachuan.demo.timer.spaceMode
 *
 * ↺ 是「重来」，不是「只把表拨回去」（2026-12-06 修）：
 * 旧实现只 `removeItem(startedAt)`——在收尾页按一下，表回到 04:55，**画面不动、幕次也不动**
 * （用户原话：「只恢复了时间，但是没有从第一页开始」）。现在它和 React 胶囊那颗 ↻ 同义
 * （`useActor.restart` → `return-to-opening.ts`）：
 *   1. 清起表时间 = 表回到**未开始**的 04:55（不是「从现在重新计」）；
 *   2. 清 `fachuan.demo.step` / `fachuan.demo.autostart` = 演示光标回到「第一幕之前」，
 *      再进演示从第 1 幕（第一页）开演，不接着上一次的幕次；
 *   3. 回到开场封面 `intro.html`（已经站在封面上就只拨表，不整页刷新）。
 */
;(function () {
  var TOTAL = 295
  var KEY_START = 'fachuan.demo.timer.startedAt'
  var KEY_HIDDEN = 'fachuan.demo.timer.hidden'
  var KEY_SPACE = 'fachuan.demo.timer.spaceMode'
  // 与 demo-mode.ts 的 DEMO_STEP_KEY / AUTOSTART_KEY 必须逐字一致（两边各写一份，改一处要改两处）
  var KEY_STEP = 'fachuan.demo.step'
  var KEY_AUTOSTART = 'fachuan.demo.autostart'
  // 与 acts.ts 的 HEAD_CHAPTER.path 一致（`nc=1` 是静态页的免缓存参数）
  var OPENING = '/demo-litigation/intro.html?nc=1'

  function getStartedAt() {
    try {
      var raw = localStorage.getItem(KEY_START)
      var n = raw ? parseInt(raw, 10) : NaN
      return isFinite(n) && n > 0 ? n : null
    } catch (_) {
      return null
    }
  }
  function startIfIdle() {
    var cur = getStartedAt()
    if (cur !== null) return cur
    var now = Date.now()
    try {
      localStorage.setItem(KEY_START, String(now))
    } catch (_) {}
    return now
  }
  function isHidden() {
    try {
      return localStorage.getItem(KEY_HIDDEN) === '1'
    } catch (_) {
      return false
    }
  }
  function setHidden(v) {
    try {
      localStorage.setItem(KEY_HIDDEN, v ? '1' : '0')
    } catch (_) {}
  }
  /** ↺ = 重来：表回到未开始 + 演示光标回到第一幕之前 + 回开场封面 */
  function restartShow() {
    // 顺手把**演示数据**清回起跑线（种子包草稿 / 彩排真上传的材料包 / 彩排真提交的
    // 法院短信及其案件日志）。不带这一步，按 ↺ 只回到封面，短信历史里还挂着上一场的
    // 记录、输入框也不回到预填。真实清库在后端（仅 *_demo 库放行），这里只发一枪：
    // keepalive 让请求在整页跳转时也能发完；没登录态 / 后端不在都不影响回封面。
    try {
      var token = localStorage.getItem('access_token')
      if (token) {
        fetch('/api/v1/demo/litigation/reset', {
          method: 'POST',
          headers: { Authorization: 'Bearer ' + token },
          keepalive: true,
        }).catch(function () {})
      }
    } catch (_) {}
    try {
      localStorage.removeItem(KEY_START)
    } catch (_) {}
    try {
      sessionStorage.removeItem(KEY_STEP)
      sessionStorage.removeItem(KEY_AUTOSTART)
    } catch (_) {}
    // 已经站在开场封面上：不再 `assign` 同一个地址。整页刷新会闪白并重跑一遍自动登录，
    // 而按 ↺ 的人想要的只是「表归零、从头开始」——原地满足即可。
    if (/\/demo-litigation\/intro\.html$/.test(location.pathname)) return
    window.location.assign(OPENING)
  }

  function fmt(sec) {
    var neg = sec < 0
    var a = Math.abs(sec)
    var m = String(Math.floor(a / 60)).padStart(2, '0')
    var s = String(a % 60).padStart(2, '0')
    return (neg ? '-' : '') + m + ':' + s
  }

  // 「开始」按钮要有液体感：悬停微浮 + 白色呼吸圈，否则观众看不出那是个能点的按钮
  var style = document.createElement('style')
  style.textContent =
    '[data-demo-timer-root] button{cursor:pointer;transition:transform .14s ease,opacity .14s ease}' +
    '[data-demo-timer-root] button:hover{transform:translateY(-1px);opacity:.95}' +
    '@keyframes fcTimerStartPulse{0%{box-shadow:0 1px 2px rgba(0,0,0,.28),0 0 0 0 rgba(255,255,255,.55)}' +
    '70%{box-shadow:0 1px 2px rgba(0,0,0,.28),0 0 0 7px rgba(255,255,255,0)}' +
    '100%{box-shadow:0 1px 2px rgba(0,0,0,.28),0 0 0 0 rgba(255,255,255,0)}}' +
    '[data-demo-timer-root] [data-act="start"]{animation:fcTimerStartPulse 2.4s ease-out infinite}' +
    '@media (prefers-reduced-motion:reduce){[data-demo-timer-root] [data-act="start"]{animation:none}' +
    '[data-demo-timer-root] button:hover{transform:none}}'
  document.head.appendChild(style)

  var root = document.createElement('div')
  root.setAttribute('data-demo-timer-root', '1')
  root.style.cssText =
    'position:fixed;right:16px;bottom:16px;z-index:9999;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;'
  document.body.appendChild(root)

  function render() {
    var started = getStartedAt()
    var elapsed = started === null ? 0 : Math.floor((Date.now() - started) / 1000)
    // 归零即停：钳在 0；`urgent/warn` 只在还剩时间时成立，00:00 回到常态色
    var rem = Math.max(0, TOTAL - elapsed)
    var urgent = rem <= 10 && rem > 0
    var warn = rem <= 30 && rem > 10
    var hidden = isHidden()

    var bg = urgent ? '#dc2626' : warn ? '#fef3c7' : 'rgba(17,24,39,0.94)'
    var fg = urgent ? '#ffffff' : warn ? '#111827' : '#ffffff'
    var border = urgent ? '#dc2626' : warn ? '#f59e0b' : 'rgba(255,255,255,0.16)'

    if (hidden) {
      root.innerHTML =
        '<button type="button" data-act="show" style="cursor:pointer;border:1px solid ' +
        border +
        ';background:' +
        bg +
        ';color:' +
        fg +
        ';border-radius:999px;padding:5px 10px;font:600 12px/1 ui-monospace,monospace;box-shadow:0 8px 24px rgba(0,0,0,.22)">' +
        fmt(rem) +
        '</button>'
      return
    }

    // 未起表：不写文案，只给一枚 ▶ 按钮（点了就地起表，不用先进演示页）
    var idle = started === null
    var startBtn = idle
      ? '<button type="button" data-act="start" title="开始 4:55 倒计时" aria-label="开始 4:55 倒计时" style="display:grid;place-items:center;width:22px;height:22px;padding:0;border:none;border-radius:999px;background:#ffffff;color:#111827">' +
        '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true" style="display:block;margin-left:1px"><path d="M8.4 5.2c0-.86.94-1.39 1.67-.94l9.1 5.62a1.1 1.1 0 0 1 0 1.86l-9.1 5.62c-.73.45-1.67-.08-1.67-.94V5.2Z"/></svg>' +
        '</button>'
      : ''
    root.innerHTML =
      '<div style="display:flex;align-items:center;gap:8px;border:1px solid ' +
      border +
      ';background:' +
      bg +
      ';color:' +
      fg +
      ';border-radius:999px;padding:6px 12px;box-shadow:0 12px 30px rgba(0,0,0,.25)">' +
      '<span style="font-size:15px;font-weight:700;letter-spacing:-0.02em;opacity:' +
      (idle ? '.75' : '1') +
      '">' +
      fmt(rem) +
      '</span>' +
      startBtn +
      '<button type="button" data-act="reset" title="重来：回到 04:55 并从第一页开始" style="border:none;background:transparent;color:' +
      fg +
      ';opacity:.75;font-size:12px">↺</button>' +
      '<button type="button" data-act="hide" title="隐藏" style="border:none;background:transparent;color:' +
      fg +
      ';opacity:.75;font-size:12px">✕</button>' +
      '</div>'
  }

  root.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('[data-act]') : null
    if (!btn) return
    e.stopPropagation()
    var act = btn.getAttribute('data-act')
    if (act === 'hide') setHidden(true)
    else if (act === 'show') setHidden(false)
    else if (act === 'start') startIfIdle()
    else if (act === 'reset') restartShow()
    render()
  })



  window.addEventListener('storage', render)
  setInterval(render, 250)
  render()
})()
