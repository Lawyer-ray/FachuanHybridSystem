/* 法穿 AI 桥（后台插件，isVisual:false）
   职责：文档内核 ↔ 法穿页面。**不带任何 UI**。

   ★ 架构：文档适配器（DocAdapter）
   ---------------------------------------------------------------
   「AI 出建议 → 律师决策 → 落痕」这个范式与文档类型无关；
   只有「怎么在文档内核里定位与写入」是类型相关的。
   所以本文件把类型差异收敛到 ADAPTERS，页面与左栏完全不用改。

     WordAdapter  docx   —— Search → Select → ReplaceTextSmart      （一期，已真机验证）
     CellAdapter  xlsx   —— 定位单元格 → SetValue（修订模式）        （二期）
     SlideAdapter pptx   —— 定位 shape → textFrame 改写              （三期，视需要）
     PdfAdapter   pdf    —— 只批注，不支持修订（明确返回 unsupported） （三期）

   适配器接口（实现几个就算几个）：
     ready()                        → bool         当前类型是否支持
     locate(anchor, hint)           → {ok, found}
     apply({orig, sug, hint})       → {ok, how?, reason?}
     bulk(accept)                   → {ok}
     insertAtSelection(text)        → {ok}

   ★ 两条实测红线（踩过，别改回去）
   1) callCommand 第二参必须 false。传 true 会让插件 iframe 直接被销毁，
      回调永远拿不到 —— 表现为「点采纳没反应、不报错」。
   2) Asc.scope 只能可靠地传 **字符串**。传对象时回调静默丢失；
      统一用 Asc.scope.key = JSON.stringify(payload)。
   -------------------------------------------------------------- */
(function (window, undefined) {
  var pageWin = (window.parent && window.parent.parent && window.parent.parent !== window)
    ? window.parent.parent : window.parent;

  function post(msg) {
    try { pageWin.postMessage(Object.assign({ source: "fachuan-plugin" }, msg), "*"); } catch (e) {}
  }

  /* ---------- 公共：只在 callCommand 内可用（Api 对象只存在于内核上下文） ---------- */

  function editorType() {
    try { return (window.Asc.plugin.info && window.Asc.plugin.info.editorType) || "word"; } catch (e) { return "word" }
  }

  /* 在每个 callCommand 内注入的工具函数（字符串模板，避免闭包丢失）

     ★ 为什么不能只做 doc.Search(anchor)
     ---------------------------------------------------------------
     合同正文几乎从不落在单个 run 里：排版、拼写检查、修订边界都会把一句话
     切成十几个 run，夹带空格/零宽字符/全半角差异。精确子串匹配在真机上
     失败率很高，一旦失败前端就只能换 key 重建画布（="整个页面刷一下"）。
     所以这里按「由严到宽」四层降级，全都在内核里完成，不产生额外往返：
       1) doc.Search(anchor)                     —— 内核原生（支持简单通配）
       2) 逐元素 GetText 包含                    —— 跨 run 但同段的整段文本
       3) 归一化后包含（去空白/零宽、全半角折叠）  —— 空格丢失/多余、全角标点
       4) 首尾截断后再搜（前 40/后 40 字）        —— 原文被局部改过但锚点仍可用
     ★ 红线：任何一层都不改变「找到才落笔」的语义 —— 找不到就返回 ok:false，
       绝不在模糊位置瞎替换（法律文书容不得错位改字）。
  */
  var KERNEL_HELPERS = [
    "function __norm(s) {",
    "  if (s === null || s === undefined) return '';",
    "  s = String(s);",
    "  try { s = s.normalize('NFKC'); } catch (e) {}",
    "  return s.replace(/[\\s\\u200b\\u200c\\u200d\\uFEFF\\u00a0]/g, '');",
    "}",
    "function __selectRange(el, needleRaw) {",
    /* 在元素内部按「归一化偏移」反推原始偏移，选中该段（跨 run 也成立） */
    "  try {",
    "    var full = el.GetText ? el.GetText() : '';",
    "    if (!full) return false;",
    "    var needle = __norm(needleRaw);",
    "    if (!needle) return false;",
    /* 建立 原始下标 <-> 归一化下标 的映射（只对保留字符计数） */
    "    var map = [], i;",
    "    for (i = 0; i < full.length; i++) {",
    "      var ch = full.charAt(i);",
    "      var nch = __norm(ch);",
    "      if (nch) { map.push(i); }",
    "    }",
    "    var normFull = __norm(full);",
    "    var k = normFull.indexOf(needle);",
    "    if (k < 0) return false;",
    "    var start = map[k];",
    "    var endIdx = k + needle.length - 1;",
    "    var end = map[endIdx];",
    "    if (start === undefined || end === undefined) return false;",
    "    var range = el.GetRange ? el.GetRange() : null;",
    "    if (!range) return false;",
    /* DS 的 ApiRange **没有** SetStart/SetEnd（实测 typeof 为 undefined），
       真实 API 是 SetStartPos/SetEndPos（真机探测确认存在）。写成前者会
       恒假——这正是归一化层一直静默不生效的原因。 */
    "    if (typeof range.SetStartPos === 'function' && typeof range.SetEndPos === 'function') {",
    "      range.SetStartPos(start);",
    "      range.SetEndPos(end + 1);",
    "      if (typeof range.Select === 'function') range.Select();",
    "      return true;",
    "    }",
    "  } catch (e) {}",
    "  return false;",
    "}",
    "function __find(doc, anchor) {",
    "  var raw = anchor === null || anchor === undefined ? '' : String(anchor);",
    "  if (!__norm(raw)) return { ok: false, how: 'empty' };",
    /* 1) 内核原生搜索 */
    "  try { var rs = doc.Search(raw); if (rs && rs.length) { rs[0].Select(); return { ok: true, how: 'search', n: rs.length }; } } catch (e) {}",
    /* 2) 逐元素整段包含 */
    "  var n = doc.GetElementsCount();",
    "  var i, el;",
    "  for (i = 0; i < n; i++) {",
    "    el = doc.GetElement(i);",
    "    try { if (el.GetText && el.GetText().indexOf(raw) >= 0) { el.GetRange().Select(); return { ok: true, how: 'element' }; } } catch (e) {}",
    "  }",
    /* 3) 归一化包含（去空白 / 全半角折叠） */
    "  for (i = 0; i < n; i++) {",
    "    el = doc.GetElement(i);",
    "    try { if (__selectRange(el, raw)) return { ok: true, how: 'normalized' }; } catch (e) {}",
    "  }",
    /* 4) 首尾截断（原文被局部改过，但开头/结尾仍能钉住位置） */
    "  var normRaw = __norm(raw);",
    "  var probes = [];",
    /* 截断只取开头：结尾常被模型顺手补全/改写，拿它钉位置反而更不稳。
       40 字足以唯一锚定一句话，且比整段更容易在脏文本里命中。 */
    "  if (normRaw.length > 24) { probes.push(raw.slice(0, 40)); }",
    "  for (var p = 0; p < probes.length; p++) {",
    "    var pr = probes[p];",
    "    if (!__norm(pr)) continue;",
    /* 先走归一化（跨 run / 带空格也能中），再退回内核 Search */
    "    for (i = 0; i < n; i++) {",
    "      el = doc.GetElement(i);",
    "      try { if (__selectRange(el, pr)) return { ok: true, how: 'partial' }; } catch (e) {}",
    "    }",
    "    try { var rs2 = doc.Search(pr); if (rs2 && rs2.length === 1) { rs2[0].Select(); return { ok: true, how: 'partial-search', n: 1 }; } } catch (e) {}",
    "  }",
    "  return { ok: false, how: 'none' };",
    "}"
  ].join("\n");

  /* 把 helper + 业务语句拼成一个无闭包依赖的函数（callCommand 会把它序列化到内核里执行） */
  function kernelFn(lines) {
    /* eslint-disable no-new-func */
    return new Function(KERNEL_HELPERS + "\ntry {\n" + lines.join("\n") + "\n} catch (e) { return { ok: false, reason: String(e.message || e) }; }");
    /* eslint-enable no-new-func */
  }

  /* 在适配器定义前声明：runWithCallback 的兜底超时

     为什么从 3s 抬到 8s：__find 的归一化降级层要遍历全部元素（十页合同
     量级很大），3s 会把「其实正在成功定位」误报成超时；而一旦误报 ok:false，
     前端就会换 key 重建画布（= 整页刷一下）。宁可多等几秒弹「正在写入」,
     也不要把可成功的修改器变成一次重载。
     前端 use-live-rewrite-apply 的 APPLY_TIMEOUT_MS 必须 >= 本值 + 1s 余量。
  */
  var COMMAND_TIMEOUT_MS = 8000;

  /* AI 修订的署名（与 backend/apps/doc_workspace/services/docx/revision.py 的
     AI_AUTHOR 必须完全一致）。同一份文档里出现两个 AI 作者名，律师在
     「审阅」面板里会看到两个「人」，按作者过滤的统计也全废。 */
  var AI_AUTHOR = "法穿AI";

  /* 开修订模式。

     DS 10.x 才有 SetAssistantTrackRevisions(isTrack, assistantName)（给 AI 修订
     单独署名）；9.4 实测**不存在**（typeof 探测见 hello 回执的 caps）。
     所以这里做能力守卫：有就用（未来升级 DS 自动获得署名分离），没有就退回
     普通修订 —— 退回去的时候修订会记在当前登录用户名下，由后端在保存回写时
     按文本指纹改写作者（见 onlyoffice/services/author_normalizer.py）。 */
  var TRACK_REVISIONS_JS = [
    "if (typeof doc.SetAssistantTrackRevisions === 'function') {",
    "  try { doc.SetAssistantTrackRevisions(true, '" + AI_AUTHOR + "'); } catch (e) { doc.SetTrackRevisions(true) }",
    "} else { doc.SetTrackRevisions(true) }"
  ];

  var ADAPTERS = {

    /* ---------------- Word（docx）---------------- */
    word: {
      ready: function () { return editorType() === "word" },
      locate: function (payload, done) {
        Asc.scope.key = JSON.stringify(payload);
        window.Asc.plugin.callCommand(kernelFn([
          "var s = JSON.parse(Asc.scope.key);",
          "return __find(Api.GetDocument(), s.orig);"
        ]), false);
      },
      apply: function (payload, done) {
        Asc.scope.key = JSON.stringify(payload);
        window.Asc.plugin.callCommand(kernelFn([
          "var s = JSON.parse(Asc.scope.key);",
          "var doc = Api.GetDocument();"
        ].concat(TRACK_REVISIONS_JS).concat([
          "var hit = __find(doc, s.orig);",
          "if (!hit.ok) return { ok: false, reason: '原文未找到（可能已被改写）' };",
          "Api.ReplaceTextSmart([s.sug], false, true);",
          "return { ok: true, how: hit.how, n: hit.n || 1 };"
        ])), false);
      },

      /* 批注（不改正文的意见）。

         AddComment 作用于**当前选区**，所以先把原文 __find 出来选中再调。
         QuoteText 由 DS 自己记录（不用我们把锚点位置算出来），这是 9.4 上
         唯一可行的批注锚定方式。

         为什么必须开修订模式再挂批注：不开的话，被批注的文本在被改写时
         批注会漂移；开了修订，DS 会把批注挂在修订后的范围上。 */
      comments: function (payload, done) {
        var items = (payload && payload.comments) || [];
        if (!items.length) return done({ ok: false, reason: "没有要添加的批注" });
        var results = [];
        var index = 0;
        function next() {
          if (index >= items.length) return done({ ok: true, results: results });
          var item = items[index];
          var seq = index;
          index += 1;
          Asc.scope.key = JSON.stringify({ orig: String(item.orig || "") });
          window.Asc.plugin.callCommand(kernelFn([
            "var s = JSON.parse(Asc.scope.key);",
            "var doc = Api.GetDocument();",
            "var hit = __find(doc, s.orig);",
            "if (!hit.ok) return { ok: false, reason: '原文未找到' };",
            "return { ok: true, how: hit.how };"
          ]), false);
          /* callCommand 的回调走 onCommandCallback；这里临时接一手，拿到定位
             结果立刻发 AddComment，再进下一条 —— 串行才能保证
             「选中的确实是这一条要评论的文字」。 */
          var prev = window.Asc.plugin.onCommandCallback;
          window.Asc.plugin.onCommandCallback = function (res) {
            window.Asc.plugin.onCommandCallback = prev;
            if (!res || !res.ok) {
              results.push({ index: seq, ok: false, reason: (res && res.reason) || "定位失败" });
              return next();
            }
            var data = {
              UserName: AI_AUTHOR,
              QuoteText: String(item.orig || ""),
              Text: String(item.text || ""),
              /* Time 必须是**毫秒时间戳（数字）**。

                 DS 内核（`BinaryCommentsTableWriter.WriteComment`）做的是：
                   new Date(comment.m_sTime - 0).toISOString()...
                 那个 `- 0` 会把值强制成数字，传 ISO 字符串就得到 NaN，
                 异常是 `RangeError: Invalid time value`，后果不是「批注时间不对」
                 而是**整份文档保存失败**（回调 status=3，律师以为存上了其实没存）。
                 真机实测（9.4.0.1 Build 129）。 */
              Time: Date.now()
            };
            var received = false;
            function finish(commentId) {
              if (received) return;
              received = true;
              results.push({ index: seq, ok: true, commentId: commentId || "" });
              next();
            }
            try {
              window.Asc.plugin.executeMethod("AddComment", [data], finish);
            } catch (e) {
              results.push({ index: seq, ok: false, reason: String(e.message || e) });
              return next();
            }
            /* AddComment 的回调在部分构建里不回 commentId，甚至不回调；
               不能让一条批注把整批卡死，所以给一个短兜底。 */
            setTimeout(function () { finish("") }, 1500);
          };
        }
        next();
      },

      getComments: function (payload, done) {
        try {
          window.Asc.plugin.executeMethod("GetAllComments", null, function (items) {
            var list = items || [];
            var out = [];
            for (var i = 0; i < list.length; i += 1) {
              var c = list[i] || {};
              var reply = c.Data || c;
              out.push({
                commentId: c.Id || c.id || "",
                quote: (reply && (reply.QuoteText || reply.quoteText)) || "",
                text: (reply && (reply.Text || reply.text)) || "",
                userName: (reply && (reply.UserName || reply.userName)) || "",
                solved: !!(reply && (reply.Solved || reply.solved))
              });
            }
            done({ ok: true, comments: out });
          });
        } catch (e) {
          done({ ok: false, reason: String(e.message || e) });
        }
      },

      /* 内核能力探测：升级 DS 前先知道哪些 API 真的在。
         回执进 hello/ready，页面侧据此决定走哪条分支，不靠猜。 */
      capabilities: function (payload, done) {
        window.Asc.plugin.callCommand(kernelFn([
          "var doc = Api.GetDocument();",
          "function has(o, n) { try { return typeof o[n] === 'function' } catch (e) { return false } }",
          "return {",
          "  ok: true,",
          "  assistantTrackRevisions: has(doc, 'SetAssistantTrackRevisions'),",
          "  trackRevisions: has(doc, 'SetTrackRevisions'),",
          "  contentControl: has(doc, 'AddContentControl'),",
          "  revisionCount: (typeof doc.GetAllRevisionChanges === 'function')",
          "};"
        ]), false);
      },
      bulk: function (accept, done) {
        Asc.scope.key = accept ? "1" : "0";
        window.Asc.plugin.callCommand(kernelFn([
          "var doc = Api.GetDocument();",
          "if (Asc.scope.key === '1') doc.AcceptAllRevisionChanges(); else doc.RejectAllRevisionChanges();",
          "return { ok: true };"
        ]), false);
      },
      insertAtSelection: function (text) {
        window.Asc.plugin.callCommand(function () {
          try { Api.GetDocument().SetTrackRevisions(true); return { ok: true } } catch (e) { return { ok: false } }
        }, false);
        window.Asc.plugin.executeMethod("InsertAndReplaceContent", [{ text: text }], function () {
          post({ type: "inserted", text: text });
        });
      }
    },

    /* ---------------- Excel（xlsx）—— 二期 ---------------- */
    cell: {
      ready: function () { return editorType() === "cell" },
      /* 合同/材料场景里 Excel 的「建议」通常是「某单元格的值应改为 X」，
         锚点用 A1 地址而不是文本搜索（文本可能重复，单元格地址唯一）。 */
      locate: function (payload, done) {
        Asc.scope.key = JSON.stringify({ cell: payload.cell || payload.orig });
        window.Asc.plugin.callCommand(function () {
          try {
            var s = JSON.parse(Asc.scope.key);
            var ws = Api.GetActiveSheet();
            var r = ws.GetRange(s.cell);
            r.Select();
            return { ok: !!r };
          } catch (e) { return { ok: false, reason: String(e.message || e) }; }
        }, false);
      },
      apply: function (payload, done) {
        Asc.scope.key = JSON.stringify(payload);
        window.Asc.plugin.callCommand(function () {
          try {
            var s = JSON.parse(Asc.scope.key);
            var ws = Api.GetActiveSheet();
            ws.GetRange(s.cell).SetValue(s.sug);
            return { ok: true, how: "cell" };
          } catch (e) { return { ok: false, reason: String(e.message || e) }; }
        }, false);
      },
      bulk: function (accept, done) { done && done({ ok: false, reason: "cell 类型暂不支持批量修订" }) },
      insertAtSelection: function (text) { post({ type: "inserted", error: "cell 类型请用单元格地址写入" }) }
    },

    /* ---------------- PowerPoint（pptx）—— 三期 ---------------- */
    slide: {
      ready: function () { return editorType() === "slide" },
      locate: function (payload, done) { done && done({ ok: false, reason: "slide 类型暂未实现" }) },
      apply: function (payload, done) { done && done({ ok: false, reason: "slide 类型暂未实现" }) },
      bulk: function (accept, done) { done && done({ ok: false, reason: "slide 类型暂未实现" }) },
      insertAtSelection: function (text) { post({ type: "inserted", error: "slide 类型暂未实现" }) }
    },

    /* ---------------- PDF —— 只批注，不改正文 ---------------- */
    pdf: {
      ready: function () { return editorType() === "pdf" },
      locate: function (payload, done) { done && done({ ok: false, reason: "PDF 不支持修订，请改用批注" }) },
      apply: function (payload, done) { done && done({ ok: false, reason: "PDF 不支持修订，请改用批注" }) },
      bulk: function (accept, done) { done && done({ ok: false, reason: "PDF 不支持修订" }) },
      insertAtSelection: function (text) { post({ type: "inserted", error: "PDF 不支持修订，请改用批注" }) }
    }
  };

  function adapter() {
    var t = editorType();
    return ADAPTERS[t] || null;
  }

  /* 统一出口：所有需要回调的 action 都走这里（保证 onCommandCallback 只装一次） */
  var pendingAction = null;
  function runWithCallback(fn, payload, kind) {
    var ad = adapter();
    if (!ad) { post({ type: kind, result: { ok: false, reason: "不支持的文档类型：" + editorType() } }); return }
    var finished = false;
    window.Asc.plugin.onCommandCallback = function (res) {
      finished = true;
      post({ type: kind, result: res || { ok: false, reason: "no-callback" }, id: payload && payload.id });
    };
    try {
      fn(ad, payload, function (res) {              /* 适配器内部直接完成的（如 unsupported） */
        if (finished) return;
        finished = true;
        post({ type: kind, result: res, id: payload && payload.id });
      });
    } catch (e) {
      if (!finished) post({ type: kind, result: { ok: false, reason: String(e.message || e) }, id: payload && payload.id });
      return;
    }
    setTimeout(function () {                         /* 兜底：超时则报错，避免「一直转」 */
      if (!finished) { finished = true; post({ type: kind, result: { ok: false, reason: "内核无响应（超时）" }, id: payload && payload.id }) }
    }, COMMAND_TIMEOUT_MS);
  }

  /* ---------- 选区 ---------- */
  function getSelection(explicit) {
    try {
      window.Asc.plugin.executeMethod("GetSelectedText", null, function (text) {
        if (text && typeof text === "object") text = text.text || text.data || "";
        pushSelection(String(text || "").trim(), explicit);
      });
    } catch (e) {}
  }
  var lastSel = undefined;
  function pushSelection(text, explicit) {
    if (text === lastSel && !explicit) return;
    lastSel = text;
    post({ type: "selection", text: text, explicit: !!explicit });
  }
  function watchSelection() {
    try { window.Asc.plugin.attachEvent && window.Asc.plugin.attachEvent("onSelectionChanged", function () { getSelection() }) } catch (e) {}
    try { window.Asc.plugin.attachEvent && window.Asc.plugin.attachEvent("onClick", function () { getSelection() }) } catch (e) {}
    setInterval(function () { getSelection() }, 700);
  }

  /* ---------- 协议入口 ---------- */
  window.addEventListener("message", function (e) {
    // 只接受宿主页面（pageWin）发来的消息：消息体里的 source 字段谁都能填，
    // 只有 e.source 是浏览器背书的事实（CodeQL js/missing-origin-check）。
    if (e.source !== pageWin) return;
    var d = e.data;
    if (!d || d.source !== "fachuan-page") return;
    var ad = adapter();

    if (d.action === "hello") {                       /* 页面握手：返回类型与支持能力 */
      post({ type: "hello", editorType: editorType(), supported: !!(ad && ad.ready()) });
      return;
    }
    if (d.action === "get-selection") { getSelection(true); return; }
    if (d.action === "insert-revision") {
      if (ad) ad.insertAtSelection(String(d.text || ""));
      return;
    }
    if (d.action === "locate") {
      runWithCallback(function (a, p, done) {
        p = { orig: String(d.text || "") };
        if (!a.ready()) return done({ ok: false, reason: "不支持的文档类型" });
        a.locate(p, done);
      }, { orig: d.text }, "located");
      return;
    }
    if (d.action === "apply-revision") {
      runWithCallback(function (a, p, done) {
        if (!a.ready()) return done({ ok: false, reason: "不支持的文档类型" });
        a.apply(p, done);
      }, d.payload || {}, "applied");
      return;
    }
    if (d.action === "add-comments") {
      runWithCallback(function (a, p, done) {
        if (!a.ready()) return done({ ok: false, reason: "不支持的文档类型" });
        if (typeof a.comments !== "function") return done({ ok: false, reason: "当前文档类型不支持批注" });
        a.comments(p, done);
      }, d.payload || {}, "commented");
      return;
    }
    if (d.action === "get-comments") {
      runWithCallback(function (a, p, done) {
        if (!a.ready()) return done({ ok: false, reason: "不支持的文档类型" });
        if (typeof a.getComments !== "function") return done({ ok: false, reason: "当前文档类型不支持批注" });
        a.getComments(p, done);
      }, d.payload || {}, "comments");
      return;
    }
    if (d.action === "capabilities") {
      runWithCallback(function (a, p, done) {
        if (!a.ready()) return done({ ok: false, reason: "不支持的文档类型" });
        a.capabilities(p, done);
      }, d.payload || {}, "capabilities");
      return;
    }
    if (d.action === "accept-all" || d.action === "reject-all") {
      var accept = d.action === "accept-all";
      runWithCallback(function (a, p, done) {
        if (!a.ready()) return done({ ok: false, reason: "不支持的文档类型" });
        a.bulk(accept, done);
      }, {}, "done");
      return;
    }
  });

  /* ---------- 生命周期 ---------- */
  window.Asc.plugin.init = function () {
    try {
      window.Asc.plugin.executeMethod("AddContextMenuItem", [{
        guid: window.Asc.plugin.guid,
        items: [{ id: "fachuanAiRewrite", text: "✦ AI 改写选中内容" }]
      }]);
    } catch (e) {}
    post({ type: "ready", editorType: editorType(), supported: !!(adapter() && adapter().ready()) });
    watchSelection();
  };

  /* 供页面在 hello/ready 之后主动查能力（返回值进入 capabilities 回执）。
     不能往 Asc.plugin 上挂自己的字段：`Asc.scope` 只能传字符串、对象会被
     静默丢弃（红线见文件头）。所以用消息 action，不用全局变量。 */
  window.Asc.plugin.button = function () { window.Asc.plugin.executeCommand("close", "") };
  window.Asc.plugin.onContextMenuClick = function (id) {
    if (id === "fachuanAiRewrite" || (id && id.id === "fachuanAiRewrite")) getSelection();
  };
})(window, undefined);
