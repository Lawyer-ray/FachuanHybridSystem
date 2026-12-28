# 第三方组件与开源许可声明（native/apple）

本文件列出法穿SI Copilot Apple 客户端（macOS / iOS，`native/apple/`）使用的第三方组件及其许可声明。
App 内「设置 › 连接与更新（iOS 为 诊断与版本）› 开源许可」展示的是同一份声明。

> 说明：本仓库自身（含 `native/apple/` 下自研代码）采用仓库根目录 [`LICENSE`](../../LICENSE) 授权的 MIT 条款及附加限制条款；
> 该文件不是第三方组件许可，不重复列于「第三方组件」段落，但应用包与仓库应随附该文件。

## 第三方组件清单

| 组件 | 版本 | 使用范围 | 许可 | 版权人 / 来源 |
|:--|:--|:--|:--|:--|
| [Sparkle](https://github.com/sparkle-project/Sparkle) | 2.11.0（`project.yml` 精确固定） | macOS App 的签名自动更新（`FachuanMac` target） | MIT（版权声明见下方许可文本） | 开源项目（sparkle-project/Sparkle） |
| [MiaoYan](https://github.com/tw93/MiaoYan) — `PdfTextRepair.swift`（适配移植） | 源码片段（2026-12 移植入 `FachuanKitUI`） | 导出 PDF 的中文可复制/可搜索修复（`FachuanKit/Sources/FachuanKitUI/PdfTextRepair.swift`，文件头保留原版权与 MIT 声明） | MIT（版权声明见下方许可文本） | 开源项目（tw93/MiaoYan） |
| `FachuanKit` / `FachuanKitUI`（本地 Swift Package） | `native/apple/FachuanKit` | 本地包，无第三方 Swift Package 依赖（`FachuanKit/Package.swift` 仅依赖自身两个 target） | 同仓库根 [`LICENSE`](../../LICENSE) | 法穿（Fachuan） |

### Sparkle 2.11.0

- 引入位置：`native/apple/project.yml` → `packages.Sparkle`（`url: https://github.com/sparkle-project/Sparkle`，`exactVersion: 2.11.0`），仅 `FachuanMac` target 依赖。
- 完整许可文本：<https://github.com/sparkle-project/Sparkle/blob/2.11.0/LICENSE>
- Sparkle 的 `LICENSE` 同时包含其内置第三方代码的许可声明：`bspatch.c` / `bsdiff.c`（bsdiff 4.3，Copyright 2003-2005 Colin Percival，BSD 风格条款）、`sais.c` / `sais.h`（sais-lite，Copyright (c) 2008-2010 Yuta Mori，MIT）、Ed25519 可移植 C 实现（Copyright (c) 2015 Orson Peters，zlib 风格条款）、`SUSignatureVerifier.m`（Copyright (c) 2011 Mark Hamlin，2 条款 BSD）。完整条款见上述 `LICENSE` 链接。
- Sparkle 主许可（MIT）文本：

```
Copyright (c) 2006-2013 Andy Matuschak.
Copyright (c) 2009-2013 Elgato Systems GmbH.
Copyright (c) 2011-2014 Kornel Lesiński.
Copyright (c) 2015-2017 Mayur Pawashe.
Copyright (c) 2014 C.W. Betts.
Copyright (c) 2014 Petroules Corporation.
Copyright (c) 2014 Big Nerd Ranch.
All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

### MiaoYan（`PdfTextRepair.swift` 适配代码）

- 引入位置：`native/apple/FachuanKit/Sources/FachuanKitUI/PdfTextRepair.swift`（源文件头注明 `Ported from MiaoYan (https://github.com/tw93/MiaoYan) Business/PdfTextRepair.swift`、`Copyright (c) 2022 Tw93 — MIT License`）。
- 完整许可文本：<https://github.com/tw93/MiaoYan/blob/main/LICENSE>
- 许可文本（MIT）：

```
MIT License

Copyright (c) 2022 Tw93

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is furnished
to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 未作为第三方组件列出的依赖

- 系统框架（Foundation、SwiftUI、WebKit、Security、LocalAuthentication、Speech、AVFoundation、MetricKit、WidgetKit、ActivityKit、CoreSpotlight、UniformTypeIdentifiers 等）随 Apple SDK / 操作系统提供，按 Apple 开发者协议使用，不随仓库分发。
- Web 标签页内嵌的前端构建产物属于本仓库自身代码（见根 `LICENSE`），不在此列。
- `Android` / `Linux` / `Windows` 原生客户端与后端 Python 依赖不在本文件范围，各自清单以对应目录为准。

## 维护约定

- 新增或升级第三方 Swift Package / 复制外部开源代码片段时，必须同步更新本文件与 `FachuanKitUI/OpenSourceLicensesView.swift` 中的 `OpenSourceLicenseNotices.text`，并在 PR 中说明依赖来源与许可。
- 版本以 `native/apple/project.yml` / `native/apple/FachuanKit/Package.swift` 为准；不要在本文件里写未经核实的版本号。
