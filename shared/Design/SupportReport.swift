import SwiftUI
import UniformTypeIdentifiers

/// Encode known fields again so new server fields cannot enter a saved report by surprise.
struct SupportReport: Codable, Sendable {
    struct Failure: Codable {
        enum Kind: String, Codable { case http, storage, runtime, helper, memory, programs }
        let utc: Int
        let kind: Kind
        let status: Int?
    }

    struct Process: Codable {
        enum Tool: String, Codable { case node, python, python3, ruby, cargo, swift, go, java, other }
        let tool: Tool
        let pid, seconds, memory_bytes: Int
        let cpu: Double
    }

    struct Memory: Codable {
        let utc: Int
        let used_gib, total_gib: Double
    }

    struct Finding: Codable {
        enum Part: String, Codable { case helper, database, git, agents, phone, relay, models, disk, copies, processes }
        enum Result: String, Codable { case fine, unavailable, sign_in, low, left, checking, off, unused }
        let part: Part
        let result: Result
    }

    let checks: [Finding]?
    let helper, python, macos: [Int]
    let utc: Int
    let errors: [Failure]
    let programs: [Process]?
    let memory: [Memory]

    func preview() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return try encoder.encode(self)
    }
}

extension APIClient {
    func diagnosticReport() async throws -> SupportReport {
        try await send(method: "GET", path: "/api/diagnostics", timeout: 60)
    }
}

private struct ReportFile: FileDocument, Identifiable {
    static var readableContentTypes: [UTType] { [.json] }
    let id = UUID()
    let data: Data

    init(data: Data) { self.data = data }
    init(configuration: ReadConfiguration) throws {
        guard let bytes = configuration.file.regularFileContents else { throw CocoaError(.fileReadCorruptFile) }
        data = try JSONDecoder().decode(SupportReport.self, from: bytes).preview()
    }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

struct SupportReportButton: View {
    let client: APIClient
    /// Where it stands at the end of a page and should not catch the eye.
    var isQuiet = false
    @State private var file: ReportFile?
    @State private var loading = false
    @State private var exporting = false
    @State private var failed = false

    private var openButton: some View {
        Button(Copy.List.reportTitle) {
            failed = false
            loading = true
        }
    }

    var body: some View {
        Group {
            if isQuiet {
                openButton.buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            } else {
                openButton.mainButton(isFilled: false, size: .small)
            }
        }
        .disabled(loading)
        .task(id: loading) {
            guard loading else { return }
            defer { loading = false }
            do {
                let report = try await client.diagnosticReport()
                if !Task.isCancelled { file = try ReportFile(data: report.preview()) }
            } catch { failed = !Task.isCancelled }
        }
        .sheet(item: $file) { document in
            VStack(alignment: .leading, spacing: 14) {
                Text(Copy.List.reportNote)
                ScrollView {
                    Text(verbatim: String(decoding: document.data, as: UTF8.self))
                        .font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                if failed { Text(Copy.List.reportProblem) }
                HStack {
                    Button(Copy.Checks.cancel) { file = nil }
                    Spacer()
                    Button(Copy.Files.save) { exporting = true }
                }
            }
            .padding()
            #if os(macOS)
            .frame(width: 540, height: 520)
            #endif
            .fileExporter(isPresented: $exporting, document: document, contentType: .json,
                          defaultFilename: Copy.List.reportFilename) { result in
                switch result {
                case .success: file = nil
                case .failure: failed = true
                }
            }
        }
        if loading { ProgressView() }
        if failed && file == nil { Text(Copy.List.reportProblem) }
    }
}
