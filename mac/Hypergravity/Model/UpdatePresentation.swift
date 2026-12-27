import Foundation
import UpdateKit

extension Copy.Updates {
    static func size(_ bytes: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }

    static func notes(_ release: UpdateRelease) -> [String] {
        let language = AppLanguage.locale.language.languageCode?.identifier ?? "en"
        return release.notes[language] ?? release.notes["en"] ?? []
    }

    static func prompt(from current: UpdateVersion, to next: UpdateVersion, release: UpdateRelease?, busy: Bool) -> Sure {
        let back = release == nil
        let from = current.version == next.version ? "\(current.version) (\(current.build))" : current.version
        let to = current.version == next.version ? "\(next.version) (\(next.build))" : next.version
        let title = back ? backTitle(from, to) : Self.title(from, to)
        let button = busy ? wait : (back ? Self.back : apply)
        var facts = release.map { notes($0) + [sizeLine(size(Int64($0.size)))] } ?? []
        if busy { facts.append(stopWork) }
        return Sure(title: title, action: button, facts: facts, undo: returnTo(from), reversible: true,
                    destructive: false, afterwards: reopen)
    }

    static func install(_ offer: Applications.Offer, location: String) -> Sure {
        switch offer {
        case .install:
            Sure(title: installTitle, action: move, facts: [location, installOpen],
                 undo: original, reversible: false, destructive: false)
        case .open(let version):
            Sure(title: openTitle(version.version), action: openCopy, facts: [location, existing],
                 undo: original, reversible: false, destructive: false)
        case .older, .foreign:
            Sure(title: offer == .older ? older : foreign, action: done, facts: [location],
                 undo: unchanged, reversible: true, destructive: false)
        }
    }

    @MainActor static func newsPrompt(_ version: String, notes: [String]) -> SurePrompt {
        let prompt = SurePrompt(Sure(title: news(version), action: done, facts: notes, undo: undo,
                                     reversible: true, destructive: false))
        prompt.isNotice = true
        return prompt
    }

    static var connection: Sure {
        Sure(title: costTitle, action: allow, facts: [money], undo: once, reversible: false, destructive: false)
    }
}

enum UpdatePhase: Equatable {
    case manual, disabled, move, readOnly, idle, checking, waiting, downloading(Int), verifying, restarting
    case problem(String)

    var stoppable: Bool {
        switch self {
        case .checking, .waiting, .downloading: true
        default: false
        }
    }

    var canReview: Bool {
        switch self {
        case .idle, .problem, .checking: true
        default: false
        }
    }

    var sidebar: String? {
        switch self {
        case .waiting, .downloading, .verifying, .restarting: line
        default: nil
        }
    }

    var line: String? {
        switch self {
        case .manual: Copy.Updates.manual
        case .move: Copy.Updates.moveFirst
        case .disabled: Copy.Updates.disabled
        case .readOnly: Copy.Updates.website
        case .idle: nil
        case .checking: Copy.Updates.checking
        case .waiting: Copy.Updates.waiting
        case .downloading(let percent): Copy.Updates.downloading(String(percent))
        case .verifying: Copy.Updates.verifying
        case .restarting: Copy.Updates.restarting
        case .problem(let message): message
        }
    }
}
