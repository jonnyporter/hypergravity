import Foundation
import UpdateKit

do {
    let args = CommandLine.arguments
    if args.count == 4, args[1] == "requirement" {
        print(try UpdateRequirement.text(team: args[2], bundleID: args[3]))
        exit(0)
    }
    guard [7, 10].contains(args.count), let highest = Int(args[3]), highest >= 0 else {
        FileHandle.standardError.write(Data("update-check LIST KEYS.json HIGHEST BUILD MACOS ARCH\n".utf8))
        exit(2)
    }
    let keys = try JSONDecoder().decode([String: Data].self, from: Data(contentsOf: URL(filePath: args[2])))
    let file = try FileHandle(forReadingFrom: URL(filePath: args[1]))
    let data = try file.read(upToCount: UpdateList.limit + 1) ?? Data()
    let list = try UpdateList.verify(data, keys: keys, highest: highest)
    let offer = try list.offer(running: args[4], macOS: args[5], arch: args[6])
    if offer != .update {
        print(list.number, offer)
        exit(3)
    }
    if args.count == 10 {
        var mode = UpdateRequirement.Mode.release
        #if DEBUG || TRIAL
        if args[9].isEmpty { mode = .adHoc }
        #endif
        try UpdateArchive.verify(URL(filePath: args[7]), release: list.release, into: URL(filePath: args[8]),
                                 team: args[9], mode: mode)
    }
    print(list.number, list.release.version, list.release.build)
} catch {
    FileHandle.standardError.write(Data("update-check: \(error is ListError || error is UpdateFault ? String(describing: error) : "invalid")\n".utf8))
    exit(1)
}
