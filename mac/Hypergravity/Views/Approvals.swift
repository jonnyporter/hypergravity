import SwiftUI

/// The answers to an approval, at the size of the Mac. Approving works a moment after it has
/// appeared, so a click meant for something else is not taken.
struct MacApprovalButtons: View {
    let approval: ApprovalRequest
    var isSending = false
    let onDecide: (ApprovalRequest, ApprovalDecision) -> Void

    @State private var armedID: String?

    private var isArmed: Bool { armedID == approval.id && !isSending }

    var body: some View {
        VStack(spacing: 8) {
            HStack(spacing: 10) {
                Button { onDecide(approval, .reject) } label: { Text("Reject").frame(maxWidth: .infinity) }
                    .buttonStyle(.macPill(isFilled: false, height: 38))
                    .help("Reject (\(AppCommand.reject.keys))")
                Button {
                    if isArmed { onDecide(approval, .approve) }
                } label: { Text("Approve").frame(maxWidth: .infinity) }
                    .buttonStyle(.macPill(height: 38))
                    .help("Approve (\(AppCommand.approve.keys))")
            }
            // The Mac confirms shell commands one at a time outside Auto, so this is offered
            // only for files.
            if approval.toolName != "run_command" {
                Button("Approve all file edits in this session") {
                    if isArmed { onDecide(approval, .approveSession) }
                }
                .buttonStyle(.macQuiet())
            }
        }
        .frame(maxWidth: 420)
        .frame(maxWidth: .infinity)
        .disabled(isSending)
        .armed(approval.id, $armedID)
    }
}

/// A command that waits, above the message box.
struct MacWaitingCard: View {
    let approval: ApprovalRequest
    var isSending = false
    let onLook: () -> Void
    let onApprove: () -> Void

    @State private var armedID: String?

    var body: some View {
        let text = ApprovalText(approval)
        HStack(spacing: 14) {
            StatusMark(kind: .waiting, size: 14)
            sentence(text)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                // Whatever can be approved here is shown whole.
                .lineLimit(text.canApproveFromCard(approval) ? nil : 3)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button("Look at it", action: onLook).buttonStyle(.macPill(isFilled: false))
            if text.canApproveFromCard(approval) {
                Button("Approve") {
                    if armedID == approval.id { onApprove() }
                }
                .buttonStyle(.macPill())
                .disabled(isSending)
                .help("Approve (\(AppCommand.approve.keys))")
            }
        }
        .padding(.leading, 18)
        .padding(.trailing, 14)
        .padding(.vertical, 12)
        .overlay { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.dim, lineWidth: 1) }
        .armed(approval.id, $armedID)
    }

    private func sentence(_ text: ApprovalText) -> Text {
        guard let code = text.wantsCode else { return Text(text.wants) }
        return Text(text.wants + " ") + Text.code(code) + Text(text.wantsRest)
    }
}

private extension View {
    func armed(_ id: String, _ armedID: Binding<String?>) -> some View {
        task(id: id) {
            armedID.wrappedValue = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armedID.wrappedValue = id }
        }
    }
}
