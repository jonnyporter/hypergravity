import XCTest

extension Journeys {
    func test21Terminal() async throws {
        try await agent()
        let (conversation, chat) = try await begin("hello")
        try await answer("hello", conversation, chat)
        await mac.lookForPhones()
        let device = try XCTUnwrap(mac.phones.first)
        await mac.setPhoneTerminal(id: device.id, allowed: true)
        let client = try XCTUnwrap(mac.client)
        let tab = try await client.createTerminal(.init(sessionID: conversation.id))
        let here = TerminalSocket(terminalID: tab.id, api: client)
        let there = TerminalSocket(terminalID: tab.id, api: chat.client)
        await here.connect()
        await there.connect()
        try await until("two live terminals") {
            let a = await here.currentState()
            let b = await there.currentState()
            return a == .connected(isHistory: false) && a == b
        }
        try await here.sendInput("value=fromMac; echo $value-ready\r")
        try await until("phone sees Mac input") {
            let log = try await chat.client.fetchTerminalLog(id: tab.id, tailBytes: 4096)
            return String(decoding: log.decodedData, as: UTF8.self).contains("fromMac-ready")
        }
        try await there.sendInput("echo $value-fromPhone\r")
        try await until("shared shell state") {
            for api in [client, chat.client] {
                let log = try await api.fetchTerminalLog(id: tab.id, tailBytes: 4096)
                let text = String(decoding: log.decodedData, as: UTF8.self)
                if !text.contains("fromMac-fromPhone") { return false }
            }
            return true
        }
        await here.disconnect()
        await there.disconnect()
        try await client.closeTerminal(id: tab.id, keepLog: false)
    }
}
