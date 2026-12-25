import Foundation

/// One row of a side by side diff. Both sides are nil when `isGap` is true.
struct SplitRow: Equatable, Identifiable, Sendable {
    let id: Int
    let old: DiffLine?
    let new: DiffLine?
    var isGap: Bool = false
}

/// Turns unified diff places into paired rows for the left and right sides.
enum SplitRows {
    static func make(_ places: [DiffPlace]) -> [SplitRow] {
        var rows: [SplitRow] = []
        var nextID = 0
        // Difference (old - new) carried across places that have no removed line of their own.
        var carryOffset = 0

        func append(old: DiffLine?, new: DiffLine?, isGap: Bool = false) {
            rows.append(SplitRow(id: nextID, old: old, new: new, isGap: isGap))
            nextID += 1
        }

        for place in places where !place.lines.isEmpty {
            if !rows.isEmpty {
                append(old: nil, new: nil, isGap: true)
            }

            // Work out the starting offset from a removed line in this place when one exists.
            var oldCount = 0
            var newCount = 0
            var oldStart: Int?
            var newStart: Int?
            for line in place.lines {
                switch line.kind {
                case .removed:
                    if oldStart == nil, let number = line.number { oldStart = number - oldCount }
                    oldCount += 1
                case .added:
                    if newStart == nil, let number = line.number { newStart = number - newCount }
                    newCount += 1
                case .context:
                    if newStart == nil, let number = line.number { newStart = number - newCount }
                    oldCount += 1
                    newCount += 1
                case .note:
                    break
                }
            }

            var offset = carryOffset
            if let oldStart, let newStart {
                offset = oldStart - newStart
            }

            let lines = place.lines
            var index = 0
            while index < lines.count {
                let line = lines[index]
                switch line.kind {
                case .context:
                    let oldNumber = line.number.map { $0 + offset }
                    let oldLine = DiffLine(id: line.id, kind: .context, text: line.text, number: oldNumber)
                    append(old: oldLine, new: line)
                    index += 1
                    while index < lines.count, lines[index].kind == .note {
                        let note = lines[index]
                        append(old: note, new: note)
                        index += 1
                    }

                case .removed:
                    var removed: [DiffLine] = []
                    while index < lines.count, lines[index].kind == .removed {
                        removed.append(lines[index])
                        offset += 1
                        index += 1
                    }
                    var removedNotes: [DiffLine] = []
                    while index < lines.count, lines[index].kind == .note {
                        removedNotes.append(lines[index])
                        index += 1
                    }
                    var added: [DiffLine] = []
                    while index < lines.count, lines[index].kind == .added {
                        added.append(lines[index])
                        offset -= 1
                        index += 1
                    }
                    var addedNotes: [DiffLine] = []
                    while index < lines.count, lines[index].kind == .note {
                        addedNotes.append(lines[index])
                        index += 1
                    }

                    let pairs = max(removed.count, added.count)
                    for pair in 0..<pairs {
                        let oldLine = pair < removed.count ? removed[pair] : nil
                        let newLine = pair < added.count ? added[pair] : nil
                        append(old: oldLine, new: newLine)
                    }
                    let notes = max(removedNotes.count, addedNotes.count)
                    for note in 0..<notes {
                        let oldNote = note < removedNotes.count ? removedNotes[note] : nil
                        let newNote = note < addedNotes.count ? addedNotes[note] : nil
                        append(old: oldNote, new: newNote)
                    }

                case .added:
                    while index < lines.count, lines[index].kind == .added {
                        append(old: nil, new: lines[index])
                        offset -= 1
                        index += 1
                    }
                    while index < lines.count, lines[index].kind == .note {
                        append(old: nil, new: lines[index])
                        index += 1
                    }

                case .note:
                    append(old: line, new: line)
                    index += 1
                }
            }

            carryOffset = offset
        }

        return rows
    }
}
