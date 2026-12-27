import SwiftUI

/// 开源许可声明的唯一静态文本来源（与仓库 `native/apple/THIRD-PARTY-NOTICES.md` 同步维护）。
///
/// 声明如实对应实际依赖：`native/apple/project.yml` 固定 Sparkle 2.11.0（MIT，macOS 自动更新）；
/// `FachuanKitUI/PdfTextRepair.swift` 移植自 MiaoYan（MIT，Copyright (c) 2022 Tw93）；
/// 本地 `FachuanKit` Swift Package 无第三方依赖。新增依赖时必须同步更新本常量与 NOTICES 文件。
public enum OpenSourceLicenseNotices {
    public static let title = "开源许可"

    public static let text = """
    法穿SI Copilot Apple 客户端开源许可声明

    一、Sparkle 2.11.0（macOS 自动更新）
    来源：https://github.com/sparkle-project/Sparkle
    许可：MIT
    完整许可文本：https://github.com/sparkle-project/Sparkle/blob/2.11.0/LICENSE

    Copyright (c) 2006-2013 Andy Matuschak.
    Copyright (c) 2009-2013 Elgato Systems GmbH.
    Copyright (c) 2011-2014 Kornel Lesiński.
    Copyright (c) 2015-2017 Mayur Pawashe.
    Copyright (c) 2014 C.W. Betts.
    Copyright (c) 2014 Petroules Corporation.
    Copyright (c) 2014 Big Nerd Ranch.
    All rights reserved.

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

    Sparkle 的 LICENSE 还包含其内置第三方代码的许可声明（bsdiff 4.3、sais-lite、Ed25519 可移植实现、SUSignatureVerifier），完整条款见上方 LICENSE 链接。

    二、MiaoYan（PdfTextRepair.swift 适配代码）
    来源：https://github.com/tw93/MiaoYan
    许可：MIT
    完整许可文本：https://github.com/tw93/MiaoYan/blob/main/LICENSE

    MIT License

    Copyright (c) 2022 Tw93

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

    三、FachuanKit / FachuanKitUI
    本地 Swift Package，无第三方 Swift Package 依赖；自研代码采用仓库根目录 LICENSE（MIT 条款及附加限制条款）。

    系统框架（SwiftUI、WebKit、Security、LocalAuthentication、Speech、AVFoundation、MetricKit、WidgetKit、ActivityKit、CoreSpotlight 等）随 Apple SDK / 操作系统提供，不随本仓库分发。

    说明：本页为随应用分发的许可声明摘要；仓库内完整版见 native/apple/THIRD-PARTY-NOTICES.md。
    """
}

/// 只读的开源许可声明页（macOS 设置 / iOS 设置共用，展示 `OpenSourceLicenseNotices.text`）。
public struct OpenSourceLicensesView: View {
    @Environment(\.dismiss) private var dismiss

    public init() {}

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: "doc.text")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .accessibilityHidden(true)
                Text(OpenSourceLicenseNotices.title)
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: FachuanSpacing.md)
                Button("关闭") { dismiss() }
                    .controlSize(.small)
                    .accessibilityIdentifier("openSourceLicenses.close")
            }

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            ScrollView {
                Text(OpenSourceLicenseNotices.text)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, FachuanSpacing.lg)
            }
            .scrollIndicators(.automatic)
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
        #if os(macOS)
        .frame(minWidth: 560, minHeight: 460)
        #endif
        .accessibilityIdentifier("openSourceLicenses.sheet")
    }
}
