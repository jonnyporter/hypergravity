import SwiftUI

enum OpeningStep: CaseIterable {
    case settings, checking, launching, waiting, retrying, work, models, connecting, history

    @MainActor static func current(_ app: AppModel) -> Self {
        switch app.supervisor.state {
        case .running: return app.hasSessions ? .models : .work
        case .restarting: return .retrying
        default:
            switch app.supervisor.step {
            case .settings: return .settings
            case .checking: return .checking
            case .launching: return .launching
            case .waiting: return .waiting
            }
        }
    }

    func text(slow: Bool) -> String {
        switch self {
        case .settings: slow ? Copy.Opening.waitSettings : Copy.Opening.settings
        case .checking: slow ? Copy.Opening.waitCheck : Copy.Opening.checking
        case .launching: slow ? Copy.Opening.waitLaunch : Copy.Opening.launching
        case .waiting: slow ? Copy.Opening.waitHelper : Copy.Opening.waiting
        case .retrying: Copy.Opening.retrying
        case .work: slow ? Copy.Opening.waitWork : Copy.Opening.work
        case .models: slow ? Copy.Opening.waitModels : Copy.FirstStart.loadingWork
        case .connecting: slow ? Copy.Opening.waitSession : Copy.Screen.labelOpeningSession
        case .history: slow ? Copy.Opening.waitHistory : Copy.Opening.history
        }
    }
}

#if HG_TESTING
extension EnvironmentValues {
    @Entry var openingExample: String? = nil
}
#endif

struct OpeningLine: View {
    let step: OpeningStep
    @State private var slow = false
    private var line: String {
        #if HG_TESTING
        if let example { return example }
        #endif
        return step.text(slow: slow)
    }
    #if HG_TESTING
    @Environment(\.openingExample) private var example
    #endif

    var body: some View {
        Text(line)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .multilineTextAlignment(.center)
            .padding(.horizontal, 16)
            .task {
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
                slow = true
            }
    }
}

struct OpeningHole: View {
    let size: CGFloat
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var opened = false

    var body: some View {
        BlackHoleView(state: .opening, size: size)
            .accessibilityHidden(true)
            .scaleEffect(opened || reduceMotion ? 1 : 0.86)
            .onAppear {
                if !reduceMotion { withAnimation(.easeOut(duration: 1.1)) { opened = true } }
            }
    }
}
