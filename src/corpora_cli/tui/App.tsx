// The corpora terminal app: convert, validate and browse through the `corpora`
// command. Run it with `corpora tui` (that is `nsh run App.tsx --target tui`).
import { token, colorScheme, keymap, mount, signal, Scroll, Text, View } from "nsh";
import { Button } from "nsh/base";
import { titleFrames } from "./src/scramble";
import { ScreenTab } from "./src/components";
import { Inspector } from "./src/Inspector";
import { compact, headerPath, railWidth } from "./src/layout";
import { MainPanel } from "./src/MainPanel";
import { Hierarchy } from "./src/screens/BrowseScreen";
import { createStore, type Store } from "./src/store";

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

function bindKeys(app: Store) {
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
      "1": () => app.navigate("convert"),
      "2": () => app.navigate("queue"),
      "3": () => app.navigate("jobs"),
      "4": () => app.navigate("validate"),
      t: app.toggleTheme,
      c: () => {
        if (screen() === "convert" && !paths.pickerOpen() && app.source().trim()) app.convert();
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
  bindKeys(app);

  return (
    <View
      class="flex-1 p-1 gap-0"
      //  style={{ backgroundColor: token("background") }}
    >
      <View class="border border-border px-3">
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
      <View class="flex-1 gap-0" style={{ flexDirection: compact() ? "column" : "row" }}>
        <View
          class={compact() ? "border border-border px-1" : "border border-border px-0 py-0 gap-0"}
          style={{
            //   backgroundColor: token("card"),
            width: compact() ? "100%" : railWidth(),
            flexDirection: compact() ? "row" : "column",
          }}
        >
          <If when={!compact()}>
            <Text style={{ color: token("secondary") }} class="font-bold p-1">
              PANE [1–4]
            </Text>
          </If>
          <ScreenTab name="convert" title="Import" current={screen} onSelect={app.navigate} />
          <ScreenTab name="queue" title="Queue" current={screen} onSelect={app.navigate} />
          <ScreenTab name="jobs" title="Completed" current={screen} onSelect={app.navigate} />
          <ScreenTab
            name="validate"
            title="Validation"
            current={() => (screen() === "browse" ? "validate" : screen())}
            onSelect={app.navigate}
          />
          <If when={!compact() && screen() === "browse" && app.sections().length > 0}>
            <Scroll class="flex-1">
              <Hierarchy app={app} />
            </Scroll>
          </If>
          <If when={!compact()}>
            <View class="flex-1" />
            <View class="border-t border-border pt-2 gap-1 px-2">
              <Text class="font-bold">Shortcuts</Text>
              <Each of={app.shortcuts()} key="index">
                {(hint) => <Text class="text-muted">{hint()}</Text>}
              </Each>
            </View>
          </If>
        </View>
        <If
          when={compact()}
          else={
            <View class="flex-1 flex-row gap-1">
              <MainPanel app={app} />
              <If when={screen() !== "convert" || (app.optionsOpen() && app.source())}>
                <Inspector app={app} />
              </If>
            </View>
          }
        >
          <If
            when={screen() === "convert"}
            else={
              <Scroll class="flex-1">
                <MainPanel app={app} />
              </Scroll>
            }
          >
            <MainPanel app={app} />
          </If>
        </If>
      </View>

      <If when={app.helpOpen()}>
        <View class="border border-border px-2">
          <Text class="text-secondary">KEYBOARD SHORTCUTS</Text>
          <Text class="text-muted">1–4 Pane Tab / Shift+Tab Move Enter Activate t Theme ? Close</Text>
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
            <Text class="flex-1 text-muted">{`CTX: ${app.context()} │ ${compact() ? "" : "[1–4] Pane   "}${screen() === "convert" ? "[c] Convert   " : screen() === "queue" && app.attempt() ? (failure() ? "[r] Retry   " : "[l] Log   ") : ""}${compact() ? "↵ · [?]" : "Tab · ↵   [?] Help"}`}</Text>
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
