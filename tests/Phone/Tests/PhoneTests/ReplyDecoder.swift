import XCTest
@testable import Phone

/// Compare populated fields with the actual stored values. Report alternate spellings for
/// review too. Never print field values or the keys of a user dictionary.
final class ReplyDecoder: JSONDecoder, @unchecked Sendable {
    // Check wire names that deliberately differ from the stored property name too.
    private static let aliases = [
        "AgentInfo.protocol": "endpointProtocol", "Commit.commit": "id",
        "ArchiveEntryContent.text": "content", "ArchiveEntryContent.is_redacted": "isSecretMasked",
        "PairedPhones.devices": "phones", "PairedPhones.paired_before": "hadPhonesBefore",
        "PairedPhones.old_phone_here": "isOldPhoneHere", "PairingCode.pairing_uri": "link",
        "PullRequestCheck.workflow": "workflowName", "SessionSearchMatch.in": "field",
        "Step.do": "name", "Step.quiet": "isQuiet", "Step.agent": "agentID", "Work.seen": "isSeen",
    ]

    override func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        let value = try super.decode(type, from: data)
        if let json = try? JSONSerialization.jsonObject(with: data) {
            if let answer = value as? WorkAnswer, let object = json as? [String: Any] {
                let session = object["session"] as? [String: Any] ?? object
                check(session["work"] ?? object, answer.work as Any, field: "WorkAnswer.work")
            } else {
                check(json, value, field: String(describing: type))
            }
        }
        return value
    }

    private func check(_ json: Any, _ value: Any, field: String) {
        if json is NSNull || (json as? String) == "" { return }
        let mirror = Mirror(reflecting: value)
        if mirror.displayStyle == .optional {
            guard let some = mirror.children.first else {
                XCTFail("Lost value of \(field)")
                return
            }
            return check(json, some.value, field: field)
        }
        if let list = json as? [Any], mirror.displayStyle == .collection {
            XCTAssertEqual(mirror.children.count, list.count, "Lost items in \(field)")
            for (item, child) in zip(list, mirror.children) { check(item, child.value, field: field) }
        } else if let text = json as? String, let actual = value as? String, !text.isEmpty {
            XCTAssertFalse(actual.isEmpty, "Lost text of \(field)")
        } else if let number = json as? NSNumber, let actual = value as? NSNumber, number.doubleValue != 0 {
            XCTAssertNotEqual(actual.doubleValue, 0, "Lost number or flag in \(field)")
        } else if let object = json as? [String: Any], mirror.displayStyle == .struct {
            let type = String(describing: mirror.subjectType)
            let fields = mirror.children.compactMap { child in
                child.label.map { ($0.lowercased(), child.value) }
            }
            for (key, part) in object where !(part is NSNull) {
                let field = type + "." + key
                let name = (Self.aliases[field] ?? key).replacingOccurrences(of: "_", with: "").lowercased()
                if let matched = fields.first(where: { $0.0 == name }) {
                    check(part, matched.1, field: field)
                } else if !fields.isEmpty, key.allSatisfy({ $0.isLowercase || $0 == "_" }) {
                    FileHandle.standardError.write(Data("contract unmatched \(field)\n".utf8))
                }
            }
        }
    }
}
