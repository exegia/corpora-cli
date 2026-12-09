import { createMemo, onCleanup, onMount } from "solid-js";
import { Button, Each, If, Scroll, Text, View, windowSize, type ViewRef } from "../widgets";
import { signal } from "../reactivity";
import { openDataset, type Detail, type Page, type TreeNode } from "../dataset";
import type { Store } from "../store";

type Row = TreeNode & { depth: number; parent: number; offset?: number };
const key = (row: Row) => row.offset === undefined ? `${row.parent}/${row.id}` : `more-${row.parent}`;

export function DatasetScreen({ app }: { app: Store }) {
  const reader = openDataset(app.corpus());
  const pages = signal(new Map<number, Page>());
  const expanded = signal(new Set<number>());
  const selected = signal("");
  const detail = signal<Detail | undefined>(undefined);
  const message = signal("Loading dataset…");
  const markup = signal(false);
  const features = signal(false);
  const refs = new Map<string, ViewRef>();
  const inflight = new Map<number, Promise<Page | undefined>>();
  let closed = false;
  onCleanup(() => { closed = true; reader.close(); });

  const rows = createMemo(() => {
    const result: Row[] = [];
    function append(parent: number, depth: number) {
      const page = pages().get(parent);
      if (!page) return;
      for (const child of page.rows) {
        result.push({ ...child, depth, parent });
        if (expanded().has(child.id)) append(child.id, depth + 1);
      }
      if (page.more !== null) result.push({
        id: parent, parent, depth, offset: page.more, branch: false, label: "Show more…",
      });
    }
    append(0, 0);
    return result;
  });
  function focus(row: Row) {
    const ref = refs.get(key(row));
    ref?.focus();
    ref?.reveal({ animated: false });
  }
  async function load(node: number, offset = 0) {
    const cached = pages().get(node);
    if (cached && !offset) return cached;
    if (inflight.has(node)) return inflight.get(node);
    const request = reader.read(node, offset).then(page => {
      if (closed) return;
      if (offset && cached) page.rows = [...cached.rows, ...page.rows];
      pages.set(new Map(pages()).set(node, page));
      return page;
    }).catch(error => {
      if (!closed) message.set(String(error));
      return undefined;
    }).finally(() => inflight.delete(node));
    inflight.set(node, request);
    return request;
  }
  async function select(row: Row) {
    const id = key(row);
    selected.set(id);
    if (row.offset !== undefined) return;
    detail.set(pages().get(row.id)?.detail);
    message.set(detail() ? "" : "Loading selection…");
    const page = await load(row.id);
    if (selected() === id && page) { detail.set(page.detail); message.set(""); }
  }
  async function activate(row: Row, toggle = true) {
    if (row.offset !== undefined) {
      const index = rows().findIndex(r => key(r) === key(row));
      const page = await load(row.parent, row.offset);
      const next = rows()[index];
      if (page && next) { focus(next); void select(next); }
      return;
    }
    void select(row);
    if (!row.branch) return;
    const next = new Set(expanded());
    if (toggle && next.has(row.id)) next.delete(row.id);
    else next.add(row.id);
    expanded.set(next);
  }
  onMount(async () => {
    const page = await load(0);
    if (closed || !page) return;
    if (page.sectionBrowser) {
      app.sectionBrowser.set(true);
      app.browse();
      return;
    }
    const first = rows()[0];
    if (first) { focus(first); void select(first); }
    else message.set("This dataset has no nodes.");
  });
  return <View class="flex-1">
    <View class="flex-row gap-2">
      <Button accessibilityLabel="Conversion details" onPress={() => app.navigate("jobs")}><Text>← Completed</Text></Button>
      <Button accessibilityLabel="Validate dataset" onPress={() => { app.navigate("validate"); app.validate(); }}><Text>Validate dataset</Text></Button>
    </View>
    <View class="flex-1 flex-row">
      <View class="border border-border" style={{ width: Math.max(16, Math.floor(windowSize().width * 0.37)) }}>
        <Text class="font-bold text-secondary">TF hierarchy</Text>
        <Scroll><Each of={rows()} key={key}>{(row, index) => {
          const id = key(row());
          onCleanup(() => refs.delete(id));
          return <Button ref={ref => refs.set(id, ref)} accessibilityLabel={row().label}
            selected={selected() === id} tabStop={selected() === id} class="selected:bg-muted focus:bg-pane-selection"
            captureKeys={["up", "down", "left", "right"]} onKeyDown={event => {
              const item = row();
              let target: Row | undefined;
              if (event.key === "ArrowRight") {
                if (!expanded().has(item.id) || item.offset !== undefined) { void activate(item, false); return; }
                target = rows()[index() + 1];
                if (target?.parent !== item.id) return;
              } else if (event.key === "ArrowLeft") {
                if (expanded().has(item.id) && item.offset === undefined) { void activate(item); return; }
                target = rows().find(r => r.id === item.parent && r.offset === undefined);
              } else target = rows()[index() + (event.key === "ArrowDown" ? 1 : -1)];
              if (target) { focus(target); void select(target); }
            }} onPress={() => void activate(row())}>
            <Text>{`${" ".repeat(Math.min(8, row().depth))}${row().branch ? expanded().has(row().id) ? "▾ " : "▸ " : "  "}${row().label}`}</Text>
          </Button>;
        }}</Each></Scroll>
      </View>
      <View class="flex-1 border border-border px-1">
        <Text class="font-bold text-secondary">HTML preview</Text>
        <If when={message()}><Text>{message()}</Text></If>
        <If when={detail()}>{d => <>
          <Text>{`Node #${d().id} · ${d().origin}`}</Text>
          <View class="flex-row gap-2">
            <If when={d().html}><Button onPress={() => { features.set(false); markup.set(!markup()); }}><Text>{markup() ? "Read text" : "Show HTML"}</Text></Button></If>
            <Button onPress={() => features.set(!features())}><Text>{features() ? "Preview" : "Node features"}</Text></Button>
          </View>
          <Scroll keyboard resetKey={d().id + "/" + features() + "/" + markup()}>
            <If when={!features()}><Text>{markup() && d().html ? d().html : d().text.trim() || "No reading text for this node."}</Text></If>
            <Text class="font-bold text-secondary">TF features</Text>
            <If when={d().featureWarning}><Text>{d().featureWarning}</Text></If>
            <Each of={Object.entries(d().features)} key={entry => entry[0]}>
              {entry => <Text>{entry()[0] + ": " + entry()[1]}</Text>}
            </Each>
          </Scroll>
        </>}</If>
      </View>
    </View>
  </View>;
}
