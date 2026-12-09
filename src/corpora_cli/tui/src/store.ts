// The app's state and what changes it: running `corpora` and reading its results.
import { colorScheme, setColorScheme, signal } from "./reactivity";
import { run, runLines } from "./process";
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
import { createPaths, listSources } from "./paths";

const TEN_MINUTES = 600_000;

export type ConversionRequest = { source: string; output: string; repair: boolean; save: boolean; id: string; pane?: boolean; maxSlots?: number };

export type HistoryRow = {
  id: string; source: string; path: string; job: string; time: string;
  outcome: string; stage: string; reason: string; request?: ConversionRequest;
  remote?: boolean; receipt?: Record<string, unknown>; validation?: Record<string, unknown>;
};

export type Screen = "convert" | "validate" | "browse" | "jobs" | "queue";

export function createStore(runtime = { environment, run, runLines }) {
  const env = runtime.environment();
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
  const previewSource = signal("");
  const queuedPreview = () => pending().find(req => req.source === previewSource());
  const batchCount = signal(0);
  const results = signal<HistoryRow[]>([]);
  const unsaved = new Map<string, HistoryRow>();
  const resultId = signal("");
  const selectedResult = () => results().find(row => row.id === resultId());
  const historyWarning = signal("");
  const scoped = signal(false);
  const sectionBrowser = signal(false);
  function selectResult(row: HistoryRow) {
    resultId.set(row.id);
    lookupId.set(row.job);
  }
  async function history(action: string, value = "") {
    const reply = await runtime.run("corpora", ["tui-history", action, value], { timeoutMs: TEN_MINUTES });
    const result = readOutcome(reply.code, reply.stdout, reply.stderr);
    if (!result.ok || !result.data) throw new Error(result.message);
    return result.data;
  }
  async function loadHistory() {
    busy.set(true);
    try {
      const data = await history("list");
      const rows = data.rows as HistoryRow[];
      if (Array.isArray(rows)) {
        results.set([...unsaved.values(), ...rows]);
        if (!selectedResult() && rows.length) selectResult(rows[0]);
      }
      historyWarning.set([unsaved.size ? "Some attempts could not be saved on this computer." : "", data.warning].filter(Boolean).join(" "));
    } catch (error) { historyWarning.set(String(error)); }
    finally { busy.set(false); }
  }
  function remember(row: HistoryRow) {
    results.update(rows => [row, ...rows.filter(item => item.id !== row.id)]);
    selectResult(row);
  }
  const usePane = signal(false);

  // Convert
  const draft = signal("");
  const source = () => selected()[selected().length - 1] || "";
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
    selected.set(value ? [value] : []); jobId.set("");
    if (!busy()) status.set("");
  }
  const paths = createPaths(env, draft, pickSource, path => listSources(path, runtime.run));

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
  async function query(args: string[], done: (data: Record<string, unknown>) => string | Promise<string>) {
    busy.set(true);
    status.set(`corpora ${args[0]}…`);
    try {
      const result = await runtime.run("corpora", args, { timeoutMs: TEN_MINUTES });
      const outcome = readOutcome(result.code, result.stdout, result.stderr);
      if (!outcome.ok || outcome.data === null) {
        if (args[0] === "validate") await saveVerdict({ error: outcome.message });
        return finish(outcome.message, true);
      }
      finish(await done(outcome.data), result.code !== 0 || outcome.data.valid === false);
    } catch (error) {
      const message = String((error as Error)?.message ?? error);
      if (args[0] === "validate") await saveVerdict({ error: message });
      finish(message, true);
    }
  }

  /** Runs a command to the end, showing each line it prints as it arrives. */
  function stream(args: string[], done: (code: number, stdout: string[]) => void, onLine?: (line: string) => void, onError = (message: string) => finish(message, true)) {
    busy.set(true);
    log.set([]);
    const printed: string[] = [];
    runtime.runLines("corpora", args, (line) => {
      if (onLine) return onLine(line);
      printed.push(line);
      log.update((lines) => [...lines, line]);
    }, (line) => log.update((lines) => [...lines.slice(-199), line]))
      .then(code => done(code, printed))
      .catch(error => onError(String(error?.message ?? error)));
  }

  function convert() {
    const files = selected();
    if (busy() || !files.length) return;
    const parent = resolvePath(output(), env).replace(/\/+$/, "");
    const requests = files.map((name): ConversionRequest => ({
      source: name,
      output: files.length === 1 ? output() : parent ? `${parent}/${defaultOutput(name).split("/").pop()}` : "",
      repair: repair() && /\.epub$/i.test(name),
      save: saveJob() && /\.epub$/i.test(name),
      pane: usePane(),
      id: files.length === 1 ? jobId().trim() : "",
    }));
    const targets = requests.map(req => convertArgs(req, env)[3]);
    if (new Set(targets).size !== targets.length) return finish("Selected files share an output name. Convert them separately.", true);
    batchCount.set(requests.length);
    previewSource.set("");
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
    const id = Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);
    async function complete(outcome: string, message: string) {
      const row: HistoryRow = {
        id, outcome, time: new Date().toISOString(), source: args[1], path: target,
        job: request.save ? request.id : "", stage: phase() || "conversion",
        reason: outcome === "succeeded" ? "" : message,
        request: { ...request, source: args[1], output: target },
      };
      try {
        const data = await history("record", JSON.stringify(row));
        remember(data.row as HistoryRow);
      } catch (error) {
        unsaved.set(row.id, row);
        remember(row);
        historyWarning.set(`Could not save this attempt: ${error}`);
      }
      if (outcome !== "succeeded") return finish(message, true);
      setCorpus(target);
      verdict.set(null);

      finish(message, false);
      const next = pending()[0];
      if (next) {
        pending.set(pending().slice(1));
        runConversion(next);
      } else {
        screen.set("jobs");
        loadHistory();
      }
    }
    status.set(`Converting to ${target}…`);
    if (/\.epub$/i.test(request.source)) {
      const argsForSidecar = ["sidecar", ...args];
      if (request.maxSlots) argsForSidecar.push("--max-slots", String(request.maxSlots));
      const saving = request.save;
      if (saving) argsForSidecar.push(...(request.id ? ["--job-id", request.id] : ["--save-job"]));
      let outcome = "";
      let detail = "";
      let firstBlocking = "";
      stream(argsForSidecar, (code) => {
        if (code !== 0 || outcome !== "succeeded") return complete(outcome === "cancelled" ? "cancelled" : "failed", detail || firstBlocking || log().slice(-1)[0] || `Conversion failed (exit ${code}).`);
        complete("succeeded", saving ? `Saved job ${request.id}` : `Converted: ${target}`);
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
          if (!detail || error.code === "cleanup_incomplete") detail = error.code === "invalid_epub" && firstBlocking ? firstBlocking : sidecarError(error);
        }
        if (event.outcome === "cancelled") detail = "Conversion cancelled.";
        const message = event.phase || event.message || detail;
        if (message) log.update((lines) => [...lines.slice(-199), message]);
      }, message => complete("failed", message));
      return;
    }
    const command = request.pane ? inRexPane(args, "convert") : args;
    stream(command, (code) => {
      if (code !== 0) return complete("failed", log().slice(-1)[0] || `Conversion failed (exit ${code}).`);
      complete("succeeded", `Converted: ${target}`);
    }, undefined, message => complete("failed", message));
  }

  async function retryResult() {
    const row = selectedResult();
    if (busy() || !row?.request) return;
    busy.set(true);
    try {
      const req = row.request.save && row.job
        ? (await history("retry", JSON.stringify({ id: row.id }))).request as ConversionRequest
        : row.request;
      batchCount.set(1); pending.set([]);
      runConversion({ ...req });
    } catch (error) { finish(String(error), true); }
  }

  async function openResult(next: "validate" | "browse") {
    const row = selectedResult();
    if (!row || row.outcome !== "succeeded" || busy()) return;
    busy.set(true);
    try {
      const data = unsaved.has(row.id) ? { path: row.path } : await history("open", JSON.stringify({ id: row.id }));
      setCorpus(String(data.path));
      scoped.set(true);
      sectionBrowser.set(false);
      status.set("");
      failed.set(false);
      screen.set(next);
      busy.set(false);
      if (next === "validate") validate();
    } catch (error) {
      if (next === "validate") await saveVerdict({ error: String(error) }, row.id);
      finish(String(error), true);
    }
  }

  const corpusPaths = createPaths(env, signal(""), setCorpus, path => listSources(path, runtime.run, true));
  function otherCorpus() {
    scoped.set(false);
    setCorpus("");
    navigate("validate");
    corpusPaths.openPicker();
  }

  async function saveVerdict(value: Record<string, unknown>, id = scoped() ? resultId() : "") {
    if (!id) return;
    results.update(rows => rows.map(row => row.id === id ? { ...row, validation: value } : row));
    try { await history("verdict", JSON.stringify({ id, validation: value })); }
    catch (error) { historyWarning.set(String(error)); }
  }

  function validate() {
    if (busy()) return;
    if (corpus().trim() === "") return finish("Name a corpus: a bundle directory or an archive.", true);
    corpusPaths.pickerOpen.set(false);
    verdict.set(null);
    if (!scoped() && usePane()) {
      const args = inRexPane(validateArgs(corpus(), env), "validate");
      status.set("Validating in a Rex pane…");
      return stream(args, (code) =>
        finish(code === 0 ? "Valid (see the pane below)." : code === 1 ? "Validation: INVALID (see the pane below)." : `Validation could not finish (exit ${code}; see the pane).`, code !== 0),
      );
    }
    query(validateArgs(corpus(), env), async (data) => {
      if (typeof data.valid !== "boolean") throw new Error("Validator returned no verdict.");
      verdict.set(data);
      await saveVerdict(data);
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
    if (busy()) return;
    if (!lookupId().trim()) return finish("Enter the saved job ID.", true);
    query(["tui-history", "lookup", lookupId().trim()], (data) => {
      if (data.row) remember(data.row as HistoryRow);
      return `Job status: ${data.status}`;
    });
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
    status.set(""); failed.set(false);
    if (next === "jobs") loadHistory();
  }

  const context = () => ({ convert: "Import", queue: "Queue", jobs: "Completed", validate: "Completed", browse: "Completed" })[screen()];
  const destination = () => output().trim() ? resolvePath(output(), env) :
    source().trim() ? defaultOutput(resolvePath(source(), env)) : "";
  const selectedFile = () => env.files.find(file => file.name === source());
  const heading = () => ({
    convert: "SOURCE FILE BROWSER", jobs: "COMPLETED CONVERSIONS",
    queue: failure() ? "CONVERSION HALTED" : "CONVERSION QUEUE → TEXT-FABRIC",
    validate: "VALIDATION INSPECTOR", browse: "TEXT & SECTION INSPECTOR",
  })[screen()];
  function toggleFile(name: string) {
    const names = selected().includes(name) ? selected().filter(item => item !== name) : [...selected(), name];
    selected.set(names);
    paths.resetDraft(source());
    jobId.set("");
  }
  const shortcuts = () => {
    switch (screen()) {
      case "convert": return ["o      Browse files", "Space  Toggle file", ...(selected().length ? ["c      Convert → TF"] : []), "/      Filter"];
      case "queue": return failure() ? ["r      Retry job", "l      Toggle log"] : ["l      Toggle log"];
      case "browse": return scoped() ? ["↑/↓  Select node", "←/→  Collapse/expand", "Tab  Preview controls"] : ["Enter  Inspect"];
      case "validate": return ["v      Validate", "3      Completed"];
      default: return ["Tab    Switch control", "Enter  Inspect"];
    }
  };
  function toggleTheme() { setColorScheme(colorScheme() === "dark" ? "light" : "dark"); }

  return {
    env, paths,
    screen, busy, status, failed, filterOpen, helpOpen, phase, attempt, failure, running, runTarget,
    stages, stageNumber, showLog, filter, selected, pending, previewSource, queuedPreview, batchCount, results, usePane,
    source, output, repair, optionsOpen, lookupId, isEpub, saveJob, jobId, archive, log,
    corpus, setCorpus, resultId, selectResult: (row: HistoryRow) => { if (!busy()) selectResult(row); }, selectedResult, historyWarning, scoped, sectionBrowser, openResult, retryResult, otherCorpus, corpusPaths, newSession: () => createStore(runtime), verdict, sections, nodeTypes, passages, passagesOf, node,
    context, destination, selectedFile, heading, shortcuts,
    finish, retry, convert, validate, browse, open, inspect, checkJob, downloadJob, navigate, toggleFile, toggleTheme,
  };
}

export type Store = ReturnType<typeof createStore>;
