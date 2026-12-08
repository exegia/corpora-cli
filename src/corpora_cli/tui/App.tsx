// The corpora terminal app: convert, validate and browse through the `corpora`
// command. Run it with `corpora tui` (that is `nsh run App.tsx --target tui`).
import { token, colorScheme, keymap, setColorScheme, windowSize, mount, Scroll, signal, Text, View } from "nsh";
import { Button, Checkbox, Input } from "nsh/base";
import process, { run, spawn } from "process";
import {
  convertArgs,
  defaultOutput,
  type Environment,
  indexArgs,
  inRexPane,
  nodeArgs,
  passagesArgs,
  readOutcome,
  recordLines,
  resolvePath,
  type Section,
  sectionRows,
  sidecarError,
  validateArgs,
} from "./src/commands";

const TEN_MINUTES = 600_000;

type SourceEntry = { name: string; size: number };
function workspaceFiles(raw: string | undefined): SourceEntry[] {
  try {
    const rows = JSON.parse(raw || "[]");
    return Array.isArray(rows) ? rows.filter(row => row && typeof row.name === "string" && Number.isFinite(row.size)) : [];
  } catch {
    return [];
  }
}
function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1048576).toFixed(1)} MiB`;
}

function environment(): Environment & { files: SourceEntry[]; version: string } {
  let env: Record<string, string> = {};
  try {
    env = process.env;
  } catch {
    // No process access on this platform: paths are used as typed.
  }
  return {
    version: env.CORPORA_TUI_VERSION || "",
    files: workspaceFiles(env.CORPORA_TUI_SOURCES),
    cwd: env.CORPORA_TUI_CWD ?? "",
    home: env.HOME ?? "",
    inRex: Boolean(env.REX_BLOCK || env.REX_SESSION),
  };
}

type ConversionRequest = { source: string; output: string; repair: boolean; save: boolean; id: string };

type Screen = "convert" | "validate" | "browse" | "jobs" | "queue";

function ScreenTab(props: { name: Screen; title: string; current: () => Screen; onSelect: (s: Screen) => void }) {
  const number = { convert: 1, queue: 2, jobs: 3, validate: 4, browse: 4 }[props.name];
  const short = { convert: "Imp", queue: "Que", jobs: "Out", validate: "Val", browse: "Val" }[props.name];
  const narrow = () => windowSize().width < 800;
  return (
    <Button role="tab" accessibilityLabel={props.title} selected={props.current() === props.name}
      onPress={() => props.onSelect(props.name)}
      class="flex-row px-2 py-1 selected:bg-primary hover:bg-muted focus:bg-accent">
      <Text class="flex-1 text-foreground font-semibold">{narrow() ? (windowSize().width >= 520 ? props.title : short) :
        `${props.current() === props.name ? "> " : "  "}${props.title}`}</Text>
      <If when={!narrow()}><Text class="text-muted-foreground">{`[${number}]`}</Text></If>
    </Button>
  );
}

function Field(props: { label: string; value: () => string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <View class="gap-1">
      <Text class="text-muted-foreground">{props.label}</Text>
      <Input
        value={props.value()}
        onChange={({ value }) => props.onChange(value)}
        placeholder={props.placeholder}
        accessibilityLabel={props.label}
        class="border border-border focus:border-primary bg-muted rounded-(--radius) px-3 py-2 text-foreground"
      />
    </View>
  );
}

function Action(props: { title: string; busy: () => boolean; onPress: () => void }) {
  return (
    <Button
      onPress={props.onPress}
      disabled={props.busy()}
      busy={props.busy()}
      class="self-start px-4 py-1 rounded-(--radius) bg-primary disabled:opacity-50"
    >
      <Text class="text-primary-foreground font-semibold">{props.busy() ? "Working…" : props.title}</Text>
    </Button>
  );
}

function Lines(props: { title: string; lines: () => string[] }) {
  return (
    <If when={props.lines().length > 0}>
      <View class="gap-1 border border-border rounded-(--radius) p-3">
        <Text class="font-semibold text-foreground">{props.title}</Text>
        <Each of={props.lines()} key="index">
          {(line) => <Text class="text-foreground">{line()}</Text>}
        </Each>
      </View>
    </If>
  );
}

function App() {
  const env = environment();
  const screen = signal<Screen>("convert");
  const busy = signal(false);
  const status = signal("");
  const failed = signal(false);
  function headerPath(path: string) {
    const limit = Math.max(5, Math.floor((windowSize().width / 8 - 64) / 2));
    return path.length > limit ? "…" + path.slice(1 - limit) : path;
  }
  const compact = () => windowSize().width < 800;
  // At the terminal's default cell size the rail grows from 22 to 26 columns.
  const railWidth = () => Math.min(208, Math.max(176, windowSize().width * 0.20));
  const filterOpen = signal(false);
  const helpOpen = signal(false);
  const phase = signal("");
  const attempt = signal("");
  const failure = signal("");
  let retryInput: ConversionRequest | undefined;
  function retry() {
    if (!retryInput || busy()) return;
    runConversion(retryInput);
  }
  const running = signal(false);
  const runTarget = signal("");
  const stages = () => ["validating", "converting", "finalizing", ...(retryInput?.save ? ["uploading"] : [])];
  const stageNumber = () => stages().indexOf(phase()) + 1;
  const showLog = signal(true);
  const filter = signal("");
  const selected = signal<string[]>([]);
  const pending = signal<ConversionRequest[]>([]);
  const batchCount = signal(0);
  const results = signal<{ path: string; job: string }[]>([]);
  const usePane = signal(false);

  // Convert
  const source = signal("");
  const output = signal("");
  const repair = signal(false);
  const optionsOpen = signal(false);
  const lookupId = signal("");
  const isEpub = () => /\.epub$/i.test(source().trim());
  const saveJob = signal(false);
  const jobId = signal("");
  const archive = signal("");
  const log = signal<string[]>([]);

  // Validate and browse share the corpus: what was just converted is next.
  const corpus = signal("");
  const verdict = signal<Record<string, unknown> | null>(null);
  const sections = signal<Section[]>([]);
  const nodeTypes = signal<string[]>([]);
  const passages = signal<{ node: number; ref: string; text: string }[]>([]);
  const passagesOf = signal("");
  const node = signal<string[]>([]);

  function finish(message: string, isFailure: boolean) {
    if (running()) {
      running.set(false);
      if (isFailure) failure.set(message);
    }
    busy.set(false);
    failed.set(isFailure);
    status.set(message);
  }

  /** Runs a `--json` command and hands its result to `done`. */
  async function query(args: string[], done: (data: Record<string, unknown>) => string) {
    busy.set(true);
    status.set(`corpora ${args[0]}…`);
    try {
      const result = await run("corpora", args, { timeoutMs: TEN_MINUTES });
      const outcome = readOutcome(result.code, result.stdout, result.stderr);
      if (!outcome.ok || outcome.data === null) return finish(outcome.message, true);
      finish(done(outcome.data), false);
    } catch (error) {
      finish(String((error as Error)?.message ?? error), true);
    }
  }

  /** Runs a command to the end, showing each line it prints as it arrives. */
  function stream(args: string[], done: (code: number, stdout: string[]) => void, onLine?: (line: string) => void) {
    busy.set(true);
    log.set([]);
    const printed: string[] = [];
    try {
      const child = spawn("corpora", args, { lines: true });
      child.on("stdout", (line) => {
        if (onLine) return onLine(line);
        printed.push(line);
        log.update((lines) => [...lines, line]);
      });
      child.on("stderr", (line) => log.update((lines) => [...lines.slice(-200), line]));
      child.on("exit", (result) => {
        if (result.error) return finish(result.error, true);
        done(result.code ?? 1, printed);
      });
    } catch (error) {
      finish(String((error as Error)?.message ?? error), true);
    }
  }

  function convert() {
    if (busy()) return;
    if (!source().trim()) return finish("Name a source: an EPUB, TEI or PDF file.", true);
    const files = selected().length ? selected() : [source()];
    const parent = resolvePath(output(), env).replace(/\/+$/, "");
    const requests = files.map((name): ConversionRequest => ({
      source: name,
      output: files.length === 1 ? output() : parent ? `${parent}/${defaultOutput(name).split("/").pop()}` : "",
      repair: repair() && /\.epub$/i.test(name),
      save: saveJob() && /\.epub$/i.test(name),
      id: files.length === 1 ? jobId().trim() : "",
    }));
    const targets = requests.map(req => convertArgs(req, env)[3]);
    if (new Set(targets).size !== targets.length) return finish("Selected files share an output name. Convert them separately.", true);
    batchCount.set(requests.length);
    pending.set(requests.slice(1));
    runConversion(requests[0]);
  }

  function runConversion(request: ConversionRequest) {
    const args = convertArgs(request, env);
    const target = args[3];
    retryInput = request;
    runTarget.set(target); attempt.set(args[1]); phase.set(""); failure.set(""); running.set(true);
    dismissCompletion();
    screen.set("queue");
    function succeeded(job: string, message: string) {
      corpus.set(target);
      lookupId.set(job);
      results.update(rows => [{ path: target, job }, ...rows.filter(row => row.path !== target)]);
      finish(message, false);
      const next = pending()[0];
      if (next) {
        pending.set(pending().slice(1));
        runConversion(next);
      } else {
        screen.set("jobs");
      }
    }
    status.set(`Converting to ${target}…`);
    if (/\.epub$/i.test(request.source)) {
      const argsForSidecar = ["sidecar", ...args];
      const saving = request.save;
      if (saving) argsForSidecar.push(...(request.id ? ["--job-id", request.id] : ["--save-job"]));
      let outcome = "";
      let detail = "";
      stream(argsForSidecar, (code) => {
        if (code !== 0 || outcome !== "succeeded") return finish(detail || `Conversion failed (exit ${code}).`, true);
        succeeded(saving ? request.id : "", saving ? `Saved job ${request.id}` : `Converted: ${target}`);
      }, (line) => {
        let event;
        try { event = JSON.parse(line); } catch { return; }
        if (saving && event.job_id) {
          request.id = event.job_id;
          if (batchCount() === 1 && source() === request.source) jobId.set(request.id);
        }
        if (event.type === "progress") { phase.set(event.phase); status.set(`Converting · ${event.phase}`); }
        if (event.type === "finished") outcome = event.outcome;
        if (event.type === "error" || event.error) detail = sidecarError(event.error || event);
        if (event.outcome === "cancelled") detail = "Conversion cancelled.";
        const message = event.phase || event.message || detail;
        if (message) log.update((lines) => [...lines.slice(-199), message]);
      });
      return;
    }
    const command = usePane() ? inRexPane(args, "convert") : args;
    stream(command, (code) => {
      if (code !== 0) return finish(`Conversion failed (exit ${code}).`, true);
      succeeded("", `Converted: ${target}`);
    });
  }

  function validate() {
    if (corpus().trim() === "") return finish("Name a corpus: a bundle directory or an archive.", true);
    verdict.set(null);
    if (usePane()) {
      const args = inRexPane(validateArgs(corpus(), env), "validate");
      status.set("Validating in a Rex pane…");
      return stream(args, (code) =>
        finish(code === 0 ? "Valid (see the pane below)." : `Not valid (exit ${code}; see the pane).`, code !== 0),
      );
    }
    query(validateArgs(corpus(), env), (data) => {
      verdict.set(data);
      failed.set(data.valid !== true);
      return data.valid === true ? "Validation: valid" : "Validation: INVALID";
    });
  }

  function browse() {
    if (corpus().trim() === "") return finish("Name a corpus: a bundle directory or an archive.", true);
    passages.set([]);
    node.set([]);
    query(indexArgs(corpus(), env), (data) => {
      const rows = sectionRows(data);
      sections.set(rows);
      nodeTypes.set(
        ((data.node_types ?? []) as Record<string, unknown>[]).map(
          (row) => `${row.type}${row.is_slot ? " (slot)" : ""}: ${row.count}`,
        ),
      );
      return `${rows.length} sections`;
    });
  }

  function open(ref: string) {
    node.set([]);
    query(passagesArgs(corpus(), ref, env), (data) => {
      const rows = ((data.passages ?? []) as Record<string, unknown>[]).map((p) => ({
        node: Number(p.node ?? 0),
        ref: String(p.ref ?? ""),
        text: String(p.text ?? ""),
      }));
      passages.set(rows);
      passagesOf.set(ref);
      return `${rows.length} passages under ${ref}`;
    });
  }

  function inspect(number: number) {
    query(nodeArgs(corpus(), number, env), (data) => {
      node.set([
        `node ${data.node} (${data.otype}), slots ${data.first_slot}–${data.last_slot}`,
        ...recordLines(data.features),
      ]);
      return `Node ${number}`;
    });
  }

  function navigate(next: Screen) {
    if (screen() === next || busy()) return;
    dismissCompletion();
    screen.set(next);
    if (!busy()) { status.set(""); failed.set(false); }
  }

  const context = () => ({convert:"Import",queue:"Queue",jobs:"Completed",validate:"Validation",browse:"Validation"})[screen()];
  const destination = () => output().trim() ? resolvePath(output(), env) :
    source().trim() ? defaultOutput(resolvePath(source(), env)) : "";
  function pickSource(value: string) {
    selected.set([]); source.set(value); jobId.set("");
    if (!busy()) status.set("");
  }
  type FolderEntry = { name: string; folder: boolean };
  const pickerOpen = signal(false);
  const directory = signal("");
  const parentDirectory = signal("");
  const entries = signal<FolderEntry[]>([]);
  const prefix = signal("");
  const page = signal(0);
  const pickerMessage = signal("");
  const loadingFolder = signal(false);
  const matches = () => entries().filter(entry => entry.name.toLowerCase().includes(prefix().toLowerCase()));
  const pageSize = 8;
  let listing = 0;

  async function listSources(path: string): Promise<{directory: string; parent: string; entries: FolderEntry[]}> {
    const result = await run("corpora", ["tui-list-sources", "--", path], { timeoutMs: 10000 });
    if (result.code !== 0) throw new Error(result.stderr.trim() || "Cannot open this folder.");
    return JSON.parse(result.stdout);
  }

  const suggestions = signal<FolderEntry[]>([]);
  const highlighted = signal(0);
  let completionRequest = 0;
  let removeCompletionKeys: (() => void) | undefined;
  let cachedDirectory: { path: string; listing: ReturnType<typeof listSources> } | undefined;

  function dismissCompletion() {
    ++completionRequest;
    removeCompletionKeys?.();
    removeCompletionKeys = undefined;
    suggestions.set([]);
  }

  function completePath() {
    const entry = suggestions()[highlighted()];
    if (!entry) return;
    const value = source();
    const base = value.slice(0, value.lastIndexOf("/") + 1);
    const completed = base + entry.name + (entry.folder ? "/" : "");
    editPath(completed, entry.folder);
  }

  async function editPath(value: string, suggest = true) {
    pickSource(value);
    dismissCompletion();
    pickerOpen.set(false);
    if (!value || !suggest) return;
    const request = completionRequest;
    const slash = value.lastIndexOf("/");
    const base = value.slice(0, slash + 1);
    const prefix = value.slice(slash + 1).toLowerCase();
    const path = resolvePath(base || ".", env);
    if (cachedDirectory?.path !== path) cachedDirectory = { path, listing: listSources(path) };
    const cached = cachedDirectory;
    try {
      const data = await cached.listing;
      if (request !== completionRequest) return;
      const entries = data.entries.filter(entry => entry.name.toLowerCase().startsWith(prefix)
        && (entry.folder || entry.name !== value.slice(slash + 1)));
      if (!entries.length) return;
      highlighted.set(0);
      suggestions.set(entries);
      const move = (step: number) => highlighted.set((highlighted() + step + entries.length) % entries.length);
      removeCompletionKeys = keymap.bind({
        up: () => move(-1), down: () => move(1), tab: completePath, escape: dismissCompletion,
      }, { when: "always", forFocus: true, overFocused: true });
    } catch {
      if (cachedDirectory === cached) cachedDirectory = undefined;
    }
  }

  async function visitFolder(path: string) {
    const request = ++listing;
    loadingFolder.set(true);
    pickerMessage.set("");
    try {
      const data = await listSources(path);
      if (request !== listing) return;
      entries.set(data.entries);
      directory.set(data.directory);
      parentDirectory.set(data.parent);
      prefix.set("");
      page.set(0);
    } catch (error) {
      if (request === listing) pickerMessage.set(String((error as Error).message));
    } finally {
      if (request === listing) loadingFolder.set(false);
    }
  }

  function openPicker() {
    dismissCompletion();
    pickerOpen.set(true);
    visitFolder(directory() || env.cwd || ".");
  }
  function togglePath() {
    if (pickerOpen()) { pickerOpen.set(false); return; }
    openPicker();
  }
  function choosePath(path: string) {
    pickSource(path);
    pickerOpen.set(false);
  }
  function PathPicker() {
    return <View class="border border-border px-3 py-2 gap-2 bg-browser">
      <Button accessibilityLabel="Close browser" class="self-start" onPress={() => pickerOpen.set(false)}><Text class="text-muted-foreground">← Back to import</Text></Button>
      <Text class="text-muted-foreground">{directory()}</Text>
      <If when={pickerMessage()}><Text class="text-destructive">{pickerMessage()}</Text></If>
      <If when={loadingFolder()}><Text>Opening folder…</Text></If>
      <If when={directory() && !loadingFolder()}>
        <View class="flex-row flex-wrap gap-4">
          <Button disabled={directory() === parentDirectory()} onPress={() => visitFolder(parentDirectory())}><Text>↑ Parent folder</Text></Button>
          <Button onPress={() => choosePath(directory())}><Text>Use this folder</Text></Button>
        </View>
        <Field label="Filter this folder" value={prefix} onChange={v => { prefix.set(v); page.set(0); }} placeholder="Part of a file or folder name" />
        <Each of={matches().slice(page() * pageSize, (page() + 1) * pageSize)} key={entry => entry.name}>
          {entry => <Button class="self-start px-1 focus:bg-accent" onPress={() => {
            const path = directory().replace(/\/+$/, "") + "/" + entry().name;
            if (entry().folder) visitFolder(path); else choosePath(path);
          }}><Text>{entry().folder ? entry().name + "/" : entry().name}</Text></Button>}
        </Each>
        <If when={!matches().length}><Text class="text-muted-foreground">{prefix() ? "No matching names." : "No folders or supported sources here."}</Text></If>
        <If when={matches().length > pageSize}><View class="flex-row gap-2">
          <Button disabled={!page()} onPress={() => page.set(page() - 1)}><Text>Previous</Text></Button>
          <Text>{`${page() + 1} / ${Math.ceil(matches().length / pageSize)}`}</Text>
          <Button disabled={(page() + 1) * pageSize >= matches().length} onPress={() => page.set(page() + 1)}><Text>Next</Text></Button>
        </View></If>
      </If>

    </View>;
  }
  const selectedFile = () => env.files.find(file => file.name === source());
  const heading = () => ({
    convert: "SOURCE FILE BROWSER", jobs: "COMPLETED TEXT-FABRIC DATASETS",
    queue: failure() ? "CONVERSION HALTED" : "CONVERSION QUEUE → TEXT-FABRIC",
    validate: "VALIDATION INSPECTOR", browse: "TEXT & SECTION INSPECTOR",
  })[screen()];
  function toggleFile(name: string) {
    const names = selected().includes(name) ? selected().filter(item => item !== name) : [...selected(), name];
    selected.set(names);
    source.set(names.includes(name) ? name : names[names.length - 1] || "");
    jobId.set("");
  }
  const shortcuts = () => {
    switch (screen()) {
      case "convert": return ["o      Browse files", "Space  Toggle file", "c      Convert → TF", "/      Filter"];
      case "queue": return failure() ? ["r      Retry job", "l      Toggle log"] : ["l      Toggle log"];
      case "validate": return ["v      Check corpus", "4      Validation"];
      default: return ["Tab    Switch control", "Enter  Inspect"];
    }
  };
  function toggleTheme() { setColorScheme(colorScheme() === "dark" ? "light" : "dark"); }
  keymap.bind({
    "shift+/": () => helpOpen.set(!helpOpen()),
    "v": () => { if (!busy() && screen() === "validate") validate(); },
    "/": () => { if (screen() === "convert") filterOpen.set(!filterOpen()); },
    "o": () => { if (screen() === "convert") togglePath(); },
    "1": () => navigate("convert"), "2": () => navigate("queue"),
    "3": () => navigate("jobs"), "4": () => navigate("validate"), "t": toggleTheme,
    "c": () => { if (screen() === "convert" && !pickerOpen() && source().trim()) convert(); },
    "r": () => { if (screen() === "queue" && failure()) retry(); },
    "l": () => { if (screen() === "queue") showLog.set(!showLog()); },
  }, {when:"notEditing"});

  function Hierarchy() {
    return <View class="gap-1">
      <Text class="font-bold text-secondary">HIERARCHY</Text>
      <Each of={sections()} key={(row) => row.ref}>
        {(row) => <Button onPress={() => open(row().ref)} disabled={busy()} class="hover:bg-muted" accessibilityLabel={`Open ${row().ref}`}>
          <Text class="text-foreground">{`${row().depth > 0 ? "  └ " : ""}${row().title}`}</Text>
        </Button>}
      </Each>
    </View>;
  }

  function Inspector() {
    return (
          <View class="border border-border bg-muted" style={{width: compact() ? "100%" : Math.max(216,(windowSize().width - railWidth() - 24) * 0.40)}}>
            <View class="border-b border-border px-2 py-1 flex-row items-center">
              <Text class="flex-1 font-bold text-foreground">{`INSPECTOR • ${({convert:"FILE",queue:failure() ? "RECOVERY" : "JOB",jobs:"OUTPUT",validate:"VALIDATION",browse:"NODE"})[screen()]}`}</Text>
              <Text class="text-secondary">{screen() === "queue" ? failure() ? "[FAILED]" : running() ? "[RUNNING]" : "" : screen() === "convert" && source() ? "[SELECTED]" : ""}</Text>
            </View>
            <View class="p-3 gap-2">
            <Text class="text-muted-foreground">{screen() === "convert" ? "SELECTED SOURCE" : screen() === "queue" ? "ACTIVE TARGET" : "DATASET"}</Text>
            <Text class="text-foreground">{screen() === "convert" ? source() || "Select a source file." : screen() === "queue" ? runTarget() || "—" : corpus() || "—"}</Text>
            <If when={screen() === "convert" && source()}>
              <Text class="text-muted-foreground">{resolvePath(source(), env)}</Text>
              <Text class="border-t border-border pt-2 text-muted-foreground">METADATA</Text>
              <Text class="text-foreground">{`Format:    ${source().split(".").pop()?.toUpperCase() || "—"}`}</Text>
              <If when={selectedFile()}>{(file) => <Text class="text-foreground">{`Size:      ${formatSize(file().size)}`}</Text>}</If>
              <Text class="text-foreground">Target:    Text-Fabric (.tf)</Text>
              <Text class="text-muted-foreground">DESTINATION</Text><Text class="text-foreground">{destination()}</Text>
            </If>
            <If when={screen() === "queue" && attempt()}>
              <Text class="text-muted-foreground">{failure() ? "RECOVERY" : "CURRENT STAGE"}</Text>
              <Text class="text-foreground">{failure() || phase() || (running() ? "Starting" : "Finished")}</Text>
              <If when={failure()}><Text class="text-muted-foreground">Retry reuses the source, output and job settings.</Text></If>
            </If>
            <If when={screen() === "browse" && node().length}><Lines title="TF FEATURES" lines={node} /></If>
            <If when={screen() === "validate" && verdict()}><Lines title="DIAGNOSTICS" lines={() => (verdict()?.reasons as string[]) || []} /></If>
            <If when={screen() === "jobs" && lookupId()}><Text class="text-muted-foreground">OWNER JOB</Text><Text class="text-foreground">{lookupId()}</Text></If>
            </View>
          </View>
    );
  }

  function MainPanel() {
    return (
          <View class="flex-1 border" classList={{"border-destructive": screen() === "queue" && Boolean(failure()), "border-primary": !(screen() === "queue" && failure())}}>
            <View class="flex-row items-center px-2 py-1 gap-2 bg-muted border-b border-border">
              <If when={screen() !== "convert"}><Text class={screen() === "queue" && failure() ? "bg-destructive text-background" : "bg-primary text-primary-foreground"}>{screen() === "queue" && failure() ? "ERR" : "FOCUS"}</Text></If>
              <If when={screen() === "convert"} else={<Text class="flex-1 font-bold text-foreground">{heading()}</Text>}>
                <Text class="flex-1 font-bold text-foreground">{pickerOpen() ? "File browser" : "Source file or folder"}</Text>
              </If>
              <If when={screen() === "jobs"}><Text class="text-secondary">{`${results().length} READY`}</Text></If>
            </View>
            <Scroll class="flex-1">
              <View class="px-3 py-2 gap-2">
        <If when={env.inRex && screen() === "validate"}>
          <Checkbox
            checked={usePane()}
            onChange={({ checked }) => usePane.set(checked)}
            accessibilityLabel="Run in a Rex pane"
            class="self-start flex-row items-center gap-2 py-1"
          >
            <Text class="text-muted-foreground">Run in a Rex pane</Text>
          </Checkbox>
        </If>

          <If when={screen() === "convert"}>
            <View class={compact() ? "gap-4" : "gap-5"}>
              <If when={pickerOpen()}><PathPicker /></If>
              <If when={!pickerOpen() && env.files.length > 0}><View class="gap-1">
                <View class="flex-row items-center gap-2">
                  <Text class="flex-1 text-muted-foreground">In this folder</Text>
                  <Button accessibilityLabel="Filter files" onPress={() => filterOpen.set(!filterOpen())}><Text>Filter  [/]</Text></Button>
                </View>
                <If when={filterOpen()}><Field label="Filename filter" value={filter} onChange={filter.set} placeholder="Filter files" /></If>
                <Each of={env.files.filter(file => file.name.toLowerCase().includes(filter().toLowerCase()))} key={(file) => file.name}>
                  {(file) => <Button onPress={() => toggleFile(file().name)} accessibilityLabel={file().name}
                    class="flex-row px-1 hover:bg-muted focus:bg-accent" classList={{"bg-primary": source() === file().name}}>
                    <Text class="flex-1 text-foreground">{`${source() === file().name ? ">[x]" : selected().includes(file().name) ? " [x]" : " [ ]"}  ${file().name}`}</Text>
                    <If when={!compact()}><Text class="text-muted-foreground">{`${(file().name.split(".").pop() || "").toUpperCase().padEnd(5)} ${formatSize(file().size).padStart(8)}`}</Text></If>
                  </Button>}
                </Each>
              </View></If>
              <If when={!pickerOpen() && source().trim()}><Button accessibilityLabel="Conversion options" onPress={() => optionsOpen.set(!optionsOpen())} class="self-start">
                <Text class="text-muted-foreground">{optionsOpen() ? "▾ Conversion options" : "▸ Conversion options"}</Text>
              </Button></If>
              <If when={!pickerOpen() && source().trim() && optionsOpen()}>
                <View class="border-l border-border pl-3 gap-2">
                  <If when={env.inRex && !isEpub()}>
                    <Checkbox checked={usePane()} onChange={({ checked }) => usePane.set(checked)}
                      accessibilityLabel="Run in a Rex pane" class="self-start flex-row items-center gap-2 py-1">
                      <Text>Run in a Rex pane</Text>
                    </Checkbox>
                  </If>
                  <Field label={selected().length > 1 ? "Batch output parent folder" : "Output folder"} value={output} onChange={output.set}
                    placeholder={source().trim() ? defaultOutput(resolvePath(source(), env)) : "Beside the source file"} />
                  <If when={isEpub()}>
                    <Checkbox checked={repair()} onChange={({ checked }) => repair.set(checked)}
                      accessibilityLabel="Repair EPUB" class="self-start flex-row items-center gap-2 py-1">
                      <Text>Repair EPUB validation errors</Text>
                    </Checkbox>
                    <If when={saveJob()}>
                      <Field label="Job ID" value={jobId} onChange={jobId.set} placeholder="Leave blank for a new job, or enter an ID to retry" />
                    </If>
                  </If>
                </View>
              </If>
              <If when={!pickerOpen() && optionsOpen() && isEpub()}>
                <Checkbox checked={saveJob()} onChange={({ checked }) => saveJob.set(checked)}
                  accessibilityLabel="Save to my account" class="self-start flex-row items-center gap-2 py-1">
                  <Text>Save progress and ZIP to my account</Text>
                </Checkbox>
                <If when={saveJob() && jobId()}>
                  <Text class="text-muted-foreground">{`Job ID  ${jobId()}`}</Text>
                </If>
              </If>

            </View>
          </If>

          <If when={screen() === "queue"}>
            <If when={batchCount() > 1}><Text class="font-bold text-foreground">{`OVERALL BATCH · file ${batchCount() - pending().length} of ${batchCount()}`}</Text></If>
            <Text class="text-muted-foreground">{attempt() || "No conversions in this session."}</Text>
            <Each of={pending()} key={(req) => req.source}>{(req) => <Text class="text-muted-foreground">{`[ ] ${req().source} · queued`}</Text>}</Each>
            <If when={attempt()}>
              <Text class="text-secondary">{failure() ? "[!] Failed" : running() ? `[▶] ${phase() || "Starting"}` : "[✓] Finished"}</Text>
              <If when={stageNumber() > 0}>
                <Text class="text-secondary">{`[${"█".repeat(stageNumber() * 3)}${"░".repeat((stages().length - stageNumber()) * 3)}]  Stage ${stageNumber()}/${stages().length} · ${phase()}`}</Text>
                <View class="flex-row flex-wrap gap-2">
                  <Each of={stages()} key={(item) => item}>
                    {(item) => <Text class="text-muted-foreground">{`${item() === phase() && failure() ? "[!]" : item() === phase() && running() ? "[▶]" : log().includes(item()) ? "[✓]" : "[ ]"} ${item()}`}</Text>}
                  </Each>
                </View>
              </If>
              <If when={failure()}><Text class="text-destructive">{failure()}</Text><Action title="Retry conversion" busy={busy} onPress={retry} /></If>
              <Button onPress={() => showLog.set(!showLog())}><Text class="text-foreground">{showLog() ? "[l] Hide activity" : "[l] Show activity"}</Text></Button>
              <If when={showLog()}><Lines title="ACTIVITY LOG" lines={log} /></If>
            </If>
          </If>

          <If when={screen() === "jobs"}>
            <View class={compact() ? "gap-4" : "gap-5"}>
              <If when={!results().length}><Text class="text-muted-foreground">No local results yet. Reopen a saved job by ID below.</Text></If>
              <View class="flex-row bg-muted px-1"><Text class="flex-1 text-muted-foreground">DATASET</Text><Text class="text-muted-foreground">STATUS</Text></View>
              <Each of={results()} key={(row) => row.path}>
                {(row) => <Button onPress={() => { corpus.set(row().path); lookupId.set(row().job); }} class="flex-row hover:bg-muted focus:bg-accent" classList={{"bg-primary":corpus() === row().path}}>
                  <Text class="flex-1 text-foreground">{`${corpus() === row().path ? ">" : " "} ${row().path.split("/").pop()}`}</Text><Text class="text-foreground">[✓] DONE</Text>
                </Button>}
              </Each>
              <If when={results().length > 0}>
                <Action title="Inspect dataset" busy={busy} onPress={() => navigate("validate")} />
              </If>
              <Field label="Saved job ID" value={lookupId} onChange={lookupId.set} placeholder="Paste the ID from a saved EPUB conversion" />
              <Action title="Check progress" busy={busy} onPress={() => {
                if (!lookupId().trim()) return finish("Enter the saved job ID.", true);
                query(["sidecar", "job", lookupId().trim()], (data) => `Job status: ${data.status}`);
              }} />
              <If when={lookupId().trim()}>
                <Field label="Save ZIP as" value={archive} onChange={archive.set} placeholder="edition.zip" />
                <Action title="Download bundle" busy={busy} onPress={() => {
                  if (!lookupId().trim() || !archive().trim()) return finish("Enter the job ID and a new ZIP filename.", true);
                  query(["sidecar", "job", lookupId().trim(), "--output", resolvePath(archive(), env)],
                    (data) => `Saved ${data.size} bytes to ${data.path}`);
                }} />
              </If>
            </View>
          </If>

          <If when={screen() === "validate"}>
            <View class={compact() ? "gap-4" : "gap-5"}>
              <Button onPress={() => navigate("browse")}><Text class="text-foreground">Browse sections →</Text></Button>
              <Field label="Corpus" value={corpus} onChange={corpus.set} placeholder="a bundle directory, or a .zip / .corpus archive" />
              <Action title="Check corpus" busy={busy} onPress={validate} />
              <If when={verdict()}>
                {(result) => (
                  <View class="gap-2">
                    <Lines title="Checks" lines={() => recordLines(result().checks)} />
                    <Lines title="Stats" lines={() => recordLines(result().stats)} />
                    <Lines title="Reasons" lines={() => ((result().reasons ?? []) as unknown[]).map(String)} />
                  </View>
                )}
              </If>
            </View>
          </If>

          <If when={screen() === "browse"}>
            <View class={compact() ? "gap-4" : "gap-5"}>
              <Button onPress={() => navigate("validate")}><Text class="text-foreground">← Validation checks</Text></Button>
              <Field label="Corpus" value={corpus} onChange={corpus.set} placeholder="a bundle directory, or a .zip / .corpus archive" />
              <Action title="Load sections" busy={busy} onPress={browse} />
              <If when={compact() && sections().length > 0}><Hierarchy /></If>
              <If when={passages().length > 0}>
                <View class="gap-1 border border-border rounded-(--radius) p-3">
                  <Text class="font-semibold text-foreground">{`Passages: ${passagesOf()}`}</Text>
                  <Each of={passages()} key={(row) => row.node}>
                    {(row) => (
                      <Button onPress={() => inspect(row().node)} class="hover:bg-muted" accessibilityLabel={`Inspect node ${row().node}`}>
                        <Text class="text-foreground line-clamp-3">{`${row().ref}  ${row().text}`}</Text>
                      </Button>
                    )}
                  </Each>
                </View>
              </If>
              <If when={node().length}><Text class="text-muted-foreground">Selected node features are in the inspector.</Text></If>
              <Lines title="Node types" lines={nodeTypes} />
            </View>
          </If>
              </View>
            </Scroll>
            <If when={screen() === "convert" && !pickerOpen()}>
              <View class="px-3">
                <If when={suggestions().length > 0}>
                  <View>
                    <Each of={suggestions().slice(Math.floor(highlighted() / 5) * 5, Math.floor(highlighted() / 5) * 5 + 5)} key={entry => entry.name}>
                      {entry => <Text class={suggestions()[highlighted()]?.name === entry().name
                        ? "bg-completion text-background px-2" : "text-muted-foreground px-2"}>
                        {`${suggestions()[highlighted()]?.name === entry().name ? "› " : "  "}${entry().name}${entry().folder ? "/" : ""}`}
                      </Text>}
                    </Each>
                  </View>
                </If>
                <Text class="bg-prompt">{" "}</Text>
                <View class="bg-prompt flex-row items-center px-3 gap-2">
                  <Text class="bg-prompt text-primary font-bold">❯</Text>
                  <Input accessibilityLabel="Source file or folder" value={source()} placeholder="Type a file or folder path…"
                    onChange={({value}) => editPath(value)} onBlur={() => { dismissCompletion(); cachedDirectory = undefined; }}
                    class="flex-1 bg-prompt text-foreground" />
                </View>
                <Text class="bg-prompt">{" "}</Text>
                <If when={suggestions().length > 0} else={
                <Button accessibilityLabel="Open path" onPress={togglePath} class="self-start px-1">
                  <Text class="text-secondary">Browse files…  [o]</Text>
                </Button>
                }><Text class="text-muted-foreground">↑↓ Select   Tab Complete   Esc Dismiss</Text></If>
              </View>
            </If>
            <If when={screen() === "convert" && !pickerOpen() && source().trim()}>
              <View class="border-t border-border px-2 py-1 gap-2 flex-row items-center flex-wrap">
                <Text class="flex-1 text-muted-foreground">{`Save to ${destination()}`}</Text>
                <Button accessibilityLabel="Start conversion" disabled={busy()} onPress={convert} class="bg-primary px-2 py-1">
                  <Text class="text-primary-foreground">{source() ? `[c] Convert ${selected().length || 1} selected` : "[c] Convert → TF"}</Text>
                </Button>
              </View>
            </If>
            <If when={compact() && screen() !== "convert"}><Inspector /></If>
          </View>
    );
  }

  return (
    <View class="flex-1 p-1 gap-1" style={{backgroundColor: token("background")}}>
      <View class="flex-row items-center border border-border px-2 gap-2" style={{backgroundColor: token("card")}}>
        <Text style={{color: token("secondary")}} class="font-bold">Corpora</Text>
        <If when={!compact() && env.version}><Text class="text-muted-foreground">{`TUI v${env.version}`}</Text></If>
        <If when={!compact()}><Text class="flex-1 text-muted-foreground">{`${headerPath(env.cwd || ".")}`}</Text></If>
        <Button onPress={toggleTheme} accessibilityLabel="Switch theme" class="px-2">
          <Text class="text-foreground">{`[t] ${colorScheme().toUpperCase()}`}</Text>
        </Button>
      </View>
      <View class="flex-1 gap-1" style={{flexDirection: compact() ? "column" : "row"}}>
        <View class={compact() ? "border border-border px-1" : "border border-border px-3 py-3 gap-2"} style={{backgroundColor: token("card"), width: compact() ? "100%" : railWidth(), flexDirection: compact() ? "row" : "column"}}>
          <If when={!compact()}><Text style={{color: token("secondary")}} class="font-bold">PANE [1–4]</Text></If>
          <ScreenTab name="convert" title="Import" current={screen} onSelect={navigate} />
          <ScreenTab name="queue" title="Queue" current={screen} onSelect={navigate} />
          <ScreenTab name="jobs" title="Completed" current={screen} onSelect={navigate} />
          <ScreenTab name="validate" title="Validation" current={() => screen() === "browse" ? "validate" : screen()} onSelect={navigate} />
          <If when={!compact() && screen() === "browse" && sections().length > 0}><Scroll class="flex-1"><Hierarchy /></Scroll></If>
          <If when={!compact()}>
            <View class="flex-1" /><View class="border-t border-border pt-2 gap-1"><Text style={{color: token("secondary")}} class="font-bold">KEYMAP</Text>
              <Each of={shortcuts()} key="index">{(hint) => <Text class="text-muted-foreground">{hint()}</Text>}</Each>
            </View>
          </If>
        </View>
        <If when={compact()} else={
          <View class="flex-1 flex-row gap-1"><MainPanel /><If when={screen() !== "convert" || (optionsOpen() && source())}><Inspector /></If></View>
        }>
          <If when={screen() === "convert"} else={<Scroll class="flex-1"><MainPanel /></Scroll>}><MainPanel /></If>
        </If>
      </View>

      <If when={helpOpen()}><View class="border border-border px-2">
        <Text class="text-secondary">KEYBOARD SHORTCUTS</Text>
        <Text class="text-muted-foreground">1–4 Pane   Tab / Shift+Tab Move   Enter Activate   t Theme   ? Close</Text>
        <Text class="text-foreground">{shortcuts().join("   ")}</Text>
      </View></If>
      <If when={status()}>
        <Text classList={{ "text-destructive": failed(), "text-foreground": !failed() }}>
          {failed() ? `Error · ${status()}` : status()}
        </Text>
      </If>
      <View class="flex-row border border-border bg-muted px-2 py-1">
        <If when={screen() === "convert"} else={<Text class="flex-1 text-muted-foreground">{`CTX: ${context()} │ ${compact() ? "" : "[1–4] Pane   "}${screen() === "convert" ? "[c] Convert   " : screen() === "queue" && attempt() ? (failure() ? "[r] Retry   " : "[l] Log   ") : ""}${compact() ? "↵ · [?]" : "Tab · ↵   [?] Help"}`}</Text>}><Text class="flex-1 text-muted-foreground">Tab  Move     Enter  Select     ?  Help</Text></If>
        <If when={!compact() && (running() || results().length > 0)}><Text class="text-muted-foreground">{`JOBS: ${running() ? 1 : 0} active · ${results().length} completed`}</Text></If>
      </View>
    </View>
  );
}

mount(App);
