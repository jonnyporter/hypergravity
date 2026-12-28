import SwiftUI

/// Compact vector mark identifying the agent provider behind a collaborating agent or swarm worker.
struct ProviderMark: View {
    let providerID: String?
    var size: CGFloat = 14

    static func canonicalID(for raw: String?) -> String {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !value.isEmpty else {
            return ""
        }
        if value.contains("antigravity") || value.contains("gemini") || value == "agy" {
            return "antigravity"
        }
        if value.contains("claude") || value.contains("anthropic") {
            return "claude"
        }
        if value.contains("codex") || value.contains("openai") || value.contains("gpt") {
            return "codex"
        }
        if value == "local" || value.hasPrefix("mlx") || value.hasPrefix("llama") {
            return "local"
        }
        return value
    }

    static func displayName(for raw: String?) -> String {
        switch canonicalID(for: raw) {
        case "antigravity": return "Antigravity"
        case "claude": return "Claude Code"
        case "codex": return "Codex"
        case "local": return Copy.Helpers.local
        case "opencode": return "OpenCode"
        case "kiro", "kiro-cli": return "Kiro"
        case "copilot": return "Copilot"
        case "grok": return "Grok"
        case "pi": return "Pi"
        case "muse": return "Muse"
        case "fx": return "fx"
        case "": return Copy.Helpers.agent
        default: return raw ?? Copy.Helpers.agent
        }
    }

    var body: some View {
        let id = Self.canonicalID(for: providerID)
        switch id {
        case "antigravity":
            AntigravitySparkle()
                .fill(
                    LinearGradient(
                        colors: [
                            Color(red: 0.36, green: 0.56, blue: 1.0),
                            Color(red: 0.62, green: 0.44, blue: 0.98),
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .frame(width: size, height: size)
                .accessibilityLabel(Self.displayName(for: id))
        case "claude":
            ClaudeBurst()
                .stroke(
                    Color(red: 0.85, green: 0.47, blue: 0.34),
                    style: StrokeStyle(lineWidth: max(1.4, size * 0.12), lineCap: .round)
                )
                .frame(width: size, height: size)
                .accessibilityLabel(Self.displayName(for: id))
        case "codex":
            CodexHex()
                .stroke(
                    HG.ink.opacity(0.88),
                    style: StrokeStyle(lineWidth: max(1.3, size * 0.11), lineCap: .round, lineJoin: .round)
                )
                .frame(width: size, height: size)
                .accessibilityLabel(Self.displayName(for: id))
        case "local":
            IconView(.mac, size: size, color: HG.muted)
                .accessibilityLabel(Self.displayName(for: id))
        default:
            IconView(.talk, size: size, color: HG.muted)
                .accessibilityLabel(Self.displayName(for: providerID))
        }
    }
}

/// Four-point sparkle emblem representing Antigravity / Gemini.
private struct AntigravitySparkle: Shape {
    func path(in rect: CGRect) -> Path {
        let w = rect.width
        let h = rect.height
        let cx = rect.midX
        let cy = rect.midY
        let inner = min(w, h) * 0.19
        var path = Path()
        path.move(to: CGPoint(x: cx, y: rect.minY))
        path.addQuadCurve(to: CGPoint(x: rect.maxX, y: cy), control: CGPoint(x: cx + inner, y: cy - inner))
        path.addQuadCurve(to: CGPoint(x: cx, y: rect.maxY), control: CGPoint(x: cx + inner, y: cy + inner))
        path.addQuadCurve(to: CGPoint(x: rect.minX, y: cy), control: CGPoint(x: cx - inner, y: cy + inner))
        path.addQuadCurve(to: CGPoint(x: cx, y: rect.minY), control: CGPoint(x: cx - inner, y: cy - inner))
        path.closeSubpath()
        return path
    }
}

/// Radial starburst emblem representing Claude Code.
private struct ClaudeBurst: Shape {
    func path(in rect: CGRect) -> Path {
        let cx = rect.midX
        let cy = rect.midY
        let radius = min(rect.width, rect.height) * 0.44
        let inner = radius * 0.22
        let spokes = 8
        var path = Path()
        for i in 0..<spokes {
            let angle = (Double(i) / Double(spokes)) * (2.0 * .pi) - (.pi / 2.0)
            let sx = cx + CGFloat(cos(angle)) * inner
            let sy = cy + CGFloat(sin(angle)) * inner
            let ex = cx + CGFloat(cos(angle)) * radius
            let ey = cy + CGFloat(sin(angle)) * radius
            path.move(to: CGPoint(x: sx, y: sy))
            path.addLine(to: CGPoint(x: ex, y: ey))
        }
        return path
    }
}

/// Hexagonal emblem representing Codex.
private struct CodexHex: Shape {
    func path(in rect: CGRect) -> Path {
        let cx = rect.midX
        let cy = rect.midY
        let radius = min(rect.width, rect.height) * 0.43
        var path = Path()
        for i in 0..<6 {
            let angle = (Double(i) / 6.0) * (2.0 * .pi) - (.pi / 2.0)
            let pt = CGPoint(
                x: cx + CGFloat(cos(angle)) * radius,
                y: cy + CGFloat(sin(angle)) * radius
            )
            if i == 0 {
                path.move(to: pt)
            } else {
                path.addLine(to: pt)
            }
        }
        path.closeSubpath()
        path.addEllipse(
            in: CGRect(x: cx - radius * 0.26, y: cy - radius * 0.26, width: radius * 0.52, height: radius * 0.52)
        )
        return path
    }
}
