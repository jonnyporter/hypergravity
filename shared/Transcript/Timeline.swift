import Foundation

/// A stretch of work between two messages.
struct TranscriptActivity: Identifiable, Equatable, Sendable {
    let id: String
    var steps: [TranscriptStep]

    func stepID(for messageID: String) -> String? {
        steps.first { $0.sourceMessageIDs.contains(messageID) }?.id
    }
}

/// What a conversation shows, from top to bottom. Changes to approve and questions are not in
/// here: each has one place of its own, below the conversation.
enum TranscriptItem: Identifiable, Equatable, Sendable {
    /// A message of yours, or something the model wrote.
    case message(ChatMessage)
    case activity(TranscriptActivity)

    var id: String {
        switch self {
        case let .message(message): return message.id
        case let .activity(activity): return activity.id
        }
    }
}

enum Transcript {
    /// Sorts messages, tools and thoughts into what the conversation shows.
    ///
    /// - Parameters:
    ///   - isPending: whether a tool waits for an approval or an answer, and so is shown
    ///     elsewhere.
    static func items(
        from messages: [ChatMessage],
        state: AgentState,
        startedAt: Date? = nil,
        thinkingStartedAt: [String: Date] = [:],
        questionAboveBox: UserQuestion? = nil,
        isPending: (ToolCallItem, String) -> Bool = { _, _ in false }
    ) -> [TranscriptItem] {
        let visible = messages.filter { $0.role != .tool }
        let lastID = visible.last?.id
        // Only the newest answer can have work under way, and only while the session works.
        let workingID = state == .idle ? nil : visible.last(where: { $0.role == .assistant })?.id
        // Fold sub-agent calls across messages and activity boundaries before look coalescing.
        let folded = foldTools(in: visible, workingID: workingID, isPending: isPending)
        var items: [TranscriptItem] = []
        var steps: [TranscriptStep] = []
        var waitingThoughts: [Thought] = []
        var waitingRemarks: [String] = []
        var sources: Set<String> = []
        var sourceBySlot: [Int: String] = [:]
        for (index, slots) in folded.slotsByMessage {
            for slot in slots { sourceBySlot[slot] = visible[index].id }
        }
        var activityID = ""

        func flush() {
            if !waitingThoughts.isEmpty || !waitingRemarks.isEmpty {
                let id = waitingThoughts.first?.id ?? "REMARK_\(steps.count)_\(activityID)"
                steps.append(TranscriptStep(id: id, thoughts: waitingThoughts, remarks: waitingRemarks, sourceMessageIDs: sources))
                sources = []
                waitingThoughts = []
                waitingRemarks = []
            }
            if !steps.isEmpty {
                items.append(.activity(TranscriptActivity(id: "ACTIVITY_\(activityID)", steps: steps)))
                steps = []
            }
        }

        for (index, message) in visible.enumerated() {
            guard message.role == .assistant else {
                flush()
                items.append(.message(message))
                continue
            }

            let topLevelSlots = (folded.slotsByMessage[index] ?? []).filter { folded.directParent[$0] == nil }
            var words = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            // Some agents repeat the entire question as prose alongside the call.
            if let question = questionAboveBox, !words.isEmpty,
               message.toolCalls.contains(where: {
                   ($0.questionID == question.id || $0.questionID == nil && $0.id == question.toolCallID)
                       && isPending($0, message.id)
               }), words.split(whereSeparator: \.isWhitespace) == question.question.split(whereSeparator: \.isWhitespace) {
                words = ""
            }
            let reasoning = message.reasoningContent?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if words.isEmpty, reasoning.isEmpty, topLevelSlots.isEmpty { continue }
            if steps.isEmpty, waitingThoughts.isEmpty, waitingRemarks.isEmpty { activityID = message.id }

            if !reasoning.isEmpty {
                let isRunning = state == .thinking && message.id == lastID && words.isEmpty && message.toolCalls.isEmpty
                sources.insert(message.id)
                waitingThoughts.append(Thought(
                    id: "THOUGHT_\(message.id)",
                    text: reasoning,
                    isRunning: isRunning,
                    seconds: message.thinkingSeconds,
                    startedAt: isRunning ? (thinkingStartedAt[message.id] ?? startedAt) : nil
                ))
            }

            if !words.isEmpty {
                let isFollowed = index + 1 < visible.count && visible[index + 1].role == .assistant
                // A call that waits for a yes counts as well. Only what a sub-agent did stands somewhere else.
                let hasCalls = !topLevelSlots.isEmpty || message.toolCalls.contains { isPending($0, message.id) }
                let isRemark = hasCalls && isFollowed && !steps.isEmpty && isShortRemark(words)
                if isRemark {
                    sources.insert(message.id)
                    waitingRemarks.append(words)
                } else {
                    flush()
                    var prose = message
                    prose.reasoningContent = nil
                    prose.toolCalls = []
                    items.append(.message(prose))
                    activityID = "\(message.id)_TOOLS"
                }
            }

            for slot in topLevelSlots {
                sources.insert(message.id)
                var children = folded.childrenByParent[slot] ?? []
                while let child = children.popLast() {
                    if let id = sourceBySlot[child] { sources.insert(id) }
                    children += folded.childrenByParent[child] ?? []
                }
                let tool = folded.tools[slot]
                let subAgents = (folded.childrenByParent[slot] ?? []).isEmpty
                    ? []
                    : buildSubAgents(rootSlot: slot, tools: folded.tools, childrenByParent: folded.childrenByParent)
                let isLook = StepWords.isLook(tool.name) && subAgents.isEmpty
                if isLook, waitingRemarks.isEmpty, var last = steps.last,
                   !last.tools.isEmpty, last.tools.allSatisfy({ StepWords.isLook($0.name) }),
                   last.subAgents.isEmpty {
                    last.tools.append(tool)
                    last.sourceMessageIDs.formUnion(sources)
                    last.thoughts += waitingThoughts
                    if tool.status == .running { last.startedAt = startedAt }
                    steps[steps.count - 1] = last
                } else {
                    let isStepRunning = tool.status == .running || subAgents.contains(where: \.isRunning)
                    steps.append(TranscriptStep(
                        id: "STEP_\(message.id)_\(tool.id)",
                        tools: [tool],
                        thoughts: waitingThoughts,
                        remarks: waitingRemarks,
                        subAgents: subAgents,
                        startedAt: isStepRunning ? startedAt : nil,
                        sourceMessageIDs: sources
                    ))
                }
                waitingThoughts = []
                waitingRemarks = []
                sources = []
            }
        }

        // A thought under way is a line of its own with a clock.
        if let running = waitingThoughts.last, running.isRunning, let lastID {
            let earlier = waitingThoughts.dropLast()
            waitingThoughts = []
            if !earlier.isEmpty {
                steps.append(TranscriptStep(
                    id: earlier[0].id, thoughts: Array(earlier), sourceMessageIDs: sources.subtracting([lastID])
                ))
            }
            steps.append(TranscriptStep(
                id: running.id, thoughts: [running], remarks: waitingRemarks, startedAt: running.startedAt,
                sourceMessageIDs: earlier.isEmpty ? sources : [lastID]
            ))
            waitingRemarks = []
        }

        flush()
        return items
    }

    private struct ToolKey: Hashable {
        let turnIndex: Int
        let id: String
    }

    private struct FoldedTools {
        let tools: [ToolCallItem]
        let slotsByMessage: [Int: [Int]]
        let directParent: [Int: Int]
        let childrenByParent: [Int: [Int]]
    }

    private static func isOpen(_ tool: ToolCallItem) -> Bool {
        [.running, .pendingApproval, .waitingAnswer].contains(tool.status)
    }

    private static func foldTools(
        in visible: [ChatMessage],
        workingID: String?,
        isPending: (ToolCallItem, String) -> Bool
    ) -> FoldedTools {
        var rawTools: [ToolCallItem] = []
        var turnBySlot: [Int] = []
        var isFromWorking: [Bool] = []
        var slotsByMessage: [Int: [Int]] = [:]
        var idToSlot: [ToolKey: Int] = [:]
        var pendingParentByKey: [ToolKey: String] = [:]
        var workingParentLinks: [ToolKey] = []
        var turnIndex = 0

        for (index, message) in visible.enumerated() {
            // Reset tool-ID scoping on each user turn while keeping steer/assistant in the same turn.
            if message.role == .user {
                turnIndex += 1
                continue
            }
            guard message.role == .assistant else { continue }
            var messageSlots: [Int] = []
            let inWorking = message.id == workingID
            for tool in message.toolCalls {
                let key = ToolKey(turnIndex: turnIndex, id: tool.id)
                if isPending(tool, message.id) {
                    if let parentID = tool.parentCallID, parentID != tool.id {
                        if pendingParentByKey[key] == nil {
                            pendingParentByKey[key] = parentID
                        }
                        if inWorking {
                            workingParentLinks.append(ToolKey(turnIndex: turnIndex, id: parentID))
                        }
                    }
                    continue
                }
                let slot = rawTools.count
                rawTools.append(tool)
                turnBySlot.append(turnIndex)
                isFromWorking.append(inWorking)
                messageSlots.append(slot)
                if idToSlot[key] == nil {
                    idToSlot[key] = slot
                }
                if inWorking, let parentID = tool.parentCallID, parentID != tool.id {
                    workingParentLinks.append(ToolKey(turnIndex: turnIndex, id: parentID))
                }
            }
            if !messageSlots.isEmpty {
                slotsByMessage[index] = messageSlots
            }
        }

        var directParent: [Int: Int] = [:]
        for slot in rawTools.indices {
            let raw = rawTools[slot]
            guard let parentID = raw.parentCallID,
                  parentID != raw.id,
                  let parentSlot = idToSlot[ToolKey(turnIndex: turnBySlot[slot], id: parentID)],
                  parentSlot != slot else { continue }
            directParent[slot] = parentSlot
        }

        // Break parent cycles so every tool in a malformed loop remains visible at top level.
        var cycleSlots: Set<Int> = []
        var visitState = Array(repeating: 0, count: rawTools.count)
        for start in rawTools.indices where visitState[start] == 0 {
            var stack: [Int] = []
            var current: Int? = start
            while let node = current {
                if visitState[node] == 2 { break }
                if visitState[node] == 1 {
                    if let first = stack.firstIndex(of: node) {
                        cycleSlots.formUnion(stack[first...])
                    }
                    break
                }
                visitState[node] = 1
                stack.append(node)
                current = directParent[node]
            }
            for node in stack {
                visitState[node] = 2
            }
        }
        for slot in cycleSlots {
            directParent.removeValue(forKey: slot)
        }

        var childrenByParent: [Int: [Int]] = [:]
        for slot in rawTools.indices {
            if let parentSlot = directParent[slot] {
                childrenByParent[parentSlot, default: []].append(slot)
            }
        }

        // Keep open ancestors and open sibling steps live whenever workingID holds a descendant.
        var isActiveAncestor = Array(repeating: false, count: rawTools.count)
        if workingID != nil {
            var activeQueue = workingParentLinks
            var visitedKeys: Set<ToolKey> = []
            while let key = activeQueue.popLast() {
                guard visitedKeys.insert(key).inserted else { continue }
                if let slot = idToSlot[key] {
                    isActiveAncestor[slot] = true
                    if let parentSlot = directParent[slot] {
                        activeQueue.append(ToolKey(turnIndex: turnBySlot[parentSlot], id: rawTools[parentSlot].id))
                    } else if !cycleSlots.contains(slot),
                              let parentID = rawTools[slot].parentCallID,
                              parentID != rawTools[slot].id,
                              idToSlot[ToolKey(turnIndex: turnBySlot[slot], id: parentID)] == nil {
                        activeQueue.append(ToolKey(turnIndex: turnBySlot[slot], id: parentID))
                    }
                } else if let parentID = pendingParentByKey[key] {
                    activeQueue.append(ToolKey(turnIndex: key.turnIndex, id: parentID))
                }
            }
        }

        var staysOpen = isFromWorking
        var worklist: [Int] = []
        for slot in rawTools.indices where isActiveAncestor[slot] && isOpen(rawTools[slot]) {
            staysOpen[slot] = true
            worklist.append(slot)
        }
        // Propagate only through open parents so stale children under completed helpers still end.
        var expanded = Array(repeating: false, count: rawTools.count)
        while let parentSlot = worklist.popLast() {
            guard !expanded[parentSlot] else { continue }
            expanded[parentSlot] = true
            for childSlot in childrenByParent[parentSlot] ?? [] where isOpen(rawTools[childSlot]) {
                staysOpen[childSlot] = true
                worklist.append(childSlot)
            }
        }

        let tools = rawTools.indices.map { slot in
            staysOpen[slot] ? rawTools[slot] : ended(rawTools[slot])
        }

        return FoldedTools(
            tools: tools,
            slotsByMessage: slotsByMessage,
            directParent: directParent,
            childrenByParent: childrenByParent
        )
    }

    private static func buildSubAgents(
        rootSlot: Int,
        tools: [ToolCallItem],
        childrenByParent: [Int: [Int]]
    ) -> [TranscriptSubAgent] {
        let rootTool = tools[rootSlot]
        let parentStopped = StepWords.isStopped(rootTool)

        func partition(_ slot: Int) -> (directTools: [ToolCallItem], childHelpers: [Int]) {
            var direct: [ToolCallItem] = []
            var helpers: [Int] = []
            // Only "helper" calls become sub-agents; non-helper intermediates stay as tool steps.
            var stack = Array((childrenByParent[slot] ?? []).reversed())
            while let child = stack.popLast() {
                if tools[child].name == "helper" {
                    helpers.append(child)
                } else {
                    direct.append(tools[child])
                    for grandChild in (childrenByParent[child] ?? []).reversed() {
                        stack.append(grandChild)
                    }
                }
            }
            return (direct, helpers)
        }

        func title(for slot: Int, directTools: [ToolCallItem]) -> String {
            let helper = tools[slot]
            if let name = trimmedNonEmpty(helper.helperName) { return name }
            if let childName = directTools.compactMap({ trimmedNonEmpty($0.helperName) }).first { return childName }
            if let task = trimmedNonEmpty(helper.parsedArguments["task"] as? String) {
                return StepWords.shortCommand(task)
            }
            return Copy.Screen.labelOtherAgent // words: draft
        }

        var result: [TranscriptSubAgent] = []
        var seenIDCounts: [String: Int] = [:]
        var stack: [(slot: Int, depth: Int, isRoot: Bool, parts: (directTools: [ToolCallItem], childHelpers: [Int]))] = []

        let rootParts = partition(rootSlot)
        if !rootParts.directTools.isEmpty {
            stack.append((slot: rootSlot, depth: 0, isRoot: true, parts: rootParts))
        } else {
            for childHelper in rootParts.childHelpers.reversed() {
                stack.append((slot: childHelper, depth: 0, isRoot: false, parts: partition(childHelper)))
            }
        }

        while let frame = stack.popLast() {
            let helper = tools[frame.slot]
            let stopped = parentStopped && (
                (!frame.isRoot && StepWords.isStopped(helper))
                || frame.parts.directTools.contains(where: StepWords.isStopped)
            )
            let baseID = frame.isRoot ? "AGENT_\(helper.id)_SELF" : "AGENT_\(helper.id)"
            let seenCount = seenIDCounts[baseID, default: 0]
            seenIDCounts[baseID] = seenCount + 1
            let agentID = seenCount == 0 ? baseID : "\(baseID)_\(seenCount)"
            result.append(TranscriptSubAgent(
                id: agentID,
                title: title(for: frame.slot, directTools: frame.parts.directTools),
                helper: helper,
                tools: frame.parts.directTools,
                depth: frame.depth,
                stoppedWithParent: stopped,
                showsHelperDetails: !frame.isRoot
            ))
            for childHelper in frame.parts.childHelpers.reversed() {
                stack.append((slot: childHelper, depth: frame.depth + 1, isRoot: false, parts: partition(childHelper)))
            }
        }
        return result
    }

    private static func trimmedNonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    /// A step that still says it is open although nothing works on it any more, for instance
    /// because the Mac was switched off in the middle of it. What it had written stays.
    private static func ended(_ tool: ToolCallItem) -> ToolCallItem {
        guard isOpen(tool) else { return tool }
        var tool = tool
        tool.status = .rejected
        tool.output = ["Interrupted.", tool.output].compactMap(\.self).joined(separator: "\n")
        return tool
    }

    /// One plain sentence between two tools belongs to the step it announces.
    private static func isShortRemark(_ text: String) -> Bool {
        guard text.count <= 160, !text.contains("\n"), !text.contains("```") else { return false }
        return !["#", "- ", "* ", "> "].contains { text.hasPrefix($0) }
    }

    /// What it said before it asked for this approval, to tell why it wants the change.
    static func reason(for approval: ApprovalRequest, in messages: [ChatMessage]) -> String? {
        guard let index = messages.lastIndex(where: { message in
            message.toolCalls.contains { $0.id == approval.toolCallID }
        }) else { return nil }
        for (position, message) in messages[...index].enumerated().reversed() {
            guard message.role == .assistant else {
                if message.role == .tool { continue }
                return nil
            }
            // Words from before another change or command were about that one.
            if position < index, message.toolCalls.contains(where: { !StepWords.isLook($0.name) }) { return nil }
            let words = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            if words.isEmpty { continue }
            let last = words.components(separatedBy: "\n\n").last ?? words
            return last.count <= 400 && !last.contains("```") ? last : nil
        }
        return nil
    }
}
