import CoreGraphics
import Foundation
import ImageIO
import SwiftUI
import Testing
import UniformTypeIdentifiers
@testable import Shared

@Suite struct OpenPictureTests {
    private func picture(_ width: Int, _ height: Int, as type: UTType = .png, orientation: Int = 1) -> Data {
        let context = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
        )!
        let data = NSMutableData()
        let out = CGImageDestinationCreateWithData(data, type.identifier as CFString, 1, nil)!
        CGImageDestinationAddImage(out, context.makeImage()!, [kCGImagePropertyOrientation: orientation] as CFDictionary)
        #expect(CGImageDestinationFinalize(out))
        return data as Data
    }

    private func url(_ data: Data, _ kind: String = "png") -> String { "data:image/\(kind);base64,\(data.base64EncodedString())" }

    private func room() -> URL { FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString) }

    @Test func becomesFilesInOrderAndGoesAway() throws {
        let place = room(), first = picture(30, 20), second = picture(20, 30, as: .jpeg)
        defer { try? FileManager.default.removeItem(at: place) }
        let files = PictureFiles.write([.dataURL(url(first)), .dataURL("data:image/png;base64,bm8="), .data(second)], to: place)
        #expect(files.count == 3)
        #expect(files[1] == nil)
        #expect(try Data(contentsOf: #require(files[0])) == first)
        #expect(try Data(contentsOf: #require(files[2])) == second)
        #expect(files[0]?.pathExtension == "png")
        #expect(["jpeg", "jpg"].contains(files[2]?.pathExtension))
        PictureFiles.remove(files.compactMap { $0 })
        #expect(try FileManager.default.contentsOfDirectory(atPath: place.path).isEmpty)
    }

    @Test func aFileThatIsNoPictureIsNeverWritten() throws {
        let place = room()
        defer { try? FileManager.default.removeItem(at: place) }
        let files = PictureFiles.write([.data(Data("#!/bin/sh\necho".utf8)), .dataURL("nothing")], to: place)
        #expect(files == [nil, nil])
        let folders = try FileManager.default.contentsOfDirectory(at: place, includingPropertiesForKeys: nil)
        for folder in folders { #expect(try FileManager.default.contentsOfDirectory(atPath: folder.path).isEmpty) }
        #expect(folders.isEmpty)
    }

    @Test func theTappedPictureOpensOrNoneOfThemDoes() throws {
        let place = room(), one = picture(40, 30), two = picture(30, 40)
        defer { try? FileManager.default.removeItem(at: place) }
        let sources: [PictureSource] = [.data(one), .dataURL("broken"), .data(two)]
        #expect(PicturePreview(sources, index: 1, in: place) == nil)
        #expect(PicturePreview(sources, index: 3, in: place) == nil)
        #expect(try FileManager.default.contentsOfDirectory(atPath: place.path).isEmpty)
        do {
            let preview = try #require(PicturePreview(sources, index: 2, in: place))
            #expect(preview.files.count == 2)
            #expect(preview.selected == preview.files.last)
            #expect(try Data(contentsOf: preview.selected) == two)
        }
        #expect(try FileManager.default.contentsOfDirectory(atPath: place.path).isEmpty)
    }

    @Test @MainActor func removingOneCopyKeepsTheOthersInOrder() {
        var pictures = ["same", "different", "same"]
        let row = DraftPictures(pictures: Binding { pictures } set: { pictures = $0 })
        row.remove("same", at: 2)
        #expect(pictures == ["same", "different"])
        row.remove("same", at: 2)
        row.remove("same", at: 1)
        #expect(pictures == ["same", "different"])
        row.remove("same", at: 0)
        #expect(pictures == ["different"])
    }

    @Test func keepsItsShape() {
        #expect(PictureShape.size(of: url(picture(40, 20))) == CGSize(width: 40, height: 20))
        // Held upright: 40 by 20 in the file, 20 by 40 for people.
        #expect(PictureShape.size(of: url(picture(40, 20, as: .jpeg, orientation: 6), "jpeg")) == CGSize(width: 20, height: 40))
        #expect(PictureShape.size(of: "data:image/png;base64,bm8=") == nil)
        #expect(PictureShape.fitting(CGSize(width: 1206, height: 2622), width: 260, height: 300) == CGSize(width: 138, height: 300))
        #expect(PictureShape.fitting(CGSize(width: 1600, height: 900), width: 260, height: 300) == CGSize(width: 260, height: 146))
        #expect(PictureShape.fitting(CGSize(width: 4000, height: 20), width: 260, height: 300) == CGSize(width: 260, height: 44))
        #expect(PictureShape.fitting(nil, width: 260, height: 300) == CGSize(width: 260, height: 195))
    }
}
