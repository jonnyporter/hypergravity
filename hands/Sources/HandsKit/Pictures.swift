import AppKit
import ScreenCaptureKit

/// Takes pictures of single windows, also when others lie over them. Never of the whole screen.
protocol Pictures: Sendable {
    /// `part` is a place in the window, `most` the longest side of the picture.
    func take(_ window: CGWindowID, part: CGRect?, most: Int) throws -> CGImage
}

/// Carries what a call brings back from another thread.
private final class Box<Result>: @unchecked Sendable {
    var result: Result?
    var error: (any Error)?
}

struct RealPictures: Pictures {
    static var isAllowed: Bool { CGPreflightScreenCaptureAccess() }

    func take(_ window: CGWindowID, part: CGRect?, most: Int) throws -> CGImage {
        // Asked for without the permission, macOS would show the person a question.
        guard Self.isAllowed else { throw Trouble(.noPermission, "macOS does not allow pictures of windows yet.") }
        let content: SCShareableContent = try wait { done in
            SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: false) { done($0, $1) }
        }
        guard let known = content.windows.first(where: { $0.windowID == window }) else { throw Trouble(.noWindow, "This window has no picture.") }
        let filter = SCContentFilter(desktopIndependentWindow: known), settings = SCStreamConfiguration()
        let area = part ?? CGRect(origin: .zero, size: known.frame.size)
        let scale = min(CGFloat(filter.pointPixelScale), CGFloat(most) / max(area.width, area.height, 1))
        if let part { settings.sourceRect = part }
        settings.width = max(1, Int(area.width * scale))
        settings.height = max(1, Int(area.height * scale))
        settings.showsCursor = false
        settings.ignoreShadowsSingleWindow = true
        return try wait { done in SCScreenshotManager.captureImage(contentFilter: filter, configuration: settings) { done($0, $1) } }
    }

    /// These calls sometimes never come back.
    private func wait<Result>(_ start: (@escaping @Sendable (Result?, (any Error)?) -> Void) -> Void) throws -> Result {
        let box = Box<Result>(), done = DispatchSemaphore(value: 0)
        start { result, error in
            box.result = result
            box.error = error
            done.signal()
        }
        guard done.wait(timeout: .now() + 4) == .success else { throw Trouble(.busy, "macOS gave no picture in time.") }
        guard let result = box.result else { throw Trouble(.notPossible, box.error?.localizedDescription ?? "macOS gave no picture.") }
        return result
    }
}

extension Desk {
    /// A picture of a window or of one thing in it. Passwords are black, and so are pages that don't say what is in them.
    func picture(_ question: Question) throws -> PictureAnswer {
        var view = try view(question.window, waitingFor: question.session), tries = 0
        guard let id = view.window.id else { throw Trouble(.noWindow, "macOS does not know this window.") }
        let most = min(max(question.most ?? 1_280, 64), 2_560)
        while true {
            // The frames of windows with a sheet over them are the frames of the window, and the sheet is in the picture too.
            let window = view.window.frame
            var part = CGRect(origin: .zero, size: window.size)
            if let number = question.thing {
                let frame = try thing(number, in: view).frame.insetBy(dx: -8, dy: -8).intersection(window)
                guard frame.width > 4, frame.height > 4 else { throw Trouble(.gone, "e\(number) is not visible.") }
                part = frame.offsetBy(dx: -window.minX, dy: -window.minY)
            }
            var hidden = try hidden(in: view)
            let image = try room.pictures.take(id, part: question.thing == nil ? nil : part, most: most)
            // Asked again, because the window may have changed in the meantime. Browsers say so a moment later.
            if view.found.values.contains(where: \.isWeb) { usleep(60_000) }
            let after = try self.view(view.window.number)
            hidden += try self.hidden(in: after)
            // The mark says what a person sees in the picture, so both have to show the same.
            if after.state.mark != view.state.mark || after.window.frame.size != window.size {
                guard tries < 3 else { throw Trouble(.changed, "The window keeps changing.") }
                tries += 1
                view = after
                continue
            }
            let boxes = Set(hidden.map(\.integral).map(Place.init)).map(\.frame)
                .map { $0.offsetBy(dx: -part.minX, dy: -part.minY) }.filter { $0.intersects(CGRect(origin: .zero, size: part.size)) }
            let scale = Double(image.width) / Double(max(part.width, 1))
            let data = try Self.jpeg(image, hiding: boxes, scale: CGFloat(scale))
            return PictureAnswer(
                picture: data.base64EncodedString(), size: [image.width, image.height], scale: (scale * 1_000).rounded() / 1_000,
                hidden: boxes.count, mark: view.state.mark
            )
        }
    }

    private struct Place: Hashable {
        var x: CGFloat, y: CGFloat, width: CGFloat, height: CGFloat
        init(_ frame: CGRect) { (x, y, width, height) = (frame.minX, frame.minY, frame.width, frame.height) }
        var frame: CGRect { CGRect(x: x, y: y, width: width, height: height) }
    }

    /// What nobody may see in a picture, by its place in the window: in the window itself and in every sheet over it.
    func hidden(in view: View) throws -> [CGRect] {
        let found: [CGRect]
        if view.top == view.window.element, !view.state.states.contains("incomplete"), view.state.more == 0 {
            let pages = (view.allSilent.isEmpty ? view.silent : view.allSilent).filter(isPage).map(\.frame)
            found = view.secrets + pages
        } else {
            var part: Element? = view.window.element, collected: [CGRect] = []
            while let here = part {
                let frame = here == view.window.element ? view.window.frame : here.read([kAXPositionAttribute, kAXSizeAttribute]).frame ?? view.topFrame
                let reader = Reader(here, frame: frame, isWhole: true)
                guard reader.isComplete else { throw Trouble(.busy, "\(app.name) answers too slowly to find the passwords in its window.") }
                collected += reader.secrets + reader.silent.filter(isPage).map(\.frame)
                part = here.children.first { $0.role == kAXSheetRole }
            }
            found = collected
        }
        return found.filter { !$0.isNull }.map { $0.offsetBy(dx: -view.window.frame.minX, dy: -view.window.frame.minY) }
    }

    static func jpeg(_ image: CGImage, hiding boxes: [CGRect], scale: CGFloat) throws -> Data {
        var image = image
        if !boxes.isEmpty {
            guard let context = CGContext(
                data: nil, width: image.width, height: image.height, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
            ) else { throw Trouble(.notPossible, "The passwords could not be blacked out.") }
            context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
            context.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
            let pad = -4 * scale
            for box in boxes {
                // Drawing counts from the bottom.
                let box = CGRect(x: box.minX * scale, y: CGFloat(image.height) - box.maxY * scale, width: box.width * scale, height: box.height * scale)
                context.fill(box.insetBy(dx: pad, dy: pad))
            }
            guard let hidden = context.makeImage() else { throw Trouble(.notPossible, "The passwords could not be blacked out.") }
            image = hidden
        }
        guard let data = NSBitmapImageRep(cgImage: image).representation(using: .jpeg, properties: [.compressionFactor: 0.7]) else {
            throw Trouble(.notPossible, "The picture could not be written.")
        }
        return data
    }
}
