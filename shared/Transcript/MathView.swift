import Foundation
import SwiftUI

/// Renders one LaTeX expression. Piece d6-5 registers a SwiftMath-backed view in
/// `MathRendererRegistry.make`; until then `PlainMathView` shows raw LaTeX source.
protocol MathRenderer: View {
    var latex: String { get }
    var isDisplay: Bool { get }
}

/// Global factory hook so app targets can opt into native formula rendering without
/// adding a SwiftMath dependency to `shared/` or `tests/Package.swift`.
enum MathRendererRegistry {
    typealias Factory = (_ latex: String, _ isDisplay: Bool) -> AnyView

    private static let lock = NSLock()
    private static var customFactory: Factory?

    static var make: Factory {
        get {
            lock.lock()
            defer { lock.unlock() }
            return customFactory ?? defaultMake
        }
        set {
            lock.lock()
            defer { lock.unlock() }
            customFactory = newValue
        }
    }

    static var isCustom: Bool {
        lock.lock()
        defer { lock.unlock() }
        return customFactory != nil
    }

    static func defaultMake(latex: String, isDisplay: Bool) -> AnyView {
        AnyView(PlainMathView(latex: latex, isDisplay: isDisplay))
    }

    static func reset() {
        lock.lock()
        defer { lock.unlock() }
        customFactory = nil
    }
}

/// Raw-LaTeX stand-in used when no native renderer is registered or rendering fails.
struct PlainMathView: MathRenderer {
    let latex: String
    let isDisplay: Bool
    var showsFallbackNotice = false

    var body: some View {
        if isDisplay {
            VStack(alignment: .leading, spacing: 6) {
                ScrollView(.horizontal) {
                    Text(verbatim: latex)
                        .type(.mono)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: true, vertical: false)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                }
                .scrollIndicators(.hidden)
                .frame(maxWidth: .infinity, alignment: .leading)
                if showsFallbackNotice {
                    Text(Copy.Docs.mathRenderFallback)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
            }
        } else {
            Text(verbatim: latex)
                .type(.monoInline)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 4)
                .padding(.vertical, 1)
                .background { RoundedRectangle(cornerRadius: 4).fill(Color.white.opacity(0.06)) }
        }
    }
}

/// Thin wrapper that delegates drawing to `MathRendererRegistry.make`, attaches raw
/// LaTeX VoiceOver labels, and copies raw source on tap or context menu.
struct MathView: View {
    let latex: String
    var isDisplay = false

    @State private var copyCount = 0

    var body: some View {
        let trimmed = latex.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            MathRendererRegistry.make(trimmed, isDisplay)
                .contentShape(Rectangle())
                .onTapGesture { copy(trimmed) }
                .contextMenu {
                    Button(Copy.Docs.copyLaTeX, sign: .copy) { copy(trimmed) }
                }
                .sensoryFeedback(.success, trigger: copyCount)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(trimmed)
                .accessibilityHint(Copy.Docs.copyLaTeX)
        }
    }

    private func copy(_ source: String) {
        Clipboard.copy(source)
        copyCount += 1
    }
}
