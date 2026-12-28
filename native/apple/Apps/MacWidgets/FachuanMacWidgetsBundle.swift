import SwiftUI
import WidgetKit

/// macOS 桌面与通知中心小组件扩展（MAC-13）。
@main
struct FachuanMacWidgetsBundle: WidgetBundle {
    var body: some Widget {
        FachuanDeadlinesWidget()
        FachuanTriageWidget()
    }
}
