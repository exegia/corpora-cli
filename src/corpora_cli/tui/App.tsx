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

function environment(): Environment & { files: SourceEntry[] } {
  let env: Record<string, string> = {};
  try {
    env = process.env;
  } catch {
    // No process access on this platform: paths are used as typed.
  }
  return {
    files: workspaceFiles(env.CORPORA_TUI_SOURCES),
    cwd: env.CORPORA_TUI_CWD ?? "",
    home: env.HOME ?? "",
    inRex: Boolean(env.REX_BLOCK || env.REX_SESSION),
  };
}

type Screen = "convert" | "validate" | "browse" | "jobs" | "queue";

function ScreenTab(props: { name: Screen; title: string; current: () => Screen; onSelect: (s: Screen) => void }) {
  return (
    <Button
      accessibilityLabel={props.title}
      role="tab"
      selected={props.current() === props.name}
      onPress={() => props.onSelect(props.name)}
      class="px-2 py-1 rounded-(--radius) selected:bg-primary hover:bg-muted focus:bg-accent"
    >
      <Text
        class="text-foreground"
        classList={{ "text-primary-foreground font-semibold": props.current() === props.name }}
      >
        {props.current() === props.name ? `▸ ${props.title}` : props.title}
      </Text>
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
  const compact = () => windowSize().width < 800;
  // At the terminal's default cell size the rail grows from 22 to 26 columns.
  const railWidth = () => Math.min(208, Math.max(176, windowSize().width * 0.20));
  const phase = signal("");
  const attempt = signal("");
  const failure = signal("");
  let retryInput: { source: string; output: string; repair: boolean; save: boolean; id: string } | undefined;
  function retry() {
    if (!retryInput || busy()) return;
    source.set(retryInput.source); output.set(retryInput.output); repair.set(retryInput.repair);
    saveJob.set(retryInput.save); jobId.set(retryInput.id);
    convert();
  }
  const running = signal(false);
  const showLog = signal(true);
  const filter = signal("");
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
    if (source().trim() === "") return finish("Name a source: an EPUB, TEI or PDF file.", true);
    const args = convertArgs({ source: source(), output: output(), repair: isEpub() && repair() }, env);
    const target = args[3];
    retryInput = { source: source(), output: output(), repair: repair(), save: saveJob(), id: jobId() };
    attempt.set(args[1]); phase.set(""); failure.set(""); running.set(true);
    screen.set("queue");
    function result(job: string) {
      corpus.set(target);
      lookupId.set(job);
      results.update(rows => [{ path: target, job }, ...rows.filter(row => row.path !== target)]);
      if (screen() === "queue") screen.set("jobs");
    }
    status.set(`Converting to ${target}…`);
    if (isEpub()) {
      const argsForSidecar = ["sidecar", ...args];
      const saving = saveJob();
      if (saving) argsForSidecar.push(...(jobId().trim() ? ["--job-id", jobId().trim()] : ["--save-job"]));
      let outcome = "";
      let detail = "";
      stream(argsForSidecar, (code) => {
        if (code !== 0 || outcome !== "succeeded") return finish(detail || `Conversion failed (exit ${code}).`, true);
        result(saving ? jobId() : "");
        finish(saving ? `Saved job ${jobId()}` : `Converted: ${target}`, false);
      }, (line) => {
        let event;
        try { event = JSON.parse(line); } catch { return; }
        if (saving && event.job_id) { jobId.set(event.job_id); if (retryInput) retryInput.id = event.job_id; }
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
      result("");
      finish(`Converted: ${target}`, false);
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
    if (screen() === next || running() && next !== "queue") return;
    screen.set(next);
    if (!busy()) { status.set(""); failed.set(false); }
  }

  const context = () => ({convert:"Import",queue:"Queue",jobs:"Completed",validate:"Validation",browse:"Validation"})[screen()];
  const destination = () => output().trim() ? resolvePath(output(), env) :
    source().trim() ? defaultOutput(resolvePath(source(), env)) : "";
  function pickSource(value: string) {
    source.set(value); jobId.set("");
    if (!busy()) status.set("");
  }
  function toggleTheme() { setColorScheme(colorScheme() === "dark" ? "light" : "dark"); }
  keymap.bind({
    "1": () => navigate("convert"), "2": () => navigate("queue"),
    "3": () => navigate("jobs"), "4": () => navigate("validate"), "t": toggleTheme,
    "c": () => { if (screen() === "convert") convert(); },
    "r": () => { if (screen() === "queue" && failure()) retry(); },
    "l": () => { if (screen() === "queue") showLog.set(!showLog()); },
  }, {when:"notEditing"});

  return (
    <View class="flex-1" style={{backgroundColor: token("background")}}>
      <View class="flex-row items-center px-4 py-2 gap-3" style={{backgroundColor: token("card")}}>
        <Text style={{color: token("secondary")}} class="font-bold">[◈] CORPORA</Text>
        <If when={!compact()}><Text class="flex-1 text-muted-foreground">{`WS: ${env.cwd || "."}   │   OUT: ${destination() || "—"}`}</Text></If>
        <Button onPress={toggleTheme} accessibilityLabel="Switch theme" class="px-2">
          <Text class="text-foreground">{`[t] ${colorScheme().toUpperCase()}`}</Text>
        </Button>
      </View>
      <View class="flex-1" style={{flexDirection: compact() ? "column" : "row"}}>
        <View class={compact() ? "px-2 py-1" : "px-4 py-4 gap-2"} style={{backgroundColor: token("card"), width: compact() ? "100%" : railWidth(), flexDirection: compact() ? "row" : "column"}}>
          <If when={!compact()}><Text style={{color: token("secondary")}} class="font-bold">PANE [1–4]</Text></If>
          <ScreenTab name="convert" title="Import" current={screen} onSelect={navigate} />
          <ScreenTab name="queue" title="Queue" current={screen} onSelect={navigate} />
          <ScreenTab name="jobs" title="Completed" current={screen} onSelect={navigate} />
          <ScreenTab name="validate" title="Validation" current={() => screen() === "browse" ? "validate" : screen()} onSelect={navigate} />
          <If when={!compact()}>
            <View class="mt-6 gap-2"><Text style={{color: token("secondary")}} class="font-bold">KEYMAP</Text>
              <Text class="text-muted-foreground">1–4  Pane</Text><Text class="text-muted-foreground">Tab  Move</Text>
              <Text class="text-muted-foreground">↵    Select</Text><Text class="text-muted-foreground">t    Theme</Text>
            </View>
          </If>
        </View>
        <Scroll class="flex-1">
          <View class={compact() ? "px-2 py-3 gap-4" : "px-4 py-4 gap-5"} style={{flexDirection: compact() ? "column" : "row", minHeight: compact() ? 0 : Math.max(180, windowSize().height - 56)}}>
          <View class={compact() ? "flex-1 gap-3 border border-primary p-3" : "flex-1 gap-4 border border-primary p-5"}>
        <If when={env.inRex && (screen() === "validate" || (screen() === "convert" && !isEpub()))}>
          <Checkbox
            checked={usePane()}
            onChange={({ checked }) => usePane.set(checked)}
            accessibilityLabel="Run in a Rex pane"
            class="flex-row items-center gap-1 ml-4"
          >
            <Text class="text-muted-foreground">Run in a Rex pane</Text>
          </Checkbox>
        </If>

          <If when={screen() === "convert"}>
            <View class={compact() ? "gap-4" : "gap-5"}>
              <Text class="font-bold text-foreground py-2">SOURCE FILE BROWSER</Text>
              <If when={env.files.length > 0}>
                <Field label="Filter files" value={filter} onChange={filter.set} placeholder="Filename" />
                <View class="flex-row px-1 bg-muted">
                  <Text class="flex-1 text-muted-foreground">SEL   FILENAME</Text>
                  <If when={!compact()}><Text class="text-muted-foreground">TYPE     SIZE</Text></If>
                </View>
                <Scroll style={{maxHeight: 128}}>
                  <Each of={env.files.filter(file => file.name.toLowerCase().includes(filter().toLowerCase()))} key={(file) => file.name}>
                    {(file) => <Button onPress={() => pickSource(file().name)} accessibilityLabel={file().name}
                      class="flex-row px-1 hover:bg-muted focus:bg-accent" classList={{"bg-primary": source() === file().name}}>
                      <Text class="flex-1 text-foreground">{`${source() === file().name ? "> [x]" : "  [ ]"}  ${file().name}`}</Text>
                      <If when={!compact()}><Text class="text-muted-foreground">{`${file().name.split(".").pop()?.toUpperCase()}   ${formatSize(file().size)}`}</Text></If>
                    </Button>}
                  </Each>
                </Scroll>
              </If>
              <Field label="Source file or folder" value={source} onChange={pickSource} placeholder="Path to an EPUB, TEI or PDF" />
              <If when={source().trim() && !optionsOpen()}>
                <Text class="text-muted-foreground">{`Output  ${resolvePath(output(), env) || defaultOutput(resolvePath(source(), env))}`}</Text>
              </If>
              <Button accessibilityLabel="Conversion options" onPress={() => optionsOpen.set(!optionsOpen())}
                class="self-start px-2 py-1 hover:bg-muted focus:bg-accent">
                <Text class="text-foreground">{optionsOpen() ? "▾ Conversion options" : "▸ Conversion options"}</Text>
              </Button>
              <If when={optionsOpen()}>
                <View class="border-l border-border pl-3 gap-2">
                  <Field label="Output folder" value={output} onChange={output.set}
                    placeholder={source().trim() ? defaultOutput(resolvePath(source(), env)) : "Beside the source file"} />
                  <If when={isEpub()}>
                    <Checkbox checked={repair()} onChange={({ checked }) => repair.set(checked)}
                      accessibilityLabel="Repair EPUB" class="flex-row items-center gap-1">
                      <Text>Repair EPUB validation errors</Text>
                    </Checkbox>
                    <If when={saveJob()}>
                      <Field label="Job ID" value={jobId} onChange={jobId.set} placeholder="Leave blank for a new job, or enter an ID to retry" />
                    </If>
                  </If>
                </View>
              </If>
              <If when={isEpub()}>
                <Checkbox checked={saveJob()} onChange={({ checked }) => saveJob.set(checked)}
                  accessibilityLabel="Save to my account" class="flex-row items-center gap-1">
                  <Text>Save progress and ZIP to my account</Text>
                </Checkbox>
                <If when={saveJob() && jobId()}>
                  <Text class="text-muted-foreground">{`Job ID  ${jobId()}`}</Text>
                </If>
              </If>
              <Action title="Start conversion" busy={busy} onPress={convert} />
            </View>
          </If>

          <If when={screen() === "queue"}>
            <Text class="font-bold text-foreground">{failure() ? "CONVERSION HALTED" : "CONVERSION QUEUE → TEXT-FABRIC"}</Text>
            <Text class="text-muted-foreground">{attempt() || "No conversions in this session."}</Text>
            <If when={attempt()}>
              <Text class="text-secondary">{failure() ? "[!] Failed" : running() ? `[▶] ${phase() || "Starting"}` : "[✓] Finished"}</Text>
              <If when={phase()}>
                <View class="flex-row flex-wrap gap-2">
                  <Each of={["validating", "converting", "finalizing", ...(retryInput?.save ? ["uploading"] : [])]} key={(item) => item}>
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
              <Text class="font-bold text-foreground py-2">COMPLETED TEXT-FABRIC DATASETS</Text>
              <If when={!results().length}><Text class="text-muted-foreground">No local results yet. Reopen a saved job by ID below.</Text></If>
              <Each of={results()} key={(row) => row.path}>
                {(row) => <Button onPress={() => { corpus.set(row().path); lookupId.set(row().job); }} class="hover:bg-muted focus:bg-accent">
                  <Text class="text-foreground">{`${corpus() === row().path ? ">" : " "} [✓] ${row().path}`}</Text>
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
              <Text class="font-bold text-foreground py-2">VALIDATION INSPECTOR</Text>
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
              <Text class="font-bold text-foreground py-2">TEXT &amp; SECTION INSPECTOR</Text>
              <Button onPress={() => navigate("validate")}><Text class="text-foreground">← Validation checks</Text></Button>
              <Field label="Corpus" value={corpus} onChange={corpus.set} placeholder="a bundle directory, or a .zip / .corpus archive" />
              <Action title="Load sections" busy={busy} onPress={browse} />
              <If when={sections().length > 0}>
                <View class="gap-1 border border-border rounded-(--radius) p-3">
                  <Text class="font-semibold text-foreground">Sections</Text>
                  <Each of={sections()} key={(row) => row.ref}>
                    {(row) => (
                      <Button onPress={() => open(row().ref)} class="hover:bg-muted" accessibilityLabel={`Open ${row().ref}`}>
                        <Text class="text-foreground">{`${row().depth > 0 ? "  └ " : ""}${row().title}`}</Text>
                      </Button>
                    )}
                  </Each>
                </View>
              </If>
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
              <Lines title="Node" lines={node} />
              <Lines title="Node types" lines={nodeTypes} />
            </View>
          </If>
          </View>
          <View class={compact() ? "border border-border p-3 gap-3" : "border border-border p-4 gap-4"} style={{backgroundColor: token("card"), width: compact() ? "100%" : 208}}>
            <Text style={{color: token("secondary")}} class="font-bold">{`INSPECTOR · ${({convert:"FILE",queue:failure() ? "RECOVERY" : "JOB",jobs:"OUTPUT",validate:"VALIDATION",browse:"NODE"})[screen()]}`}</Text>
            <Text class="text-muted-foreground">{screen() === "convert" ? "SELECTED SOURCE" : screen() === "queue" ? "ACTIVE TARGET" : "DATASET"}</Text>
            <Text class="text-foreground">{screen() === "convert" ? source() || "Select a source file." : screen() === "queue" ? destination() || "—" : corpus() || "—"}</Text>
            <If when={screen() === "convert" && source()}>
              <Text class="text-muted-foreground">TARGET FORMAT</Text><Text class="text-foreground">Text-Fabric (.tf)</Text>
              <Text class="text-muted-foreground">DESTINATION</Text><Text class="text-foreground">{destination()}</Text>
            </If>
            <If when={screen() === "validate" && verdict()}><Lines title="DIAGNOSTICS" lines={() => (verdict()?.reasons as string[]) || []} /></If>
            <If when={screen() === "jobs" && lookupId()}><Text class="text-muted-foreground">OWNER JOB</Text><Text class="text-foreground">{lookupId()}</Text></If>
          </View>
          </View>
        </Scroll>
      </View>

      <If when={status()}>
        <Text classList={{ "text-destructive": failed(), "text-foreground": !failed() }}>
          {failed() ? `Error · ${status()}` : status()}
        </Text>
      </If>
      <View class="px-1 py-1">
        <Text class="text-muted-foreground">{`CTX: ${context()} │ ${compact() ? "" : "[1–4] Pane   "}${screen() === "convert" ? "[c] Convert   " : screen() === "queue" && attempt() ? (failure() ? "[r] Retry   " : "[l] Log   ") : ""}Tab · ↵`}</Text>
      </View>
    </View>
  );
}

mount(App);
