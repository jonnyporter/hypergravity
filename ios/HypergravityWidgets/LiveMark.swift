import SwiftUI

/// Pure-SwiftUI state mark for Live Activities and the Dynamic Island.
///
/// WidgetKit cannot archive `UIViewRepresentable`, so this avoids `Turning.swift`.
struct LiveMark: View {
    let phase: LiveState.Phase
    var isStale = false
    var size: CGFloat = 14
    let palette: Palette

    var body: some View {
        let lineWidth = max(1.5, size / 7.8)
        Group {
            if isStale {
                ZStack {
                    Circle()
                        .trim(from: 0.07, to: 0.43)
                        .stroke(palette.bad.color, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                    Circle()
                        .trim(from: 0.57, to: 0.93)
                        .stroke(palette.bad.color, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                }
                .rotationEffect(.degrees(90))
                .padding(lineWidth / 2)
            } else {
                switch phase {
                case .needsYou:
                    Circle()
                        .fill(palette.accent.color)
                case .working:
                    ZStack {
                        Circle()
                            .strokeBorder(palette.dim.color.opacity(0.45), lineWidth: lineWidth)
                        Circle()
                            .trim(from: 0, to: 0.25)
                            .stroke(palette.ink.color, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                            .rotationEffect(.degrees(-90))
                            .padding(lineWidth / 2)
                    }
                case .ready:
                    Circle()
                        .strokeBorder(palette.accent.color, lineWidth: lineWidth)
                case .idle:
                    Circle()
                        .strokeBorder(palette.dim.color, lineWidth: max(1.25, lineWidth * 0.85))
                }
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}
