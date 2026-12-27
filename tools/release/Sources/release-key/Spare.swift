import CommonCrypto
import CryptoKit
import Darwin
import Foundation

struct Spare: Codable {
    let rounds: UInt32
    let salt: [UInt8]
    let box: Data

    private static func phrase(_ prompt: String) throws -> [CChar] {
        var buffer = [CChar](repeating: 0, count: 1024)
        defer { buffer.withUnsafeMutableBytes { _ = memset_s($0.baseAddress, $0.count, 0, $0.count) } }
        // Opening /dev/tty can succeed even when changing its echo mode fails.
        let fd = STDIN_FILENO
        var saved = termios()
        guard isatty(fd) == 1, tcgetattr(fd, &saved) == 0 else { throw Failure.passphrase }
        var hidden = saved
        hidden.c_lflag &= ~tcflag_t(ECHO | ECHONL)
        guard tcsetattr(fd, TCSAFLUSH, &hidden) == 0 else { throw Failure.passphrase }
        defer {
            _ = tcsetattr(fd, TCSAFLUSH, &saved)
            FileHandle.standardError.write(Data("\n".utf8))
        }
        guard tcgetattr(fd, &hidden) == 0, hidden.c_lflag & tcflag_t(ECHO | ECHONL) == 0 else {
            throw Failure.passphrase
        }
        FileHandle.standardError.write(Data(prompt.utf8))
        guard readpassphrase("", &buffer, buffer.count, RPP_STDIN | RPP_ECHO_OFF) != nil,
              let count = buffer.firstIndex(of: 0), (12...1022).contains(count) else { throw Failure.passphrase }
        return Array(buffer.prefix(count))
    }

    private static func derive(_ prompt: String, rounds: UInt32, salt: [UInt8]) throws -> SymmetricKey {
        var password = try phrase(prompt)
        defer { password.withUnsafeMutableBytes { _ = memset_s($0.baseAddress, $0.count, 0, $0.count) } }
        var bytes = [UInt8](repeating: 0, count: 32)
        defer { bytes.withUnsafeMutableBytes { _ = memset_s($0.baseAddress, $0.count, 0, $0.count) } }
        guard (600_000...20_000_000).contains(rounds), salt.count == 16,
              CCKeyDerivationPBKDF(UInt32(kCCPBKDF2), password, password.count, salt, salt.count,
                                   UInt32(kCCPRFHmacAlgSHA256), rounds, &bytes, 32) == kCCSuccess else {
            throw Failure.storage
        }
        return SymmetricKey(data: bytes)
    }

    static func read(_ file: URL, confirmation: SymmetricKey? = nil) throws -> Key {
        let handle = try FileHandle(forReadingFrom: file)
        defer { try? handle.close() }
        guard let data = try handle.read(upToCount: 1025), data.count <= 1024 else { throw Failure.storage }
        let spare = try JSONDecoder().decode(Self.self, from: data)
        let secret = try confirmation ?? derive("Passphrase: ", rounds: spare.rounds, salt: spare.salt)
        let bytes = try AES.GCM.open(AES.GCM.SealedBox(combined: spare.box), using: secret)
        return try Key(rawRepresentation: bytes)
    }

    static func save(_ key: Key, to folder: URL) throws {
        let file = folder.appending(path: "Hypergravity-spare.json")
        let rounds = max(600_000, CCCalibratePBKDF(UInt32(kCCPBKDF2), 32, 16, UInt32(kCCPRFHmacAlgSHA256), 32, 1000))
        let salt = (0..<16).map { _ in UInt8.random(in: .min ... .max) }
        let secret = try derive("New passphrase (12 or more characters): ", rounds: rounds, salt: salt)
        let confirmation = try derive("Repeat passphrase: ", rounds: rounds, salt: salt)
        guard confirmation == secret else { throw Failure.mismatch }
        guard let box = try AES.GCM.seal(key.rawRepresentation, using: secret).combined else { throw Failure.storage }
        let encoded = try JSONEncoder().encode(Self(rounds: rounds, salt: salt, box: box))
        try encoded.write(to: file, options: .withoutOverwriting)
        let handle = try FileHandle(forWritingTo: file)
        try handle.synchronize()
        try handle.close()
        guard try Data(contentsOf: file) == encoded,
              try read(file, confirmation: confirmation).publicKey.rawRepresentation == key.publicKey.rawRepresentation else {
            throw Failure.mismatch
        }
    }
}
