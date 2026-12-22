import SwiftUI

/// 两张很小的无色纹理只生成一次；视图缩放、树木摇动、昼夜变化都不重新采样噪声。
private enum ForestTexture {
    static let grain: CGImage? = {
        var random = ForestRandom(seed: 137)
        let size = 192
        let pixels = Data((0..<(size * size)).map { _ in UInt8(truncatingIfNeeded: random.bits()) })
        guard let provider = CGDataProvider(data: pixels as CFData) else { return nil }
        return CGImage(width: size, height: size, bitsPerComponent: 8, bitsPerPixel: 8, bytesPerRow: size,
                       space: CGColorSpaceCreateDeviceGray(), bitmapInfo: [], provider: provider,
                       decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    }()

    /// 叠加六个尺度的平滑噪声。边缘渐隐后可以拉长成山岚，也可以铺开成高空卷云。
    static let veil: CGImage? = {
        let width = 288, height = 96
        var random = ForestRandom(seed: 971)
        var field = [Double](repeating: 0, count: width * height)
        var gain = 0.7
        for octave in 0..<6 {
            let columns = (6 << octave) + 1, rows = (2 << octave) + 1
            let grid = (0..<(columns * rows)).map { _ in random.next(-1, 1) }
            for j in 0..<height {
                let y = Double(j * (rows - 1)) / Double(height)
                let v = y - floor(y), fy = v * v * (3 - 2 * v)
                for i in 0..<width {
                    let x = Double(i * (columns - 1)) / Double(width)
                    let u = x - floor(x), fx = u * u * (3 - 2 * u)
                    let a = Int(y) * columns + Int(x), b = a + columns
                    let top = grid[a] + fx * (grid[a + 1] - grid[a])
                    let bottom = grid[b] + fx * (grid[b + 1] - grid[b])
                    field[j * width + i] += gain * (top + fy * (bottom - top))
                }
            }
            gain *= 0.59
        }
        var pixels = [UInt32](repeating: 0, count: width * height)
        for j in 0..<height {
            let y = Double(j) / Double(height - 1) * 2 - 1
            for i in 0..<width {
                let x = Double(i) / Double(width - 1) * 2 - 1
                let edge = max(0, 1 - x * x - y * y)
                let a = max(0, min(1, 0.53 + field[j * width + i] - 0.24 * abs(y)))
                // 预乘白色蒙版，四个通道写入相同的透明度。
                pixels[j * width + i] = UInt32(a * edge * 255) * 0x0101_0101
            }
        }
        let data = pixels.withUnsafeBytes { Data($0) }
        guard let provider = CGDataProvider(data: data as CFData) else { return nil }
        return CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: width * 4,
                       space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: true, intent: .defaultIntent)
    }()
}

extension GraphicsContext {
    func mist(_ x: CGFloat, _ y: CGFloat, width: CGFloat, height: CGFloat, angle: Double = 0, color: Color) {
        guard let image = ForestTexture.veil else { return }
        var c = self
        c.translateBy(x: x, y: y)
        c.rotate(by: .radians(angle))
        var cloud = c.resolve(Image(decorative: image, scale: 1).renderingMode(.template))
        cloud.shading = .color(color)
        c.draw(cloud, in: CGRect(x: -width / 2, y: -height / 2, width: width, height: height))
    }

    func grain(in rect: CGRect) {
        guard let image = ForestTexture.grain else { return }
        var c = self
        c.blendMode = .softLight
        c.opacity = 0.072
        c.fill(Path(rect), with: .tiledImage(Image(decorative: image, scale: 1).interpolation(.none)))
    }
}
