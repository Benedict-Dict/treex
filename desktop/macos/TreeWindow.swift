import AppKit
import WebKit

// Route gestures only inside this window's tree canvas. Lists, fields, sheets
// and popovers retain AppKit and WebKit scrolling behavior.
final class TreeWindow: NSWindow {
    var canvas: NSRect = .zero

    override func sendEvent(_ event: NSEvent) {
        guard !canvas.isEmpty, let browser = contentView as? WKWebView,
              event.type == .magnify || (event.type == .scrollWheel && event.hasPreciseScrollingDeltas
                && (!event.phase.isEmpty || !event.momentumPhase.isEmpty)
                && !event.modifierFlags.contains(.control)) else {
            super.sendEvent(event)
            return
        }
        let location = browser.convert(event.locationInWindow, from: nil)
        let point = NSPoint(x: location.x, y: browser.isFlipped ? location.y : browser.bounds.height - location.y)
        guard canvas.contains(point) else {
            super.sendEvent(event)
            return
        }
        let pinch = event.type == .magnify
        let dx = pinch ? 0 : event.scrollingDeltaX
        let dy = pinch ? 0 : event.scrollingDeltaY
        let factor = pinch ? max(0.01, 1 + event.magnification) : 1
        if dx == 0 && dy == 0 && factor == 1 { return }
        browser.callAsyncJavaScript("window.treexGesture?.(dx, dy, factor, x, y)", arguments: [
            "dx": dx, "dy": dy, "factor": factor, "x": point.x - canvas.minX, "y": point.y - canvas.minY
        ], in: nil, in: .page, completionHandler: nil)
    }
}
