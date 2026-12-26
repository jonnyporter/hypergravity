import Foundation
import Testing
@testable import EngineKit

@Suite("What runs in a folder", .serialized)
struct ProgramTests {
    /// Serves a port, or does not listen when it is asked to end. When the test is cut off, it ends by itself: as soon as the
    /// folder is gone, or after two minutes.
    private static let server = """
    import os, signal, socket, sys, time
    if "stubborn" in sys.argv: signal.signal(signal.SIGTERM, signal.SIG_IGN)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen()
    open(sys.argv[1], "w").write(str(s.getsockname()[1]))
    end = time.time() + 120
    while time.time() < end and os.path.exists(sys.argv[1]): time.sleep(0.2)
    """

    /// Starts something in a folder that goes on after the shell has ended, as an agent's server does.
    private func start(_ talk: Talk, _ command: String, in folder: String = "repo") async throws -> Int {
        try talk.run("(\(command)) > /dev/null 2>&1 &", in: folder)
        #expect(await talk.waits { (try? talk.run("cat port", in: folder))?.isEmpty == false })
        return try #require(Int(try talk.run("cat port", in: folder)))
    }

    @Test("One entry for a program with all it started, and all of it ends")
    func family() async throws {
        let talk = try Talk("cat > serve.py <<'X'\n\(Self.server)\nX\nprint 'import subprocess; subprocess.run([\"/bin/sh\", \"-c\", \"/usr/bin/python3 serve.py port; true\"])' > dev.py; copy other")
        let port = try await start(talk, "/usr/bin/python3 \(talk.path())/dev.py --watch")
        let paths = [talk.path(), talk.path("other")]
        let found = await talk.ask("running", ["paths": paths]).ok.programs.items
        #expect(found.count == 1, "\(found)")
        let program = try #require(found.first)
        #expect(program.ports.items.map(\.whole) == [port] && program.folder.words == talk.path() && program.name.words == "python")
        #expect(program.command.words?.hasSuffix("dev.py --watch") == true && program.command.words?.contains("/") == false)
        #expect(program.is_left_over.isFalse && program.runs_away.isFalse && program.is_agent.isFalse && (program.memory.whole ?? 0) > 1_000_000)
        #expect(await talk.ask("running", ["paths": [talk.path("other")]]).ok.programs.items.isEmpty)

        // With another start time it is another program, and so nobody is ended.
        let pid = try #require(program.pid.whole), started = try #require(program.started_at.words)
        let wrong = await talk.ask("stop", ["paths": paths, "pid": pid, "started_at": "2020-01-01T00:00:00.000000Z"])
        #expect(wrong.why.words == "not_running")
        #expect(await talk.ask("stop", ["paths": [talk.path("other")], "pid": pid, "started_at": started]).why.words == "not_running")
        let answer = await talk.ask("stop", ["paths": paths, "pid": pid, "started_at": started]).ok
        #expect(answer.has_ended.isTrue && answer.ports.items.count == 1 && answer.ports[0].is_free.isTrue && answer.left.items.isEmpty)
        #expect(await talk.ask("running", ["paths": paths]).ok.programs.items.isEmpty)
    }

    @Test("One that does not want to end is said to be there, and ends with force")
    func stubborn() async throws {
        let talk = try Talk("cat > serve.py <<'X'\n\(Self.server)\nX")
        let port = try await start(talk, "/usr/bin/python3 serve.py port stubborn")
        let program = await talk.ask("running", ["paths": [talk.path()]]).ok.programs[0]
        let question: [String: Any] = ["paths": [talk.path()], "pid": program.pid.whole ?? 0, "started_at": program.started_at.words ?? ""]
        let first = await talk.ask("stop", question).ok
        #expect(first.has_ended.isFalse && first.left.items.map(\.pid) == [program.pid] && first.ports[0].is_free.isFalse && first.ports[0].port.whole == port)
        let second = await talk.ask("stop", question.merging(["force": true]) { $1 }).ok
        #expect(second.has_ended.isTrue && second.ports[0].is_free.isTrue)
    }

    @Test("A command reads the way somebody would type it")
    func commands() {
        #expect(RunningAnswer.Program.short("/opt/homebrew/bin/node /work/shop/node_modules/.bin/vite --port 5173", in: "/work/shop") == "node node_modules/.bin/vite --port 5173")
        #expect(RunningAnswer.Program.short("npm run dev", in: "/work/shop") == "npm run dev")
        #expect(RunningAnswer.Program.short("/bin/x /work/shopping/a", in: "/work/shop") == "x /work/shopping/a")
    }
}
