/*
 * 法穿网页固证 · content script
 *
 * 职责：读取当前页面标题/规范链接/站点名/用户选段/清洗正文，按诚实降级红线给出
 * status=complete|degraded，并响应 background 的截图 request 标记。
 * 安全边界：不持有 JWT、不发起任何上传请求——所有鉴权与入卷由法穿主 App 完成。
 */
(() => {
  const ext = globalThis.browser ?? globalThis.chrome;
  if (!ext || !ext.runtime) return;

  const MAX_CONTENT_CHARS = 200000;
  const MIN_COMPLETE_TEXT_CHARS = 200;
  const MAX_EXCERPT_CHARS = 20000;

  function metaContent(selectors) {
    for (const selector of selectors) {
      const node = document.querySelector(selector);
      const value = (node && node.getAttribute("content")) || "";
      const trimmed = value.replace(/\s+/g, " ").trim();
      if (trimmed) return trimmed;
    }
    return "";
  }

  function canonicalUrl() {
    const link = document.querySelector('link[rel="canonical"]');
    const raw = (link && link.href) || location.href || "";
    return raw.split("#")[0];
  }

  function extractReadableText() {
    const root =
      document.querySelector("article") ||
      document.querySelector("main") ||
      document.body;
    if (!root) return "";
    const clone = root.cloneNode(true);
    clone
      .querySelectorAll("script, style, noscript, nav, footer, aside, header, iframe, canvas, svg, form")
      .forEach((node) => node.remove());

    const blocks = [];
    const blockNodes = clone.querySelectorAll("h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,td,th");
    blockNodes.forEach((node) => {
      const text = ((node.textContent || "") + "").replace(/\s+/g, " ").trim();
      if (text) blocks.push(text);
    });
    let text = blocks.length ? blocks.join("\n\n") : (clone.textContent || "");
    text = text
      .replace(/\u00a0/g, " ")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
    return text.slice(0, MAX_CONTENT_CHARS);
  }

  function selectedExcerpt() {
    const selection = window.getSelection ? window.getSelection() : null;
    const raw = (selection && selection.toString()) || "";
    return raw.replace(/\s+/g, " ").trim().slice(0, MAX_EXCERPT_CHARS);
  }

  async function sha256Hex(text) {
    try {
      const data = new TextEncoder().encode(text);
      if (!globalThis.crypto || !globalThis.crypto.subtle) return "";
      const digest = await globalThis.crypto.subtle.digest("SHA-256", data);
      return Array.from(new Uint8Array(digest))
        .map((byte) => byte.toString(16).padStart(2, "0"))
        .join("");
    } catch (_err) {
      return "";
    }
  }

  async function collectCapture(includeScreenshot) {
    const title = (document.title || "").trim() || location.hostname || "未命名页面";
    const siteName =
      metaContent(['meta[property="og:site_name"]', 'meta[name="application-name"]']) ||
      location.hostname ||
      "";
    const url = canonicalUrl();
    const content = extractReadableText();
    let excerpt = selectedExcerpt();
    const hasReadableBody = content.length >= MIN_COMPLETE_TEXT_CHARS;
    const status = hasReadableBody ? "complete" : "degraded";

    // 诚实降级红线：提取不到正文时绝不报 complete，且必须保留 URL / 标题 / 选段。
    if (!hasReadableBody && !excerpt) {
      excerpt = (metaContent(['meta[name="description"]']) || title || url).slice(0, 2000);
    }
    const fingerprintSource = content.trim() ? content : excerpt;
    const contentSha256 = await sha256Hex(fingerprintSource);

    return {
      type: "fachuan.capture.payload",
      canonical_url: url,
      page_title: title,
      site_name: siteName,
      selected_excerpt: excerpt,
      content_markdown: content,
      content_sha256: contentSha256,
      status,
      captured_at: new Date().toISOString(),
      screenshot_requested: Boolean(includeScreenshot),
    };
  }

  ext.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") return false;
    if (message.type === "fachuan.capture.ping") {
      sendResponse({ ok: true, href: location.href });
      return false;
    }
    if (message.type === "fachuan.capture.extract") {
      collectCapture(message.includeScreenshot !== false)
        .then((payload) => sendResponse({ ok: true, payload }))
        .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
      return true;
    }
    return false;
  });
})();
