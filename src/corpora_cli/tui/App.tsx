// The corpora terminal app: convert, validate and browse through the `corpora`
// command. Run it with `corpora tui` (that is `nsh run App.tsx --target tui`).
import { mount, Scroll, signal, Text, View } from "nsh";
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

function environment(): Environment {
  let env: Record<string, string> = {};
  try {
    env = process.env;
  } catch {
    // No process access on this platform: paths are used as typed.
  }
  return {
    cwd: env.CORPORA_TUI_CWD ?? "",
    home: env.HOME ?? "",
    inRex: Boolean(env.REX_BLOCK || env.REX_SESSION),
  };
}

type Screen = "convert" | "validate" | "browse" | "jobs";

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
  const usePane = signal(false);

  // Convert
  const source = signal("");
  const output = signal("");
  const repair = signal(false);
  const optionsOpen = signal(false);
  const completedJob = signal("");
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
    if (source().trim() === "") return finish("Name a source: an EPUB, TEI or PDF file.", true);
    const args = convertArgs({ source: source(), output: output(), repair: isEpub() && repair() }, env);
    const target = args[3];
    completedJob.set("");
    status.set(`Converting to ${target}…`);
    if (isEpub()) {
      const argsForSidecar = ["sidecar", ...args];
      const saving = saveJob();
      if (saving) argsForSidecar.push(...(jobId().trim() ? ["--job-id", jobId().trim()] : ["--save-job"]));
      let outcome = "";
      let detail = "";
      stream(argsForSidecar, (code) => {
        if (code !== 0 || outcome !== "succeeded") return finish(detail || `Conversion failed (exit ${code}).`, true);
        corpus.set(target);
        if (saving) completedJob.set(jobId());
        finish(saving ? `Saved job ${jobId()}` : `Converted: ${target}`, false);
      }, (line) => {
        let event;
        try { event = JSON.parse(line); } catch { return; }
        if (saving && event.job_id) jobId.set(event.job_id);
        if (event.type === "progress") status.set(`Converting · ${event.phase}`);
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
      corpus.set(target);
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
    if (screen() === next) return;
    screen.set(next);
    if (!busy()) { status.set(""); failed.set(false); }
  }

  return (
    <View class="flex-1 bg-background px-4 py-2 gap-4">
      <View class="flex-row items-center flex-wrap gap-2 py-2">
        <Text class="font-bold text-cyan-400">Corpora</Text>
        <ScreenTab name="convert" title="Convert" current={screen} onSelect={navigate} />
        <ScreenTab name="jobs" title="Jobs" current={screen} onSelect={navigate} />
        <ScreenTab name="validate" title="Validate" current={screen} onSelect={navigate} />
        <ScreenTab name="browse" title="Browse" current={screen} onSelect={navigate} />
        <If when={env.inRex && (screen() === "validate" || (screen() === "convert" && !/\.epub$/i.test(source().trim())))}>
          <Checkbox
            checked={usePane()}
            onChange={({ checked }) => usePane.set(checked)}
            accessibilityLabel="Run in a Rex pane"
            class="flex-row items-center gap-1 ml-4"
          >
            <Text class="text-muted-foreground">Run in a Rex pane</Text>
          </Checkbox>
        </If>
      </View>

      <Scroll class="flex-1">
        <View class="gap-3 p-1">
          <If when={screen() === "convert"}>
            <View class="gap-4">
              <Text class="font-bold text-foreground py-2">Convert to Text-Fabric</Text>
              <Field label="Source file or folder" value={source} onChange={(value) => {
                source.set(value); jobId.set(""); completedJob.set(""); log.set([]);
                if (!busy()) status.set("");
              }} placeholder="Path to an EPUB, TEI or PDF" />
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
                <If when={saveJob() && jobId() && !completedJob()}>
                  <Text class="text-muted-foreground">{`Job ID  ${jobId()}`}</Text>
                </If>
              </If>
              <Action title="Start conversion" busy={busy} onPress={convert} />
              <If when={completedJob() && !busy()}>
                <Button onPress={() => { jobId.set(completedJob()); navigate("jobs"); }}
                  class="self-start px-2 py-1 bg-muted hover:bg-accent focus:bg-accent">
                  <Text>Open saved job →</Text>
                </Button>
              </If>
              <Lines title="Conversion activity" lines={log} />
            </View>
          </If>

          <If when={screen() === "jobs"}>
            <View class="gap-4">
              <Text class="font-bold text-foreground py-2">Retrieve a saved conversion</Text>
              <Field label="Saved job ID" value={jobId} onChange={jobId.set} placeholder="Paste the ID from a saved EPUB conversion" />
              <Action title="Check progress" busy={busy} onPress={() => {
                if (!jobId().trim()) return finish("Enter the saved job ID.", true);
                query(["sidecar", "job", jobId().trim()], (data) => `Job status: ${data.status}`);
              }} />
              <If when={jobId().trim()}>
                <Field label="Save ZIP as" value={archive} onChange={archive.set} placeholder="edition.zip" />
                <Action title="Download bundle" busy={busy} onPress={() => {
                  if (!jobId().trim() || !archive().trim()) return finish("Enter the job ID and a new ZIP filename.", true);
                  query(["sidecar", "job", jobId().trim(), "--output", resolvePath(archive(), env)],
                    (data) => `Saved ${data.size} bytes to ${data.path}`);
                }} />
              </If>
            </View>
          </If>

          <If when={screen() === "validate"}>
            <View class="gap-4">
              <Text class="font-bold text-foreground py-2">Validate a corpus</Text>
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
            <View class="gap-4">
              <Text class="font-bold text-foreground py-2">Browse corpus sections</Text>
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
      </Scroll>

      <If when={status()}>
        <Text classList={{ "text-destructive": failed(), "text-foreground": !failed() }}>
          {failed() ? `Error · ${status()}` : status()}
        </Text>
      </If>
      <View class="px-1 py-1">
        <Text class="text-muted-foreground">Tab / Shift+Tab move · Enter select · Ctrl+C quit</Text>
      </View>
    </View>
  );
}

mount(App);
