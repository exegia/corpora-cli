// Core renders the TF children by reading offset, then source byte. Verify that
// hierarchy once per frame load; heading text and screen coordinates are never keys.
(() => {
  const model = JSON.parse(document.getElementById("locations").textContent);
  const source = document.getElementById("source");
  const tf = document.getElementById("tf-rendered");
  const chapter = document.getElementById("chapter");
  const status = document.createElement("p");
  status.setAttribute("aria-live", "polite");
  source.closest(".grid").before(status);
  const frames = [source, tf];
  const bound = new WeakSet();
  let highlights = [];

  function markTf(el, node) {
    const info = model.tree[node];
    if (!info) throw Error("Unknown TF scope");
    if (info.tag) {
      const tag = el.dataset.sourceTag || el.localName;
      if (tag !== info.tag) throw Error("TF element differs from export");
      el.dataset.corporaNode = node;
      if (tag === "svg" || tag === "math") return;
    }
    const children = [...el.children].flatMap(child =>
      el.localName === "table" && child.localName === "tbody" &&
      !info.children.some(id => model.tree[id].tag === "tbody") ? [...child.children] : [child]);
    if (children.length !== info.children.length) throw Error("TF hierarchy differs from export");
    info.children.forEach((id, i) => markTf(children[i], id));
  }

  function clear() {
    for (const el of highlights) el.removeAttribute("data-selected");
    highlights = [];
  }
  function current() {
    const i = Number(chapter.value);
    const member = model.documents[i];
    const matches = (frame, path) => frame.contentDocument?.URL === new URL(path, location.href).href;
    return matches(source, (model.repaired ? "validated/" : "source/") + member) &&
      matches(tf, "tf-rendered/" + String(i + 1).padStart(4, "0") + ".html");
  }
  function textPoint(root, offset) {
    const walker = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      if (offset <= walker.currentNode.length) return [walker.currentNode, offset];
      offset -= walker.currentNode.length;
    }
    return [root, root.childNodes.length];
  }
  function pick(frame, event) {
    if (!current()) return;
    const doc = frame.contentDocument;
    const selection = doc.getSelection();
    const range = selection.rangeCount && !selection.isCollapsed ? selection.getRangeAt(0) : null;
    const start = range ? range.commonAncestorContainer : event.target;
    const el = (start.nodeType === 1 ? start : start.parentElement)?.closest("[data-corpora-node]");
    if (!el) return;
    const id = el.dataset.corporaNode;
    const other = (frame === tf ? source : tf).contentDocument;
    const peer = other.querySelector('[data-corpora-node="' + id + '"]');
    clear();
    delete status.dataset.node;
    if (!peer) {
      status.textContent = "This element has no counterpart in the displayed chapter.";
      return;
    }
    for (const item of [el, peer]) item.setAttribute("data-selected", "true");
    highlights = [el, peer];
    peer.scrollIntoView({block: "nearest", inline: "nearest"});
    const mirror = other.getSelection();
    mirror.removeAllRanges();
    // DOM Range uses UTF-16 offsets. Copy a subrange only in the same text;
    // normalization can change character positions between XHTML and TF.
    if (range && el.textContent === peer.textContent) {
      const prefix = doc.createRange();
      prefix.selectNodeContents(el);
      prefix.setEnd(range.startContainer, range.startOffset);
      const offset = prefix.toString().length;
      const mapped = other.createRange();
      mapped.setStart(...textPoint(peer, offset));
      mapped.setEnd(...textPoint(peer, offset + range.toString().length));
      mirror.addRange(mapped);
    } else if (!range) {
      selection.removeAllRanges();
    }
    const info = model.tree[id];
    status.textContent = info.member + " · TF node " + id + " · validated XHTML byte " + info.byte;
    status.dataset.node = id;
    status.dataset.export = model.export;
  }
  function bind() {
    clear();
    delete status.dataset.node;
    if (!current()) {
      status.textContent = model.repaired && source.contentDocument?.URL.includes("/source/") ?
        "Original XHTML. Switch to validated XHTML to match Core locations." : "";
      return;
    }
    try {
      if (!bound.has(tf.contentDocument))
        for (const root of tf.contentDocument.querySelectorAll("[data-tf-node]"))
          markTf(root, root.dataset.tfNode);
    } catch (error) {
      for (const el of tf.contentDocument.querySelectorAll("[data-corpora-node]"))
        el.removeAttribute("data-corpora-node");
      status.textContent = "Selection unavailable: " + error.message;
      return;
    }
    for (const frame of frames) {
      const doc = frame.contentDocument;
      if (bound.has(doc)) continue;
      const css = doc.createElementNS("http://www.w3.org/1999/xhtml", "style");
      css.textContent = '[data-selected]{outline:3px solid #de852c!important;outline-offset:-2px}';
      doc.documentElement.append(css);
      for (const el of doc.querySelectorAll("h1,h2,h3,h4,h5,h6,p,img"))
        if (el.hasAttribute("data-corpora-node")) el.setAttribute("tabindex", "0");
      for (const name of ["mouseup", "click", "keyup"])
        doc.addEventListener(name, e => pick(frame, e));
      doc.addEventListener("click", e => {
        if (e.target.closest?.("a")) e.preventDefault();
      }, true);
      bound.add(doc);
    }
    status.textContent = "Select an element or text in either view.";
  }
  frames.forEach(f => f.addEventListener("load", bind));
  bind();
})();
