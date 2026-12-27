import AppKit
import ApplicationServices
import ScreenCaptureKit
import VideoToolbox

enum SimulatorGeometry {
    static func point(_ point: CGPoint, in bounds: CGSize, image: CGSize) -> CGPoint? {
        guard image.width > 0, image.height > 0, bounds.width > 0, bounds.height > 0 else { return nil }
        let scale = min(bounds.width / image.width, bounds.height / image.height)
        let x = (point.x - bounds.width / 2) / (image.width * scale) + 0.5
        let y = (point.y - bounds.height / 2) / (image.height * scale) + 0.5
        guard (0...1).contains(x), (0...1).contains(y) else { return nil }
        return CGPoint(x: x, y: y)
    }

    static func marker(_ point: CGPoint, in bounds: CGSize, image: CGSize) -> CGPoint? {
        guard image.width > 0, image.height > 0, bounds.width > 0, bounds.height > 0 else { return nil }
        let scale = min(bounds.width / image.width, bounds.height / image.height)
        return CGPoint(x: bounds.width / 2 + (point.x - 0.5) * image.width * scale,
                       y: bounds.height / 2 + (point.y - 0.5) * image.height * scale)
    }

    static func matches(_ title: String?, name: String, runtime: String) -> Bool {
        guard let title, !name.isEmpty else { return false }
        if title == name { return true }
        guard !runtime.isEmpty, title.hasPrefix(name + " ") else { return false }
        let suffix = title.dropFirst(name.count + 1)
        return suffix == "(\(runtime))" ||
            (suffix.first?.isPunctuation == true && suffix.dropFirst() == " \(runtime)")
    }
}

/// One window only. Without verified display bounds use the helper's device screenshots.
final class SimulatorCapture: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let frames: AsyncStream<CGImage>.Continuation

    private init(_ frames: AsyncStream<CGImage>.Continuation) { self.frames = frames }

    private static func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
        return value
    }

    private static func frame(_ element: AXUIElement) -> CGRect? {
        var p = CGPoint.zero, size = CGSize.zero
        guard let origin = attribute(element, kAXPositionAttribute), CFGetTypeID(origin) == AXValueGetTypeID(),
              let dimensions = attribute(element, kAXSizeAttribute), CFGetTypeID(dimensions) == AXValueGetTypeID(),
              AXValueGetValue(origin as! AXValue, .cgPoint, &p),
              AXValueGetValue(dimensions as! AXValue, .cgSize, &size),
              size.width > 0, size.height > 0 else { return nil }
        return CGRect(origin: p, size: size)
    }

    private static func display(in window: SCWindow) -> CGRect? {
        guard let owner = window.owningApplication, AXIsProcessTrusted() else { return nil }
        let app = AXUIElementCreateApplication(owner.processID)
        let windows = attribute(app, kAXWindowsAttribute) as? [AXUIElement] ?? []
        let matches = windows.filter { attribute($0, kAXTitleAttribute) as? String == window.title && frame($0) == window.frame }
        guard matches.count == 1, let target = matches.first else { return nil }
        func largestGroup(_ parent: AXUIElement) -> (AXUIElement, CGRect)? {
            let children = attribute(parent, kAXChildrenAttribute) as? [AXUIElement] ?? []
            return children.compactMap { child -> (AXUIElement, CGRect)? in
                guard attribute(child, kAXRoleAttribute) as? String == kAXGroupRole,
                      let r = frame(child), r.height > window.frame.height * 0.4, window.frame.contains(r)
                else { return nil }
                return (child, r)
            }.max { $0.1.width * $0.1.height < $1.1.width * $1.1.height }
        }
        guard let outer = largestGroup(target) else { return nil }
        let area = largestGroup(outer.0)?.1 ?? outer.1
        return area.offsetBy(dx: -window.frame.minX, dy: -window.frame.minY)
    }

    static func run(name: String, runtime: String, show: @MainActor (CGImage) -> Void) async throws {
        guard CGPreflightScreenCaptureAccess() else { return }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        let matches = content.windows.filter {
            $0.owningApplication?.bundleIdentifier == "com.apple.iphonesimulator" &&
            $0.windowLayer == 0 && SimulatorGeometry.matches($0.title, name: name, runtime: runtime)
        }
        guard matches.count == 1, let window = matches.first, let rect = display(in: window) else { return }
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let config = SCStreamConfiguration()
        config.showsCursor = false
        config.queueDepth = 3
        config.ignoreShadowsSingleWindow = true
        config.sourceRect = rect
        let scale = min(CGFloat(filter.pointPixelScale), 1600 / max(rect.width, rect.height))
        config.width = max(2, Int(rect.width * scale))
        config.height = max(2, Int(rect.height * scale))
        config.minimumFrameInterval = CMTime(value: 1, timescale: 20)
        config.pixelFormat = kCVPixelFormatType_32BGRA
        let (images, sink) = AsyncStream<CGImage>.makeStream(bufferingPolicy: .bufferingNewest(1))
        let output = SimulatorCapture(sink)
        let stream = SCStream(filter: filter, configuration: config, delegate: output)
        try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: DispatchQueue(label: "Simulator video"))
        try Task.checkCancellation()
        try await stream.startCapture()
        let firstFrame = Task {
            do { try await Task.sleep(for: .seconds(3)) } catch { return }
            sink.finish()
        }
        for await image in images {
            firstFrame.cancel()
            if Task.isCancelled { break }
            await show(image)
        }
        firstFrame.cancel()
        try? await stream.stopCapture()
        try? stream.removeStreamOutput(output, type: .screen)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) { frames.finish() }

    func stream(_ stream: SCStream, didOutputSampleBuffer buffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, buffer.isValid, let pixels = buffer.imageBuffer else { return }
        var image: CGImage?
        if VTCreateCGImageFromCVPixelBuffer(pixels, options: nil, imageOut: &image) == noErr, let image {
            frames.yield(image)
        }
    }
}
