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

    func body(content: Content) -> some View {
        content
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            .background(HG.background.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .navigationBarBackButtonHidden()
            .accessibilityAction(.escape) { dismiss() }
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
