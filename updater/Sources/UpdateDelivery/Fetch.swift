import Darwin
import Foundation
import UpdateKit

public struct UpdateDelivery: Sendable {
    private let source: UpdateSource?
    private let configure: @Sendable (Bool) -> URLSessionConfiguration

    public init(_ source: UpdateSource?) {
        self.init(source, configure: Transfer.configuration)
    }

    init(_ source: UpdateSource?, configure: @escaping @Sendable (Bool) -> URLSessionConfiguration) {
        self.source = source
        self.configure = configure
    }

    public func check(_ storage: UpdateStorage, manual: Bool, allowCost: Bool = false) async throws -> UpdateRelease? {
        guard let source else { throw UpdateFault.manual }
        let stream = Transfer(limit: UpdateList.limit)
        do {
            let data = try await stream.fetch(source.url, configuration: configure(allowCost))
            try Task.checkCancellation()
            _ = try storage.receive(data, source: source)
            return try storage.offered(source, manual: manual)
        } catch {
            if error is ListError || error is DecodingError
                || [UpdateFault.manual, .invalidArchive, .network].contains(error as? UpdateFault) {
                try storage.forgetOffer()
            }
            throw error
        }
    }

    public func download(_ release: UpdateRelease, storage: UpdateStorage, allowCost: Bool,
                         progress: @escaping @Sendable (Int) -> Void) async throws {
        guard let source, let url = UpdateRelease.secureURL(release.url),
              try storage.offered(source, manual: true) == release else { throw UpdateFault.changed }
        let dir = storage.folder
        let lock = try dir.lock("receiving")
        defer { try? lock.close() }
        for attempt in 0...1 {
            do {
                let stream = try Transfer(archive: release, dir: dir, progress: progress)
                _ = try await stream.fetch(url, configuration: configure(allowCost))
                return
            } catch is CancellationError {
                throw CancellationError()
            } catch let fault as UpdateFault where fault == .interrupted || fault == .cost {
                throw fault
            } catch {
                try dir.discard("partial")
                try dir.discard("resume")
                if case UpdateFault.changed = error, attempt == 0 { continue }
                throw error
            }
        }
    }
}

private struct Resume: Codable {
    let digest: String
    let tag: String
}

/// One delegate queue serializes response, bytes and completion. Cancellation
/// touches only URLSession, including when the first response has not arrived.
final class Transfer: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private var completed: CheckedContinuation<Data, Error>?
    private var failure: Error?
    private let limit: Int
    private var bytes = Data()
    private var dir: UpdateFolder?
    private var output: FileHandle?
    private var digest = ""
    private var tag: String?
    private var progress: (@Sendable (Int) -> Void)?
    private var used = 0
    private var redirects = 0
    private var received = false
    private var started = SuspendingClock.now
    private var start = 0
    private var lastProgressAt: SuspendingClock.Instant?
    private var lastProgressBytes = 0

    init(limit: Int) { self.limit = limit }

    init(archive: UpdateRelease, dir: UpdateFolder, progress: @escaping @Sendable (Int) -> Void) throws {
        limit = archive.size
        self.dir = dir
        self.progress = progress
        digest = archive.sha256
        try dir.check()
        if let saved = try dir.read(Resume.self, "resume"), saved.digest == digest,
           try dir.identity("partial") != nil {
            let file = try dir.file("partial", O_RDWR)
            let offset = try file.seekToEnd()
            if offset > 0 && offset < limit {
                used = Int(offset)
                tag = saved.tag
                output = file
            }
        }
        if output == nil {
            try dir.discard("partial")
            try dir.discard("resume")
            output = try dir.file("partial", O_RDWR | O_CREAT | O_EXCL)
        }
    }

    static func configuration(allowCost: Bool) -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 3600
        config.allowsExpensiveNetworkAccess = allowCost
        config.allowsConstrainedNetworkAccess = allowCost
        return config
    }

    func request(_ url: URL) throws -> URLRequest {
        try checkUpdate(UpdateRelease.secureURL(url.absoluteString) != nil, .network)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.setValue("Updater", forHTTPHeaderField: "User-Agent")
        request.setValue("*", forHTTPHeaderField: "Accept-Language")
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        if let tag {
            request.setValue("bytes=\(used)-", forHTTPHeaderField: "Range")
            request.setValue(tag, forHTTPHeaderField: "If-Range")
        }
        return request
    }

    func fetch(_ url: URL, configuration: URLSessionConfiguration) async throws -> Data {
        let request = try request(url)
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: queue)
        let task = session.dataTask(with: request)
        defer { session.invalidateAndCancel() }
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                queue.addOperation {
                    if task.state == .canceling || task.state == .completed {
                        continuation.resume(throwing: CancellationError())
                        return
                    }
                    self.completed = continuation
                    task.resume()
                }
            }
        } onCancel: {
            queue.addOperation { task.cancel() }
        }
    }

    func redirect(_ url: URL) throws -> URLRequest {
        redirects += 1
        try checkUpdate(redirects <= 5, .network)
        return try request(url)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        if let url = request.url, let next = try? redirect(url) { completionHandler(next) }
        else { failure = UpdateFault.network; completionHandler(nil) }
    }

    func begin(_ http: HTTPURLResponse, now: SuspendingClock.Instant = .now) throws {
        if (400...599).contains(http.statusCode), ![404, 410, 416].contains(http.statusCode) {
            throw UpdateFault.interrupted
        }
        guard !received, let url = http.url, UpdateRelease.secureURL(url.absoluteString) != nil,
              ["identity", nil].contains(http.value(forHTTPHeaderField: "Content-Encoding")?.lowercased())
        else { throw UpdateFault.network }
        let etag = http.value(forHTTPHeaderField: "ETag")
        if http.statusCode == 206 {
            guard let tag, etag == tag, used > 0,
                  http.value(forHTTPHeaderField: "Content-Range") == "bytes \(used)-\(limit - 1)/\(limit)"
            else { throw UpdateFault.changed }
        } else {
            if http.statusCode == 416, used > 0 { throw UpdateFault.changed }
            try checkUpdate(http.statusCode == 200, .network)
            if let output, let dir {
                try output.truncate(atOffset: 0)
                try output.seek(toOffset: 0)
                used = 0
                try dir.discard("resume")
                if let etag, etag.first == "\"", etag.last == "\"", etag.utf8.count <= 512,
                   etag.rangeOfCharacter(from: .controlCharacters) == nil {
                    try dir.store(Resume(digest: digest, tag: etag), "resume")
                }
            }
        }
        let size = http.expectedContentLength
        if size >= 0 {
            try checkUpdate(size <= limit - used && (output == nil || size == limit - used), .invalidArchive)
        }
        start = used
        started = now
        lastProgressAt = nil
        lastProgressBytes = used
        received = true
    }

    func append(_ data: Data, now: SuspendingClock.Instant = .now) throws {
        try checkUpdate(received && data.count <= limit - used, .invalidArchive)
        used += data.count
        let seconds = (now - started).components.seconds
        try checkUpdate(seconds < 30 || used - start >= seconds * 1024, .interrupted)
        if let output {
            try output.write(contentsOf: data)
            if used == limit
                || lastProgressAt == nil
                || (now - lastProgressAt!) >= .milliseconds(100)
                || used - lastProgressBytes >= 262_144 {
                lastProgressAt = now
                lastProgressBytes = used
                progress?(used)
            }
        } else { bytes.append(data) }
    }

    func finish() throws -> Data {
        try checkUpdate(received && used > 0 && (output == nil || used == limit), .invalidArchive)
        try output?.synchronize()
        try output?.close()
        return bytes
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void) {
        do {
            guard let http = response as? HTTPURLResponse, failure == nil else { throw UpdateFault.network }
            try begin(http)
            completionHandler(.allow)
        } catch { failure = error; completionHandler(.cancel) }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard failure == nil else { return }
        do { try append(data) }
        catch { failure = error; dataTask.cancel() }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        defer { completed = nil }
        do {
            if let failure { throw failure }
            if let e = error as? URLError {
                if e.code == .cancelled { throw CancellationError() }
                if e.networkUnavailableReason != nil { throw UpdateFault.cost }
            }
            if error != nil { throw UpdateFault.interrupted }
            completed?.resume(returning: try finish())
        } catch { completed?.resume(throwing: error) }
    }
}
