# scripts/macos_accel —— macOS 原生加速 sidecar（`fachuan-macos-accel`）

macOS 原生加速 sidecar：PDF 页光栅化（CoreGraphics）+ 文字/表格 OCR（Vision）+ 图像预处理
（Accelerate vImage / CoreImage：EXIF 方向归一、倾斜角检测、自适应对比度、384×384 张量缩放）的
长驻 UDS 守护进程。JSON over UDS、单文件 `main.swift`、纯内存无临时文件。
契约真相源：`docs/analysis/macos-perf-2026-12-16/CONTRACT.md` §4。

## 构建

```bash
bash scripts/macos_accel/build.sh
# → scripts/macos_accel/bin/fachuan-macos-accel（构建产物不入库）
```

依赖 Xcode Command Line Tools（`xcrun swiftc`）。产物为当前架构本机二进制（arm64）。

## 启动 / 停止

```bash
./scripts/macos_accel/bin/fachuan-macos-accel &
# 日志走 stderr：`[fachuan-accel] listening path=/tmp/fachuan-accel-<uid>.sock pid=<pid>`
# 停止：
kill <pid>
rm -f /tmp/fachuan-accel-$(id -u).sock
```

- socket 路径：`/tmp/fachuan-accel-$(id -u).sock`（权限 `0600`，仅本用户可连）。
- 启动时自动 `unlink` 旧 socket；同一路径单实例（第二个实例 `bind` 失败退出 1）。
- 串行 Accept 循环：每连接读一行 JSON → 处理 → 回写一行 JSON → close。
- 客户端连上后 10s 不发请求会超时断开；处理完成后后端不发送 `timeout_ms` 的语义由 Python 侧
  自己掐（sidecar 只负责尽快回一行）。

## 协议

请求（一行 JSON + `\n`，`schema_version` 可省，缺省视为 1；其他值报 `unsupported_schema_version`）：

```json
{"schema_version": 1, "op": "healthz", "payload": {}}
```

响应恒为一行 JSON + `\n`，带 `schema_version: 1`：

- 成功：`{"ok": true, "schema_version": 1, "result": {...}}`
- 失败：`{"ok": false, "schema_version": 1, "error": {"code": "...", "message": "..."}}`

### `healthz`

```json
{"op": "healthz"}
→ {"ok":true,"schema_version":1,"result":{"pid":12345}}
```

### `layout_page`

payload：`{"pdf_path": "/abs/path.pdf", "page": 1, "dpi": 200}`

- `pdf_path`：绝对路径；`page`：1 起；`dpi`：可选，默认 200，范围 36..600。
- `clip_permille` 暂不支持（显式传会回 `unsupported_payload`）。
- 渲染：`CGPDFDocument` + `CGContext`（BGRA，白底，`autoreleasepool`），尺寸 = dpi/72 × mediaBox。
- OCR：`VNRecognizeTextRequest`（`recognitionLevel = .accurate`、`recognitionLanguages =
  ["zh-Hans", "en-US"]`、`usesLanguageCorrection = true`）。
- 每个 observation 一个块：`type` 恒 `"text"`、`text_level` 恒 `null`、`bbox` 为千分比
  0..1000 左上原点整数 `[x0,y0,x1,y1]`（Vision 左下原点已翻转：`y0=round((1-(y+h))*1000)`）；
  空文本块跳过。`result.text` 为全部块文本以 `\n` 拼接。

```json
{"op":"layout_page","payload":{"pdf_path":"/abs/a.pdf","page":1,"dpi":200}}
→ {"ok":true,"schema_version":1,"result":{
    "page_no":1,"width":1000.0,"height":1000.0,
    "blocks":[{"type":"text","text":"…","text_level":null,"bbox":[120,85,890,140]}],
    "text":"…",
    "table_grids":[{"page_no":1,"bbox":[359,342,629,554],"rows":4,"cols":4,
      "cells":[{"row":0,"col":0,"text":"…","bbox":[362,350,420,380]}]}]}}
```

**表格网格（macOS 26+）**：`layout_page` 在 macOS 26.0+ 用 `Vision.RecognizeDocumentsRequest`
一次产出正文行 + 表格网格（`table_grids`，形状对齐 CONTRACT §4.3：rows/cols/cells +
千分比 bbox）；低版本或请求失败回落 `VNRecognizeTextRequest`（`table_grids: []`）。
`minimumTextHeightFraction` 必须显式置 0（默认 1/32 页高会漏检小字正文）。
**已知限制**：块类型只有 `text`（无标题/页眉页脚分类）；合并单元格不展开（按 rows 索引
写 1×1）；旧系统仅编译验证、未真机跑。

### `rasterize`

与 `layout_page` 同 payload（只光栅化，不跑 OCR）：

```json
→ {"ok":true,"schema_version":1,"result":{
    "page_no":1,"pixel_width":1654,"pixel_height":2339,"dpi":200,"render_ms":42}}
```

### `preprocess`

图像预处理算子（`Accelerate`/`vImage` + `CoreImage` + `Vision`，Phase 3 切片 C，最小可用）：

payload：`{"image_path": "/abs/img.png", "mode": "auto"}`

- `image_path`：绝对路径（PNG/JPEG/TIFF 等 `CGImageSource` 可解码格式）；`mode`：可选，当前只支持 `"auto"`。
- **EXIF 方向归一**：读 `CGImageSource` 属性 `kCGImagePropertyOrientation`（1..8，缺省 1）；
  非 1 时用 `CIImage.oriented(forExifOrientation:)` 转正，输出宽高随之交换。
- **倾斜角检测**：Vision `VNDetectHorizonRequest`；`VNHorizonObservation.angle`（弧度）→ 度，
  round 2 位；无观测结果或请求失败时 **`skew_deg: null`**（不编造）。注意它面向地平线而非
  文档文字基线，无水平线的普通文本页通常返回 null。
- **自适应对比度**：转 8 位灰度平面缓冲（白底）后 `vImageContrastStretch_Planar8` 直方图拉伸；
  `vImageHistogramCalculation_Planar8` 算拉伸前后平均亮度（0..255，round 2 位）→
  `enhance.mean_before` / `enhance.mean_after`（不落增强图）。
- **384×384 张量预处理**：BGRA 位图 + `vImageScale_ARGB8888`（高质缩放）到 384×384，返回形状描述
  `tensor_shape: [1, 3, 384, 384]`（不实际产出 float 数组）。

```json
{"op":"preprocess","payload":{"image_path":"/abs/img.png","mode":"auto"}}
→ {"ok":true,"schema_version":1,"result":{
    "width":768,"height":1024,"orientation":1,"skew_deg":null,
    "enhance":{"mean_before":243.26,"mean_after":241.26},
    "tensor_shape":[1,3,384,384],"ms":49}}
```

### 错误码

| code | 含义 |
|---|---|
| `bad_request` | 非 JSON / 顶层非对象 / 缺 `op` / 空请求行 |
| `unsupported_schema_version` | `schema_version` 不是 1 |
| `unknown_op` | `op` 不在 `healthz`/`layout_page`/`rasterize`/`preprocess` |
| `invalid_payload` | `pdf_path`/`page`/`dpi` 缺失或越界；`image_path` 缺失或 `mode` 非 `auto` |
| `unsupported_payload` | 传了暂不支持的 `clip_permille` |
| `pdf_open_failed` | 文件不存在或无法打开 PDF |
| `page_out_of_range` | `page` 超出总页数 |
| `render_failed` / `page_too_large` | 位图上下文创建失败 / 像素数超 80M 上限 |
| `ocr_failed` | Vision 识别抛错 |
| `image_open_failed` | `image_path` 文件不存在或不是可解码图片 |
| `image_decode_failed` | 图片帧解码失败或尺寸为 0 |
| `image_too_large` | 图片像素数超 80M 上限 |
| `preprocess_failed` | EXIF 方向归一 / vImage 直方图拉伸 / 384×384 缩放失败 |

任何畸形输入都只回 `ok:false` 一行，不 crash；进程存活继续接下一连接。

## 隐私

- stderr 日志只记 `op` / 页号 / blocks 数 / text_len / 耗时 ms / 数字统计与错误码，**不输出 OCR 文本，
  也不输出 `pdf_path` / `image_path`**。
- 响应里的 OCR 文本只回给本机调用方（socket `0600`），sidecar 不落盘（`preprocess` 也不落增强图）。
