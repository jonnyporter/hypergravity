import SwiftUI
import UIKit

// MARK: - Mac Memory

struct MacMemoryBarView: View {
    let status: ServerStatus
    var compact: Bool = false

    private var tint: Color {
        let ratio = status.memoryUsageRatio
        if ratio >= 0.88 { return HGTheme.danger }
        if ratio >= 0.72 { return HGTheme.amberGold }
        return HGTheme.cyan
    }

    private static func gigabytes(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(value >= 100 ? 0 : 1)))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 7 : 9) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text("\(Self.gigabytes(status.memoryAvailableGB)) GB free")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                Spacer(minLength: 4)
                if status.swapUsedGB > 0.05 {
                    Text("\(Self.gigabytes(status.swapUsedGB)) GB swap")
                        .foregroundStyle(status.swapUsedGB > 4 ? HGTheme.amberGold : HGTheme.textTertiary)
                }
                Text("\(Self.gigabytes(status.memoryUsedGB)) of \(Self.gigabytes(status.memoryTotalGB)) GB")
                    .foregroundStyle(HGTheme.textSecondary)
            }
            .font(.caption)
            .monospacedDigit()
            .lineLimit(1)
            .minimumScaleFactor(0.8)

            Capsule()
                .fill(.white.opacity(0.08))
                .overlay {
                    GeometryReader { proxy in
                        Capsule()
                            .fill(tint)
                            .frame(width: max(proxy.size.height, proxy.size.width * status.memoryUsageRatio))
                    }
                }
                .frame(height: compact ? 4 : 6)
                .animation(.easeInOut(duration: 0.5), value: status.memoryUsageRatio)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Mac memory")
        .accessibilityValue(
            "\(Self.gigabytes(status.memoryUsedGB)) of \(Self.gigabytes(status.memoryTotalGB)) gigabytes used"
        )
    }
}

// MARK: - Pill

struct StatusPill: View {
    let text: String
    var systemImage: String? = nil
    var tint: Color = HGTheme.accent

    var body: some View {
        HStack(spacing: 4) {
            if let systemImage {
                Image(systemName: systemImage)
            }
            Text(text)
                .lineLimit(1)
        }
        .font(.caption2.weight(.semibold))
        .foregroundStyle(tint)
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .background(tint.opacity(0.13), in: Capsule())
    }
}
