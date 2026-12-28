// MAC-08：LPR 在线利率与权威计算服务桥（EnvironmentKey 注入，离线自动回退内存缓存）。
import Foundation
import SwiftUI
import FachuanKit

/// 壳层注入的 LPR 在线服务桥：对齐 `/api/v1/lpr/calculate` 与 `/api/v1/lpr/rates`。
public struct FachuanLPRService: Sendable {
    public let calculate: @Sendable (LPRCalculateRequest) async throws -> LPRCalculateResponse
    public let fetchRates: @Sendable () async throws -> [LPRRatePoint]

    public init(
        calculate: @escaping @Sendable (LPRCalculateRequest) async throws -> LPRCalculateResponse,
        fetchRates: @escaping @Sendable () async throws -> [LPRRatePoint]
    ) {
        self.calculate = calculate
        self.fetchRates = fetchRates
    }
}

private struct FachuanLPRServiceKey: EnvironmentKey {
    static let defaultValue: FachuanLPRService? = nil
}

public extension EnvironmentValues {
    var fachuanLPRService: FachuanLPRService? {
        get { self[FachuanLPRServiceKey.self] }
        set { self[FachuanLPRServiceKey.self] = newValue }
    }
}

/// 进程内 LPR 利率缓存（非敏感公开央行利率表）：首次在线拉取后供离线本地预估使用，退登/换部署清空。
@MainActor
public final class LPRRatesMemoryCache {
    public static let shared = LPRRatesMemoryCache()

    public private(set) var rates: [LPRRatePoint] = []
    private var isFetching = false

    public init() {}

    public func store(_ points: [LPRRatePoint]) {
        guard !points.isEmpty else { return }
        rates = points
    }

    public func clear() {
        rates = []
        isFetching = false
    }

    public func warmIfNeeded(using service: FachuanLPRService) async {
        guard rates.isEmpty, !isFetching else { return }
        isFetching = true
        defer { isFetching = false }
        if let fetched = try? await service.fetchRates(), !fetched.isEmpty {
            rates = fetched
        }
    }
}

/// 接入环境的 LPR 卡片宿主：优先走服务端权威计算，离线或接口异常时自动回退内存缓存的 LPR 利率做本地预估。
struct LPRLiveCalculatorCardHost: View {
    let seed: LPRCalculatorSeed
    let privacyBlocked: Bool
    let onExportXLSX: ((Data) -> Void)?
    @Environment(\.fachuanLPRService) private var lprService

    var body: some View {
        let service = lprService
        LPRCalculatorCardView(
            seed: seed,
            ratesProvider: { LPRRatesMemoryCache.shared.rates },
            calculate: { request in
                guard let service else { throw URLError(.notConnectedToInternet) }
                if LPRRatesMemoryCache.shared.rates.isEmpty {
                    Task { @MainActor in await LPRRatesMemoryCache.shared.warmIfNeeded(using: service) }
                }
                return try await service.calculate(request)
            },
            onExportXLSX: { data in
                guard !privacyBlocked else { return }
                onExportXLSX?(data)
            }
        )
        .task(id: service != nil) {
            guard let service else { return }
            await LPRRatesMemoryCache.shared.warmIfNeeded(using: service)
        }
    }
}
