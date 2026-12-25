// Makes the Mac icon in all sizes from the square picture that the phone uses.
// swift tools/icon.swift <picture 1024 x 1024> Hypergravity/Assets.xcassets/AppIcon.appiconset
import AppKit

let arguments = CommandLine.arguments
guard arguments.count == 3,
      let source = NSImage(contentsOfFile: arguments[1])?.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fatalError("Give the picture and the folder of the icon set.")
}
let folder = URL(fileURLWithPath: arguments[2])
let space = CGColorSpace(name: CGColorSpace.sRGB)!

func canvas(_ side: Int) -> CGContext {
    let context = CGContext(
        data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0, space: space,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    )!
    context.interpolationQuality = .high
    return context
}

func gray(_ value: CGFloat, _ alpha: CGFloat) -> CGColor { CGColor(colorSpace: space, components: [value, value, value, alpha])! }

/// The rounded square of Mac icons: 824 of 1024 points, with even curves.
let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
let shape = CGMutablePath()
shape.addLines(between: (0..<720).map { step in
    let angle = CGFloat(step) / 720 * 2 * .pi
    func along(_ value: CGFloat) -> CGFloat { (value < 0 ? -1 : 1) * pow(abs(value), 2 / 5) * tile.width / 2 }
    return CGPoint(x: tile.midX + along(cos(angle)), y: tile.midY + along(sin(angle)))
})
shape.closeSubpath()

let master = canvas(1024)
master.saveGState()
master.setShadow(offset: CGSize(width: 0, height: -14), blur: 30, color: gray(0, 0.42))
master.addPath(shape)
master.setFillColor(gray(0.1, 1))
master.fillPath()
master.restoreGState()

master.saveGState()
master.addPath(shape)
master.clip()
master.draw(source, in: tile.insetBy(dx: -tile.width * 0.02, dy: -tile.height * 0.02))
master.restoreGState()

// A fine light edge, so that it does not melt into a dark Dock.
master.addPath(shape)
master.setStrokeColor(gray(1, 0.1))
master.setLineWidth(2)
master.strokePath()
let picture = master.makeImage()!

var entries: [[String: String]] = []
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let side = points * scale
        let small = canvas(side)
        small.draw(picture, in: CGRect(x: 0, y: 0, width: side, height: side))
        let name = "icon_\(points)x\(points)\(scale == 2 ? "@2x" : "").png"
        let data = NSBitmapImageRep(cgImage: small.makeImage()!).representation(using: .png, properties: [:])!
        try! data.write(to: folder.appending(path: name))
        entries.append(["filename": name, "idiom": "mac", "scale": "\(scale)x", "size": "\(points)x\(points)"])
    }
}
let contents: [String: Any] = ["images": entries, "info": ["author": "xcode", "version": 1]]
try! JSONSerialization.data(withJSONObject: contents, options: [.prettyPrinted, .sortedKeys])
    .write(to: folder.appending(path: "Contents.json"))
