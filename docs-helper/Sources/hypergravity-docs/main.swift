import DocsKit
import Foundation

func reply(_ id: Int, _ result: [String: Any]) {
    var object = result
    object["id"] = id
    guard var data = try? JSONSerialization.data(withJSONObject: object) else { return }
    data.append(10)
    FileHandle.standardOutput.write(data)
}

func handle(_ line: Data) {
    guard line.count <= 16384, let request = try? JSONDecoder().decode(Request.self, from: line) else {
        let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
        reply(object?["id"] as? Int ?? 0, ["why": "invalid"])
        return
    }
    // A framework call may never return. End this disposable process in that case.
    let timer = DispatchSource.makeTimerSource(queue: .global())
    timer.setEventHandler {
        reply(request.id, ["why": "timeout"])
        _exit(1)
    }
    func reset() { timer.schedule(deadline: .now() + 30) }
    reset()
    timer.resume()
    defer { timer.cancel() }
    do {
        let result = try request.run(resetDeadline: reset)
        reply(request.id, ["ok": result])
    } catch {
        reply(request.id, ["why": ((error as? Failure) ?? .unreadable).rawValue])
    }
}

var line = Data()
while true {
    let chunk = FileHandle.standardInput.availableData
    if chunk.isEmpty { break }
    for byte in chunk {
        if byte == 10 {
            autoreleasepool { handle(line) }
            line.removeAll(keepingCapacity: true)
        } else if line.count <= 16384 {
            line.append(byte)
        }
    }
}
if !line.isEmpty { handle(line) }
