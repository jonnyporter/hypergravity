import SwiftUI

/// Whether a conversation stays at its end, and where it has to stand. Without any view, so
/// that it can be tested.
struct Following: Equatable {
    private(set) var isOn = true
    private var last: CGFloat = 0

    /// Whoever scrolls down gets caught this far before the end.
    static let slack: CGFloat = 44

    mutating func goToEnd() { isOn = true }

    /// The page moved. `end` is the offset at which its last line stands at the bottom.
    mutating func moved(to offset: CGFloat, start: CGFloat, end: CGFloat, byHand: Bool) {
        defer { last = offset }
        let below = end - offset
        if end - start < 10 || below <= 4 {
            isOn = true
        } else if byHand {
            if offset < last - 1 { isOn = false } else if offset > last + 1, below <= Self.slack { isOn = true }
        }
    }

    /// Where it has to go after its length or its height changed, or `nil` if it stands right.
    func correction(offset: CGFloat, start: CGFloat, end: CGFloat, byHand: Bool) -> CGFloat? {
        guard !byHand else { return nil }
        // Past the end there is nothing to see. That must never be left standing.
        if offset > end + 0.5 { return end }
        guard isOn, end - start >= 1, end - offset > 0.5 else { return nil }
        return end
    }
}

/// Which part of a long conversation is on the page. All of it is laid out, so that its length
/// is known and not guessed; that is why it starts with the newest part.
struct TranscriptWindow: Equatable {
    static let size = 60
    /// Above this it is cut back to the newest part, but only while someone is at the end.
    static let limit = 180

    private var hidden: Int?

    func hidden(of count: Int) -> Int { min(hidden ?? max(0, count - Self.size), max(0, count - 1)) }

    mutating func changed(count: Int, isAtEnd: Bool) {
        guard count > 0 else { hidden = nil; return }
        let now = hidden(of: count)
        hidden = isAtEnd && count - now > Self.limit ? count - Self.size : now
    }

    mutating func showEarlier(of count: Int) { hidden = max(0, hidden(of: count) - Self.size) }
}

/// Keeps a page at its end while it grows, and finds the way back there.
///
/// It moves the scroll view itself. `ScrollViewProxy` aims with guessed heights, can land past
/// the end, which leaves an empty screen, and loses against a page that is still rolling.
@MainActor
@Observable
final class PageEnd {
    private(set) var isAtEnd = true

    @ObservationIgnored private var following = Following()
    @ObservationIgnored private var page: (any Page)?
    /// What stood below the top edge before earlier lines were put above it.
    @ObservationIgnored private var keptBelow: CGFloat?

    func attach(_ new: (any Page)?) {
        page = new
        guard let page else { return }
        page.onMove = { [weak self] byHand in self?.moved(byHand: byHand) }
        page.onResize = { [weak self] in self?.resized() }
        resized()
    }

    func go(animated: Bool = true) {
        following.goToEnd()
        publish()
        guard let page else { return }
        page.halt()
        let way = page.end - page.offset
        guard way > 0.5 else { page.offset = page.end; return }
        guard animated else { page.offset = page.end; return }
        // From far up it starts close to the end, so that the way there is short.
        if way > page.height * 1.5 { page.offset = page.end - page.height }
        page.roll(to: page.end)
    }

    /// Call it before earlier lines are added on top. What is being read stays where it is.
    func keepPlace() {
        guard let page else { return }
        keptBelow = page.length - page.offset
    }

    private func moved(byHand: Bool) {
        guard let page else { return }
        following.moved(to: page.offset, start: page.start, end: page.end, byHand: byHand)
        publish()
    }

    /// The scroll view got higher or lower. On the iPhone the view itself does not tell.
    func heightChanged() {
        resized()
        // It may not have been laid out anew yet.
        Task { self.resized() }
    }

    private func resized() {
        guard let page else { return }
        if let below = keptBelow {
            guard page.length - page.offset != below else { return }
            keptBelow = nil
            page.offset = min(max(page.start, page.length - below), page.end)
        }
        if let to = following.correction(offset: page.offset, start: page.start, end: page.end, byHand: page.isHeld) {
            page.offset = to
        }
        moved(byHand: page.isHeld)
    }

    /// Later, because the page often moves while the views are being updated.
    private func publish() {
        guard following.isOn != isAtEnd else { return }
        Task { @MainActor in
            if self.isAtEnd != self.following.isOn { self.isAtEnd = self.following.isOn }
        }
    }

    /// What it needs to know of a scroll view.
    @MainActor
    protocol Page: AnyObject {
        var offset: CGFloat { get set }
        var start: CGFloat { get }
        var end: CGFloat { get }
        var height: CGFloat { get }
        var length: CGFloat { get }
        /// A finger moves it, or it still rolls from that.
        var isHeld: Bool { get }
        /// Says whether a person moved it.
        var onMove: (Bool) -> Void { get set }
        var onResize: () -> Void { get set }
        func halt()
        func roll(to offset: CGFloat)
    }
}

extension View {
    /// On the content of the scroll view, not on the scroll view.
    func standsAt(_ end: PageEnd) -> some View { background { PageFinder(end: end).accessibilityHidden(true) } }

    /// On the scroll view. It opens at the end instead of rolling there, and stays there when
    /// what stands below it takes more room.
    @ViewBuilder
    func keeps(_ end: PageEnd) -> some View {
        let page = onGeometryChange(for: CGFloat.self) { $0.size.height } action: { _ in end.heightChanged() }
        if #available(iOS 18.0, macOS 15.0, *) { page.defaultScrollAnchor(.bottom, for: .initialOffset) } else { page }
    }
}

#if canImport(UIKit)
import UIKit

private struct PageFinder: UIViewRepresentable {
    let end: PageEnd

    func makeUIView(context: Context) -> Finder { Finder(end: end) }
    func updateUIView(_ view: Finder, context: Context) {}

    final class Finder: UIView {
        private let end: PageEnd
        private var page: ScrollPage?

        init(end: PageEnd) {
            self.end = end
            super.init(frame: .zero)
            isUserInteractionEnabled = false
        }

        required init?(coder: NSCoder) { nil }

        override func didMoveToWindow() {
            super.didMoveToWindow()
            guard window != nil else { return }
            var view = superview
            while let next = view, !(next is UIScrollView) { view = next.superview }
            guard let scroll = view as? UIScrollView, scroll !== page?.view else { return }
            let new = ScrollPage(scroll)
            page = new
            end.attach(new)
        }
    }
}

@MainActor
private final class ScrollPage: PageEnd.Page {
    weak var view: UIScrollView?
    var onMove: (Bool) -> Void = { _ in }
    var onResize: () -> Void = {}
    private var watches: [NSKeyValueObservation] = []

    init(_ view: UIScrollView) {
        self.view = view
        watches = [
            view.observe(\.contentOffset) { [weak self] _, _ in
                MainActor.assumeIsolated { if let self { self.onMove(self.isHeld) } }
            },
            view.observe(\.contentSize, options: [.old, .new]) { [weak self] _, change in
                guard change.oldValue != change.newValue else { return }
                MainActor.assumeIsolated { self?.onResize() }
            },
            view.observe(\.bounds, options: [.old, .new]) { [weak self] _, change in
                guard change.oldValue?.size != change.newValue?.size else { return }
                MainActor.assumeIsolated { self?.onResize() }
            },
        ]
    }

    var offset: CGFloat {
        get { view?.contentOffset.y ?? 0 }
        set { if let view, view.contentOffset.y != newValue { view.contentOffset.y = newValue } }
    }
    var start: CGFloat { -(view?.adjustedContentInset.top ?? 0) }
    var end: CGFloat {
        guard let view else { return 0 }
        return max(start, view.contentSize.height - view.bounds.height + view.adjustedContentInset.bottom)
    }
    var height: CGFloat { view?.bounds.height ?? 0 }
    var length: CGFloat { view?.contentSize.height ?? 0 }
    var isHeld: Bool { view.map { $0.isTracking || $0.isDragging || $0.isDecelerating } ?? false }

    func halt() {
        guard let view else { return }
        view.setContentOffset(view.contentOffset, animated: false)
    }

    func roll(to offset: CGFloat) {
        guard let view else { return }
        view.setContentOffset(CGPoint(x: view.contentOffset.x, y: offset), animated: true)
    }
}
#else
import AppKit

private struct PageFinder: NSViewRepresentable {
    let end: PageEnd

    func makeNSView(context: Context) -> Finder { Finder(end: end) }
    func updateNSView(_ view: Finder, context: Context) {}

    final class Finder: NSView {
        private let end: PageEnd
        private var page: ScrollPage?

        init(end: PageEnd) {
            self.end = end
            super.init(frame: .zero)
        }

        required init?(coder: NSCoder) { nil }

        override func hitTest(_ point: NSPoint) -> NSView? { nil }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard window != nil, let scroll = enclosingScrollView, scroll !== page?.view else { return }
            let new = ScrollPage(scroll)
            page = new
            end.attach(new)
        }
    }
}

@MainActor
private final class ScrollPage: PageEnd.Page {
    weak var view: NSScrollView?
    var onMove: (Bool) -> Void = { _ in }
    var onResize: () -> Void = {}
    private var watches: [any NSObjectProtocol] = []
    private var isMine = false
    private var isLive = false
    private var clipSize = CGSize.zero

    init(_ view: NSScrollView) {
        self.view = view
        clipSize = view.contentView.bounds.size
        view.contentView.postsBoundsChangedNotifications = true
        view.contentView.postsFrameChangedNotifications = true
        view.documentView?.postsFrameChangedNotifications = true
        watch(NSView.boundsDidChangeNotification, view.contentView) { $0.clipMoved() }
        watch(NSView.frameDidChangeNotification, view.contentView) { $0.clipMoved() }
        if let document = view.documentView { watch(NSView.frameDidChangeNotification, document) { $0.onResize() } }
        watch(NSScrollView.willStartLiveScrollNotification, view) { $0.isLive = true }
        watch(NSScrollView.didEndLiveScrollNotification, view) { page in
            page.isLive = false
            page.onResize()
        }
    }

    deinit { watches.forEach(NotificationCenter.default.removeObserver) }

    private func watch(_ name: Notification.Name, _ object: AnyObject, _ work: @escaping @MainActor (ScrollPage) -> Void) {
        watches.append(NotificationCenter.default.addObserver(forName: name, object: object, queue: nil) { [weak self] _ in
            MainActor.assumeIsolated { if let self { work(self) } }
        })
    }

    private func clipMoved() {
        let size = view?.contentView.bounds.size ?? .zero
        if size != clipSize {
            clipSize = size
            onResize()
        } else {
            // A plain wheel and the keys do not count as a live scroll, so whatever it did not do itself.
            onMove(!isMine)
        }
    }

    var offset: CGFloat {
        get { view?.contentView.bounds.minY ?? 0 }
        set { set(newValue) }
    }
    var start: CGFloat { -(view?.contentInsets.top ?? 0) }
    var end: CGFloat { max(start, length - height + (view?.contentInsets.bottom ?? 0)) }
    var height: CGFloat { view?.contentView.bounds.height ?? 0 }
    var length: CGFloat { view?.documentView?.frame.height ?? 0 }
    var isHeld: Bool { isLive }

    func halt() {}

    func roll(to offset: CGFloat) {
        guard let clip = view?.contentView else { return }
        isMine = true
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0.25
            context.timingFunction = CAMediaTimingFunction(name: .easeOut)
            clip.animator().setBoundsOrigin(NSPoint(x: clip.bounds.minX, y: offset))
        } completionHandler: { [weak self] in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.isMine = false
                self.view.map { $0.reflectScrolledClipView($0.contentView) }
                self.onResize()
            }
        }
    }

    private func set(_ offset: CGFloat) {
        guard let view, view.contentView.bounds.minY != offset else { return }
        isMine = true
        view.contentView.setBoundsOrigin(NSPoint(x: view.contentView.bounds.minX, y: offset))
        view.reflectScrolledClipView(view.contentView)
        isMine = false
    }
}
#endif
