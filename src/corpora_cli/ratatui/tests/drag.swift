// Included only in the opt-in real-bundle test. Measure glyphs in WebKit,
// then deliver AppKit mouse events through the preview window's event queue.
let endpoints = """
(() => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const runs = [];
    while (walker.nextNode()) runs.push(walker.currentNode);
    const a = runs.find(n => n.data.includes('fifteenth year'));
    const b = runs.find(n => n.data.includes('came to Nazareth'));
    if (!a || !b) return null;
    function caret(node, offset) {
        const range = document.createRange();
        range.setStart(node, offset);
        range.collapse(true);
        return range.getBoundingClientRect();
    }
    window.scrollBy(0, caret(b, 0).top - window.innerHeight / 2);
    return [caret(a, a.length - 10), caret(b, b.data.indexOf('Nazareth') + 8)]
        .flatMap(rect => [rect.x, rect.y + rect.height / 2]);
})();
"""
func dragWhenLoaded() {
    view.evaluateJavaScript(endpoints) { result, _ in
        guard let points = result as? [CGFloat], points.count == 4 else {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { dragWhenLoaded() }
            return
        }
        for step in 0...12 {
            let fraction = CGFloat(min(step, 11)) / 11
            let x = points[0] + (points[2] - points[0]) * fraction
            let y = points[1] + (points[3] - points[1]) * fraction
            let position = view.convert(NSPoint(x: x, y: view.isFlipped ? y : view.bounds.height - y), to: nil)
            let type: NSEvent.EventType = step == 0 ? .leftMouseDown : step == 12 ? .leftMouseUp : .leftMouseDragged
            DispatchQueue.main.asyncAfter(deadline: .now() + Double(step) * 0.045) {
                if let event = NSEvent.mouseEvent(with: type, location: position, modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                    context: nil, eventNumber: step, clickCount: 1, pressure: step == 12 ? 0 : 1) {
                    app.postEvent(event, atStart: false)
                }
            }
        }
    }
}
DispatchQueue.main.async { dragWhenLoaded() }
app.run()
