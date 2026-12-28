import SwiftUI

/// Which voice reads aloud, and how fast. A tap chooses one and lets a person hear it.
struct VoicesPage: View {
    let voices: MacVoices

    @Environment(\.dynamicTypeSize) private var typeSize

    static let speeds = [0.8, 1, 1.2, 1.5]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            let downloading = voices.now?.state == .missing || voices.now?.state == .coming
            Text(downloading ? Copy.Voices.untilReady : Copy.Voices.note).type(Sized.note).foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true).padding(.bottom, 18)
            if let now = voices.now {
                let columns = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 18))
                    : AnyLayout(HStackLayout(alignment: .top, spacing: 18))
                if now.state != .unavailable {
                    columns {
                        group(Copy.Voices.women, now.voices.filter(\.isWoman), now)
                        group(Copy.Voices.men, now.voices.filter { !$0.isWoman }, now)
                    }
                }
                row(Copy.Voices.system, id: "", isOn: now.voice.isEmpty || now.state == .unavailable)
                    .disabled(now.state == .unavailable)
                SectionLabel(Copy.Voices.speed).padding(.top, 22).padding(.bottom, 8)
                SegmentRow(
                    label: Copy.Voices.speed,
                    options: Self.speeds,
                    selection: Binding(
                        get: { Self.speeds.min { abs($0 - now.speed) < abs($1 - now.speed) } ?? 1 },
                        set: { voices.choose(speed: $0) }
                    ),
                    minHeight: Sized.rowHeight - 4
                ) { Copy.Voices.times($0.formatted()) }
            } else if voices.problem == nil {
                ProgressView().controlSize(.small).frame(maxWidth: .infinity, minHeight: 160)
            }
        }
        .task {
            // Another device may change it at any time, and a download goes on by itself.
            while !Task.isCancelled {
                await voices.look()
                try? await Task.sleep(for: .seconds(voices.now?.state == .coming ? 1 : 4))
            }
        }
        .onDisappear { voices.stopSample() }
    }

    private func group(_ title: String, _ some: [VoicesNow.Voice], _ now: VoicesNow) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(title).padding(.bottom, 4)
            ForEach(some) { voice in
                row(voice.name, note: voice.isBritish ? Copy.Voices.british : nil, id: voice.id, isOn: voice.id == now.voice)
            }
        }
    }

    private func row(_ title: String, note: String? = nil, id: String, isOn: Bool) -> some View {
        Button { voices.choose(id) } label: {
            HStack(spacing: 12) {
                ChoiceMark(isOn: isOn)
                VStack(alignment: .leading, spacing: 0) {
                    Text(title).type(Sized.text).foregroundStyle(isOn ? HG.ink : HG.muted)
                    if let note { Text(note).type(Sized.note).foregroundStyle(HG.dim) }
                }
                Spacer(minLength: 0)
                if !id.isEmpty, voices.sampling == id {
                    IconView(.speak, size: Sized.iconSmall, color: HG.accentText).transition(.opacity)
                }
            }
            .frame(minHeight: Sized.lineHeight + 4)
            .overlay(alignment: .top) { Rule() }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
        .accessibilityHint(id.isEmpty ? "" : Copy.Voices.hint)
    }
}

/// The foot of the page: gets the voices, shows how far they are, or lets them go again.
struct VoicesFoot: View {
    let voices: MacVoices
    @State private var asks = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let problem = voices.problem {
                WorkProblem(text: problem)
                if voices.now == nil && problem != Copy.Voices.update {
                    Button(Copy.Agents.tryAgain) { Task { await voices.look() } }.plainButton(HG.accentText)
                }
            } else if voices.sampleFailed {
                WorkProblem(text: Copy.Voices.sampleFailed)
            } else if let why = voices.now?.why {
                // That this Mac can't have them is a fact, and nothing went wrong.
                if voices.now?.state == .unavailable {
                    Text(why).type(Sized.note).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
                } else {
                    WorkProblem(text: why)
                }
            }
            Group {
                switch voices.now?.state {
                case .missing: get
                case .coming: coming
                case .ready: remove
                case .unavailable, nil: EmptyView()
                }
            }
            .disabled(voices.isSaving)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var get: some View {
        Button(Copy.Voices.download) { voices.download() }.mainButton()
        Text(Copy.Voices.downloadNote(AppLanguage.bytes(voices.now?.downloadBytes ?? 0, style: .file)))
            .type(Sized.note).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
    }

    private var coming: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 8) {
                Text(voices.now?.line ?? "").type(Sized.note).foregroundStyle(HG.muted).monospacedDigit()
                ModelProgressLine(progress: voices.now?.progress ?? 0)
                    .background(alignment: .bottom) { HG.rule.frame(height: 2) }
            }
            IconButton(.stop, Copy.Speaking.stop) { voices.stopDownload() }
        }
    }

    private var remove: some View {
        Button(Copy.Voices.remove) { asks = true }
            .plainButton()
            .confirmationDialog(Copy.Voices.removeQuestion, isPresented: $asks, titleVisibility: .visible) {
                Button(Copy.Voices.remove, role: .destructive) { voices.remove() }
                Button(Copy.Files.cancel, role: .cancel) {}
            } message: { Text(Copy.Voices.removeNote) }
    }
}
