// The corpora terminal app: convert, validate and browse through the `corpora`
// command. Run it with `corpora tui` (that is `nsh run App.tsx --target tui`).
import { colorScheme, keymap, mount, signal, Scroll, Text, View, type ViewRef } from "nsh";
import { Button } from "nsh/base";
import { titleFrames } from "./src/scramble";
import { ScreenTab } from "./src/components";
import { Inspector } from "./src/Inspector";
import { compact, headerPath } from "./src/layout";
import { SavedJobPrompt } from "./src/screens/JobsScreen";
import { MainPanel } from "./src/MainPanel";
import { ContextPane, createContextPane } from "./src/ContextPane";
import { createStore, type Screen, type Store } from "./src/store";

function Brand() {
  const frame = signal(0);
  const timer = setInterval(() => {
    frame.set(frame() + 1);
    if (frame() === titleFrames.length - 1) clearInterval(timer);
  }, 50);
  return (
    <View>
      <Text accessibilityLabel="Corpora" style={{ color: "#ffb43f" }} class="font-mono font-bold">
        {titleFrames[frame()]}
      </Text>
      <Text class="text-muted-foreground">Tools that follow the text, not the reader</Text>
    </View>
  );
}

function bindKeys(app: Store, activate: (screen: Screen) => void) {
  const { screen, busy, failure, paths } = app;
  keymap.bind(
    {
      "shift+/": () => app.helpOpen.set(!app.helpOpen()),
      v: () => {
        if (!busy() && screen() === "validate") app.validate();
      },
      "/": () => {
        if (screen() === "convert") app.filterOpen.set(!app.filterOpen());
      },
      o: () => {
        if (screen() === "convert") paths.togglePath();
      },
      "1": () => activate("convert"),
      "2": () => activate("queue"),
      "3": () => activate("jobs"),
      t: app.toggleTheme,
      c: () => {
        if (screen() === "convert" && !paths.pickerOpen()) app.convert();
      },
      r: () => {
        if (screen() === "queue" && failure()) app.retry();
      },
      l: () => {
        if (screen() === "queue") app.showLog.set(!app.showLog());
      },
    },
    { when: "notEditing" },
  );
}

function App() {
  const app = createStore();
  const { env, screen, failure } = app;
  bindKeys(app, activatePane);
  const panes = [
    { name: "convert", title: "Import" },
    { name: "queue", title: "Queue" },
    { name: "jobs", title: "Completed" },
  ] as const;
  const currentPane = () => screen() === "browse" || screen() === "validate" ? "jobs" : screen();
  const tabs = new Map<Screen, ViewRef>();
  let panel: ViewRef | undefined;
  const panelRef = (node: ViewRef) => { panel = node; };
  const sidebar = createContextPane(app);
  const focusContent = () => panel?.focus();
  function activatePane(name: Screen) {
    app.navigate(name);
    if (screen() === name) setTimeout(() => panel?.focus(), 0);
  }

  return (
    <View class="flex-1 p-1 gap-0">
      <View class="border border-border focus-within:border-primary px-3">
        <View class="flex-row items-center gap-2">
          <Brand />
          <View class="flex-1" />
          <Button onPress={app.toggleTheme} accessibilityLabel="Switch theme" class="px-2">
            <Text class="text-foreground">{`[t] ${colorScheme().toUpperCase()}`}</Text>
          </Button>
        </View>
        <Text class="text-muted-foreground">
          {`TUI${env.version ? ` v${env.version}` : ""} [${headerPath(env.cwd || ".", env.version.length)}]`}
        </Text>
      </View>
      <View class="border border-border focus-within:border-primary" style={{ paddingTop: 16, paddingBottom: 16 }}>
        <View class="flex-row">
          <Each of={panes} key={(pane) => pane.name}>
            {(pane, index) => (
              <View
                captureKeys={["left", "right"]}
                onKeyDown={(event) => {
                  if (!event.defaultPrevented) return;
                  const step = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
                  if (step) tabs.get(panes[(index() + step + panes.length) % panes.length].name)?.focus();
                }}
              >
                <ScreenTab name={pane().name} title={pane().title} current={currentPane}
                  tabRef={(node) => tabs.set(pane().name, node)} onSelect={activatePane} />
              </View>
            )}
          </Each>
        </View>
      </View>
      <View class="flex-1 flex-row">
        <If when={sidebar.present()}>
          <ContextPane app={app} pane={sidebar} enterContent={focusContent} />
        </If>
        <If
          when={compact()}
          else={
            <View class="flex-1 flex-row gap-1">
              <MainPanel app={app} panelRef={panelRef} sidebar={sidebar} />
              <If when={screen() !== "convert" || (app.optionsOpen() && app.source())}>
                <Inspector app={app} />
              </If>
            </View>
          }
        >
          <If
            when={screen() === "convert" || screen() === "jobs"}
            else={
              <Scroll class="flex-1">
                <MainPanel app={app} panelRef={panelRef} sidebar={sidebar} />
                <Inspector app={app} />
              </Scroll>
            }
          >
            <MainPanel app={app} panelRef={panelRef} sidebar={sidebar} />
          </If>
        </If>
      </View>

      <If when={screen() === "jobs"}><SavedJobPrompt app={app} /></If>
      <If when={app.helpOpen()}>
        <View class="border border-border px-2">
          <Text class="text-secondary">KEYBOARD SHORTCUTS</Text>
          <Text class="text-muted">←/→ Tabs   Enter Open   ← List   ↑/↓ Choose   → Content   Tab / Shift+Tab Move   t Theme   ? Close</Text>
          <Text class="text-foreground">{app.shortcuts().join("   ")}</Text>
        </View>
      </If>
      <If when={app.status()}>
        <Text classList={{ "text-destructive": app.failed(), "text-foreground": !app.failed() }}>
          {app.failed() ? `Error · ${app.status()}` : app.status()}
        </Text>
      </If>
      <View class="flex-row border border-border p-2">
        <If
          when={screen() === "convert"}
          else={
            <Text class="flex-1 text-muted">{`CTX: ${app.context()} │ ${compact() ? "" : "[1–3] Tabs   "}${screen() === "convert" ? "[c] Convert   " : screen() === "queue" && app.attempt() ? (failure() ? "[r] Retry   " : "[l] Log   ") : ""}${compact() ? "↵ · [?]" : "Tab · ↵   [?] Help"}`}</Text>
          }
        >
          <Text class="flex-1 text-muted">Tab Move Enter Select ? Help</Text>
        </If>
        <If when={!compact() && (app.running() || app.results().length > 0)}>
          <Text class="text-muted">{`JOBS: ${app.running() ? 1 : 0} active · ${app.results().length} completed`}</Text>
        </If>
      </View>
    </View>
  );
}

mount(App);
