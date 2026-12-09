import { useRenderer } from "@opentui/solid";
import { onCleanup } from "solid-js";
import { colorScheme, signal } from "./src/reactivity";
import { Button, Each, If, Text, View, installNavigation, type ViewRef } from "./src/widgets";
import { titleFrames } from "./src/scramble";
import { ScreenTab } from "./src/components";
import { Inspector } from "./src/Inspector";
import { compact, headerPath } from "./src/layout";
import { JobActions, SavedJobPrompt } from "./src/screens/JobsScreen";
import { DatasetScreen } from "./src/screens/DatasetScreen";
import { MainPanel } from "./src/MainPanel";
import { ContextPane, createContextPane } from "./src/ContextPane";
import { createStore, type Screen, type Store } from "./src/store";

function Brand() {
  const frame = signal(0);
  const timer = setInterval(() => {
    frame.set(frame() + 1);
    if (frame() === titleFrames.length - 1) clearInterval(timer);
  }, 50);
  onCleanup(() => clearInterval(timer));
  return (
    <View>
      <Text accessibilityLabel="Corpora" style={{ color: "#ffb43f" }} class="font-mono font-bold">
        {titleFrames[frame()]}
      </Text>
      <Text class="text-muted-foreground">Tools that follow the text, not the reader</Text>
    </View>
  );
}

function bindKeys(app: Store, activate: (screen: Screen) => void, validateCorpus: () => void, enabled: () => boolean) {
  const { screen, busy, failure, paths } = app;
  installNavigation(
    {
      f4: validateCorpus,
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
    }, enabled,
  );
}

export function App(props: { store?: Store } = {}) {
  const app = props.store ?? createStore();
  const renderer = useRenderer();
  const validation = signal<Store | undefined>(undefined);
  let previousFocus: typeof renderer.currentFocusedRenderable;
  function showValidation() {
    if (validation()) return;
    previousFocus = renderer.currentFocusedRenderable;
    previousFocus?.blur();
    const session = app.newSession();
    session.otherCorpus();
    validation.set(session);
  }
  function back() {
    validation.set(undefined);
    if (previousFocus && !previousFocus.isDestroyed) previousFocus.focus();
  }
  return <box flexGrow={1}>
    <box flexGrow={1} visible={!validation()}>
      <Workspace app={app} enabled={() => !validation()} validateCorpus={showValidation} />
    </box>
    <If when={validation()}>{session => <Workspace app={session()} back={back}
      enabled={() => !!validation()} validateCorpus={back} />}</If>
  </box>;
}

function Workspace(props: { app: Store; back?: () => void; validateCorpus: () => void; enabled: () => boolean }) {
  const app = props.app;
  const { env, screen, failure } = app;
  bindKeys(app, activatePane, props.validateCorpus, props.enabled);
  const panes = [
    { name: "convert", title: "Import" },
    { name: "queue", title: "Queue" },
    { name: "jobs", title: "Completed" },
  ] as const;
  const datasetOpen = () => screen() === "browse" && app.scoped() && !app.sectionBrowser();
  const currentPane = () => screen() === "browse" || screen() === "validate" ? "jobs" : screen();
  const tabs = new Map<Screen, ViewRef>();
  let panel: ViewRef | undefined;
  const panelRef = (node: ViewRef) => { panel = node; };
  const sidebar = createContextPane(app);
  const focusContent = () => panel?.focus();
  function activatePane(name: Screen) {
    if (props.back) return;
    app.navigate(name);
    if (screen() === name) setTimeout(() => panel?.focus(), 0);
  }

  return (
    <View class="flex-1 bg-background">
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
      <If when={!props.back}><View class="border border-border focus-within:border-primary">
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
      </If>
      <View class="flex-1 flex-row">
        <If when={datasetOpen()}><DatasetScreen app={app} /></If>
        <If when={!datasetOpen()}>
          <If when={sidebar.present()}>
            <ContextPane app={app} pane={sidebar} enterContent={focusContent} />
          </If>
          <MainPanel app={app} back={props.back} panelRef={panelRef} sidebar={sidebar} />
          <If when={!compact() && screen() !== "jobs" && (screen() !== "convert" || (app.optionsOpen() && app.source()))}>
            <Inspector app={app} />
          </If>
        </If>
      </View>

      <If when={screen() === "jobs"}><SavedJobPrompt app={app} /><JobActions app={app} /></If>
      <If when={app.helpOpen()}>
        <View class="border border-border px-2">
          <Text class="text-secondary">KEYBOARD SHORTCUTS</Text>
          <Text class="text-muted">←/→ Tabs   Enter Open   ← List   ↑/↓ Choose   → Content   Tab / Shift+Tab Move   F4 Validate a corpus…   t Theme   ? Close</Text>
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
        <Button accessibilityLabel={props.back ? "Back to workspace" : "Validate a corpus…"} onPress={props.validateCorpus}>
          <Text class="text-primary">{props.back ? "[F4] Back" : "[F4] Validate a corpus…"}</Text>
        </Button>
        <If when={!compact() && (app.running() || app.results().length > 0)}>
          <Text class="text-muted">{`JOBS: ${app.running() ? 1 : 0} active · ${app.results().length} completed`}</Text>
        </If>
      </View>
    </View>
  );
}
