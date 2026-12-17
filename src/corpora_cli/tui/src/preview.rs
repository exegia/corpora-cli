//! Native WebKit window for one EPUB chapter, run as a helper process because
//! AppKit needs the main thread that the terminal app occupies.
use std::io::{self, Write};

use objc2::{
    define_class, msg_send, rc::Retained, runtime::ProtocolObject, MainThreadMarker, MainThreadOnly,
};
use objc2_app_kit::{
    NSApplication, NSApplicationActivationPolicy, NSBackingStoreType, NSWindow, NSWindowDelegate,
    NSWindowStyleMask,
};
use objc2_foundation::{
    ns_string, NSArray, NSNotification, NSNumber, NSObject, NSObjectProtocol, NSPoint, NSRect,
    NSSize, NSString,
};
use objc2_web_kit::{
    WKScriptMessage, WKScriptMessageHandler, WKUserContentController, WKUserScript,
    WKUserScriptInjectionTime, WKWebView, WKWebViewConfiguration, WKWebsiteDataStore,
};

// Each message contains the deepest exported element owning each selected
// text run, in document order. DOM offsets are already UTF-16 offsets.
pub const BRIDGE: &str = r#"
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
"#;

const STYLE: &str = "<style>body{max-width:42em;margin:2em auto;padding:0 2em;font:18px/1.55 Georgia,serif;color:#222}</style>";

define_class!(
    #[unsafe(super(NSObject))]
    #[thread_kind = MainThreadOnly]
    #[name = "CorporaPreviewController"]
    struct Controller;

    unsafe impl NSObjectProtocol for Controller {}

    unsafe impl WKScriptMessageHandler for Controller {
        #[unsafe(method(userContentController:didReceiveScriptMessage:))]
        fn did_receive(&self, _controller: &WKUserContentController, message: &WKScriptMessage) {
            let Ok(body) = unsafe { message.body() }.downcast::<NSArray>() else {
                return;
            };
            let ids: Option<Vec<i64>> = body
                .iter()
                .map(|id| id.downcast_ref::<NSNumber>().map(NSNumber::as_i64))
                .collect();
            let Some(ids) = ids else { return };
            let mut out = io::stdout().lock();
            let _ = serde_json::to_writer(&mut out, &ids);
            let _ = out.write_all(b"\n");
            let _ = out.flush();
        }
    }

    unsafe impl NSWindowDelegate for Controller {
        #[unsafe(method(windowWillClose:))]
        fn window_will_close(&self, _notification: &NSNotification) {
            NSApplication::sharedApplication(self.mtm()).terminate(None);
        }
    }
);

/// Show the chapter read from stdin, writing one JSON array of selected node
/// IDs per line to stdout until the window closes. `shown` receives the live
/// view so tests can drive it.
pub fn run(bridge: &str, shown: fn(Retained<WKWebView>, Retained<NSWindow>)) -> io::Result<()> {
    let chapter: serde_json::Value = serde_json::from_reader(io::stdin().lock())?;
    let field = |name| chapter[name].as_str().unwrap_or_default();
    let mtm = MainThreadMarker::new()
        .ok_or_else(|| io::Error::other("The WebKit preview must start on the main thread."))?;
    let app = NSApplication::sharedApplication(mtm);
    app.setActivationPolicy(NSApplicationActivationPolicy::Regular);
    let controller: Retained<Controller> =
        unsafe { msg_send![super(Controller::alloc(mtm).set_ivars(())), init] };
    let frame = NSRect::new(NSPoint::new(0., 0.), NSSize::new(640., 750.));
    let view = unsafe {
        let config = WKWebViewConfiguration::new(mtm);
        config.setWebsiteDataStore(&WKWebsiteDataStore::nonPersistentDataStore(mtm));
        let content = config.userContentController();
        content.addScriptMessageHandler_name(
            ProtocolObject::from_ref(&*controller),
            ns_string!("selection"),
        );
        content.addUserScript(
            &WKUserScript::initWithSource_injectionTime_forMainFrameOnly(
                WKUserScript::alloc(mtm),
                &NSString::from_str(bridge),
                WKUserScriptInjectionTime::AtDocumentEnd,
                true,
            ),
        );
        let view = WKWebView::initWithFrame_configuration(WKWebView::alloc(mtm), frame, &config);
        view.loadHTMLString_baseURL(
            &NSString::from_str(&format!("{STYLE}{}", field("html"))),
            None,
        );
        view
    };
    let window = unsafe {
        NSWindow::initWithContentRect_styleMask_backing_defer(
            NSWindow::alloc(mtm),
            frame,
            NSWindowStyleMask::Titled
                | NSWindowStyleMask::Closable
                | NSWindowStyleMask::Resizable
                | NSWindowStyleMask::Miniaturizable,
            NSBackingStoreType::Buffered,
            false,
        )
    };
    // AppKit would otherwise release the window a second time when it closes.
    unsafe { window.setReleasedWhenClosed(false) };
    window.setTitle(&NSString::from_str(field("title")));
    window.setContentView(Some(&view));
    window.setDelegate(Some(ProtocolObject::from_ref(&*controller)));
    window.center();
    window.makeKeyAndOrderFront(None);
    #[allow(deprecated)]
    app.activateIgnoringOtherApps(true);
    shown(view, window);
    app.run();
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use block2::RcBlock;
    use objc2::runtime::AnyObject;
    use objc2_app_kit::{NSEvent, NSEventModifierFlags, NSEventType};
    use objc2_foundation::{NSError, NSProcessInfo, NSTimer};
    use std::ptr::NonNull;

    // Locate the two runs independently by their text; the browser tests
    // assert Core's IDs, which are never supplied to WebKit. The phrases come
    // from chapter one of the synthetic EPUB in `tests/make_test_epub.py`.
    const SELECT: &str = r#"
    ;(() => {
        const runs = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        const texts = [];
        while (runs.nextNode()) texts.push(runs.currentNode);
        const a = texts.find(n => n.data.includes('harbour bell'));
        const b = texts.find(n => n.data.includes('salt road'));
        const select = (start, i, end, j) => {
            window.getSelection().setBaseAndExtent(start, i, end, j);
        };
        setTimeout(() => select(a, a.data.indexOf('harbour'), a, a.data.indexOf('bell') + 4), 200);
        setTimeout(() => select(a, a.length - 10, b, b.data.indexOf('salt road') + 9), 1200);
    })();
    "#;

    // Measure glyphs in WebKit so the drag follows the rendered layout.
    const ENDPOINTS: &str = r#"
    (() => {
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        const runs = [];
        while (walker.nextNode()) runs.push(walker.currentNode);
        const a = runs.find(n => n.data.includes('harbour bell'));
        const b = runs.find(n => n.data.includes('salt road'));
        if (!a || !b) return null;
        function caret(node, offset) {
            const range = document.createRange();
            range.setStart(node, offset);
            range.collapse(true);
            return range.getBoundingClientRect();
        }
        window.scrollBy(0, caret(b, 0).top - window.innerHeight / 2);
        return [caret(a, a.length - 10), caret(b, b.data.indexOf('salt road') + 9)]
            .flatMap(rect => [rect.x, rect.y + rect.height / 2]);
    })();
    "#;

    fn after(seconds: f64, action: impl Fn() + 'static) {
        let block = RcBlock::new(move |_: NonNull<NSTimer>| action());
        unsafe { NSTimer::scheduledTimerWithTimeInterval_repeats_block(seconds, false, &block) };
    }

    /// Deliver AppKit mouse events through the preview window's event queue.
    fn drag(view: Retained<WKWebView>, window: Retained<NSWindow>) {
        let script = NSString::from_str(ENDPOINTS);
        let target = view.clone();
        let measured = RcBlock::new(move |result: *mut AnyObject, _: *mut NSError| {
            let (view, window) = (target.clone(), window.clone());
            let points: Vec<f64> = unsafe { result.as_ref() }
                .and_then(|result| result.downcast_ref::<NSArray>())
                .map(|array| {
                    let numbers = array.iter().filter_map(|n| n.downcast::<NSNumber>().ok());
                    numbers.map(|n| n.as_f64()).collect()
                })
                .unwrap_or_default();
            if points.len() != 4 {
                return after(0.1, move || drag(view.clone(), window.clone()));
            }
            for step in 0..=12 {
                let fraction = f64::from(step.min(11)) / 11.;
                let x = points[0] + (points[2] - points[0]) * fraction;
                let y = points[1] + (points[3] - points[1]) * fraction;
                let y = if view.isFlipped() {
                    y
                } else {
                    view.bounds().size.height - y
                };
                let position = view.convertPoint_toView(NSPoint::new(x, y), None);
                let kind = match step {
                    0 => NSEventType::LeftMouseDown,
                    12 => NSEventType::LeftMouseUp,
                    _ => NSEventType::LeftMouseDragged,
                };
                let window = window.clone();
                after(f64::from(step) * 0.045, move || {
                    let event = NSEvent::mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure(
                        kind,
                        position,
                        NSEventModifierFlags::empty(),
                        NSProcessInfo::processInfo().systemUptime(),
                        window.windowNumber(),
                        None,
                        step as isize,
                        1,
                        if step == 12 { 0. } else { 1. },
                    );
                    if let Some(event) = event {
                        NSApplication::sharedApplication(window.mtm())
                            .postEvent_atStart(&event, false);
                    }
                });
            }
        });
        unsafe { view.evaluateJavaScript_completionHandler(&script, Some(&measured)) };
    }

    /// The browser tests re-run this test binary with a gesture named in the
    /// environment, as the app re-runs itself with the preview argument.
    /// libtest runs tests off the main thread, which AppKit refuses, so the
    /// helper starts from a load-time initializer instead of a test.
    #[used]
    #[link_section = "__DATA,__mod_init_func"]
    static HELPER: extern "C" fn() = helper;

    extern "C" fn helper() {
        let result = match std::env::var(crate::browser::PREVIEW_GESTURE).as_deref() {
            Ok("select") => run(&format!("{BRIDGE}{SELECT}"), |_, _| {}),
            // Sample the production bridge at mouse-up so an intermediate
            // drag event cannot satisfy the assertion.
            Ok("drag") => run(&BRIDGE.replace("'selectionchange'", "'mouseup'"), drag),
            _ => return,
        };
        std::process::exit(result.is_err().into());
    }
}
