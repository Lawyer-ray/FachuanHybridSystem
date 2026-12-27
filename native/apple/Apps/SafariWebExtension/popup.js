/*
 * 法穿网页固证 · popup 交互
 * 只负责展示当前标签页信息与触发 background 采集；不直接接触登录凭据。
 */
(() => {
  const ext = globalThis.browser ?? globalThis.chrome;
  const titleEl = document.getElementById("page-title");
  const urlEl = document.getElementById("page-url");
  const statusEl = document.getElementById("status");
  const button = document.getElementById("capture-btn");
  const screenshotCheckbox = document.getElementById("include-screenshot");

  function setStatus(text, tone) {
    statusEl.textContent = text;
    statusEl.className = "status" + (tone ? " " + tone : "");
  }

  function sendMessage(message) {
    return new Promise((resolve, reject) => {
      try {
        const maybePromise = ext.runtime.sendMessage(message, (response) => {
          if (ext.runtime.lastError) {
            reject(new Error(ext.runtime.lastError.message || "消息发送失败"));
            return;
          }
          resolve(response);
        });
        if (maybePromise && typeof maybePromise.then === "function") {
          maybePromise.then(resolve).catch(reject);
        }
      } catch (err) {
        reject(err);
      }
    });
  }

  async function loadActiveTab() {
    try {
      const tabs = await ext.tabs.query({ active: true, currentWindow: true });
      const tab = tabs && tabs.length ? tabs[0] : null;
      if (!tab) {
        titleEl.textContent = "未找到当前网页";
        return;
      }
      titleEl.textContent = tab.title || "未命名页面";
      urlEl.textContent = tab.url || "";
      button.disabled = false;
    } catch (err) {
      titleEl.textContent = "无法读取当前网页";
      setStatus(String(err && err.message ? err.message : err), "err");
    }
  }

  async function runCapture() {
    button.disabled = true;
    setStatus("正在提取正文与快照…");
    try {
      const result = await sendMessage({
        type: "fachuan.capture.collect",
        includeScreenshot: Boolean(screenshotCheckbox && screenshotCheckbox.checked),
      });
      if (!result || !result.ok) {
        setStatus((result && result.error) || "固证失败", "err");
        return;
      }
      const statusLabel = result.status === "degraded" ? "降级固证（未提取到正文，已保留标题与选段）" : "完整固证";
      if (result.staged) {
        setStatus(`法穿客户端未连接，已暂存等待拉取 · ${statusLabel}`, "warn");
      } else {
        setStatus(`已交给法穿客户端入卷 · ${statusLabel}`, "ok");
      }
    } catch (err) {
      setStatus(String(err && err.message ? err.message : err), "err");
    } finally {
      button.disabled = false;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    loadActiveTab();
    if (button) button.addEventListener("click", runCapture);
  });
})();
