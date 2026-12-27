import AppKit
import Metal
import SwiftUI
import XCTest

extension PictureBookTests {
    func testOpeningPages() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_OPENING_PICTURES"] else { return }
        try Self.registerFonts()
        let disk = try OpeningDisk()
        BlackHoleView.bookPicture = { _, size in
            do { return try disk.picture(Int(size)) }
            catch { XCTFail(String(describing: error)); return Image(systemName: "xmark") }
        }
        defer { BlackHoleView.bookPicture = nil }
        let defaults = try TestDefaults.make(in: self)
        let items = try ["Check delivery dates", "Track returned parcels", "Forecast accuracy", "Compare hourly readings"]
            .enumerated().map { index, title in
                let base = #"{"id":"\#(index)","title":"\#(title)","workspace_path":"/example/Harbor","model_id":"local","created_at":"2026-12-25T12:00:00Z","updated_at":"2026-12-25T19:00:00Z","message_count":12,"agent_mode":"agent","sandbox_policy":"workspace","auto_approve":false,"reasoning_effort":"medium","context_length":32768,"plan_steps":[]}"#
                return try JSONDecoder().decode(SessionSummary.self, from: Data(base.utf8))
            }
        let list = LaunchList(serverID: "example", groups: SessionGroups(items))
        let running = HelperSupervisor.State.running(.init(port: 9100, serverID: "example", version: "1", owner: .app))
        let samples: [(String, HelperSupervisor.State, HelperSupervisor.Step)] = [
            ("settings", .starting, .settings), ("checking", .starting, .checking),
            ("launching", .starting, .launching), ("waiting", .starting, .waiting),
            ("saved", .starting, .waiting), ("session", .starting, .waiting),
            ("work", running, .waiting), ("models", running, .waiting),
            ("retry", .restarting(count: 1), .waiting), ("stopped", .restarting(count: 3), .waiting),
            ("port", .portTaken(port: 9100, free: 9101), .checking),
            ("damaged", .damagedSettings, .settings), ("failed", .failed(Copy.Transport.missingHelper), .launching),
            ("slow", .starting, .waiting), ("history", running, .waiting), ("live", running, .waiting),
            ("session-slow", running, .waiting), ("session-connect", running, .waiting),
            ("session-failed", .failed(Copy.Transport.missingHelper), .launching)
        ]
        for (name, state, step) in samples {
            let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper:
                LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})))
            app.supervisor.showForTesting(state, step: step)
            let window = WindowModel()
            if name == "saved" || name == "session" { app.showLaunchListForTesting(list) }
            if name == "session" || name == "session-failed" {
                app.showLaunchListForTesting(list)
                window.show("0")
            }
            let conversation = ["history", "session-slow", "session-connect"].contains(name)
            if name == "models" || name == "live" { app.take(items, PendingWork()) }
            if name == "live" || conversation {
                app.setOverviewForTesting(models: [], agents: [AgentInfo(id: "codex", name: "Codex")])
            }
            if conversation {
                app.setClientForTesting(APIClient(config: ConnectionConfig(macName: "Studio", lanURL: "http://127.0.0.1:1", token: "test")))
                app.take(items, PendingWork())
                window.show("0")
            }
            let line = name == "slow" ? OpeningStep.waiting.text(slow: true)
                : name == "history" || name == "session-slow" ? OpeningStep.history.text(slow: name == "session-slow") : nil
            for width in [1000, 1440] {
                for light in [false, true] {
                    try autoreleasepool {
                        let content = MainWindow(window: window).environment(app)
                            .environment(\.openingExample, line)
                            .defaultAppStorage(defaults).environment(\.colorScheme, light ? .light : .dark)
                            .frame(width: CGFloat(width), height: 800).background(HG.background)
                        let host = NSHostingView(rootView: content)
                        host.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
                        host.frame = NSRect(x: 0, y: 0, width: width, height: 800)
                        host.layoutSubtreeIfNeeded()
                        let image = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width,
                            pixelsHigh: 800, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                            isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
                        host.cacheDisplay(in: host.bounds, to: image)
                        let png = try XCTUnwrap(image.representation(using: .png, properties: [:]))
                        let label = "\(name)-\(width)-\(light ? "light" : "dark").png"
                        try png.write(to: URL(fileURLWithPath: path).appending(path: label))
                    }
                }
            }
        }
    }
}

@MainActor private final class OpeningDisk {
    let device: MTLDevice
    let pipeline: MTLComputePipelineState
    var pictures: [Int: Image] = [:]

    init() throws {
        let gpu = try XCTUnwrap(MTLCreateSystemDefaultDevice())
        device = gpu
        let light = try String(contentsOfFile: "shared/Shaders/Light.h", encoding: .utf8)
        let shader = try String(contentsOfFile: "shared/Shaders/BlackHoleShader.metal", encoding: .utf8)
            .replacingOccurrences(of: "#include <SwiftUI/SwiftUI_Metal.h>", with: "")
            .replacingOccurrences(of: "#include \"Light.h\"", with: light)
            .replacingOccurrences(of: "[[ stitchable ]]", with: "inline")
        let library = try gpu.makeLibrary(source: shader + """

        kernel void opening(texture2d<half, access::write> out [[texture(0)]],
                            constant float4 *p [[buffer(0)]], device const void *gas [[buffer(1)]],
                            uint2 xy [[thread_position_in_grid]]) {
            float4 bounds = float4(0, 0, out.get_width(), out.get_height());
            out.write(hypergravityBlackHole(float2(xy) + 0.5, half4(0), bounds,
                      p[0], p[1], p[2], p[3], 0, 0, 0, gas, 0), xy);
        }
        """, options: nil)
        pipeline = try gpu.makeComputePipelineState(function: XCTUnwrap(library.makeFunction(name: "opening")))
    }

    func picture(_ size: Int) throws -> Image {
        if let picture = pictures[size] { return picture }
        let descriptor = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba8Unorm, width: size,
                                                                    height: size, mipmapped: false)
        descriptor.usage = .shaderWrite
        descriptor.storageMode = .shared
        let texture = try XCTUnwrap(device.makeTexture(descriptor: descriptor))
        let command = try XCTUnwrap(device.makeCommandQueue()?.makeCommandBuffer())
        let encoder = try XCTUnwrap(command.makeComputeCommandEncoder())
        encoder.setComputePipelineState(pipeline)
        encoder.setTexture(texture, index: 0)
        BlackHoleView.openingFrame(size: CGFloat(size)).withUnsafeBytes {
            encoder.setBytes($0.baseAddress!, length: $0.count, index: 0)
        }
        let table = DiskGas.table.withUnsafeBytes { device.makeBuffer(bytes: $0.baseAddress!, length: $0.count) }
        encoder.setBuffer(try XCTUnwrap(table), offset: 0, index: 1)
        encoder.dispatchThreads(MTLSize(width: size, height: size, depth: 1),
                                threadsPerThreadgroup: MTLSize(width: 8, height: 8, depth: 1))
        encoder.endEncoding()
        command.commit()
        command.waitUntilCompleted()
        if let error = command.error { throw error }
        let context = try XCTUnwrap(CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
            bytesPerRow: size * 4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        texture.getBytes(try XCTUnwrap(context.data), bytesPerRow: size * 4, from: MTLRegionMake2D(0, 0, size, size), mipmapLevel: 0)
        let picture = Image(decorative: try XCTUnwrap(context.makeImage()), scale: 1)
        pictures[size] = picture
        return picture
    }
}
