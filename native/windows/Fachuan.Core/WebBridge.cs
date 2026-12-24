using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// WebView2 ↔ native bridge constants and the document-start bootstrap script.
/// Mirrors native/linux/crates/fachuan-shell/src/web_bridge.rs and the Apple
/// WebTabView contract. Pure string/JSON logic, cross-platform unit-testable.
/// </summary>
public static class WebBridge
{
    public const string MessageHandlerName = "nativeAuth";
    public const string ApiBaseUrlKey = "api_base_url";
    public const string AccessTokenKey = "access_token";
    public const string RefreshTokenKey = "refresh_token";
    public const string AccessCookieName = "fachuan_access";
    public const string RefreshCookieName = "fachuan_refresh";

    public static string JsStringLiteral(string value) => JsonSerializer.Serialize(value);

    /// <summary>
    /// documentStart bootstrap:
    /// 1) write api_base_url;
    /// 2) restore tokens in localStorage from the same-origin cookies the shell keeps;
    /// 3) shim window.webkit.messageHandlers.nativeAuth onto chrome.webview.postMessage
    ///    so the existing frontend token.ts bridge works unchanged;
    /// 4) intercept POST .../token/refresh fetches and delegate to the native
    ///    AuthManager single-flight refresh (host replies with a chrome.webview message, not a
    ///    global function).
    /// </summary>
    public static string BootstrapScript(string apiBase) => Template.Replace("__API_BASE_LITERAL__", JsStringLiteral(apiBase));

    private const string Template = """
    (function () {
      // Only the top-level document may install the auth bridge (don't run inside iframes).
      try { if (window.top !== window) { return; } } catch (e) { return; }
      try { localStorage.setItem('api_base_url', __API_BASE_LITERAL__); } catch (e) {}
      try {
        var cookies = document.cookie.split('; ');
        var found = {};
        for (var i = 0; i < cookies.length; i++) {
          var kv = cookies[i].split('=');
          var k = kv.shift();
          if (k === 'fachuan_access' || k === 'fachuan_refresh') {
            try { found[k] = decodeURIComponent(kv.join('=')); } catch (e) {}
          }
        }
        if (found['fachuan_access']) { localStorage.setItem('access_token', found['fachuan_access']); }
        if (found['fachuan_refresh']) { localStorage.setItem('refresh_token', found['fachuan_refresh']); }
      } catch (e) {}
      try {
        if (!window.webkit) { window.webkit = {}; }
        if (!window.webkit.messageHandlers) { window.webkit.messageHandlers = {}; }
        if (!window.webkit.messageHandlers.nativeAuth) {
          window.webkit.messageHandlers.nativeAuth = {
            postMessage: function (msg) {
              try { window.chrome.webview.postMessage(msg); } catch (e) {}
            }
          };
        }
      } catch (e) {}
      if (window.__fachuanFetchPatched) return;
      window.__fachuanFetchPatched = true;
      var pending = {};
      var seq = 0;
      // Host answers via postMessage ({type:'refreshResult', id, payload}) instead of calling a
      // global function: keeps the resolve path inside this closure so page scripts cannot forge
      // refresh results by calling a well-known window function.
      try {
        window.chrome.webview.addEventListener('message', function (event) {
          // Defense in depth: ignore page-synthesized events (dispatchEvent) and stop propagation
          // once a real host result matched so later page listeners can't observe tokens.
          if (event && event.isTrusted === false) return;
          var data = event && event.data;
          if (!data || data.type !== 'refreshResult') return;
          var id = data.id;
          if (id === undefined || id === null) return;
          if (!Object.prototype.hasOwnProperty.call(pending, id)) return;
          if (event.stopImmediatePropagation) event.stopImmediatePropagation();
          var resolve = pending[id];
          delete pending[id];
          resolve(data.payload === undefined ? null : data.payload);
        });
      } catch (e) {}
      var origFetch = window.fetch ? window.fetch.bind(window) : null;
      if (!origFetch) return;
      window.fetch = function (input, init) {
        var url = typeof input === 'string' ? input : (input && input.url) || '';
        var method = (init && init.method) || (input && input.method) || 'GET';
        var isRefresh = false;
        try {
          var parsed = new URL(url, location.href);
          var apiBaseOrigin = '';
          try { apiBaseOrigin = new URL(__API_BASE_LITERAL__).origin; } catch (e) {}
          var sameOrigin = parsed.origin === location.origin || (apiBaseOrigin && parsed.origin === apiBaseOrigin);
          isRefresh = sameOrigin && parsed.pathname.replace(/\/$/, '').endsWith('/token/refresh');
        } catch (e) { isRefresh = false; }
        if (isRefresh && String(method).toUpperCase() === 'POST') {
          return new Promise(function (resolve, reject) {
            // Prefer an unguessable id (hex from crypto) so a stale/forged result can't collide with
            // a new document's pending promise; fall back to the counter when crypto is unavailable.
            var id = (window.crypto && crypto.getRandomValues)
              ? Array.prototype.map.call(crypto.getRandomValues(new Uint8Array(16)), function (b) { return ('0' + b.toString(16)).slice(-2); }).join('')
              : ++seq;
            var done = false;
            var timer = 0;
            function finish(v) { if (done) return; done = true; delete pending[id]; if (timer) clearTimeout(timer); resolve(v); }
            function abort() {
              if (done) return; done = true; delete pending[id]; if (timer) clearTimeout(timer);
              reject(new DOMException('Aborted', 'AbortError'));
            }
            pending[id] = finish;
            var signal = init && init.signal;
            if (signal) {
              if (signal.aborted) { abort(); return; }
              signal.addEventListener('abort', abort, { once: true });
            }
            // Native bridge answers normally via postMessage; fall back to null (401) after 15s if it never does.
            timer = setTimeout(function () { finish(null); }, 15000);
            try {
              window.chrome.webview.postMessage({ type: 'refresh', id: id });
            } catch (e) { finish(null); }
          }).then(function (payload) {

            if (payload && payload.access) {
              return new Response(JSON.stringify({ access: payload.access, refresh: payload.refresh }), {
                status: 200, headers: { 'Content-Type': 'application/json' }
              });
            }
            return new Response(JSON.stringify({ detail: 'refresh failed' }), {
              status: 401, headers: { 'Content-Type': 'application/json' }
            });
          });
        }
        return origFetch(input, init);
      };
    })();
    """;
}
