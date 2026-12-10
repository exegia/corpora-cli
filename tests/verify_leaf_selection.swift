import Foundation
import AppKit
import WebKit
// Run against the loopback URL of the two-chapter repaired comparison.
guard (2...3).contains(CommandLine.arguments.count),
      let url = URL(string: CommandLine.arguments[1]), url.host == "127.0.0.1" else {
    print("Usage: swift tests/verify_leaf_selection.swift http://127.0.0.1:PORT/index.html")
    exit(64)
}
let comparisonJS = #"""
await new Promise(r=>setTimeout(r,300));
const wait = ms => new Promise(r => setTimeout(r,ms));
const assert = (v,m) => {if (!v) throw Error(m)};
const toc = document.querySelector('#chapter');
toc.value=1; toc.dispatchEvent(new Event('change'));
const sf=document.querySelector('#source'), tf=document.querySelector('#tf-rendered');
for(let i=0;i<80 && !tf.contentDocument?.querySelector('[data-corpora-node="194"]');i++) await wait(50);
const s=sf.contentDocument,t=tf.contentDocument;
const nodes=(d,id)=>d.querySelector('[data-corpora-node="'+id+'"]');
assert(s.URL.endsWith('/validated/EPUB/garden.xhtml'),s.URL);
assert([...s.querySelectorAll('h2')].map(e=>e.textContent).join('|')==='Moon 🪴|Moon 🪴','duplicate');
const select=(e)=>e.dispatchEvent(new MouseEvent('click',{bubbles:true}));
select(nodes(s,194));
assert(nodes(t,194).hasAttribute('data-selected') && !nodes(t,192).hasAttribute('data-selected'),'source→TF mismatch');
select(nodes(t,192));
assert(nodes(s,192).hasAttribute('data-selected') && !nodes(s,194).hasAttribute('data-selected'),'TF→source mismatch');
const target=nodes(t,194), range=t.createRange();
range.setStart(target.firstChild,5);range.setEnd(target.firstChild,7);
t.getSelection().addRange(range);select(target);
assert(s.getSelection().toString()==='🪴','astral text mirrored: '+s.getSelection());
s.getSelection().removeAllRanges(); select(nodes(s,197));
assert(nodes(t,197).hasAttribute('data-selected'),'image');
assert(nodes(s,197).naturalWidth>0 && nodes(t,197).naturalWidth>0,'local asset missing');
document.getElementById('source-toggle').click(); await wait(250);
assert(sf.contentDocument.URL.endsWith('/source/EPUB/garden.xhtml') && !sf.contentDocument.querySelector('[data-corpora-node]'),'original offsets active');
document.getElementById('source-toggle').click();await wait(250);
select(nodes(sf.contentDocument,194));
assert(document.querySelector('[aria-live]').textContent.includes('391'),'validated location');
return {status:document.querySelector('[aria-live]').textContent,hasDuplicate:true,unicode:'🪴',asset:'moon.svg',repaired:true}
"""#
let js = CommandLine.arguments.count == 3 ? try String(contentsOfFile: CommandLine.arguments[2], encoding: .utf8) : comparisonJS
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let web = WKWebView(frame:NSRect(x:0,y:0,width:1200,height:900), configuration: config)
final class Delegate: NSObject, WKNavigationDelegate {
    func webView(_ web: WKWebView, didFinish _: WKNavigation!) {
        Task { @MainActor in
            do {
                let value = try await web.callAsyncJavaScript(js, arguments: [:], in: nil, contentWorld: .page)
                let data = try JSONSerialization.data(withJSONObject: value ?? NSNull(), options:[.fragmentsAllowed,.sortedKeys])
                print(String(decoding:data,as:UTF8.self)); exit(0)
            } catch { print(error); exit(1) }
        }
    }
    func webView(_ web: WKWebView, didFailProvisionalNavigation _: WKNavigation!, withError error: Error) { print(error); exit(1) }
}
let delegate = Delegate()
web.navigationDelegate = delegate
web.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline:.now()+20) { print("Page probe timed out"); exit(1) }
app.run()
