import SwiftUI
import WidgetKit

@main
struct HypergravityWidgetsBundle: WidgetBundle {
    var body: some Widget {
        HypergravityLiveActivity()
        StatusWidget()
        LimitsWidget()
        CustomAgentWidget()
    }
}
