import AppKit
import WebKit

// Each message contains the deepest exported element owning each selected
// text run, in document order. DOM offsets are already UTF-16 offsets.
let bridge = """
document.addEventListener('selectionchange', () => {
    const selection = document.getSelection();
    const nodes = new Set();
    if (selection.rangeCount && !selection.isCollapsed) {
        const range = selection.getRangeAt(0);
        const walker = document.createTreeWalker(range.commonAncestorContainer, NodeFilter.SHOW_TEXT);
        function include(text) {
            if (text.nodeType !== Node.TEXT_NODE || !range.intersectsNode(text)) return;
            const start = range.startContainer === text ? range.startOffset : 0;
            const end = range.endContainer === text ? range.endOffset : text.length;
            const owner = text.parentElement.closest('[data-tf-node]');
            if (owner && text.data.slice(start, end).trim()) nodes.add(Number(owner.dataset.tfNode));
        }
        include(walker.currentNode);
        while (walker.nextNode()) include(walker.currentNode);
    }
    window.webkit.messageHandlers.selection.postMessage([...nodes]);
});
"""

final class Controller: NSObject, WKScriptMessageHandler, NSWindowDelegate {
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let ids = message.body as? [NSNumber],
              let bytes = try? JSONEncoder().encode(ids.map { $0.intValue }) else { return }
        FileHandle.standardOutput.write(bytes + Data([10]))
    }
    func windowWillClose(_ notification: Notification) { NSApp.terminate(nil) }
}

struct Chapter: Decodable { let html: String; let title: String }
let chapter = try JSONDecoder().decode(Chapter.self, from: FileHandle.standardInput.readDataToEndOfFile())
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let controller = Controller()
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
config.userContentController.add(controller, name: "selection")
config.userContentController.addUserScript(WKUserScript(source: bridge, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
let view = WKWebView(frame: NSRect(x: 0, y: 0, width: 640, height: 750), configuration: config)
let style = "<style>body{max-width:42em;margin:2em auto;padding:0 2em;font:18px/1.55 Georgia,serif;color:#222}</style>"
view.loadHTMLString(style + chapter.html, baseURL: nil)
let window = NSWindow(contentRect: view.frame, styleMask: [.titled,.closable,.resizable,.miniaturizable], backing: .buffered, defer: false)
window.title = chapter.title
window.contentView = view
window.delegate = controller
window.center()
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
app.run()
