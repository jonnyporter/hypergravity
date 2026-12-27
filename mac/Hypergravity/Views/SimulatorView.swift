import SwiftUI

/// A frame from one selected device. Only a direct tap can ask for input access.
struct SimulatorView: View {
    @Environment(\.scenePhase) private var scenePhase
    let api: APIClient
    @Bindable var controller: PreviewController
    @State private var devices: [SimulatorInfo] = []
    @State private var selected: String?
    @State private var askingToBoot: SimulatorInfo?
    @State private var screenAccess = CGPreflightScreenCaptureAccess()
    @State private var allowInput = false
    @State private var text = ""
    @State private var filter = ""
    @State private var waiting = false
    @State private var problem: String?
    @State private var lastPoint: CGPoint?
    @State private var restart = 0

    private var device: SimulatorInfo? { devices.first { $0.udid == selected } }
    private var choices: [SimulatorInfo] {
        devices.filter { $0.isFree || $0.inUseBySession == controller.sessionID }
    }

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                if waiting {
                    ProgressView().controlSize(.small)
                } else if choices.isEmpty {
                    Text(Copy.Preview.noSimulator)
                } else if choices.count == 1, let device {
                    Text(device.name).lineLimit(1)
                } else {
                    Menu(device?.name ?? Copy.Preview.simulator) {
                        ForEach(choices.filter { filter.isEmpty || $0.name.localizedCaseInsensitiveContains(filter) }, id: \.udid) { sim in
                            Button("\(sim.name) (\(sim.runtime))") {
                                if sim.state == "Booted" { selected = sim.udid }
                                else { askingToBoot = sim }
                            }
                        }
                    }.disabled(controller.isRecording)
                }
                if choices.count > 6 { TextField(Copy.Preview.find, text: $filter) }
                Button(Copy.Preview.reload) { Task { await refresh() } }.disabled(waiting || controller.isRecording)
            }
            if let problem { ProblemLine(text: problem) { self.problem = nil } }
            if let device {
                if !screenAccess {
                    HStack {
                        Text(Copy.Preview.askScreen)
                        Button(Copy.Actions.open) { screenAccess = CGRequestScreenCaptureAccess() }.disabled(controller.isRecording)
                    }
                }
                if !allowInput {
                    HStack {
                        Text(Copy.Preview.askAccessibility)
                        Button(Copy.Screen.labelEnableTaps) { allowInput = true } // words: draft
                    }
                }
                if let image = controller.simulatorImage {
                    GeometryReader { proxy in
                        Image(nsImage: image).resizable().scaledToFit()
                            .frame(width: proxy.size.width, height: proxy.size.height)
                            .contentShape(Rectangle())
                            .onTapGesture { location in
                                guard let point = SimulatorGeometry.point(location, in: proxy.size, image: image.size) else { return }
                                if controller.isPointing || NSEvent.modifierFlags.contains(.option) {
                                    controller.pinSimulator(point)
                                } else if allowInput {
                                    lastPoint = point
                                    Task { await tap(device, point: point, text: nil) }
                                }
                            }
                    }
                    if allowInput, let lastPoint {
                        TextField(Copy.Screen.labelTypeAtTheLastTap, text: $text) // words: draft
                            .onSubmit {
                                guard !text.isEmpty else { return }
                                let value = text
                                Task { await tap(device, point: lastPoint, text: value) }
                            }
                    }
                } else {
                    Spacer()
                    if problem == nil { ProgressView() }
                    Spacer()
                }
            } else { Spacer() }
        }
        .padding(10)
        .task { await refresh() }
        .onChange(of: selected) {
            lastPoint = nil
            text = ""
        }
        .task(id: "\(selected ?? ""):\(screenAccess):\(restart):\(scenePhase == .active || controller.isRecording)") {
            controller.simulatorImage = nil
            controller.simulatorDeviceID = device?.udid
            guard scenePhase == .active || controller.isRecording, let device else { return }
            await watch(device)
        }
        .confirmationDialog(Copy.Screen.labelBootSimulator, isPresented: Binding( // words: draft
            get: { askingToBoot != nil }, set: { if !$0 { askingToBoot = nil } }
        ), presenting: askingToBoot) { sim in
            Button(sim.name) { Task { await boot(sim) } }
        }
    }

    private func refresh() async {
        waiting = true
        problem = nil
        defer { waiting = false }
        do {
            devices = Array(try await api.fetchSimulators().prefix(200))
            let live = choices.filter { $0.state == "Booted" }
            selected = live.first { $0.udid == (selected ?? controller.previewInfo?.simulatorUDID) }?.udid ?? live.first?.udid
            restart += 1
        } catch { if !Task.isCancelled { problem = error.localizedDescription } }
    }

    private func boot(_ device: SimulatorInfo) async {
        guard !waiting else { return }
        waiting = true
        defer { waiting = false }
        do {
            _ = try await api.bootSimulator(.init(udid: device.udid, confirmSecond: true))
            selected = device.udid
            await refresh()
        } catch { problem = error.localizedDescription }
    }

    private func tap(_ device: SimulatorInfo, point: CGPoint, text: String?) async {
        guard allowInput, selected == device.udid else { return }
        do {
            _ = try await api.tapSimulator(udid: device.udid, .init(x: point.x, y: point.y, text: text))
            if self.text == text { self.text = "" }
        } catch { problem = error.localizedDescription }
    }

    private func watch(_ device: SimulatorInfo) async {
        defer {
            if !Task.isCancelled, selected == device.udid {
                controller.simulatorImage = nil
                lastPoint = nil
            }
        }
        if screenAccess, devices.filter({ $0.state == "Booted" && $0.name == device.name }).count == 1 {
            try? await SimulatorCapture.run(name: device.name, runtime: device.runtime) { image in
                if !Task.isCancelled, selected == device.udid {
                    controller.simulatorImage = NSImage(cgImage: image, size: .zero)
                }
            }
        }
        guard !Task.isCancelled else { return }
        do {
            try await MacSimulatorFrames.watch(api: api, sessionID: controller.sessionID, udid: device.udid) { data in
                if !Task.isCancelled, selected == device.udid { controller.simulatorImage = NSImage(data: data) }
            }
        } catch { if !Task.isCancelled { problem = error.localizedDescription } }
    }
}
