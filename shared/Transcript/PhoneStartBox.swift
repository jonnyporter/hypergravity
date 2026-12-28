import SwiftUI

/// The phone's start field and controls. Local choices and file pickers come from FirstMessage.
struct PhoneStartBox<Before: View, Choices: View, Attach: View>: View {
    let cloud: CloudStart
    let text: Binding<String>
    let draft: Binding<String>
    let focus: FocusState<Bool>.Binding
    let room: CGFloat
    let voice: VoiceControlsModel
    let source: DictationSource
    var acceptsAudio = false
    var label = Copy.Screen.labelStart
    var filled = true
    var tonight = false
    var canSend = true
    let send: () -> Void
    let queueTonight: () -> Void
    @ViewBuilder let before: Before
    @ViewBuilder let choices: (Bool) -> Choices
    @ViewBuilder let ordinaryAttach: Attach
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            before
            field
            chips.padding(.top, 10)
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
        .padding(.bottom, 12)
        .clipShape(RoundedRectangle(cornerRadius: 18))
        .raisedCard(radius: 18, held: focus.wrappedValue)
    }

    private var field: some View {
        TextField("", text: PastedDraft.field(text), prompt: Text(Copy.FirstStart.prompt).foregroundStyle(HG.dim), axis: .vertical)
            .type(.body)
            .foregroundStyle(HG.ink)
            .tint(HG.accent)
            // Above the keyboard of a low display there has to be room for what stands below it as well.
            .lineLimit(1...(typeSize.isAccessibilitySize || room < 400 ? 3 : 6))
            .fixedSize(horizontal: false, vertical: true)
            .focused(focus)
            .textFieldStyle(.plain)
            .accessibilityLabel(Copy.Screen.labelMessage)
    }

    /// What goes along at the left, who works in the middle, and at the right what sends.
    @ViewBuilder
    private var chips: some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                // Large type takes as many lines as it needs.
                Flow(spacing: 14) {
                    if !cloud.chosen { choices(true) }
                    CloudChip(start: cloud)
                }
                HStack(spacing: 0) {
                    attach
                    Spacer(minLength: 0)
                    buttons
                }
            }
        } else {
            HStack(spacing: 0) {
                attach.padding(.trailing, 3)
                ViewThatFits(in: .horizontal) {
                    names(level: true)
                    // The level gives way first. The sheet behind the name says it too.
                    names(level: false)
                    names(level: false).frame(idealWidth: 100, maxWidth: .infinity, alignment: .leading)
                }
                Spacer(minLength: 0)
                buttons.padding(.leading, -3)
            }
        }
    }

    @ViewBuilder private var attach: some View {
        if cloud.chosen {
            IconButton(.attach, Copy.Cloud.textOnly) { cloud.problem = Copy.Cloud.textOnly }
        } else {
            ordinaryAttach
        }
    }

    private func names(level: Bool) -> some View {
        HStack(spacing: 14) {
            if !cloud.chosen { choices(level) }
            CloudChip(start: cloud)
        }
    }

    private var buttons: some View {
        HStack(spacing: 0) {
            VoiceMicControls(voice: voice, draft: draft, acceptsAudio: acceptsAudio, source: source)
            SendButton(label: cloud.chosen ? Copy.Cloud.action : label,
                       isFilled: cloud.chosen || filled, isForTonight: !cloud.chosen && tonight, action: send)
                .keyboardShortcut(.return, modifiers: .command)
                .contextMenu { if !cloud.chosen { Button(Copy.Night.queueForTonight, sign: .moon) { queueTonight() } } }
                .disabled(!canSend)
        }
        .fixedSize()
    }
}
