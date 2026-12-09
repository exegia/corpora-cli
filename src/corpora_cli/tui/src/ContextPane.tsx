// The active workspace's sources, conversion queue, completed attempts or sections.
import { Button, Each, If, Scroll, Text, View, type ViewRef, windowSize } from "./widgets";
import { cleanup } from "./reactivity";
import { ConversionStatus, Field } from "./components";
import { formatSize } from "./environment";
import { compact, railWidth } from "./layout";
import type { Store } from "./store";

type Row = {
  id: string;
  text: string;
  label?: string;
  detail?: string;
  outcome?: string;
  selected: boolean;
  activate: () => void;
  open?: () => void;
  followFocus?: boolean;
};

export function createContextPane(app: Store) {
  const refs = new Map<string, ViewRef>();
  let filterButton: ViewRef | undefined;
  const filesVisible = () => app.screen() === "convert" && !app.paths.pickerOpen() && app.env.files.length > 0;
  function rows(): Row[] {
    switch (app.screen()) {
      case "convert":
        if (!filesVisible()) return [];
        return app.env.files.filter(file => file.name.toLowerCase().includes(app.filter().toLowerCase())).map(file => ({
          id: file.name, label: file.name, text: (app.selected().includes(file.name) ? "[x] " : "[ ] ") + file.name,
          selected: app.source() === file.name, detail: formatSize(file.size), activate: () => app.toggleFile(file.name),
        }));
      case "jobs":
        return app.results().map(row => ({
          id: row.id, text: (row.source || row.path || row.job).split("/").pop() || row.id,
          outcome: row.outcome, selected: row.id === app.resultId(),
          followFocus: true, activate: () => app.selectResult(row),
          open: () => { app.selectResult(row); if (row.outcome === "succeeded") void app.openResult("browse"); },
        }));
      case "browse":
        return app.sections().map(row => ({
          id: row.ref, text: (row.depth > 0 ? "  └ " : "") + row.title, label: "Open " + row.ref,
          selected: app.passagesOf() === row.ref, activate: () => app.open(row.ref),
        }));
      case "queue":
        return [app.attempt(), ...app.pending().map(req => req.source)].filter(Boolean).map(source => ({
          id: source, text: source.split("/").pop() || source,
          selected: (app.queuedPreview()?.source || app.attempt()) === source, followFocus: true,
          activate: () => app.previewSource.set(source),
        }));
      default: return [];
    }
  }
  const present = () => filesVisible()
    || (app.screen() === "jobs" && app.results().length > 0)
    || (app.screen() === "browse" && app.sections().length > 0)
    || (app.screen() === "queue" && Boolean(app.attempt()));
  const focus = () => {
    const options = rows();
    const row = options.find(item => item.selected) || options[0];
    const ref = row ? refs.get(row.id) : filterButton;
    ref?.focus();
    ref?.reveal({ animated: false });
  };
  return { rows, present, focus, refs, filesVisible, setFilterRef: (ref: ViewRef) => { filterButton = ref; } };
}

export function ContextPane(props: { app: Store; pane: ReturnType<typeof createContextPane>; enterContent: () => void }) {
  const { app, pane } = props;
  const title = () => ({ convert: "In this folder", queue: "Conversions", jobs: "Conversions", browse: "Hierarchy", validate: "" })[app.screen()];
  return <View
    class="border border-border focus-within:border-primary"
    style={{ width: compact() ? Math.min(22, Math.floor(windowSize().width * 0.3)) : railWidth() }}
    captureKeys={["right"]}
    onKeyDown={event => {
      if (event.defaultPrevented && event.key === "ArrowRight") props.enterContent();
    }}
  >
    <Text class="font-bold text-secondary px-1">{title()}</Text>
    <If when={pane.filesVisible()}>
      <Button ref={pane.setFilterRef} accessibilityLabel="Filter files" onPress={() => app.filterOpen.set(!app.filterOpen())}><Text>Filter [/]</Text></Button>
      <If when={app.filterOpen()}><Field label="Filename filter" value={app.filter} onChange={app.filter.set} placeholder="Filter files" /></If>
    </If>
    <Scroll class="flex-1">
      <Each of={pane.rows()} key={(row) => row.id}>
        {(row, index) => {
          const id = row().id;
          const selected = () => app.screen() === "convert" ? app.selected().includes(id) : row().selected;
          cleanup(() => pane.refs.delete(id));
          return (
            <View
              captureKeys={["up", "down"]}
              onKeyDown={event => {
                if (!event.defaultPrevented) return;
                const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
                const next = pane.rows()[index() + step];
                if (!step || !next) return;
                if (next.followFocus) next.activate();
                const ref = pane.refs.get(next.id);
                ref?.focus();
                ref?.reveal({ animated: false });
              }}
            >
              <Button
                ref={node => pane.refs.set(id, node)}
                onPress={() => (row().open ?? row().activate)()}
                accessibilityLabel={row().label || row().text}
                selected={selected()}
                highlightFocus={app.screen() !== "jobs"}
                disabled={(app.screen() === "jobs" || app.screen() === "browse") && app.busy()}
                class={app.screen() === "jobs" ? "px-1" : app.screen() === "convert" ? "px-1 selected:bg-muted" : "px-1 hover:bg-muted focus:bg-accent selected:bg-pane-selection"}
              >
                <Text class={selected() ? (app.screen() === "jobs" ? "text-primary font-bold underline" : "text-pane-selection-foreground") : "text-foreground"}>{row().text}</Text>
                <If when={row().outcome}>{outcome => <ConversionStatus outcome={outcome()} />}</If>
                <If when={row().detail}>
                  <Text class={row().selected ? "text-pane-selection-foreground" : "text-muted"}>{row().detail}</Text>
                </If>
              </Button>
            </View>
          );
        }}
      </Each>
    </Scroll>
  </View>;
}
