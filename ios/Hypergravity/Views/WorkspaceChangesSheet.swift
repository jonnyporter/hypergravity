import SwiftUI

struct WorkspaceChangesSheet: View {
    let session: SessionSummary
    let apiClient: APIClient

    @Environment(\.dismiss) private var dismiss

    @State private var changes: WorkspaceChangesResponse?
    @State private var isLoading: Bool = false
    @State private var errorMessage: String?
    @State private var expandedPaths: Set<String> = []
    @State private var viewingFileContent: WorkspaceFileContent?
    @State private var isLoadingFile: Bool = false

    var body: some View {
        NavigationStack {
            ZStack {
                CosmicBackgroundView()

                Group {
                    if isLoading && changes == nil {
                        VStack(spacing: 14) {
                            BlackHoleView(mode: .runningTool, size: 64)
                            Text("Inspecting workspace changes...")
                                .font(.subheadline)
                                .foregroundStyle(HGTheme.textSecondary)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else if let errorMessage {
                        VStack(spacing: 12) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 32))
                                .foregroundStyle(HGTheme.danger)
                            Text(errorMessage)
                                .font(.subheadline)
                                .foregroundStyle(HGTheme.danger)
                                .multilineTextAlignment(.center)
                                .padding(.horizontal, 24)
                            Button("Retry") {
                                Task { await loadChanges() }
                            }
                            .buttonStyle(.borderedProminent)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else if let changes {
                        changesContent(changes)
                    } else {
                        EmptyView()
                    }
                }
            }
            .navigationTitle("Workspace Changes")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await loadChanges() }
                    } label: {
                        if isLoading {
                            ProgressView().controlSize(.small)
                        } else {
                            Image(systemName: "arrow.clockwise")
                        }
                    }
                }
            }
            .sheet(item: Binding(
                get: { viewingFileContent.map { FileViewerItem(content: $0) } },
                set: { if $0 == nil { viewingFileContent = nil } }
            )) { item in
                WorkspaceFileSheet(file: item.content)
            }
            .task {
                await loadChanges()
            }
        }
    }

    @ViewBuilder
    private func changesContent(_ data: WorkspaceChangesResponse) -> some View {
        List {
            Section {
                HStack(spacing: 10) {
                    Image(systemName: data.isGitRepo ? "arrow.triangle.branch" : "folder.fill")
                        .foregroundStyle(data.isGitRepo ? HGTheme.cyan : HGTheme.textSecondary)

                    VStack(alignment: .leading, spacing: 2) {
                        Text(data.isGitRepo ? (data.branch ?? "detached HEAD") : "Not a Git repository")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Text(session.workspacePath)
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(HGTheme.textTertiary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }

                    Spacer()

                    if data.isGitRepo {
                        StatusPill(
                            text: "\(data.files.count) \(data.files.count == 1 ? "file" : "files")",
                            tint: data.files.isEmpty ? HGTheme.success : HGTheme.accent
                        )
                    }
                }
                .padding(.vertical, 2)
                .listRowBackground(HGTheme.glassFill)
            }

            if data.isGitRepo && data.files.isEmpty {
                Section {
                    VStack(spacing: 10) {
                        Image(systemName: "checkmark.seal.fill")
                            .font(.system(size: 30))
                            .foregroundStyle(HGTheme.success)
                        Text("Working tree clean")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Text("No modified, staged, or untracked files in this workspace.")
                            .font(.caption)
                            .foregroundStyle(HGTheme.textSecondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 22)
                    .listRowBackground(HGTheme.glassFill)
                }
            } else if !data.files.isEmpty {
                Section {
                    ForEach(data.files) { file in
                        changedFileRow(file)
                            .listRowBackground(HGTheme.glassFill)
                            .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
                    }
                } header: {
                    Text("Changed Files")
                }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
    }

    private func changedFileRow(_ file: ChangedFileItem) -> some View {
        let isExpanded = expandedPaths.contains(file.path)
        let badgeColor = statusColor(for: file.status)

        return VStack(alignment: .leading, spacing: 10) {
            Button {
                withAnimation(.easeInOut(duration: 0.16)) {
                    if isExpanded {
                        expandedPaths.remove(file.path)
                    } else {
                        expandedPaths.insert(file.path)
                    }
                }
            } label: {
                HStack(spacing: 10) {
                    Text(file.status)
                        .font(.system(size: 11, weight: .bold, design: .monospaced))
                        .foregroundStyle(badgeColor)
                        .frame(width: 26, height: 24)
                        .background(badgeColor.opacity(0.15))
                        .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .stroke(badgeColor.opacity(0.35), lineWidth: 1)
                        )

                    VStack(alignment: .leading, spacing: 2) {
                        Text(file.fileName)
                            .font(.system(size: 13.5, weight: .semibold, design: .monospaced))
                            .foregroundStyle(HGTheme.textPrimary)
                            .lineLimit(1)
                        if !file.parentDir.isEmpty {
                            Text(file.parentDir)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(HGTheme.textTertiary)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                    }

                    Spacer()

                    if file.status != "D" {
                        Button {
                            Task { await openFullFile(path: file.path) }
                        } label: {
                            Image(systemName: "doc.text")
                                .font(.system(size: 13))
                                .foregroundStyle(HGTheme.textSecondary)
                                .padding(6)
                                .background(HGTheme.surfaceElevated)
                                .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        .disabled(isLoadingFile)
                    }

                    Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(HGTheme.textTertiary)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isExpanded {
                if !file.diff.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    UnifiedDiffView(diff: file.diff, maxHeight: 320)
                } else {
                    Text("No diff preview available (binary or empty file).")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textTertiary)
                        .padding(.vertical, 4)
                }
            }
        }
    }

    private func statusColor(for status: String) -> Color {
        let s = status.trimmingCharacters(in: .whitespaces)
        if s.contains("D") { return HGTheme.danger }
        if s.contains("A") || s == "??" { return HGTheme.success }
        if s.contains("R") { return HGTheme.cyan }
        return HGTheme.warning
    }

    private func loadChanges() async {
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            let result = try await apiClient.fetchSessionChanges(sessionID: session.id)
            changes = result
            if expandedPaths.isEmpty, let first = result.files.first {
                expandedPaths.insert(first.path)
            }
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func openFullFile(path: String) async {
        isLoadingFile = true
        defer { isLoadingFile = false }
        do {
            viewingFileContent = try await apiClient.fetchSessionFile(sessionID: session.id, relativePath: path)
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

private struct FileViewerItem: Identifiable {
    let id = UUID()
    let content: WorkspaceFileContent
}

private struct WorkspaceFileSheet: View {
    let file: WorkspaceFileContent
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView([.horizontal, .vertical]) {
                Text(file.content)
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(HGTheme.textPrimary)
                    .textSelection(.enabled)
                    .padding(14)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(HGTheme.codeBackground.ignoresSafeArea())
            .navigationTitle((file.path as NSString).lastPathComponent)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Text("\(file.lineCount) lines")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }
        }
    }
}
