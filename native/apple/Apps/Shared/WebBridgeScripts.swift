import Foundation
import WebKit
#if os(iOS)
import UIKit
#elseif os(macOS)
import AppKit
#endif

// MARK: - 桥协议常量与脚本

/// WebView ↔ 原生桥的常量与脚本生成。
/// 键名与前端 `frontend/src/lib/token.ts`（access_token / refresh_token）和
/// `frontend/src/lib/api.ts`（api_base_url）保持一致。
enum WebBridge {
    static let messageHandlerName = "nativeAuth"
    static let apiBaseURLKey = "api_base_url"
    static let accessTokenKey = "access_token"
    static let refreshTokenKey = "refresh_token"
    static let accessCookieName = "fachuan_access"
    static let refreshCookieName = "fachuan_refresh"

    /// JSON 字符串字面量（含引号），避免手工转义破坏 JS 语法。
    static func jsStringLiteral(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value]),
              let array = String(data: data, encoding: .utf8),
              array.hasPrefix("["), array.hasSuffix("]") else {
            return "\"\""
        }
        return String(array.dropFirst().dropLast())
    }

    /// `documentStart` 引导脚本：
    /// 1) 写 `api_base_url`；
    /// 2) 从同源 cookie（原生刷新后即时写入）读 token 写 localStorage —— cookie 同步可读，
    ///    每次导航拿到的都是最新 token，不把 token 焊死在 user script 里；
    /// 3) 拦截前端对 `/token/refresh` 的 fetch，转交原生 `AuthManager` 单飞刷新
    ///    （后端 refresh 轮换 + 黑名单：只允许一个刷新方）。
    static func bootstrapScript(apiBaseURL: URL) -> String {
        let apiLiteral = jsStringLiteral(apiBaseURL.absoluteString)
        return """
        (function () {
          try { localStorage.setItem('\(apiBaseURLKey)', \(apiLiteral)); } catch (e) {}
          try {
            var cookies = document.cookie.split('; ');
            var found = {};
            for (var i = 0; i < cookies.length; i++) {
              var kv = cookies[i].split('=');
              var k = kv.shift();
              if (k === '\(accessCookieName)' || k === '\(refreshCookieName)') {
                found[k] = decodeURIComponent(kv.join('='));
              }
            }
            if (found['\(accessCookieName)'] && found['\(refreshCookieName)']) {
              localStorage.setItem('\(accessTokenKey)', found['\(accessCookieName)']);
              localStorage.setItem('\(refreshTokenKey)', found['\(refreshCookieName)']);
            }
          } catch (e) {}
          if (window.__fachuanFetchPatched) return;
          window.__fachuanFetchPatched = true;
          var pending = {};
          var seq = 0;
          window.__fachuanResolveRefresh = function (id, payload) {
            var resolve = pending[id];
            if (!resolve) return;
            delete pending[id];
            resolve(payload);
          };
          var origFetch = window.fetch ? window.fetch.bind(window) : null;
          if (!origFetch) return;
          window.fetch = function (input, init) {
            var url = typeof input === 'string' ? input : (input && input.url) || '';
            var method = (init && init.method) || (input && input.method) || 'GET';
            try {
              var parsed = new URL(url, location.href);
              var sameOrigin = parsed.origin === location.origin;
              var isRefresh = parsed.pathname.replace(/\\/$/, '').endsWith('/token/refresh');
            } catch (e) { sameOrigin = false; isRefresh = false; }
            if (isRefresh && sameOrigin && String(method).toUpperCase() === 'POST') {
              return new Promise(function (resolve) {
                var id = ++seq;
                var done = false;
                function finish(v) { if (done) return; done = true; delete pending[id]; resolve(v); }
                pending[id] = finish;
                var signal = init && init.signal;
                if (signal) {
                  if (signal.aborted) { finish(null); return; }
                  signal.addEventListener('abort', function () { finish(null); }, { once: true });
                }
                try {
                  window.webkit.messageHandlers.\(messageHandlerName).postMessage({ type: 'refresh', id: id });
                } catch (e) {
                  finish(null);
                }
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
        """
    }

    @MainActor
    static func documentStartScript(source: String) -> WKUserScript {
        WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }

    /// 外链只放行 http/https（`file:` / 自定义 scheme / `data:` 一律丢弃）。
    @MainActor
    static func openExternally(_ url: URL) {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return }
        #if os(iOS)
        UIApplication.shared.open(url, options: [:], completionHandler: nil)
        #elseif os(macOS)
        NSWorkspace.shared.open(url)
        #endif
    }
}
