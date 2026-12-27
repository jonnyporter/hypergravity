import AppKit
import SwiftUI
import XCTest

/// The states of the chooser, drawn without a window. Run through picture-book.sh --chooser. All names are made up here.
extension PictureBookTests {
    func testChooser() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_CHOOSER_PICTURES"] else { return }
        try Self.registerFonts()
        let folder = URL(fileURLWithPath: path)
        // How large the letters are is settled once for a whole run.
        let isLarge = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large"
        for sample in ChooserSample.all {
            for look in sample.looks where look.isLarge == isLarge {
                try autoreleasepool {
                    let page = look.isPhone ? AnyView(PhonePicture(sample: sample, look: look)) : AnyView(MacPicture(sample: sample, look: look))
                    try draw(page, to: folder.appendingPathComponent("\(sample.name)-\(look.rawValue).png"), light: look == .light)
                }
            }
        }
    }

    /// The places outside of the message box, each in its real screen.
    func testChooserForms() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_CHOOSER_PICTURES"] else { return }
        try Self.registerFonts()
        let folder = URL(fileURLWithPath: path)
        let isLarge = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large"
        let known = ChooserSample.everybody
        let client = APIClient(config: ConnectionConfig(macName: "Studio", lanURL: "http://127.0.0.1:1", token: "test"))
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)), login: LoginItem(keeper: keeper))
        app.setClientForTesting(client)
        app.setOverviewForTesting(models: known.models, agents: known.agents)
        app.setWorkersForTesting(nil, support: .supported)
        let session = SessionSummary(
            id: "one", title: "Plan the autumn trip", workspacePath: "/work/harbor", agentID: "claude", modelID: "default", createdAt: "", updatedAt: ""
        )
        let plan = GroupSummary(id: "draft", title: "Weekend deliveries", parts: [
            .init(id: "dates", title: "Calculate local dates", agentID: "codex", modelID: "gpt-6.3-astra", touches: ["Shipping/Delivery.swift"]),
            .init(id: "tests", title: "Write the tests", agentID: Worker.local, modelID: "m1", touches: ["Tests/DeliveryTests.swift"], after: ["dates"]),
        ])
        let spec = RuleSpec(
            id: "news", name: "Morning news", sentence: "Every morning at 8, read what is new and tell me what matters",
            place: RuleWhere(projectPath: "/work/harbor"), who: RuleWho(agent: "claude", model: "sonnet", effort: "high")
        )
        let rule = RuleEditorView(
            model: RuleEditorModel(client: client, projectPath: "/work/harbor", editing: RuleDetail(id: "news", spec: spec)), onBack: {}, onSaved: { _ in },
            workers: ChooserSource(known: known)
        )
        let limit = try JSONDecoder().decode(Work.self, from: Data("""
        {"state": "needs_you", "why": "limit", "line": "Claude Code limit resets at 4:00 PM, Codex has 44% left",
         "next": {"do": "switch", "title": "Use Codex", "agent": "codex"}, "also": [{"do": "wait", "title": "Resume at 4:00 PM"},
         {"do": "clean_switch", "title": "Clean handover", "agent": "codex"}]}
        """.utf8))
        let row = try XCTUnwrap(WorkRow(limit, now: .init(run: .ended(RunEnding(run: LastRun(outcome: .completed), steps: [], updatedAt: nil)))))
        let pages: [(String, CGFloat, AnyView)] = [
            ("form-compare", 520, AnyView(StartRaceSheet(
                projectPath: "/work/harbor", initialPrompt: "Find out why the orders of Sunday arrive on Monday", current: session.worker, isGitRepo: true
            ) { _ in })),
            ("form-plan", 700, AnyView(PlanGroupSection(session: session, example: plan).padding(24))),
            ("form-rule", 700, AnyView(rule.frame(height: 1500))),
            ("form-rule-phone", 390, AnyView(rule.frame(height: 1700))),
            ("form-limit", 760, AnyView(WorkRowView(row: row) { _ in }.padding(24))),
        ]
        for (name, width, page) in pages {
            try autoreleasepool {
                try draw(
                    page.frame(width: width).environment(app).environment(WindowModel()).macLook(),
                    to: folder.appendingPathComponent("\(name)\(isLarge ? "-large" : "").png"), light: false
                )
            }
        }
    }

    private func draw(_ page: some View, to file: URL, light: Bool) throws {
        let host = NSHostingView(rootView: page)
        host.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
        host.frame = NSRect(origin: .zero, size: host.fittingSize)
        // Never shown. A list only scrolls to the chosen one when it stands somewhere.
        let surface = NSWindow(contentRect: host.bounds, styleMask: .borderless, backing: .buffered, defer: true)
        surface.isReleasedWhenClosed = false
        surface.contentView = host
        defer { surface.contentView = nil }
        for _ in 0..<6 {
            host.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        }
        let size = host.bounds.size
        let image = try XCTUnwrap(NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2), bitsPerSample: 8, samplesPerPixel: 4,
            hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
        ))
        image.size = size
        host.cacheDisplay(in: host.bounds, to: image)
        try XCTUnwrap(image.representation(using: .png, properties: [:])).write(to: file)
    }
}

enum ChooserPictureLook: String {
    case mac, light, large, phone
    case phoneLarge = "phone-large"

    var isPhone: Bool { self == .phone || self == .phoneLarge }
    var isLarge: Bool { self == .large || self == .phoneLarge }
}

struct ChooserSample {
    let name: String
    var looks: [ChooserPictureLook] = [.mac]
    var known = ModelChoices.Known()
    var chosen: [Worker] = []
    var rules = ModelChoices.Rules()
    var effort = ReasoningEffort.medium
    var isFast = false
    var length = 0
    var efforts: [String: [ReasoningEffort]] = [:]
    var extras: (ModelChoices.Who) -> [String] = { _ in [] }
    var below: String?
    var change: (inout ModelChooserState, ModelChoices) -> Void = { _, _ in }

    static let now = Date()

    private static func usage(_ name: String, _ used: Double, _ hours: Double) -> AgentInfo.Usage {
        .init(name: name, used: used, resetsAt: now.timeIntervalSince1970 + hours * 3600)
    }

    private static let five: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max]

    static func claude(_ usage: [AgentInfo.Usage]? = nil) -> AgentInfo {
        AgentInfo(id: "claude", name: "Claude Code", models: [
            .init(id: "default", name: "Its default", efforts: five, standsFor: "Opus 5.6"),
            .init(id: "sonnet", name: "Sonnet 5.6", efforts: five, purpose: "Sonnet 5.6 · Best for everyday tasks"),
            .init(id: "fable", name: "Fable 5.2", efforts: five, purpose: "Fable 5.2 · Most capable for your hardest and longest-running tasks"),
            .init(id: "haiku", name: "Haiku 5.5", efforts: [], purpose: "Haiku 5.5 · Fastest for quick answers"),
        ], defaultModel: "default", usage: usage ?? [self.usage("5 hours", 0.18, 3.2), self.usage("Week", 0.41, 70)], plan: "Max")
    }

    static func codex(_ usage: [AgentInfo.Usage]? = nil) -> AgentInfo {
        let fast = "2x speed, increased usage"
        return AgentInfo(id: "codex", name: "Codex", models: [
            .init(id: "gpt-6.3-astra", name: "GPT-6.3-Astra", efforts: five, defaultEffort: .medium, fastDescription: fast,
                  purpose: "Frontier model for complex coding, research, and real-world work."),
            .init(id: "gpt-6.3-astra-mini", name: "GPT-6.3-Astra-Mini", efforts: five, purpose: "Small, fast, and cost-efficient model for simpler tasks."),
            .init(id: "gpt-6.2-luna", name: "GPT-6.2-Luna", efforts: [.low, .medium, .high], purpose: "Strong model for everyday work."),
            .init(id: "gpt-6-codex", name: "GPT-6-Codex", efforts: five, purpose: "Optimized for long-running agentic coding."),
            .init(id: "gpt-6-spark", name: "GPT-6-Codex-Spark", efforts: [.low, .medium, .high], purpose: "Ultra-fast coding model."),
            .init(id: "a", name: "GPT-6", isOlder: true), .init(id: "b", name: "GPT-5.4", isOlder: true),
            .init(id: "c", name: "GPT-5.4-Mini", isOlder: true), .init(id: "d", name: "GPT-5.2-Codex", isOlder: true),
        ], defaultModel: "gpt-6.3-astra", usage: usage ?? [self.usage("5 hours", 0.26, 2), self.usage("Week", 0.56, 98)], plan: "Pro")
    }

    static let gemini = AgentInfo(id: "antigravity", name: "Antigravity", models: [
        .init(id: "neon", name: "Gemini 4 Neon", efforts: [.low, .high]), .init(id: "helium", name: "Gemini 4 Helium", efforts: [.low, .medium, .high]),
    ], defaultModel: "neon", usage: [usage("Week", 0.93, 26)])

    static let away = [
        AgentInfo(id: "copilot", name: "GitHub Copilot", state: .signedOut, signInOn: ["mac", "phone"]),
        AgentInfo(id: "grok", name: "Grok", state: .missing), AgentInfo(id: "opencode", name: "OpenCode", state: .missing),
        AgentInfo(id: "pi", name: "Pi", state: .missing), AgentInfo(id: "kimi", name: "Kimi", state: .missing),
    ]

    private static func model(_ id: String, _ name: String, _ gigabytes: Double, loaded: Bool = false, fit: ModelFit? = .yes, line: String? = nil,
                              state: ModelState? = nil, download: String? = nil) -> ModelInfo {
        ModelInfo(
            id: id, displayName: name, architecture: "qwen3", paramsLabel: "", quantFormat: "MLX 4bit", sizeBytes: Int64(gigabytes * 1_000_000_000),
            loaded: loaded, fitsInMemory: fit != .no, contextMax: 262_144, contextAuto: 65_536, contextPossible: 262_144,
            contextMemory: [
                ContextMemory(tokens: 32_768, bytes: 19_000_000_000), ContextMemory(tokens: 65_536, bytes: 21_000_000_000),
                ContextMemory(tokens: 131_072, bytes: 26_000_000_000), ContextMemory(tokens: 262_144, bytes: 35_000_000_000),
            ],
            state: state, line: line, fit: fit, downloadID: download
        )
    }

    static let local: [ModelInfo] = [
        model("m1", "Qwen3 Coder Next 80B", 45.1, loaded: true), model("m2", "Gemma 4 31B", 18.4), model("m3", "Gemma 4 12B", 7.6),
        model("m4", "GPT-OSS 120B", 65.3, fit: .tight, line: "Fits when other apps are closed"), model("m5", "GPT-OSS 20B", 12.1), model("m6", "Qwen3.5 35B", 20.4),
        model("m7", "Qwen3.5 9B", 6.0), model("m8", "Devstral 2 24B", 14.2), model("m9", "Mistral Small 4", 14.3), model("m10", "Llama 4 Scout", 61.1, fit: .tight),
        model("m11", "Phi-5 Mini", 2.4), model("m12", "Granite 4.1 30B", 17.7), model("m13", "GLM 5 Air", 58.9, fit: .tight),
        model("m14", "DeepSeek R2 Distill 14B", 8.9), model("m15", "Kimi K3", 540, fit: .no), model("m16", "DeepSeek V4", 380, fit: .no),
        model("m17", "Qwen3 235B", 132, fit: .no),
    ]

    private static let memory = MemoryShare(total: 128, model: 45, free: 31)
    static let everybody = ModelChoices.Known(agents: [claude(), codex(), gemini] + away, models: local, memory: memory)
    private static let astra = Worker(agentID: "codex", modelID: "gpt-6.3-astra")
    private static let opus = Worker(agentID: "claude", modelID: "default")

    static var all: [ChooserSample] {
        var recent = everybody
        recent.recent = [astra, Worker(agentID: "claude", modelID: "sonnet"), opus, Worker(modelID: "m1"), Worker(agentID: "antigravity", modelID: "neon")]
        let long = "Qwen3-Coder-Next-80B-A3B-Instruct-Abliterated-MLX-DWQ-4bit-v2"
        var names = ModelChoices.Known(agents: [AgentInfo(
            id: "claude:work", name: "Claude Code", models: claude().models + [.init(id: "x", name: "Claude Opus 5.6 with a very long name for a million words", purpose: "Opus with a longer memory")],
            defaultModel: "default", usage: claude().usage, kind: .account, parentID: "claude", label: "Studio North, Accounts and Billing"
        )], models: [model("long", long, 45.1), model("long2", "bartowski/" + long + ".gguf", 45.1, loaded: true)], memory: memory)
        names.agents.append(codex())
        let used = ModelChoices.Known(agents: [
            claude([usage("5 hours", 1, 1.4), usage("Week", 0.62, 70)]), codex([]), gemini,
        ], models: Array(local.prefix(4)), memory: memory)
        return [
            ChooserSample(name: "codex", looks: [.mac, .light, .large, .phone, .phoneLarge], known: recent, chosen: [astra]),
            ChooserSample(name: "claude", looks: [.mac, .phone], known: everybody, chosen: [opus], effort: .high),
            ChooserSample(name: "older", known: everybody, chosen: [Worker(agentID: "codex", modelID: "c")], effort: .high),
            ChooserSample(name: "local", looks: [.mac, .large, .phone, .phoneLarge], known: everybody, chosen: [Worker(modelID: "m12")], efforts: ["m12": [.none, .on]],
                          extras: { $0 == .thisMac ? [Copy.Screen.labelModelsAndMemory] : [] }),
            ChooserSample(name: "length", looks: [.mac, .phone], known: everybody, chosen: [Worker(modelID: "m1")], effort: .none, length: 131_072,
                          efforts: ["m1": [.none, .low, .medium, .high]], change: { state, _ in state.showsLength = true }),
            ChooserSample(name: "recent", looks: [.mac, .phone], known: recent, chosen: [opus], change: { state, all in state.look(at: .recent, all) }),
            ChooserSample(name: "search", looks: [.mac, .phone], known: recent, chosen: [astra], change: { state, all in state.type("mini", all) }),
            ChooserSample(name: "search-many", known: recent, chosen: [astra], change: { state, all in state.type("5", all) }),
            ChooserSample(name: "search-none", known: recent, chosen: [astra], change: { state, all in state.type("zebra", all) }),
            ChooserSample(name: "used-up", looks: [.mac, .phone], known: used, chosen: [Worker(agentID: "claude", modelID: "sonnet")]),
            ChooserSample(name: "sign-in", looks: [.mac, .phone], known: everybody, chosen: [astra], change: { state, all in state.look(at: .agent("copilot"), all) }),
            ChooserSample(name: "working", looks: [.mac, .phone], known: everybody, chosen: [opus], rules: .init(isWorking: true),
                          extras: { $0 == .agent("claude") ? [Copy.Workers.cleanHandOver] : [] }, below: Copy.Workers.startRace,
                          change: { state, all in state.look(at: .agent("codex"), all) }),
            ChooserSample(name: "running", known: everybody, chosen: [opus], extras: { $0 == .agent("claude") ? [] : [Copy.Workers.cleanHandOver] },
                          below: Copy.Workers.startRace, change: { state, all in state.look(at: .agent("codex"), all) }),
            ChooserSample(name: "long-names", looks: [.mac, .phone], known: names, chosen: [Worker(modelID: "long")], efforts: ["long": [.none, .low, .medium, .high]]),
            ChooserSample(name: "long-agent", known: names, chosen: [Worker(agentID: "claude:work", modelID: "x")]),
            ChooserSample(name: "one-agent", looks: [.mac, .phone], known: .init(agents: [claude()]), chosen: [opus], rules: .init(takesModels: false)),
            ChooserSample(name: "nothing", looks: [.mac, .phone], known: .init(agents: away, noModels: "No models found on this Mac yet."), chosen: []),
            ChooserSample(name: "opening", looks: [.mac, .phone], known: .init(), chosen: [astra]),
            ChooserSample(name: "compare", looks: [.mac, .phone], known: everybody, chosen: [opus, astra], rules: RaceDraft.rules, effort: .high),
            ChooserSample(name: "menu-bar", known: everybody, chosen: [Worker(modelID: "m1")], rules: .init(takesAgents: false), extras: { _ in [Copy.Screen.labelModelsAndMemory] }),
            ChooserSample(name: "rule-any", looks: [.mac, .phone], known: everybody, chosen: [Worker(modelID: Worker.anyModel)], rules: .init(takesAnyModel: true)),
        ]
    }
}

private extension ChooserSample {
    var choices: ModelChoices { ModelChoices(known, chosen: chosen, rules: rules) }

    var dials: ModelDials {
        var dials = ModelDials(
            chosen.first, models: known.models, agents: known.agents, localEfforts: efforts,
            effort: .constant(effort), length: .constant(length), isFast: .constant(isFast), isWorking: rules.isWorking
        )
        // Outside of a message box there is only the level, and where a model is loaded not even that.
        if rules.most > 1 || rules.takesAnyModel || !rules.takesAgents {
            dials = ModelDials()
            guard rules.takesAgents else { return dials }
            dials.levels = choices.levels(efforts)
            dials.effort = .constant(effort)
        }
        return dials
    }

    var desk: ChooserDesk {
        var desk = ChooserDesk()
        desk.extras = { who in extras(who).map { ChooserDesk.Extra(title: $0, isAble: !rules.isWorking) {} } }
        desk.below = below.map { ChooserDesk.Extra(title: $0, icon: .race, isAble: !rules.isWorking) {} }
        return desk
    }

    var state: ModelChooserState {
        let choices = choices
        var state = ModelChooserState.opened(choices)
        change(&state, choices)
        return state
    }

    var words: ChosenWords {
        chosen.first.map {
            ChosenWords(model: $0.modelName(models: known.models, agents: known.agents), levels: dials.levels, effort: effort, isFast: isFast)
        } ?? ChosenWords(model: Copy.Box.worker)
    }
}

/// The chooser as it stands over the message box, with the button that opened it.
private struct MacPicture: View {
    let sample: ChooserSample
    let look: ChooserPictureLook

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ModelChooser(sample.choices, dials: sample.dials, desk: sample.desk, state: sample.state, onTake: { _ in }, onClose: {})
                .background(HG.background)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(HG.rule, lineWidth: 1) }
            MessageBox(prompt: "Message the agent", text: .constant(""), pictures: .constant([]), onSend: {}) {
                ChoiceButton(choice: .mode, title: "Agent", label: "Mode") { _ in EmptyView() }
                ChoiceButton(choice: .worker, title: "", words: sample.words, label: "Worker", isBare: true) { _ in EmptyView() }
                ChoiceButton(choice: .folder, title: "harbor", label: "Folder") { _ in EmptyView() }
            } actions: { SendButton(isFilled: false) {} }
            .environment(WindowModel())
        }
        .frame(width: ModelChooser.width)
        .padding(24)
        .macLook()
        .environment(\.colorScheme, look == .light ? .light : .dark)
    }
}

/// The sheet over a page, on a phone that is 390 wide.
private struct PhonePicture: View {
    let sample: ChooserSample
    let look: ChooserPictureLook

    var body: some View {
        let height = ModelChooserSheet.height(sample.choices, dials: sample.dials, desk: sample.desk, scale: look == .phoneLarge ? 1.35 : 1)
        ZStack(alignment: .bottom) {
            VStack(alignment: .leading, spacing: 14) {
                Text("harbor").type(.label).foregroundStyle(HG.muted)
                Text("Sort the photos of the boat trip").type(.sheetTitle).foregroundStyle(HG.ink)
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 70)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(HG.background)
            .overlay(Color.black.opacity(0.45))
            ModelChooserSheet(sample.choices, dials: sample.dials, desk: sample.desk, state: sample.state) { _ in }
                .frame(height: min(height, 760))
                .padding(.bottom, 34)
                .background(HG.raised)
                .overlay(alignment: .top) { Capsule().fill(HG.dim).frame(width: 36, height: 5).padding(.top, 6) }
                .clipShape(UnevenRoundedRectangle(topLeadingRadius: 28, topTrailingRadius: 28))
        }
        .frame(width: 390, height: 844)
        .environment(\.colorScheme, .dark)
        .environment(\.dynamicTypeSize, look == .phoneLarge ? .accessibility2 : .large)
    }
}
