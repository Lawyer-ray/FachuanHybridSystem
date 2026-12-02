/**
 * 静态开场/收尾页共用的 4:55 右下角悬浮倒计时脚本。
 * 与 React 端 DemoCountdownOverlay 共享完全一致的 localStorage 键：
 *   - fachuan.demo.timer.startedAt
 *   - fachuan.demo.timer.hidden
 *   - fachuan.demo.timer.spaceMode
 */
;(function () {
  var TOTAL = 295
  var KEY_START = 'fachuan.demo.timer.startedAt'
  var KEY_HIDDEN = 'fachuan.demo.timer.hidden'
  var KEY_SPACE = 'fachuan.demo.timer.spaceMode'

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
  function isSpaceOn() {
    try {
      return localStorage.getItem(KEY_SPACE) !== '0'
    } catch (_) {
      return true
    }
  }
  function setSpaceOn(v) {
    try {
      localStorage.setItem(KEY_SPACE, v ? '1' : '0')
    } catch (_) {}
  }
  function fmt(sec) {
    var neg = sec < 0
    var a = Math.abs(sec)
    var m = String(Math.floor(a / 60)).padStart(2, '0')
    var s = String(a % 60).padStart(2, '0')
    return (neg ? '-' : '') + m + ':' + s
  }

  var root = document.createElement('div')
  root.setAttribute('data-demo-timer-root', '1')
  root.style.cssText =
    'position:fixed;right:16px;bottom:16px;z-index:9999;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;'
  document.body.appendChild(root)

  function render() {
    var started = getStartedAt()
    var elapsed = started === null ? 0 : Math.floor((Date.now() - started) / 1000)
    var rem = TOTAL - elapsed
    var urgent = rem <= 10
    var warn = rem <= 30 && rem > 10
    var hidden = isHidden()
    var spaceOn = isSpaceOn()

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

    var status = started === null ? '点击/空格开始' : rem < 0 ? '已超时' : '倒计时'
    root.innerHTML =
      '<div style="display:flex;align-items:center;gap:8px;border:1px solid ' +
      border +
      ';background:' +
      bg +
      ';color:' +
      fg +
      ';border-radius:999px;padding:6px 12px;box-shadow:0 12px 30px rgba(0,0,0,.25)">' +
      '<span style="font-size:15px;font-weight:700;letter-spacing:-0.02em">' +
      fmt(rem) +
      '</span>' +
      '<span style="font-family:system-ui,-apple-system,sans-serif;font-size:10px;opacity:.7">' +
      status +
      '</span>' +
      '<button type="button" data-act="space" style="cursor:pointer;border:none;border-radius:999px;padding:2px 8px;font:500 10px/1.4 system-ui,sans-serif;background:' +
      (spaceOn ? 'rgba(255,255,255,0.22)' : 'transparent') +
      ';color:' +
      fg +
      ';opacity:' +
      (spaceOn ? '1' : '0.45') +
      '">空格</button>' +
      '<button type="button" data-act="reset" title="重置 4:55" style="cursor:pointer;border:none;background:transparent;color:' +
      fg +
      ';opacity:.75;font-size:12px">↺</button>' +
      '<button type="button" data-act="hide" title="隐藏" style="cursor:pointer;border:none;background:transparent;color:' +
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
    else if (act === 'space') setSpaceOn(!isSpaceOn())
    else if (act === 'reset') {
      try {
        localStorage.removeItem(KEY_START)
      } catch (_) {}
    }
    render()
  })

  window.addEventListener(
    'pointerdown',
    function (e) {
      if (e.target && e.target.closest && e.target.closest('[data-demo-timer-root="1"]')) return
      startIfIdle()
      render()
    },
    true,
  )

  /**
   * 回车是现场唯一要记的键：第一次回车 = 开倒计时并进入第 1 幕；
   * 之后在应用内每按一次回车就推进一幕（那条逻辑在 DemoCountdownOverlay 里）。
   * 空格保留为备用键（可在悬浮条上关掉），但不再是必须的。
   */
  function isAdvanceKey(e) {
    return e.key === 'Enter' || ((e.code === 'Space' || e.key === ' ') && isSpaceOn())
  }

  window.addEventListener('keydown', function (e) {
    if (!isAdvanceKey(e)) return
    if (e.metaKey || e.ctrlKey || e.altKey || e.repeat) return
    e.preventDefault()
    startIfIdle()
    render()
    var cta = document.querySelector('a.cta, [data-demo-space-target="1"]')
    if (cta) cta.click()
  })

  window.addEventListener('storage', render)
  setInterval(render, 250)
  render()
})()
