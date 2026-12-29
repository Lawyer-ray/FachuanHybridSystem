// MAC-08 / MAC-09 / MAC-11 / MAC-15 / MAC-31：运行期安全与业务桥接（LPR 在线桥、Local MCP 回执、
// 假名化与隐私清理、FileProvider Darwin 回调、网页固证消费）。
import Foundation
import FachuanKit
import FachuanKitUI

private struct InsightCaptureRequestBody: Encodable {
    let caseId: Int?
    let contractId: Int?
    let canonicalUrl: String
    let pageTitle: String
    let siteName: String
    let selectedExcerpt: String
    let contentMarkdown: String
    let screenshotFile: String
    let status: String

    enum CodingKeys: String, CodingKey {
        case caseId = "case_id"
        case contractId = "contract_id"
        case canonicalUrl = "canonical_url"
        case pageTitle = "page_title"
        case siteName = "site_name"
        case selectedExcerpt = "selected_excerpt"
        case contentMarkdown = "content_markdown"
        case screenshotFile = "screenshot_file"
        case status
    }
}

private struct InsightCaptureReceipt: Decodable {
    let id: Int
    let deduplicated: Bool?
}

extension AppModel {
    /// 登录装配后挂载端侧 Local MCP 回执客户端、隐私锁同源判据与 FileProvider Darwin 监听。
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
        #if os(macOS)
        FileProviderMountCoordinator.shared.installDarwinObservers(
            onTokenRefreshRequested: { [weak self] in
                guard let self else { return }
                Task { @MainActor in _ = await self.refreshTokensForWeb() }
            },
            onConflictCopyCreated: {
                NotificationCenterBridge.post(
                    title: "访达云盘检测到并发修改",
                    body: "已自动保存为冲突副本，避免覆盖他人修改，请在访达案卷目录中核对。",
                    identifier: "fileprovider.conflict.\(UUID().uuidString)"
                )
            }
        )
        Task { @MainActor [weak self] in
            await self?.drainStagedWebCaptures()
        }
        #endif
    }

    /// 退登 / 换号时彻底撤销待审批本地工具、断掉回执通道并清空全部内存/磁盘残留与外部扩展快照。
    func clearRuntimeSecurityBridges() {
        let accountSnapshot = currentAccount
        let center = DeviceToolApprovalCenter.shared
        center.denyAllPending()
        center.resultSubmitter = nil
        FachuanFilePreviewAccess.isPrivacyShielded = { false }
        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
        LPRRatesMemoryCache.shared.clear()
        WebBridgeHostAdapter.shared.resetOnLogout()
        if let accountSnapshot {
            Task { await PDFVisionCoordinator().destroyCacheKey(for: accountSnapshot) }
        }
        #if os(macOS)
        LocalWordEditCoordinator.endAllActiveSessions()
        QuickLookLocalPreview.shared.dismiss()
        CourtroomPresenterController.shared.stopPresentation()
        syncWidgetSnapshot()
        if let accountSnapshot {
            let prefix = DeadlineCalendarPlan.accountHashPrefix(for: accountSnapshot)
            Task { @MainActor in
                await DeadlineCalendarSyncController.shared.removeSyncedItems(accountHashPrefix: prefix)
            }
        }
        #endif
    }

    /// 隐私锁 / 锁屏生效时立即拒绝在途本地工具、清理假名化映射与受管编辑沙箱（fail-closed）。
    func handlePrivacyShieldActivated() {
        DeviceToolApprovalCenter.shared.denyAllPending()
        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
        if let accountSnapshot = currentAccount {
            Task { await PDFVisionCoordinator().evictCacheKey(for: accountSnapshot) }
        }
        #if os(macOS)
        LocalWordEditCoordinator.endAllActiveSessions()
        QuickLookLocalPreview.shared.dismiss()
        syncWidgetSnapshot()
        #endif
    }

    #if os(macOS)
    /// MAC-11：消费 Safari / Chrome 网页固证扩展暂存在 App Group `WebCaptureInbox/*.json` 的快照并上报后端。
    func drainStagedWebCaptures() async {
        guard user != nil, !isPrivacyShielded, let client = makeAuthenticatedAPIClient() else { return }
        let urls = WebCaptureStaging.pendingFileURLs()
        guard !urls.isEmpty else { return }
        let activeScope = store?.currentScope
        let defaultCaseId: Int? = activeScope?.kind == .caseGroup ? activeScope?.refId : nil
        let defaultContractId: Int? = activeScope?.kind == .contract ? activeScope?.refId : nil

        for fileURL in urls {
            guard let payload = WebCaptureStaging.loadPayload(from: fileURL) else {
                WebCaptureStaging.removeStaged(jsonURL: fileURL)
                continue
            }
            let body = InsightCaptureRequestBody(
                caseId: payload.caseID ?? defaultCaseId,
                contractId: payload.contractID ?? defaultContractId,
                canonicalUrl: payload.canonicalURL,
                pageTitle: payload.pageTitle,
                siteName: payload.siteName,
                selectedExcerpt: payload.selectedExcerpt,
                contentMarkdown: payload.contentMarkdown,
                screenshotFile: payload.screenshotFile ?? "",
                status: payload.status.rawValue
            )
            do {
                let raw = try JSONEncoder().encode(body)
                let responseData = try await client.postRawJSON("insight/captures", bodyData: raw)
                _ = try? JSONDecoder().decode(InsightCaptureReceipt.self, from: responseData)
                WebCaptureStaging.removeStaged(jsonURL: fileURL)
            } catch {
                // 网络错误保留在暂存目录等待下次前台重试；4xx 参数错误清掉防止毒丸死循环。
                if let apiErr = error as? FachuanAPIError,
                   case .http(let status, _) = apiErr, (400..<500).contains(status), status != 401 {
                    WebCaptureStaging.removeStaged(jsonURL: fileURL)
                }
            }
        }
    }
    #endif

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
