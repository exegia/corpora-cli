import { expect, open, test } from "nsh/test";
import {
  convertArgs,
  defaultOutput,
  inRexPane,
  lastJson,
  readOutcome,
  recordLines,
  resolvePath,
  sectionRows,
  sidecarError,
} from "./src/commands";

const env = { cwd: "/work", home: "/home/me", inRex: false };

test("paths are read against where corpora tui was started", () => {
  expect(resolvePath("book.epub", env)).toBe("/work/book.epub");
  expect(resolvePath("./tei/", env)).toBe("/work/tei/");
  expect(resolvePath("~/books/a.pdf", env)).toBe("/home/me/books/a.pdf");
  expect(resolvePath("/abs/a.epub", env)).toBe("/abs/a.epub");
  expect(resolvePath("  ", env)).toBe("");
});

test("a conversion without an output lands beside its source", () => {
  expect(defaultOutput("/work/book.epub")).toBe("/work/book-tf");
  expect(defaultOutput("/work/edition.tei.xml")).toBe("/work/edition-tf");
  expect(convertArgs({ source: "book.epub", output: "", repair: true }, env)).toEqual([
    "convert",
    "/work/book.epub",
    "--output",
    "/work/book-tf",
    "--repair",
  ]);
});

test("a Rex pane runs the same command without --json", () => {
  expect(inRexPane(["validate", "/work/book-tf", "--json"], "validate")).toEqual([
    "rex", "run", "--where", "below", "--label", "validate", "validate", "/work/book-tf",
  ]);
});

test("results are the last JSON line; errors keep their message", () => {
  expect(lastJson('chatter\n{"valid": true}\n')).toEqual({ valid: true });
  expect(readOutcome(1, '{"valid": false, "reasons": ["x"]}', "").ok).toBe(true);
  expect(readOutcome(2, '{"error": "not installed", "code": "core_unavailable"}', "").message).toBe("not installed");
  expect(readOutcome(2, "", "boom\n").message).toBe("boom");
  expect(recordLines({ a: true, b: false, c: null, d: 3 })).toEqual(["a: pass", "b: FAIL", "c: n/a", "d: 3"]);
});

test("the section tree becomes rows", () => {
  const rows = sectionRows({
    sections: { items: [{ title: "Chapter 1", ref: "ch 1", children: [{ title: "1:1", ref: "ch 1 1" }] }] },
  });
  expect(rows).toEqual([
    { title: "Chapter 1", ref: "ch 1", depth: 0 },
    { title: "1:1", ref: "ch 1 1", depth: 1 },
  ]);
});

const fakes = {
  process: {
    "default.env": { CORPORA_TUI_SOURCES: JSON.stringify([{ name: "Alpha.epub", size: 1 }, { name: "paper.pdf", size: 2 }]) },
    spawn: { on: () => {} },
    run: (_command: string, args: string[]) => {
      if (args[0] === "tui-history" && args[1] === "record") {
        return { code: 0, stdout: JSON.stringify({ row: JSON.parse(args[2]) }), stderr: "" };
      }
      if (args[0] === "tui-history" && args[1] === "list") return { code: 0, stdout: '{"rows":[]}', stderr: "" };
      if ((args[0] === "tui-history" && args[1] === "lookup") || (args[0] === "sidecar" && args[1] === "job")) {
        const index = args.indexOf("--output");
        const payload = index < 0 ? { status: "uploading" } : { path: args[index + 1], size: 128 };
        return { code: 0, stdout: JSON.stringify(payload), stderr: "" };
      }
      if (args[0] === "tui-list-sources") {
        const entries = args[2].endsWith("Books/")
          ? [{ name: "Alpha.epub", folder: false }, { name: "Beta.epub", folder: false }]
          : [{ name: "Books", folder: true }, { name: "Alpha.epub", folder: false }, { name: "paper.pdf", folder: false }];
        return { code: 0, stdout: JSON.stringify({ entries }), stderr: "" };
      }
      if (args[0] === "validate") {
        if (args[1] === "broken-tf") {
          return { code: 1, stdout: JSON.stringify({ valid: false, reasons: ["Missing otype.tf"] }), stderr: "" };
        }
        return {
          code: 0,
          stdout: JSON.stringify({ valid: true, checks: { text_fabric_load: true }, stats: { max_slot: 103 }, reasons: [] }),
          stderr: "",
        };
      }
      if (args.includes("--node")) {
        return {
          code: 0,
          stdout: JSON.stringify({ node: 7, otype: "word", first_slot: 1, last_slot: 1, features: { lemma: "in" } }),
          stderr: "",
        };
      }
      if (args.includes("--ref")) {
        return { code: 0, stdout: JSON.stringify({ passages: [{ node: 7, ref: "ch 1 1", text: "In the beginning" }] }), stderr: "" };
      }
      return {
        code: 0,
        stdout: JSON.stringify({
          sections: { items: [{ title: "Chapter 1", ref: "ch 1", children: [] }] },
          node_types: [{ type: "word", count: 3, is_slot: true }],
        }),
        stderr: "",
      };
    },
  },
};

const viewport = { width: 800, height: 600 };

/** The app with `corpora` faked, or `null` on a real target (`--target tui`),
 * where stand-ins are not available and the app would run the real command. */
async function openFaked(modules = fakes) {
  try {
    return await open("./App.tsx", { platform: "macos", ...viewport, modules });
  } catch (error) {
    if ((error as { code?: string }).code === "ERR_NSH_TEST_UNSUPPORTED") return null;
    if (String((error as Error).message).includes("unsupported on --target")) return null;
    throw error;
  }
}

test("workspace navigation is reachable (also on a real terminal)", async () => {
  const app = (await openFaked()) ?? (await open("./App.tsx"));
  expect(app.texts()).toContain("Source file or folder");
  await app.press("Completed");
  await app.waitFor("text:Validate another corpus");
  await app.press("Validate another corpus");
  await app.waitFor("text:Corpus");
  expect(app.texts()).not.toContain("Source file or folder");
  await app.press("Browse sections →");
  await app.waitFor("text:Load sections");
});

test("validating shows the verdict and the checks", async () => {
  const app = await openFaked();
  if (app === null) return; // needs the faked command: headless only
  await app.press("Completed");
  await app.waitFor("text:Validate another corpus");
  await app.press("Validate another corpus");
  await app.type("label:Corpus", "book-tf");
  await app.press("Check corpus");
  await app.waitFor("text:Validation: valid");
  expect(app.texts()).toContain("text_fabric_load: pass");
  expect(app.texts()).toContain("max_slot: 103");
});

test("editing the corpus clears a failed verdict", async () => {
  const app = await openFaked();
  if (!app) return;
  await app.press("Completed");
  await app.waitFor("text:Validate another corpus");
  await app.press("Validate another corpus");
  await app.type("label:Corpus", "broken-tf");
  await app.press("Check corpus");
  await app.waitFor("text:[!] Corpus validation failed");
  expect(app.texts()).toContain("Missing otype.tf");
  await app.type("label:Corpus", "-edited");
  expect(app.texts()).not.toContain("Missing otype.tf");
  expect(app.texts()).not.toContain("[!] Corpus validation failed");
});

test("browsing lists sections, opens passages and inspects a node", async () => {
  const app = await openFaked();
  if (app === null) return; // needs the faked command: headless only
  await app.press("Completed");
  await app.waitFor("text:Validate another corpus");
  await app.press("Validate another corpus");
  await app.press("Browse sections →");
  await app.type("label:Corpus", "book-tf");
  await app.press("Load sections");
  await app.waitFor("text:Chapter 1");
  expect(app.texts()).toContain("word (slot): 3");
  await app.press("Chapter 1");
  await app.waitFor("text:ch 1 1  In the beginning");
  await app.press("text:ch 1 1  In the beginning");
  await app.waitFor("text:lemma: in");
});

test("reopened Jobs screen checks owner progress and saves the ZIP", async () => {
  const app = await openFaked();
  if (app === null) return;
  await app.press("Completed");
  await app.type("label:Saved job ID", "00000000-0000-4000-8000-000000000001");
  await app.press("Check progress");
  await app.waitFor("text:Job status: uploading");
  await app.type("label:Save ZIP as", "/tmp/edition.zip");
  await app.press("Download bundle");
  await app.waitFor("text:Saved 128 bytes to /tmp/edition.zip");
});

test("a cleanup failure identifies the staging directory", () => {
  expect(sidecarError({ code: "cleanup_incomplete", message: "Cleanup failed.", staging_path: "/tmp/stage" }))
    .toBe("cleanup_incomplete: Cleanup failed. Inspect staging directory: /tmp/stage");
});

test("conversion options follow the source format", async () => {
  const app = await openFaked();
  if (!app) return;
  expect(app.texts()).not.toContain("Output folder");
  await app.press("label:paper.pdf");
  await app.press("label:Conversion options");
  await app.waitFor("text:Output folder");
  expect(app.texts()).not.toContain("Repair EPUB validation errors");
  await app.press("label:paper.pdf");
  await app.type("label:Source file or folder", "Alpha.epub");
  await app.waitFor("label:Conversion options");
  await app.waitFor("text:Repair EPUB validation errors");
  await app.press("label:Save to my account");
  await app.waitFor("text:Job ID");
  await app.press("label:Conversion options");
  await app.waitFor("label:Start conversion");
  expect(app.texts()).not.toContain("Output folder");
});

test("editing an exact source clears selection and disables the conversion shortcut", async () => {
  for (const draft of ["random words", "Al", "missing.pdf", "notes.txt", "Alpha.epub.bak"]) {
    const app = await openFaked();
    if (!app) return;
    if (draft.startsWith("Alpha.epub")) {
      await app.type("label:Source file or folder", "Alpha.epub");
      await app.waitFor("text:[c] Convert 1 selected");
      await app.type("label:Source file or folder", ".bak");
    } else {
      await app.type("label:Source file or folder", draft);
    }
    await app.keyboard.press("escape");
    await app.keyboard.press("tab");
    await app.keyboard.press("c");
    expect(app.texts()).not.toContain("[c] Convert 1 selected");
    expect(app.texts()).toContain("Source file or folder");
  }
});

test("batch toggles count selected files and the button starts the batch", async () => {
  const app = await openFaked();
  if (!app) return;
  await app.press("label:Alpha.epub");
  await app.press("label:paper.pdf");
  await app.waitFor("text:[c] Convert 2 selected");
  await app.press("label:Alpha.epub");
  await app.waitFor("text:[c] Convert 1 selected");
  await app.press("label:Alpha.epub");
  await app.press("label:Start conversion");
  await app.waitFor("text:OVERALL BATCH · file 1 of 2");
});

test("desktop workspace shows its footer beneath the tab bar", async () => {
  if (await openFaked()) return; // Cell snapshots are available on the TUI target.
  const app = await open("./App.tsx", { width: 1024, height: 640 });
  const snapshot = JSON.parse(new TextDecoder().decode(await app.screenshot()));
  const rows = snapshot.rows.map((row: { symbol: string }[]) => row.map(cell => cell.symbol).join(""));
  expect(rows.findIndex((row: string) => row.includes("Import") && row.includes("Completed")) > 0).toBe(true);
  expect(rows.findIndex((row: string) => row.includes("Tab Move")) > 25).toBe(true);
});

test("Tab completes the highlighted path one component at a time", async () => {
  const app = await openFaked();
  if (!app) return;
  await app.type("label:Source file or folder", "Bo");
  await app.waitFor("text:› Books/");
  await app.keyboard.press("tab");
  await app.waitFor("text:› Alpha.epub");
  expect(app.texts()).not.toContain("[c] Convert 1 selected");
  await app.keyboard.press("down");
  await app.waitFor("text:› Beta.epub");
  await app.keyboard.press("tab");
  expect(app.texts()).toContain("Save to Books/Beta-tf");
  await app.keyboard.press("tab");
  await app.keyboard.press("c");
  await app.waitFor("text:Books/Beta.epub");
  expect(app.texts()).not.toContain("↑↓ Select   Tab Complete   Esc Dismiss");
});

test("compact Import anchors a three-row prompt above the footer", async () => {
  if (await openFaked()) return;
  const app = await open("./App.tsx", { width: 776, height: 640 });
  const snapshot = JSON.parse(new TextDecoder().decode(await app.screenshot()));
  type Cell = { symbol: string; bg: string };
  const rows: Cell[][] = snapshot.rows;
  const inputRow = rows.findIndex(row => row.map(cell => cell.symbol).join("").includes("Type a file or folder path"));
  expect(inputRow > 30).toBe(true);
  const background = rows[inputRow][10].bg;
  expect(background === "reset").toBe(false);
  for (const row of rows.slice(inputRow - 1, inputRow + 2)) {
    expect(row.filter(cell => cell.bg === background).length > 85).toBe(true);
  }
});

test("source files occupy the contextual pane beside the path prompt", async () => {
  const app = await openFaked();
  if (!app) return;
  for (const width of [1024, 776]) {
    await app.setViewport(width, 640);
    const file = app.layout("label:Alpha.epub");
    const prompt = app.layout("label:Source file or folder");
    expect(Boolean(file && prompt && file.x + file.width <= prompt.x)).toBe(true);
    await app.press("label:Queue");
    expect(app.texts()).not.toContain("In this folder");
    await app.press("label:Import");
  }
});

for (const width of [1024, 776]) {
  test(`horizontal workspace tabs support keyboard activation at width ${width}`, async () => {
    if (await openFaked()) return;
    const app = await open("./App.tsx", { width, height: 640 });
    const cells = JSON.parse(new TextDecoder().decode(await app.screenshot())).rows;
    const lines = cells.map((row: { symbol: string }[]) => row.map(cell => cell.symbol).join(""));
    expect(lines.some((line: string) => /Import.*Queue.*Completed/.test(line))).toBe(true);
    const key = (name: string) => app.keyboard.press(name);
    await key("tab"); // Theme
    await key("tab"); // Import
    await key("left"); // Wrap to Completed
    await key("right"); // Import
    await key("right"); // Queue
    await key("enter");
    await app.waitFor("text:No conversions in this session.");
  });
}

for (const width of [1024, 776]) {
  test(`pane borders follow keyboard and pointer focus at width ${width}`, async () => {
    if (await openFaked()) return; // Check the TUI renderer's cell colors.
    const app = await open("./App.tsx", { width, height: 640 });
    async function frameColors() {
      const snapshot = JSON.parse(new TextDecoder().decode(await app.screenshot()));
      const rows: { symbol: string; fg: string }[][] = snapshot.rows;
      // Import shows three outer frames in reading order at both widths.
      return rows.flat().filter(cell => cell.symbol === "┌").slice(0, 3).map(cell => cell.fg);
    }
    await app.keyboard.press("tab");
    for (const theme of ["DARK", "LIGHT"]) {
      await app.waitFor(`text:[t] ${theme}`);
      const [primary, ordinary] = await frameColors();
      expect(primary === ordinary).toBe(false);
      await app.keyboard.press("tab"); // Import tab
      expect(await frameColors()).toEqual([ordinary, primary, ordinary]);
      await app.keyboard.press("enter"); // Main panel
      expect(await frameColors()).toEqual([ordinary, ordinary, primary]);
      await app.keyboard.press("tab"); // Source field
      expect(await frameColors()).toEqual([ordinary, ordinary, primary]);
      await app.press("label:Switch theme");
    }
  });
}

for (const width of [1024, 776]) {
  test(`Completed pins its saved job prompt at width ${width}`, async () => {
    if (await openFaked()) return;
    const app = await open("./App.tsx", { width, height: 640 });
    await app.keyboard.press("3");
    await app.waitFor("text:Saved job ID");
    const snapshot = JSON.parse(new TextDecoder().decode(await app.screenshot()));
    const rows: { symbol: string; bg: string }[][] = snapshot.rows;
    const i = rows.findIndex(row => row.map(cell => cell.symbol).join("").includes("Paste a saved job ID"));
    expect(i > rows.length - 10).toBe(true);
    const bg = rows[i][10].bg;
    expect(bg === "reset").toBe(false);
    for (const row of rows.slice(i - 1, i + 2)) {
      expect(row.filter(cell => cell.bg === bg).length > rows[0].length * 0.8).toBe(true);
    }
  });
}

test("Completed keeps a failed validation attached to its successful attempt", async () => {
  const modules = { process: { ...fakes.process, run: (_command: string, args: string[]) => {
    let data: Record<string, unknown> = {};
    if (args[1] === "list") data = { rows: [
      { id: "failure", source: "bad.epub", path: "bad-tf", outcome: "failed", job: "",
        stage: "validating", reason: "Missing spine", request: { source: "bad.epub" } },
      { id: "success", source: "good.epub", path: "good-tf", outcome: "succeeded", job: "" },
    ] };
    if (args[1] === "open") data = { path: "good-tf" };
    if (args[0] === "validate") data = { valid: false, reasons: ["Missing feature"], checks: { loader: false } };
    return { code: args[0] === "validate" ? 1 : 0, stdout: JSON.stringify(data), stderr: "" };
  } } };
  const app = await openFaked(modules);
  if (!app) return;
  await app.press("Completed");
  await app.waitFor("text:validating: Missing spine");
  await app.press("label:good.epub");
  await app.press("Validate dataset");
  await app.waitFor("text:[!] Corpus validation failed");
  expect(app.texts()).toContain("Missing feature");
  await app.press("← Completed");
  await app.waitFor("text:Conversion: succeeded");
  expect(app.texts()).toContain("Validate dataset");
});
