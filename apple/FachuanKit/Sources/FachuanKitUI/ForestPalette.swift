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

/// 森林的整套配色。全部关键帧都留在品牌的紫 / 橙家族里，昼夜只改明暗与冷暖，
/// 松鼠的橙色在任何时刻都是画面里最跳的颜色。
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
        sky: (0x070A26, 0x1B1A57, 0x43307F), haze: 0x5B46A0, ridges: (0x3C2F80, 0x2B2168, 0x1E1650),
        lines: (0x1B1346, 0x130D36), lake: (0x2C2474, 0x110C38), ground: (0x1D1445, 0x150E33, 0x0D0822),
        foliage: (0x1C1347, 0x33277A), trunk: 0x1A0F30, light: 0xF2EFFF, cloud: 0x2A2468,
        stars: 1, night: 1
    )
    private static let dawn = make(
        sky: (0x2B2F80, 0x9A74BE, 0xFFB88C), haze: 0xFFC7A6, ridges: (0xB190CC, 0x8668B4, 0x5E4894),
        lines: (0x4B3879, 0x37285C), lake: (0xD6A7C8, 0x6A58A6), ground: (0x3B2B66, 0x2B1E50, 0x1D1338),
        foliage: (0x37285C, 0x7257A6), trunk: 0x2B1C47, light: 0xFFE6B8, cloud: 0xF6C6C0,
        stars: 0.12, night: 0.25
    )
    private static let day = make(
        sky: (0x425FB6, 0x94CDE8, 0xFFE2BE), haze: 0xF9E2DA, ridges: (0xBAACD3, 0x857DB5, 0x535E9C),
        lines: (0x415088, 0x254466), lake: (0xAED8E6, 0x4486A1), ground: (0x3B7176, 0x345765, 0x192745),
        foliage: (0x16425A, 0x62AAA0), trunk: 0x37294D, light: 0xFFF7D4, cloud: 0xFFFFFF,
        stars: 0, night: 0
    )
    private static let dusk = make(
        sky: (0x1A1046, 0x7B3F96, 0xFF8F6B), haze: 0xFFA27E, ridges: (0xB56B9F, 0x7E4B8E, 0x4D2D70),
        lines: (0x2F1B54, 0x20113A), lake: (0xD98A8F, 0x3B2468), ground: (0x261542, 0x1B0E32, 0x110923),
        foliage: (0x231240, 0x5D2F7C), trunk: 0x1D0E30, light: 0xFFD98C, cloud: 0xC9709A,
        stars: 0.4, night: 0.6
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
