// MAC-08 / MAC-15 / MAC-31：运行期安全与业务桥接（LPR 在线计算/利率拉取 + Local MCP 回执/锁屏清理 + 假名化清理）。
import Foundation
import FachuanKit
import FachuanKitUI

extension AppModel {
    /// 登录装配后挂载端侧 Local MCP 回执客户端与隐私锁同源判据。
    func bindRuntimeSecurityBridges(apiURL: URL, credentials: LoginCredentials) {
        let center = DeviceToolApprovalCenter.shared
        center.resultSubmitter = DeviceToolResultClient(
            baseURL: apiURL,
            tokenStore: credentials,
            session: session,
            monitor: networkMonitor
        )
        center.isPrivacyLocked = { [weak self] in self?.isPrivacyShielded ?? false }
        FachuanFilePreviewAccess.isPrivacyShielded = { [weak self] in self?.isPrivacyShielded ?? false }
    }

    /// 退登 / 换号时彻底撤销待审批本地工具、断掉回执通道并清空假名化映射与 LPR 缓存。
    func clearRuntimeSecurityBridges() {
        let center = DeviceToolApprovalCenter.shared
        center.denyAllPending()
        center.resultSubmitter = nil
        FachuanFilePreviewAccess.isPrivacyShielded = { false }
        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
        LPRRatesMemoryCache.shared.clear()
    }

    /// 隐私锁 / 锁屏生效时立即拒绝在途本地工具并清掉内存假名化映射（fail-closed）。
    func handlePrivacyShieldActivated() {
        DeviceToolApprovalCenter.shared.denyAllPending()
        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
    }

    /// MAC-08：构建绑定当前账号认证与 401 单飞刷新的在线 LPR 服务桥。
    /// `LPRCalculateRequest` / `LPRCalculateResponse` / `LPRRatePoint` 自带显式 snake_case CodingKeys，
    /// 必须用默认 `JSONEncoder` / `JSONDecoder`（不能叠 `.convertFromSnakeCase`）。
    func makeLPRService() -> FachuanLPRService? {
        guard let apiURL, let credentials else { return nil }
        let client = APIClient(
            baseURL: apiURL,
            tokenStore: credentials,
            session: session,
            monitor: networkMonitor
        )
        return FachuanLPRService(
            calculate: { request in
                let payload = try JSONEncoder().encode(request)
                let data = try await client.postRawJSON("lpr/calculate", bodyData: payload)
                return try JSONDecoder().decode(LPRCalculateResponse.self, from: data)
            },
            fetchRates: {
                let (data, _) = try await client.getRaw("lpr/rates", query: ["limit": "200"])
                guard let points = LPRRatePoint.decodeList(from: data) else {
                    throw FachuanAPIError.decoding("LPR 利率响应解析失败")
                }
                return points
            }
        )
    }

    /// MAC-10：本地 Word 编辑回写专用受权 `APIClient`（同源 401 单飞刷新 + 网络监视）。
    func makeAuthenticatedAPIClient() -> APIClient? {
        guard let apiURL, let credentials else { return nil }
        return APIClient(
            baseURL: apiURL,
            tokenStore: credentials,
            session: session,
            monitor: networkMonitor
        )
    }
}
