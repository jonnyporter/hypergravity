import Foundation
import Testing
@testable import Shared

/// What a phone reads from a code, and what it keeps.
struct PairingTests {
    private let one = Base64URL.encodeNoPad(Data(repeating: 7, count: 32))
    private let two = Base64URL.encodeNoPad(Data(repeating: 9, count: 32))
    private let three = Base64URL.encodeNoPad(Data(repeating: 11, count: 32))

    /// As `new_pairing_code` in the helper writes it.
    private var link: String {
        "hypergravity://pair?lan=http%3A//192.168.1.24%3A8765&tailscale=&name=Work%20%26%20Play&server_id=mac-1"
            + "&mac=\(one)&invite=\(two)&token=0&relay=https%3A//relay.example&place=room-0123456789abcdef&proof=\(three)"
    }

    @Test func theCode() throws {
        let config = try #require(ConnectionConfig.parsePairingURI(link))
        #expect(config.macName == "Work & Play")
        #expect(config.lanURL == "http://192.168.1.24:8765")
        #expect(config.tailscaleURL == nil)
        #expect(config.serverID == "mac-1")
        #expect(config.wormholeURL == "https://relay.example")
        #expect(config.wormholeKey == three)
        #expect(config.keys?.mac == Data(repeating: 7, count: 32))
        #expect(config.keys?.secret == Data(repeating: 9, count: 32))
        #expect(config.isConfigured)
        #expect(!config.isThisMac)
        #expect(ActiveRoute.allCases.filter(config.isSetUp) == [.lan, .wormhole])
        #expect(!ConnectionConfig.isFromOldMac(link))
    }

    @Test func codesThatAreNotWhole() {
        for part in ["&mac=\(one)", "&invite=\(two)", "&proof=\(three)"] {
            #expect(ConnectionConfig.parsePairingURI(link.replacingOccurrences(of: part, with: "")) == nil, "\(part)")
        }
        #expect(ConnectionConfig.parsePairingURI(link + "&mac=\(three)") == nil)
        #expect(ConnectionConfig.parsePairingURI(link.replacingOccurrences(of: one, with: String(one.dropLast()))) == nil)
    }

    @Test func aCodeFromAnOldMac() {
        let old = "hypergravity://pair?lan=http://192.168.1.24:8765&tailscale=&token=abc&name=Mac&server_id=mac-1"
        #expect(ConnectionConfig.parsePairingURI(old) == nil)
        #expect(ConnectionConfig.isFromOldMac(old))
        #expect(!ConnectionConfig.isFromOldMac("https://example.com/?token=abc"))
    }

    @Test func theKeyOfAnOlderVersionOpensNothing() {
        let before = ConnectionConfig(macName: "Mac", lanURL: "http://192.168.1.24:8765", token: "abc")
        #expect(!before.isConfigured)
        #expect(before.keys == nil)
    }

    @Test func parsesMinimalComputerHealthAndOS() throws {
        let minimalJSON = Data("""
        {"server_id":"box-1","hostname":"Tower","version":"0.1.0","os":"windows","arch":"x86_64","model_stream":1}
        """.utf8)
        let health = try JSONDecoder().decode(HealthResponse.self, from: minimalJSON)
        #expect(health.status == "ok")
        #expect(health.app == "Hypergravity")
        #expect(health.serverID == "box-1")
        #expect(health.hostname == "Tower")
        #expect(health.os == "windows")
        #expect(health.arch == "x86_64")
        #expect(health.modelStream == 1)

        #expect(MacWords.kind("Tower", os: "windows") == "PC")
        #expect(MacWords.kind("devbox", os: "linux") == "computer")
        #expect(MacWords.kind("workstation", os: nil) == "computer")
        #expect(MacWords.kind("Sams-MacBook-Pro", os: "darwin") == "MacBook")
        #expect(MacWords.kind("Studio", os: "darwin") == "Mac")
    }

    @Test func phoneUsesTheComputerNameOrANeutralFallback() {
        for platform: String? in ["darwin", "windows", "linux", nil] {
            var config = ConnectionConfig(macName: "Mac", lanURL: "", token: "")
            config.hostOS = platform
            for placeholder in ["", "Mac", "My Mac", "This Mac", "Computer"] {
                config.macName = placeholder
                #expect(config.resolvedTitle == "Your computer")
            }
            config.macName = "  Sam’s Mac mini  "
            #expect(config.resolvedTitle == "Sam’s Mac mini")
            #expect(ConnectionIssue.needsLocalNetwork(macName: config.macName, hostOS: platform).title == "Can’t reach your computer from here")
            #expect(ConnectionIssue.identityMismatch(macName: config.macName, hostOS: platform).title == "Can’t verify your computer")
        }
    }

    @Test func pairingAndControlExplainTheComputer() {
        for line in [Copy.Screen.labelRunAgentsAndModelsOnYourMac, Copy.FirstStart.pairMacRequirement,
                     ScreenWords.controlReady, ScreenWords.viewOnly, Copy.Cloud.mac,
                     Copy.Models.placeAccessHelp(forDrive: false, on: .phone)] {
            #expect(line.contains("computer"))
            #expect(!line.contains("Mac"))
        }
    }

    @Test func plainHTTPStaysOnThisMac() {
        #expect(ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:8765", token: "abc").isThisMac)
        for address in ["http://192.168.1.24:8765", "http://127.0.0.1.example.com:8765", "http://localhost.example:1", ""] {
            #expect(!ConnectionConfig(macName: "Mac", lanURL: address, token: "abc").isThisMac, "\(address)")
        }
    }
}

/// What the relay knows comes up to the screen, and the words for developers don't.
struct RelayProblemTests {
    private let words: [(RelayProblem, String)] = [
        (.macNotThere, "Your computer isn’t connected to the relay."),
        (.tooManyDevices, "Too many devices are connected to the relay."),
        (.keyRefused, "The relay rejected this pairing key. Scan the QR code on your computer to pair again."),
        (.replyTooLarge, "The response from your computer is too large for the relay."),
    ]

    @Test func itsWordsComeUp() {
        for (problem, words) in words {
            let error = APIError.from(MacChannelError.relay(problem))
            #expect(error.localizedDescription == words)
            guard let issue = ConnectionIssue(error: error, network: nil, config: nil) else {
                // The computer is there then, so the screen stays and shows the words beside what failed.
                #expect(problem == .replyTooLarge)
                continue
            }
            #expect(issue.message.hasPrefix(words))
            #expect(issue.isFixedByPairing == (problem == .keyRefused))
        }
    }

    @Test func theWordsForDevelopersStayAway() {
        for error in [MacChannelError.ended, .timedOut, .closed(code: 1011, reason: "Traceback")] {
            #expect(APIError.from(error).localizedDescription == "Couldn’t reach your computer.")
        }
        #expect(APIError.untrustedServer("Port 80").localizedDescription == "Something else responded instead of your computer.")
    }

    /// Several ways were tried, and a person hears about one of them.
    @Test func whatIsToldFirst() {
        func told(_ errors: APIError...) -> String { APIClient.worst(errors).localizedDescription }
        let quiet = APIError.networkError(""), other = APIError.untrustedServer(""), relay = APIError.relay(.macNotThere)
        #expect(told(quiet, relay) == words[0].1)
        #expect(told(relay, other, quiet) == words[0].1)
        #expect(told(quiet, relay, .unauthorized) == APIError.unauthorized.localizedDescription)
        #expect(told(other, quiet) == quiet.localizedDescription)
        #expect(told(other) == other.localizedDescription)
    }
}

struct HardwareAndMultiComputerIsolationTests {
    @Test func decodesPCHardwareAndFormatsGPUAndVRAM() throws {
        let json = """
        {
          "hostname": "workstation",
          "os": "windows",
          "arch": "x86_64",
          "memory_total_gb": 64.0,
          "memory_used_gb": 21.5,
          "memory_available_gb": 42.5,
          "swap_used_gb": 0.0,
          "hardware": {
            "os": "windows",
            "os_name": "Windows 11",
            "arch": "x86_64",
            "cpu": "AMD Ryzen 9 7950X",
            "memory_unified": false,
            "memory_total_gb": 64.0,
            "memory_used_gb": 21.5,
            "memory_available_gb": 42.5,
            "gpu_name": "NVIDIA GeForce RTX 4090",
            "gpu_vendor": "nvidia",
            "gpu_backend": "cuda",
            "gpu_count": 1,
            "gpu_memory_total_gb": 24.0,
            "gpu_memory_used_gb": 4.2,
            "gpu_memory_available_gb": 19.8,
            "gpus": [
              {
                "name": "NVIDIA GeForce RTX 4090",
                "vendor": "nvidia",
                "backend": "cuda",
                "memory_total_gb": 24.0,
                "memory_used_gb": 4.2,
                "memory_available_gb": 19.8,
                "unified": false
              }
            ]
          }
        }
        """
        let status = try JSONDecoder().decode(ServerStatus.self, from: Data(json.utf8))
        let hw = try #require(status.hardware)
        #expect(status.os == "windows")
        #expect(status.arch == "x86_64")
        #expect(hw.hasDiscreteGPU)
        #expect(hw.hasDiscreteVRAM)
        #expect(HardwareWords.gpuLine(for: hw) == "NVIDIA GeForce RTX 4090 (CUDA)")
        #expect(HardwareWords.heroLine(for: hw) == "RTX 4090, 19.8 of 24 GB VRAM free")
        #expect(HardwareWords.vramLine(for: hw) == "19.8 of 24 GB VRAM free")
        #expect(HardwareWords.memoryLine(for: hw, status: status) == "42.5 of 64 GB RAM free")
        #expect(HardwareWords.systemLine(for: hw) == "AMD Ryzen 9 7950X, Windows 11")
        #expect(HardwareWords.savedSummary(for: hw) == "RTX 4090, 24 GB VRAM, 64 GB RAM")

        let appleSilicon = HardwareInfo(
            os: "darwin",
            osName: "macOS 15.4",
            arch: "arm64",
            cpu: "Apple M3 Max",
            memoryUnified: true,
            memoryTotalGB: 36,
            memoryUsedGB: 17.6,
            memoryAvailableGB: 18.4,
            gpuName: "Apple M3 Max",
            gpuVendor: "apple",
            gpuBackend: "metal",
            gpuCount: 1,
            gpuMemoryTotalGB: 36
        )
        #expect(!appleSilicon.hasDiscreteGPU)
        #expect(!appleSilicon.hasDiscreteVRAM)
        #expect(HardwareWords.heroLine(for: appleSilicon) == "")
        #expect(HardwareWords.memoryLine(for: appleSilicon, status: nil) == "18.4 of 36 GB unified memory free")
        #expect(HardwareWords.savedSummary(for: appleSilicon) == "Apple M3 Max, 36 GB")
    }

    @Test @MainActor func messageDraftsStayIsolatedPerComputerAcrossSwitchesAndErase() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("drafts-iso-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let drafts = MessageDrafts(folder: dir)
        drafts.switchComputer(to: "pc-1")
        drafts.put("s1", "PC draft message")
        #expect(drafts["s1"]?.text == "PC draft message")

        // Switch to another computer and write its own draft.
        drafts.switchComputer(to: "mac-2")
        #expect(drafts["s1"] == nil)
        drafts.put("s2", "Mac draft message")
        #expect(drafts["s2"]?.text == "Mac draft message")

        // Switching back to PC preserves the PC draft completely untouched.
        drafts.switchComputer(to: "pc-1")
        #expect(drafts["s1"]?.text == "PC draft message")
        #expect(drafts["s2"] == nil)

        // Erasing one computer deletes only its drafts and leaves the other computer intact.
        drafts.eraseComputer("pc-1")
        #expect(drafts["s1"] == nil)
        drafts.switchComputer(to: "mac-2")
        #expect(drafts["s2"]?.text == "Mac draft message")
    }
}
