import SwiftUI
import WidgetKit

@main
struct MacWidgetsBundle: WidgetBundle {
    var body: some Widget {
        StatusWidget()
        LimitsWidget()
        CustomAgentWidget()
    }
}
