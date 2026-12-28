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
    private let onRelease: (() -> Void)?
    private var isDown = false
    /// Every key hears of all of them, so each has a number of its own.
    private let number: UInt32
    private static var last: UInt32 = 0

    init(onRelease: (() -> Void)? = nil, _ action: @escaping () -> Void) {
        self.onRelease = onRelease
        self.action = action
        Self.last += 1
        number = Self.last
    }

    /// `nil` takes it away. Says whether the key is free.
    @discardableResult
    func set(_ new: KeyChoice?) -> Bool {
        guard new != key else { return true }
        isDown = false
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
        var types = [kEventHotKeyPressed, kEventHotKeyReleased].map {
            EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32($0))
        }
        let me = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, event, context in
            var id = EventHotKeyID()
            guard let context, GetEventParameter(
                event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil, MemoryLayout<EventHotKeyID>.size, nil, &id
            ) == noErr else { return OSStatus(eventNotHandledErr) }
            guard id.signature == 0x4859_5052 else { return OSStatus(eventNotHandledErr) }
            let key = Unmanaged<HotKey>.fromOpaque(context).takeUnretainedValue(), number = id.id
            let released = GetEventKind(event) == UInt32(kEventHotKeyReleased)
            return MainActor.assumeIsolated {
                guard key.number == number else { return OSStatus(eventNotHandledErr) }
                key.changed(released: released)
                return noErr
            }
        }, onRelease == nil ? 1 : 2, &types, me, &handler)
    }

    func changed(released: Bool) {
        if onRelease == nil { return action() }
        guard released == isDown else { return }
        isDown = !released
        if released { onRelease?() } else { action() }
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
