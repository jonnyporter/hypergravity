import SwiftUI

/// Viewless layout and link model for one pointed Preview item.
struct PinLineModel: Equatable, Sendable {
    let id: String
    /// Text shown before the clickable source reference.
    let leadText: String
    /// Short file and line reference such as `Checkout.tsx:41`, when safe to open.
    let sourceLabel: String?
    /// Destination passed to `FileDoor` when the source reference is activated.
    let spot: FileSpot?
    /// Full untruncated text used for hover help and VoiceOver.
    let fullLabel: String
    /// Display text capped at `limit` characters while keeping the source reference visible.
    let compactLabel: String
    /// Safe inline `data:image/` crop thumbnail, when present.
    let imageDataURL: String?
    /// True when the pin lacked an explicit label and fell back to role, text, and size.
    let isFallback: Bool

    var separator: String {
        leadText.isEmpty || sourceLabel == nil ? "" : ", "
    }

    init(_ pin: PreviewPin, limit: Int = PreviewPin.maxLabelLength) {
        id = pin.id
        isFallback = pin.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        imageDataURL = Self.safeImageDataURL(pin.imageDataURL)

        let resolvedSpot = Self.safeSourceSpot(file: pin.sourceFile, line: pin.sourceLine)
        let resolvedLabel = resolvedSpot != nil ? pin.sourceSpot : nil
        spot = resolvedLabel != nil ? resolvedSpot : nil
        sourceLabel = resolvedLabel

        let display = pin.displayLabel
        guard let resolvedLabel else {
            leadText = Self.truncate(display, limit: limit)
            fullLabel = display
            compactLabel = leadText
            return
        }

        let suffix = ", \(resolvedLabel)"
        if display == resolvedLabel {
            leadText = ""
            fullLabel = resolvedLabel
            compactLabel = resolvedLabel
            return
        }

        let baseLead: String
        let composedFull: String
        if display.hasSuffix(suffix) {
            baseLead = String(display.dropLast(suffix.count))
            composedFull = display
        } else {
            baseLead = display
            composedFull = "\(display)\(suffix)"
        }
        fullLabel = composedFull

        // Keep the source target intact even when a long filename alone fills the limit.
        guard limit > suffix.count + 2 else {
            let shortLead = Self.truncate(baseLead, limit: 20)
            leadText = shortLead
            compactLabel = pin.truncatedLabel(limit: limit)
            return
        }

        let leadBudget = limit - suffix.count
        let trimmedLead = Self.truncate(baseLead, limit: leadBudget)
        leadText = trimmedLead
        compactLabel = trimmedLead.isEmpty ? resolvedLabel : "\(trimmedLead)\(suffix)"
    }

    func attributed(linked: Bool) -> AttributedString {
        var result = AttributedString()
        if !leadText.isEmpty {
            var lead = AttributedString(leadText)
            lead.foregroundColor = HG.muted
            result.append(lead)
        }
        if !separator.isEmpty {
            var sep = AttributedString(separator)
            sep.foregroundColor = HG.muted
            result.append(sep)
        }
        if let sourceLabel {
            var source = AttributedString(sourceLabel)
            if linked, let url = spot?.url {
                source.link = url
                source.foregroundColor = HG.accentText
                source.underlineStyle = Text.LineStyle(color: HG.dim)
            } else {
                source.foregroundColor = HG.ink
            }
            result.append(source)
        }
        return result
    }

    private static func safeSourceSpot(file: String?, line: Int?) -> FileSpot? {
        guard let file = file?.trimmingCharacters(in: .whitespacesAndNewlines),
              !file.isEmpty,
              !file.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }
        return FileSpot(path: file, line: line)
    }

    private static func safeImageDataURL(_ raw: String?) -> String? {
        guard let raw, ProofMedia.isImageDataURL(raw) else {
            return nil
        }
        return raw
    }

    private static func truncate(_ text: String, limit: Int) -> String {
        guard limit > 0 else { return "" }
        guard text.count > limit else { return text }
        guard limit > 1 else { return "…" }
        return "\(text.prefix(limit - 1))…"
    }
}

/// Enforces the per-message pin display cap outside the view with stable row identities.
struct PinGroupModel: Equatable, Sendable {
    struct Item: Equatable, Identifiable, Sendable {
        /// Matches `pin.id`, disambiguated only when duplicate IDs arrive.
        let id: String
        let pin: PreviewPin
        let model: PinLineModel
    }

    let items: [Item]
    let hiddenCount: Int

    var visible: [PinLineModel] { items.map(\.model) }
    var isEmpty: Bool { items.isEmpty }

    init(pins: [PreviewPin], cap: Int = PreviewPin.maxPerMessage) {
        let safeCap = max(0, cap)
        var usedIDs: Set<String> = []
        items = pins.prefix(safeCap).map { pin in
            var rowID = pin.id
            var suffix = 1
            while !usedIDs.insert(rowID).inserted {
                rowID = "\(pin.id)#\(suffix)"
                suffix += 1
            }
            return Item(id: rowID, pin: pin, model: PinLineModel(pin))
        }
        hiddenCount = max(0, pins.count - safeCap)
    }
}

/// One quiet monospace line for a pointed Preview element, with optional thumbnail and remove control.
struct PinLine: View {
    let model: PinLineModel
    var alignment: TextAlignment = .leading
    var onRemove: (() -> Void)? = nil

    @Environment(FileDoor.self) private var door: FileDoor?
    @Environment(\.dynamicTypeSize) private var typeSize

    init(pin: PreviewPin, alignment: TextAlignment = .leading, onRemove: (() -> Void)? = nil) {
        self.model = PinLineModel(pin)
        self.alignment = alignment
        self.onRemove = onRemove
    }

    init(model: PinLineModel, alignment: TextAlignment = .leading, onRemove: (() -> Void)? = nil) {
        self.model = model
        self.alignment = alignment
        self.onRemove = onRemove
    }

    var body: some View {
        let isLinked = door != nil && model.spot != nil
        HStack(alignment: .center, spacing: 8) {
            if let imageDataURL = model.imageDataURL {
                AttachedPicture(dataURL: imageDataURL, width: 32, height: 24)
            }
            pinText(model, isLinked: isLinked)
            if onRemove != nil, alignment == .leading {
                Spacer(minLength: 0)
            }
            if let onRemove {
                removeButton(onRemove)
            }
        }
        .frame(maxWidth: .infinity, alignment: frameAlignment)
    }

    private func pinText(_ model: PinLineModel, isLinked: Bool) -> some View {
        let base = Text(model.attributed(linked: isLinked))
            .type(.monoSmall)
            .foregroundStyle(HG.muted)
            .tint(HG.accentText)
            .lineLimit(typeSize.isAccessibilitySize ? 3 : 2)
            .truncationMode(.middle)
            .multilineTextAlignment(alignment)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityLabel(model.fullLabel)
        #if os(macOS)
        let withHelp = base.help(model.fullLabel)
        #else
        let withHelp = base
        #endif
        return Group {
            if let spot = model.spot, let door {
                let name = (spot.path as NSString).lastPathComponent
                withHelp.accessibilityAction(named: Copy.Files.open(name)) {
                    door.open(spot, FileDoor.isAlone)
                }
            } else {
                withHelp
            }
        }
    }

    private func removeButton(_ action: @escaping () -> Void) -> some View {
        #if os(macOS)
        let side: CGFloat = 28
        #else
        let side: CGFloat = 44
        #endif
        return Button(action: action) {
            Path { path in
                path.move(to: .zero)
                path.addLine(to: CGPoint(x: 8, y: 8))
                path.move(to: CGPoint(x: 8, y: 0))
                path.addLine(to: CGPoint(x: 0, y: 8))
            }
            .stroke(style: StrokeStyle(lineWidth: 1.4))
            .foregroundStyle(HG.muted)
            .frame(width: 8, height: 8)
            .frame(width: side, height: side)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityLabel(Copy.Preview.removePin)
    }

    private var frameAlignment: Alignment {
        switch alignment {
        case .leading: return .leading
        case .center: return .center
        case .trailing: return .trailing
        }
    }
}

/// Renders up to 8 `PinLine` rows in either the transcript or the message box.
struct PinLines: View {
    let pins: [PreviewPin]
    var alignment: TextAlignment = .leading
    var showsRules = false
    var onRemove: ((PreviewPin) -> Void)? = nil

    var body: some View {
        let group = PinGroupModel(pins: pins)
        if !group.isEmpty {
            VStack(alignment: stackAlignment, spacing: showsRules ? 0 : 3) {
                ForEach(Array(group.items.enumerated()), id: \.element.id) { index, item in
                    PinLine(
                        model: item.model,
                        alignment: alignment,
                        onRemove: onRemove.map { handler in { handler(item.pin) } }
                    )
                    .padding(.vertical, showsRules ? 4 : 0)
                    .overlay(alignment: .top) {
                        if showsRules && index > 0 { Rule() }
                    }
                }
            }
        }
    }

    private var stackAlignment: HorizontalAlignment {
        switch alignment {
        case .leading: return .leading
        case .center: return .center
        case .trailing: return .trailing
        }
    }
}
