// The app's state and what changes it: running `corpora` and reading its results.
import { colorScheme, setColorScheme, signal } from "nsh";
import { run, spawn } from "process";
import {
  convertArgs,
  defaultOutput,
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
} from "./commands";
import { environment } from "./environment";
import { createPaths } from "./paths";

const TEN_MINUTES = 600_000;

export type ConversionRequest = { source: string; output: string; repair: boolean; save: boolean; id: string };

export type Screen = "convert" | "validate" | "browse" | "jobs" | "queue";

export function createStore() {
  const env = environment();
  const screen = signal<Screen>("convert");
  const busy = signal(false);
  const status = signal("");
  const failed = signal(false);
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

  function setCorpus(path: string) {
    if (path === corpus()) return;
    corpus.set(path);
    verdict.set(null);
    sections.set([]);
    nodeTypes.set([]);
    passages.set([]);
    passagesOf.set("");
    node.set([]);
    status.set("");
    failed.set(false);
  }

  function pickSource(value: string) {
    selected.set([]); source.set(value); jobId.set("");
    if (!busy()) status.set("");
  }
  const paths = createPaths(env, source, pickSource);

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
      finish(done(outcome.data), result.code !== 0 || outcome.data.valid === false);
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
    paths.dismissCompletion();
    screen.set("queue");
    function succeeded(job: string, message: string) {
      setCorpus(target);
      verdict.set(null);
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
      let firstBlocking = "";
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
        if (event.type === "diagnostic" && event.severity === "error" && !firstBlocking) {
          const where = [event.location?.member, event.location?.line].filter(Boolean).join(":");
          firstBlocking = `${event.code}: ${event.message}${where ? " (" + where + ")" : ""}`;
        }
        if (event.type === "finished") outcome = event.outcome;
        if (event.type === "error" || event.error) {
          const error = event.error || event;
          detail = error.code === "invalid_epub" && firstBlocking ? firstBlocking : sidecarError(error);
        }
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

  function validateResult() {
    if (busy()) return;
    const dataset = results().find(row => row.path === corpus()) ?? results()[0];
    if (!dataset) return;
    setCorpus(dataset.path);
    navigate("validate");
    validate();
  }

  function validate() {
    if (busy()) return;
    if (corpus().trim() === "") return finish("Name a corpus: a bundle directory or an archive.", true);
    verdict.set(null);
    if (usePane()) {
      const args = inRexPane(validateArgs(corpus(), env), "validate");
      status.set("Validating in a Rex pane…");
      return stream(args, (code) =>
        finish(code === 0 ? "Valid (see the pane below)." : code === 1 ? "Validation: INVALID (see the pane below)." : `Validation could not finish (exit ${code}; see the pane).`, code !== 0),
      );
    }
    query(validateArgs(corpus(), env), (data) => {
      if (typeof data.valid !== "boolean") throw new Error("Validator returned no verdict.");
      verdict.set(data);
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

  function checkJob() {
    if (!lookupId().trim()) return finish("Enter the saved job ID.", true);
    query(["sidecar", "job", lookupId().trim()], (data) => `Job status: ${data.status}`);
  }

  function downloadJob() {
    if (!lookupId().trim() || !archive().trim()) return finish("Enter the job ID and a new ZIP filename.", true);
    query(["sidecar", "job", lookupId().trim(), "--output", resolvePath(archive(), env)],
      (data) => `Saved ${data.size} bytes to ${data.path}`);
  }

  function navigate(next: Screen) {
    if (screen() === next || busy()) return;
    paths.dismissCompletion();
    screen.set(next);
    if (!busy()) { status.set(""); failed.set(false); }
  }

  const context = () => ({ convert: "Import", queue: "Queue", jobs: "Completed", validate: "Validation", browse: "Validation" })[screen()];
  const destination = () => output().trim() ? resolvePath(output(), env) :
    source().trim() ? defaultOutput(resolvePath(source(), env)) : "";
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

  return {
    env, paths,
    screen, busy, status, failed, filterOpen, helpOpen, phase, attempt, failure, running, runTarget,
    stages, stageNumber, showLog, filter, selected, pending, batchCount, results, usePane,
    source, output, repair, optionsOpen, lookupId, isEpub, saveJob, jobId, archive, log,
    corpus, setCorpus, validateResult, verdict, sections, nodeTypes, passages, passagesOf, node,
    context, destination, selectedFile, heading, shortcuts,
    finish, retry, convert, validate, browse, open, inspect, checkJob, downloadJob, navigate, toggleFile, toggleTheme,
  };
}

export type Store = ReturnType<typeof createStore>;
