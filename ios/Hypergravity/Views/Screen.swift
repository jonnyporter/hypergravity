import SwiftUI

extension EnvironmentValues {
    /// Between the last button and the bottom safe area. Phones without a home bar need more.
    @Entry var bottomSpace: CGFloat = Space.bottom
}

/// The line at the top of every screen but the first: back, a title, something short at the
/// right.
struct ScreenHead<Trailing: View>: View {
    let title: String
    /// For a screen about one part of a session, where the session's name is only the way back.
    var isQuiet = false
    var onBack: (() -> Void)?
    @ViewBuilder var trailing: Trailing

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        HStack(spacing: 8) {
            BackButton { onBack?() ?? dismiss() }
            Text(title)
                .type(isQuiet ? .small : .bar)
                .foregroundStyle(isQuiet ? HG.muted : HG.ink)
                .lineLimit(2)
                .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            trailing
                .type(.label)
                .foregroundStyle(HG.muted)
        }
        .frame(minHeight: 44)
        .padding(.top, 3)
        .padding(.leading, 12)
        .padding(.trailing, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
    }
}

extension ScreenHead where Trailing == EmptyView {
    init(title: String, isQuiet: Bool = false, onBack: (() -> Void)? = nil) {
        self.init(title: title, isQuiet: isQuiet, onBack: onBack) { EmptyView() }
    }
}

struct BackButton: View {
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Chevron(direction: .back, width: 8, lineWidth: 1.8)
                .foregroundStyle(HG.ink)
                .frame(width: 44, height: 44)
        }
        .buttonStyle(.row)
        .accessibilityLabel("Back")
    }
}

/// A screen that scrolls between its head and the buttons at the bottom. With very large text
/// the buttons move into the page, so that they never cover it.
struct ScreenPage<Content: View, Bottom: View>: View {
    @ViewBuilder var content: Content
    @ViewBuilder var bottom: Bottom

    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var heightClass
    @Environment(\.bottomSpace) private var bottomSpace

    private var isBottomInPage: Bool { typeSize.isAccessibilitySize || heightClass == .compact }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(spacing: 0) {
                    content
                    if isBottomInPage {
                        bottom
                            .padding(.horizontal, Space.side)
                            .padding(.top, 24)
                    }
                }
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
                .padding(.bottom, 24)
            }
            .scrollBounceBehavior(.basedOnSize)
            .scrollDismissesKeyboard(.interactively)
            if !isBottomInPage {
                bottom
                    .padding(.horizontal, Space.side)
                    .padding(.top, 10)
                    .padding(.bottom, bottomSpace)
                    .frame(maxWidth: ScreenWidth.column)
            }
        }
    }
}

extension ScreenPage where Bottom == EmptyView {
    init(@ViewBuilder content: () -> Content) {
        self.init(content: content) { EmptyView() }
    }
}

enum ScreenWidth {
    /// Text does not get wider than this on an iPad or a phone held sideways.
    static let column: CGFloat = 640
}

extension View {
    /// What every screen shares: its background, no system bar, and leaving by the VoiceOver
    /// escape gesture.
    func screen() -> some View { modifier(ScreenModifier()) }
}

private struct ScreenModifier: ViewModifier {
    @Environment(\.dismiss) private var dismiss
    @State private var pull = ScreenPull()
    @State private var writing = WritingArea()

    func body(content: Content) -> some View {
        content
            .environment(\.screenPull, pull)
            .environment(\.writingArea, writing)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            .background(ScreenTouches(pull: pull, writing: writing).accessibilityHidden(true))
            .background(HG.background.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .navigationBarBackButtonHidden()
            .accessibilityAction(.escape) { dismiss() }
    }
}

/// The parts of a screen that belong to writing. A tap anywhere else puts the keyboard away.
@MainActor
final class WritingArea {
    fileprivate let views = NSHashTable<UIView>.weakObjects()

    fileprivate func contains(_ touch: UITouch) -> Bool {
        var view = touch.view
        while let current = view {
            if current is UITextInput { return true }
            view = current.superview
        }
        return views.allObjects.contains { $0.window != nil && $0.bounds.contains(touch.location(in: $0)) }
    }
}

extension EnvironmentValues {
    @Entry fileprivate var writingArea: WritingArea?
}

extension View {
    /// Taps in here leave the keyboard open.
    func keepsKeyboard() -> some View { modifier(KeepsKeyboard()) }
}

private struct KeepsKeyboard: ViewModifier {
    @Environment(\.writingArea) private var writing

    func body(content: Content) -> some View {
        content.background(Marker(writing: writing).accessibilityHidden(true))
    }

    private struct Marker: UIViewRepresentable {
        let writing: WritingArea?

        func makeUIView(context: Context) -> UIView {
            let view = UIView()
            view.isUserInteractionEnabled = false
            return view
        }

        func updateUIView(_ view: UIView, context: Context) { writing?.views.add(view) }
    }
}

/// Sees every touch on a screen and takes none away: the black hole follows the finger, and a
/// tap beside the text puts the keyboard away.
private struct ScreenTouches: UIViewRepresentable {
    let pull: ScreenPull
    let writing: WritingArea

    func makeCoordinator() -> Coordinator { Coordinator(pull: pull, writing: writing) }

    func makeUIView(context: Context) -> Probe {
        let probe = Probe()
        probe.isUserInteractionEnabled = false
        probe.coordinator = context.coordinator
        return probe
    }

    func updateUIView(_ view: Probe, context: Context) {}

    static func dismantleUIView(_ view: Probe, coordinator: Coordinator) { coordinator.leave() }

    /// Finds the view of the screen it stands on.
    final class Probe: UIView {
        weak var coordinator: Coordinator?

        override func didMoveToWindow() {
            super.didMoveToWindow()
            guard window != nil else { return }
            var next: UIResponder? = self
            while let current = next, !(current is UIViewController) { next = current.next }
            if let screen = (next as? UIViewController)?.viewIfLoaded { coordinator?.watch(screen) }
        }
    }

    @MainActor
    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        private let pull: ScreenPull
        private let writing: WritingArea
        private lazy var pan = UIPanGestureRecognizer(target: self, action: #selector(panned))
        private lazy var tap = UITapGestureRecognizer(target: self, action: #selector(tapped))

        init(pull: ScreenPull, writing: WritingArea) {
            self.pull = pull
            self.writing = writing
            super.init()
            pan.maximumNumberOfTouches = 1
            for recognizer in [pan, tap] {
                recognizer.cancelsTouchesInView = false
                recognizer.delaysTouchesEnded = false
                recognizer.delegate = self
            }
        }

        func watch(_ screen: UIView) {
            guard pan.view !== screen else { return }
            leave()
            screen.addGestureRecognizer(pan)
            screen.addGestureRecognizer(tap)
        }

        func leave() {
            pan.view?.removeGestureRecognizer(pan)
            tap.view?.removeGestureRecognizer(tap)
            pull.move(to: nil)
        }

        @objc private func panned(_ recognizer: UIPanGestureRecognizer) {
            switch recognizer.state {
            case .began, .changed:
                // Measured in the window, since the page moves under the finger.
                let way = recognizer.translation(in: nil), speed = recognizer.velocity(in: nil)
                pull.move(to: CGSize(width: way.x, height: way.y), pace: hypot(speed.x, speed.y))
            default:
                pull.move(to: nil)
            }
        }

        @objc private func tapped(_ recognizer: UITapGestureRecognizer) {
            let window = recognizer.view?.window
            // The tap itself comes first: a button must not move away under it.
            DispatchQueue.main.async { window?.endEditing(true) }
        }

        func gestureRecognizer(_ recognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            recognizer === pan || !writing.contains(touch)
        }

        func gestureRecognizer(
            _ recognizer: UIGestureRecognizer,
            shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer
        ) -> Bool { true }
    }
}

/// Hiding the system bar also turns off the swipe from the left edge that goes back. This
/// turns it on again.
struct SwipeBack: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> Finder { Finder() }
    func updateUIViewController(_ controller: Finder, context: Context) {}

    final class Finder: UIViewController, UIGestureRecognizerDelegate {
        private weak var stack: UINavigationController?

        override func didMove(toParent parent: UIViewController?) {
            super.didMove(toParent: parent)
            guard let navigation = navigationController else { return }
            stack = navigation
            navigation.interactivePopGestureRecognizer?.delegate = self
            navigation.interactivePopGestureRecognizer?.isEnabled = true
        }

        func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
            (stack?.viewControllers.count ?? 0) > 1 && stack?.transitionCoordinator == nil
        }
    }
}

/// A plain line about something that went wrong, next to where it happened.
struct ProblemText: View {
    let text: String

    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .type(.small)
            .foregroundStyle(HG.bad)
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityLabel("Problem: \(text)")
    }
}
