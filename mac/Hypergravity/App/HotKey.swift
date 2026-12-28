import AppKit
import Carbon.HIToolbox

/// One key that works in every app. The system watches for it, so no permission to read the
/// keyboard is needed.
@MainActor
final class HotKey {
    private var reference: EventHotKeyRef?
    private var handler: EventHandlerRef?
    private var key: KeyChoice?
    private let action: () -> Void
    /// Every key hears of all of them, so each has a number of its own.
    private let number: UInt32
    private static var last: UInt32 = 0

    init(_ action: @escaping () -> Void) {
        self.action = action
        Self.last += 1
        number = Self.last
    }

    /// `nil` takes it away. Says whether the key is free.
    @discardableResult
    func set(_ new: KeyChoice?) -> Bool {
        guard new != key else { return true }
        if let reference { UnregisterEventHotKey(reference) }
        reference = nil
        key = nil
        guard let new else { return true }
        listen()
        let id = EventHotKeyID(signature: 0x4859_5052, id: number)
        let status = RegisterEventHotKey(UInt32(new.code), Self.carbon(new.flags), id, GetApplicationEventTarget(), 0, &reference)
        if status == noErr { key = new }
        return status == noErr
    }

    private func listen() {
        guard handler == nil else { return }
        var type = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let me = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, event, context in
            var id = EventHotKeyID()
            guard let context, GetEventParameter(
                event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil, MemoryLayout<EventHotKeyID>.size, nil, &id
            ) == noErr else { return OSStatus(eventNotHandledErr) }
            let key = Unmanaged<HotKey>.fromOpaque(context).takeUnretainedValue(), number = id.id
            return MainActor.assumeIsolated {
                guard key.number == number else { return OSStatus(eventNotHandledErr) }
                key.action()
                return noErr
            }
        }, 1, &type, me, &handler)
    }

    static func carbon(_ flags: NSEvent.ModifierFlags) -> UInt32 {
        var result = 0
        if flags.contains(.command) { result |= cmdKey }
        if flags.contains(.option) { result |= optionKey }
        if flags.contains(.control) { result |= controlKey }
        if flags.contains(.shift) { result |= shiftKey }
        return UInt32(result)
    }
}
