/*
 * 法穿网页固证 · background service worker（Safari Web Extension / Chrome MV3 共用）
 *
 * 消息路由：
 *   popup → {type:"fachuan.capture.collect"} → 当前标签页 content.js 提取 → 可选
 *   captureVisibleTab 可视区截图 → 经 Native Messaging 交给法穿主 App；
 *   主 App 未安装/通道不可用时暂存到 extension storage，不丢载荷。
 * 隐私边界：扩展内不存储 JWT / refresh token，不直接访问法穿后端。
 */
const ext = globalThis.browser ?? globalThis.chrome;

const NATIVE_APP_ID = "top.xlaw.fachuan.capture";
const PENDING_KEY = "fachuan.pendingCapture";
const LAST_RESULT_KEY = "fachuan.lastCaptureResult";

async function queryActiveTab() {
  const tabs = await ext.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs.length ? tabs[0] : null;
}

async function requestPageExtract(tabId, includeScreenshot) {
  try {
    return await ext.tabs.sendMessage(tabId, {
      type: "fachuan.capture.extract",
      includeScreenshot,
    });
  } catch (_err) {
    // 页面在扩展安装前已打开时 content script 尚未注入，按需补注入一次
    if (!ext.scripting || !ext.scripting.executeScript) {
      return { ok: false, error: "无法连接页面脚本" };
    }
    await ext.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    return ext.tabs.sendMessage(tabId, {
      type: "fachuan.capture.extract",
      includeScreenshot,
    });
  }
}

const MAX_NATIVE_PAYLOAD_BYTES = 900 * 1024;

async function captureVisibleScreenshot(tab) {
  try {
    if (!ext.tabs || !ext.tabs.captureVisibleTab) return "";
    let dataUrl = await ext.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 78 });
    if (typeof dataUrl === "string" && dataUrl.startsWith("data:image/") && dataUrl.length <= MAX_NATIVE_PAYLOAD_BYTES) {
      return dataUrl;
    }
    dataUrl = await ext.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 45 });
    return typeof dataUrl === "string" && dataUrl.startsWith("data:image/") && dataUrl.length <= MAX_NATIVE_PAYLOAD_BYTES
      ? dataUrl
      : "";
  } catch (_err) {
    return "";
  }
}

async function deliverToNativeHost(payload) {
  if (!ext.runtime || typeof ext.runtime.sendNativeMessage !== "function") {
    return { delivered: false, channel: "unavailable" };
  }
  try {
    const response = await ext.runtime.sendNativeMessage(NATIVE_APP_ID, {
      type: "fachuan.capture.payload",
      payload,
    });
    const ok = Boolean(response && response.ok !== false);
    return { delivered: ok, channel: "native", response: response || null };
  } catch (err) {
    return {
      delivered: false,
      channel: "native-unavailable",
      error: String(err && err.message ? err.message : err),
    };
  }
}

async function stagePending(payload, reason) {
  const staged = {
    staged_at: new Date().toISOString(),
    reason: reason || "native-host-unavailable",
    payload,
  };
  await ext.storage.local.set({ [PENDING_KEY]: staged });
  return staged;
}

async function handleCollect(message) {
  const tab = await queryActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "未找到当前标签页" };
  }
  const includeScreenshot = message.includeScreenshot !== false;
  const extracted = await requestPageExtract(tab.id, includeScreenshot);
  if (!extracted || !extracted.ok || !extracted.payload) {
    return { ok: false, error: (extracted && extracted.error) || "页面提取失败" };
  }
  const payload = { ...extracted.payload };
  // Chrome/Safari Native Messaging 单条消息上限 1MB：先做 JPEG 降采样，仍超限时自动降级为无图正文固证
  if (includeScreenshot) {
    const screenshot = await captureVisibleScreenshot(tab);
    if (screenshot) {
      payload.screenshot_data_url = screenshot;
      const estimatedBytes = new TextEncoder().encode(JSON.stringify(payload)).length;
      if (estimatedBytes > MAX_NATIVE_PAYLOAD_BYTES) {
        delete payload.screenshot_data_url;
        payload.screenshot_omitted_reason = "payload_exceeded_1mb_limit";
      }
    }
  }
  payload.tab_url = tab.url || payload.canonical_url;

  const delivery = await deliverToNativeHost(payload);
  if (delivery.delivered) {
    await ext.storage.local.remove(PENDING_KEY);
    const result = {
      ok: true,
      channel: delivery.channel,
      staged: false,
      status: payload.status,
      content_sha256: payload.content_sha256 || "",
      page_title: payload.page_title || "",
    };
    await ext.storage.local.set({ [LAST_RESULT_KEY]: result });
    return result;
  }

  const staged = await stagePending(payload, delivery.error || delivery.channel);
  const result = {
    ok: true,
    channel: delivery.channel,
    staged: true,
    staged_at: staged.staged_at,
    status: payload.status,
    content_sha256: payload.content_sha256 || "",
    page_title: payload.page_title || "",
  };
  await ext.storage.local.set({ [LAST_RESULT_KEY]: result });
  return result;
}

function onMessage(message, _sender, sendResponse) {
  if (!message || typeof message !== "object") return false;
  if (message.type === "fachuan.capture.collect") {
    handleCollect(message)
      .then((result) => sendResponse(result))
      .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
    return true;
  }
  if (message.type === "fachuan.capture.pending") {
    ext.storage.local
      .get(PENDING_KEY)
      .then(async (data) => {
        const pending = data[PENDING_KEY] || null;
        if (pending && pending.payload) {
          const retry = await deliverToNativeHost(pending.payload);
          if (retry.delivered) {
            await ext.storage.local.remove(PENDING_KEY);
            sendResponse({ ok: true, pending: null, flushed: true });
            return;
          }
        }
        sendResponse({ ok: true, pending });
      })
      .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
    return true;
  }
  if (message.type === "fachuan.capture.clearPending") {
    ext.storage.local
      .remove(PENDING_KEY)
      .then(() => sendResponse({ ok: true }))
      .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
    return true;
  }
  if (message.type === "fachuan.capture.lastResult") {
    ext.storage.local
      .get(LAST_RESULT_KEY)
      .then((data) => sendResponse({ ok: true, result: data[LAST_RESULT_KEY] || null }))
      .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
    return true;
  }
  return false;
}

if (ext && ext.runtime && ext.runtime.onMessage) {
  ext.runtime.onMessage.addListener(onMessage);
}
