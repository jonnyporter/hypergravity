import DocsKit
import Foundation

func reply(_ id: Int, _ result: [String: Any]) {
    var object = result
    object["id"] = id
    guard var data = try? JSONSerialization.data(withJSONObject: object) else { return }
    data.append(10)
    FileHandle.standardOutput.write(data)
}

func handle(_ line: Data, cold: inout Bool) {
    guard line.count <= 16384, let request = try? JSONDecoder().decode(Request.self, from: line) else {
        let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
        reply(object?["id"] as? Int ?? 0, ["why": "invalid"])
        return
    }
    // A framework call may never return. Replace the process, keeping the original
    // pipes and process group. No bytes of the next request have been read yet.
    let executable = Bundle.main.executableURL?.path ?? CommandLine.arguments[0]
    let queue = DispatchQueue(label: "docs.watchdog")
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.setEventHandler {
        reply(request.id, ["why": "timeout"])
        executable.withCString { path in
            var args: [UnsafeMutablePointer<CChar>?] = [UnsafeMutablePointer(mutating: path), nil]
            _ = execv(path, &args)
        }
        _exit(1)
    }
    func reset() { timer.schedule(deadline: .now() + 30) }
    reset()
    timer.resume()
    let response: [String: Any]
    do {
        let result = try request.run(startOCR: { page in
            // Vision prepares the recognition model on the first scan, even
            // when the process has already read many pages of ordinary text.
            let seconds = cold ? 180 : 30
            cold = false
            timer.schedule(deadline: .now() + .seconds(seconds))
            if request.progress == true { reply(request.id, ["ocr_page": page]) }
            #if DEBUG
            if ProcessInfo.processInfo.environment["HG_DOCS_TEST_CLOCK"] == "1" {
                if seconds == 30 { timer.schedule(deadline: .now() + .milliseconds(200)) }
                Thread.sleep(forTimeInterval: 0.5)
            }
            #endif
        }, resetDeadline: reset)
        response = ["ok": result]
    } catch {
        response = ["why": ((error as? Failure) ?? .unreadable).rawValue]
    }
    queue.sync { timer.cancel() }
    reply(request.id, response)
}

var line = Data()
var cold = true
var byte: UInt8 = 0
while true {
    let count = read(STDIN_FILENO, &byte, 1)
    if count < 0 && errno == EINTR { continue }
    if count != 1 { break }
    if byte == 10 {
        autoreleasepool { handle(line, cold: &cold) }
        line.removeAll(keepingCapacity: true)
    } else if line.count <= 16384 {
        line.append(byte)
    }
}
if !line.isEmpty { handle(line, cold: &cold) }
