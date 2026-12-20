import SwiftUI

/// sRGB 三元组：关键帧之间按分量插值，最后才转成 Color。
struct RGB: Equatable, Sendable {
    var r: Double
    var g: Double
    var b: Double

    init(_ hex: UInt32) {
        r = Double((hex >> 16) & 0xFF) / 255
        g = Double((hex >> 8) & 0xFF) / 255
        b = Double(hex & 0xFF) / 255
    }

    private init(r: Double, g: Double, b: Double) {
        self.r = r
        self.g = g
        self.b = b
    }

    func mix(_ other: RGB, _ t: Double) -> RGB {
        RGB(r: r + (other.r - r) * t, g: g + (other.g - g) * t, b: b + (other.b - b) * t)
    }

    var color: Color { Color(red: r, green: g, blue: b) }
}

/// 远山随雾变浅，近岸保留墨色。暖色只留给低空的日光，避免和松鼠的橙色争抢视线。
struct ForestPalette: Sendable {
    var skyTop: RGB
    var skyMid: RGB
    var skyLow: RGB
    var haze: RGB
    /// 远 → 近三道山
    var ridges: [RGB]
    /// 远岸树线、近岸树线
    var treeLines: [RGB]
    var lakeTop: RGB
    var lakeBottom: RGB
    /// 岸、地面、前景
    var ground: [RGB]
    var foliageDark: RGB
    var foliageLight: RGB
    var trunk: RGB
    var light: RGB
    var cloud: RGB
    var stars: Double
    /// 0 白天 … 1 深夜：决定萤火虫还是花粉、是否打盹。
    var night: Double

    func mix(_ other: ForestPalette, _ t: Double) -> ForestPalette {
        ForestPalette(
            skyTop: skyTop.mix(other.skyTop, t),
            skyMid: skyMid.mix(other.skyMid, t),
            skyLow: skyLow.mix(other.skyLow, t),
            haze: haze.mix(other.haze, t),
            ridges: zip(ridges, other.ridges).map { $0.mix($1, t) },
            treeLines: zip(treeLines, other.treeLines).map { $0.mix($1, t) },
            lakeTop: lakeTop.mix(other.lakeTop, t),
            lakeBottom: lakeBottom.mix(other.lakeBottom, t),
            ground: zip(ground, other.ground).map { $0.mix($1, t) },
            foliageDark: foliageDark.mix(other.foliageDark, t),
            foliageLight: foliageLight.mix(other.foliageLight, t),
            trunk: trunk.mix(other.trunk, t),
            light: light.mix(other.light, t),
            cloud: cloud.mix(other.cloud, t),
            stars: stars + (other.stars - stars) * t,
            night: night + (other.night - night) * t
        )
    }

    private static func make(
        sky: (UInt32, UInt32, UInt32), haze: UInt32, ridges: (UInt32, UInt32, UInt32),
        lines: (UInt32, UInt32), lake: (UInt32, UInt32), ground: (UInt32, UInt32, UInt32),
        foliage: (UInt32, UInt32), trunk: UInt32, light: UInt32, cloud: UInt32,
        stars: Double, night: Double
    ) -> ForestPalette {
        ForestPalette(
            skyTop: RGB(sky.0), skyMid: RGB(sky.1), skyLow: RGB(sky.2), haze: RGB(haze),
            ridges: [RGB(ridges.0), RGB(ridges.1), RGB(ridges.2)],
            treeLines: [RGB(lines.0), RGB(lines.1)],
            lakeTop: RGB(lake.0), lakeBottom: RGB(lake.1),
            ground: [RGB(ground.0), RGB(ground.1), RGB(ground.2)],
            foliageDark: RGB(foliage.0), foliageLight: RGB(foliage.1), trunk: RGB(trunk),
            light: RGB(light), cloud: RGB(cloud), stars: stars, night: night
        )
    }

    private static let night = make(
        sky: (0x050A24, 0x1A2B5A, 0x6678A9), haze: 0x8FA6C9, ridges: (0x414F7B, 0x283F68, 0x1A3055),
        lines: (0x102642, 0x0B1B35), lake: (0x7895C1, 0x112950), ground: (0x1F3848, 0x152739, 0x080F1D),
        foliage: (0x0D1A2D, 0x5B778B), trunk: 0x080F20, light: 0xF3F6FF, cloud: 0xA8BAEB,
        stars: 1, night: 1
    )
    private static let dawn = make(
        sky: (0x445575, 0xA4A7B1, 0xFBD5AE), haze: 0xF0D8C9, ridges: (0xAD999D, 0x778295, 0x446577),
        lines: (0x2D4A5C, 0x203948), lake: (0xDBBDAF, 0x3C5C6B), ground: (0x465B5D, 0x253E45, 0x0F1D29),
        foliage: (0x122F38, 0x8D9384), trunk: 0x11232D, light: 0xFFF2D2, cloud: 0xFFE2C8,
        stars: 0.07, night: 0.23
    )
    private static let day = make(
        sky: (0x3C7295, 0x9BCCD5, 0xFFEFCD), haze: 0xE2F1E9, ridges: (0x82A1AE, 0x487990, 0x215A68),
        lines: (0x174A51, 0x0E363E), lake: (0xC9E8DB, 0x246771), ground: (0x708456, 0x3D5843, 0x0B2225),
        foliage: (0x0F3534, 0xB5C17A), trunk: 0x10242A, light: 0xFFF4CA, cloud: 0xFFFDF1,
        stars: 0, night: 0
    )
    private static let dusk = make(
        sky: (0x273961, 0xC07C7C, 0xFFB863), haze: 0xFFD3AA, ridges: (0xB5685F, 0x7C536B, 0x484565),
        lines: (0x2A3451, 0x1B263B), lake: (0xFFBD8C, 0x38436A), ground: (0x664D46, 0x36333F, 0x131B2D),
        foliage: (0x152133, 0xD79D5D), trunk: 0x111A2B, light: 0xFFE6AA, cloud: 0xFFAF80,
        stars: 0.09, night: 0.41
    )

    /// 一天里的关键时刻：(钟点, 配色)。相邻两帧之间线性过渡，24 点与 0 点首尾相接。
    private static let keys: [(hour: Double, palette: ForestPalette)] = [
        (0, night), (4.6, night), (6.2, dawn), (9.5, day), (15.5, day),
        (18.4, dusk), (20.4, dusk.mix(night, 0.4)), (22.4, night), (24, night),
    ]

    static func at(hour: Double) -> ForestPalette {
        let h = hour.truncatingRemainder(dividingBy: 24)
        let hour = h < 0 ? h + 24 : h
        guard let index = keys.lastIndex(where: { $0.hour <= hour }), index + 1 < keys.count else {
            return keys[0].palette
        }
        let a = keys[index], b = keys[index + 1]
        let t = (hour - a.hour) / max(b.hour - a.hour, 0.0001)
        return a.palette.mix(b.palette, min(max(t, 0), 1))
    }
}

/// 森林跟着真实时钟走：钟点决定配色与日月位置，日期决定种子。
enum ForestClock {
    /// 年 × 1000 + 一年中的第几天：同一天永远是同一片森林，隔天换一片。
    static func seed(for date: Date) -> UInt64 {
        let calendar = Calendar.current
        let day = calendar.ordinality(of: .day, in: .year, for: date) ?? 1
        return UInt64(truncatingIfNeeded: calendar.component(.year, from: date) * 1000 + day)
    }

    /// 含分钟的小时数，例如 18:30 → 18.5。
    static func hour(for date: Date) -> Double {
        let parts = Calendar.current.dateComponents([.hour, .minute], from: date)
        return Double(parts.hour ?? 12) + Double(parts.minute ?? 0) / 60
    }
}
