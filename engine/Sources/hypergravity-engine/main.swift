import DeckelCore
import EngineKit
import Foundation

// hypergravity-engine <folder for its own files>
// Reads questions from its input, one JSON object per line, and writes answers the same way. It ends with its input.

signal(SIGPIPE, SIG_IGN)
guard CommandLine.arguments.count == 2, CommandLine.arguments[1].hasPrefix("/") else {
    FileHandle.standardError.write(Data("usage: hypergravity-engine <folder for its own files>\n".utf8))
    exit(64)
}
let store = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)

let (lines, input) = AsyncStream<String>.makeStream()
// A plain thread, because waiting for the next line must not hold up anything else.
Thread.detachNewThread {
    while let line = readLine() { input.yield(line) }
    input.finish()
}
// Asked to end, it stops what it started first.
signal(SIGTERM, SIG_IGN)
let ending = DispatchSource.makeSignalSource(signal: SIGTERM)
ending.setEventHandler { input.finish() }
ending.resume()

/// The same for everything that this person runs, whatever TMPDIR says.
func checkRoom() -> URL {
    #if HG_TESTING
    let parent = store.path
    #else
    var name = [CChar](repeating: 0, count: Int(PATH_MAX))
    let length = confstr(_CS_DARWIN_USER_TEMP_DIR, &name, name.count)
    let parent = length > 0 ? String(cString: name) : NSTemporaryDirectory()
    #endif
    return URL(fileURLWithPath: parent, isDirectory: true).appendingPathComponent("net.oovra.check-room", isDirectory: true)
}

do {
    let engine = try Engine(store: store, room: checkRoom())
    GateRunnerService.removeLeftovers()
    for await line in lines { await engine.take(line) }
    await engine.close()
} catch {
    FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
    exit(1)
}
