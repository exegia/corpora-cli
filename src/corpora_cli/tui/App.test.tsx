import { afterEach, expect, test } from "bun:test";
import { Renderable, TextRenderable } from "@opentui/core";
import { testRender } from "@opentui/solid";
import { App } from "./App";
import { colorScheme, setColorScheme } from "./src/reactivity";
import { createStore } from "./src/store";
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
  files: [{ name: "Alpha.epub", size: 1 }, { name: "paper.pdf", size: 2 }],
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
      return { code: 0, stdout: JSON.stringify({ directory: "/work", parent: "/", entries }), stderr: "" };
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
};

const sessions: Awaited<ReturnType<typeof testRender>>[] = [];
afterEach(async () => {
  for (const session of sessions.splice(0)) await session.dispose();
});

async function openFaked(fixture = fakes, width = 128, height = 48) {
  for (const session of sessions.splice(0)) await session.dispose();
  const runtime = {
    environment: () => ({
      files: fixture.files,
      cwd: "", home: "", inRex: false, version: "test",
    }),
    run: async (command: string, args: string[]) => fixture.run(command, args),
    // Hold the local command at its first stage for the queue interaction test.
    runLines: () => new Promise<number>(() => {}),
  };
  const session = await testRender(() => <App store={createStore(runtime)} />, { width, height });
  sessions.push(session);
  const { renderer, mockInput, renderOnce, captureCharFrame } = session;
  await renderOnce();

  function *descendants(root: Renderable): Generator<Renderable> {
    yield root;
    for (const child of root.getChildren()) yield *descendants(child);
  }
  function find(selector: string) {
    const label = selector.replace(/^(label|text):/, "");
    const nodes = [...descendants(renderer.root)];
    return nodes.find(node => node.id === "label:" + label)
      ?? nodes.find(node => node instanceof TextRenderable && node.plainText === label);
  }
  async function focus(selector: string) {
    await renderOnce();
    let control = find(selector);
    while (control && !control.focusable) control = control.parent ?? undefined;
    if (!control) throw new Error("No focusable control for " + selector + "\n" + captureCharFrame());
    control.focus();
  }
  const keyboard = { async press(key: string) {
    const codes: Record<string, string> = { tab: "TAB", escape: "ESCAPE", enter: "RETURN", left: "ARROW_LEFT",
      right: "ARROW_RIGHT", down: "ARROW_DOWN", up: "ARROW_UP" };
    mockInput.pressKey(codes[key] ?? key);
    await Bun.sleep(2);
    await renderOnce();
  }};
  return {
    ...session, keyboard, texts: captureCharFrame, layout: find,
    async type(selector: string, value: string) {
      await focus(selector);
      await mockInput.typeText(value);
      await renderOnce();
    },
    async press(selector: string) {
      await focus(selector);
      await keyboard.press("enter");
    },
    async waitFor(selector: string) {
      const label = selector.replace(/^(label|text):/, "");
      try {
        await session.waitFor(() => Boolean(find(selector)) || captureCharFrame().includes(label));
      } catch (error) {
        throw new Error("Missing " + selector + "\n" + captureCharFrame(), { cause: error });
      }
    },
    async setViewport(columns: number, rows: number) {
      session.resize(columns, rows);
      await renderOnce();
    },
  };
}

test("workspace navigation exposes ad hoc validation and dataset browsing", async () => {
  const app = await openFaked();
  expect(app.texts()).toContain("Source file or folder");
  await app.press("Completed");
  await app.waitFor("text:Validate by path");
  await app.press("Validate by path");
  await app.waitFor("text:Corpus");
  expect(app.texts()).not.toContain("Source file or folder");
  await app.press("Browse sections →");
  await app.waitFor("text:Load sections");
});

test("validating shows the verdict and the checks", async () => {
  const app = await openFaked();

  await app.press("Completed");
  await app.waitFor("text:Validate by path");
  await app.press("Validate by path");
  await app.type("label:Corpus", "book-tf");
  await app.press("Validate");
  await app.waitFor("text:Validation: valid");
  expect(app.texts()).toContain("text_fabric_load: pass");
  expect(app.texts()).toContain("max_slot: 103");
});

test("editing the corpus clears a failed verdict", async () => {
  const app = await openFaked();

  await app.press("Completed");
  await app.waitFor("text:Validate by path");
  await app.press("Validate by path");
  await app.type("label:Corpus", "broken-tf");
  await app.press("Validate");
  await app.waitFor("text:[!] Corpus validation failed");
  expect(app.texts()).toContain("Missing otype.tf");
  await app.type("label:Corpus", "-edited");
  expect(app.texts()).not.toContain("Missing otype.tf");
  expect(app.texts()).not.toContain("[!] Corpus validation failed");
});

test("browsing lists sections, opens passages and inspects a node", async () => {
  const app = await openFaked();

  await app.press("Completed");
  await app.waitFor("text:Validate by path");
  await app.press("Validate by path");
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

  await app.press("Completed");
  await app.type("label:Saved job ID", "00000000-0000-4000-8000-000000000001");
  await app.keyboard.press("enter");
  await app.waitFor("text:Job status: uploading");
  expect(app.texts()).not.toContain("Check progress");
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
  const app = await openFaked(fakes, 128, 40);
  const rows = app.texts().split("\n");
  expect(rows.findIndex((row: string) => row.includes("Import") && row.includes("Completed")) > 0).toBe(true);
  expect(rows.findIndex((row: string) => row.includes("Tab Move")) > 25).toBe(true);
});

test("Tab completes the highlighted path one component at a time", async () => {
  const app = await openFaked();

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

function expectPromptStrip(app: Awaited<ReturnType<typeof openFaked>>, row: number, minWidth: number) {
  const lines = app.captureSpans().lines;
  const input = lines[row].spans.find(span => span.text.includes("Type a file") || span.text.includes("Paste a saved"));
  expect(input).toBeDefined();
  for (const line of lines.slice(row - 1, row + 2)) {
    const width = line.spans.filter(span => span.bg.toString() === input!.bg.toString())
      .reduce((total, span) => total + span.width, 0);
    expect(width).toBeGreaterThan(minWidth);
  }
}

test("compact Import anchors a three-row prompt above the footer", async () => {
  const app = await openFaked(fakes, 97, 40);
  const lines = app.texts().split("\n");
  const row = lines.findIndex(line => line.includes("Type a file or folder path"));
  expect(row).toBeGreaterThan(25);
  expect(lines.slice(row + 1).join("\n")).toContain("Tab Move");
  expectPromptStrip(app, row, 65);

});

test("light Import paints the entire path strip gray while editing", async () => {
  const previous = colorScheme();
  setColorScheme("light");
  try {
    const app = await openFaked();
    const selector = "label:Source file or folder";
    const input = app.layout(selector)!;
    function checkStrip(text: string, foreground: number[]) {
      const rows = app.captureSpans().lines.slice(input.y - 1, input.y + 2);
      const content = rows[1].spans.find(span => span.text.includes(text));
      expect(content?.fg.toInts().slice(0, 3)).toEqual(foreground);
      for (const row of rows) {
        let x = 0;
        for (const span of row.spans) {
          const start = x;
          x += span.width;
          if (start < input.x + input.width && x > input.x) {
            expect(span.bg.toInts().slice(0, 3)).toEqual([232, 232, 232]);
          }
        }
      }
    }
    checkStrip("Type a file", [102, 102, 102]);
    await app.type(selector, "manual.epub");
    expect(app.renderer.currentFocusedRenderable).toBe(input);
    checkStrip("manual.epub", [28, 27, 27]);
  } finally {
    setColorScheme(previous);
  }
});

test("source files occupy the contextual pane beside the path prompt", async () => {
  const app = await openFaked();

  for (const width of [128, 97]) {
    await app.setViewport(width, 40);
    const file = app.layout("label:Alpha.epub");
    const prompt = app.layout("label:Source file or folder");
    expect(Boolean(file && prompt && file.x + file.width <= prompt.x)).toBe(true);
    await app.press("label:Queue");
    expect(app.texts()).not.toContain("In this folder");
    await app.press("label:Import");
  }
});

for (const width of [128, 97]) {
  test(`horizontal workspace tabs support keyboard activation at width ${width}`, async () => {
    const app = await openFaked(fakes, width, 40);
    const lines = app.texts().split("\n");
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

for (const width of [128, 97]) {
  test(`pane borders follow keyboard and pointer focus at width ${width}`, async () => {
    const noSources = { ...fakes, files: [] };
    const app = await openFaked(noSources, width, 40);
    function colors() {
      return app.captureSpans().lines.flatMap(line => line.spans
        .filter(span => span.text.includes("┌"))
        .map(span => span.fg.toString())).slice(0, 3);
    }
    await app.keyboard.press("tab");
    for (let theme = 0; theme < 2; theme++) {
      const [active, ordinary] = colors();
      expect(active).toBeDefined();
      expect(ordinary).toBeDefined();
      expect(active).not.toEqual(ordinary);
      await app.keyboard.press("tab");
      expect(colors()).toEqual([ordinary, active, ordinary]);
      await app.keyboard.press("enter");
      expect(colors()).toEqual([ordinary, ordinary, active]);
      const switcher = app.layout("label:Switch theme")!;
      await app.mockMouse.click(switcher.x, switcher.y);
      await app.renderOnce();
    }
  });
}

for (const width of [128, 97]) {
  test(`Completed pins its saved job prompt at width ${width}`, async () => {
    const app = await openFaked(fakes, width, 40);
    await app.keyboard.press("3");
    const lines = app.texts().split("\n");
    const prompt = lines.findIndex(line => line.includes("Paste a saved job ID"));
    expect(prompt).toBeGreaterThan(lines.length - 12);
    expectPromptStrip(app, prompt, width * 0.8);
  });
}

for (const [width, height] of [[128, 40], [80, 24]]) {
  test(`Completed selects conversions and activates footer actions at ${width}×${height}`, async () => {
    const fixture = { ...fakes, run: (_command: string, args: string[]) => {
      let data: Record<string, unknown> = {};
      if (args[1] === "list") data = { rows: [
        { id: "failure", source: "bad.epub", path: "bad-tf", outcome: "failed", job: "",
          stage: "validating", reason: "Missing spine", request: { source: "bad.epub" } },
        { id: "success", source: "good.epub", path: "good-tf", outcome: "succeeded", job: "" },
      ] };
      if (args[1] === "open") data = { path: "good-tf" };
      if (args[0] === "validate") data = { valid: false, reasons: ["Missing feature"], checks: { loader: false } };
      return { code: args[0] === "validate" ? 1 : 0, stdout: JSON.stringify(data), stderr: "" };
    } };
    const app = await openFaked(fixture, width, height);

    await app.press("Completed");
    await app.waitFor("text:validating: Missing spine");
    expect(app.texts()).toContain("Conversions");
    const statusColor = (label: string) => app.captureSpans().lines.flatMap(line => line.spans)
      .find(span => span.text.includes(label))?.fg.toString();
    expect(app.layout("Retry")).toBeDefined();
    await app.keyboard.press("left");
    for (let theme = 0; theme < 2; theme++) {
      const failed = statusColor("✗ Failed");
      expect(failed).toBeDefined();
      await app.keyboard.press("down");
      const succeeded = statusColor("✓ Succeeded");
      expect(succeeded).toBeDefined();
      expect(succeeded).not.toBe(failed);
      await app.keyboard.press("up");
      await app.keyboard.press("t");
    }
    await app.keyboard.press("down");
    expect(app.renderer.currentFocusedRenderable?.id).toBe("label:good.epub");
    expect(app.layout("Retry")).toBeUndefined();
    const open = app.layout("Open dataset")!;
    const validate = app.layout("Validate")!;
    expect(open.y).toBe(validate.y);
    expect(open.y).toBeGreaterThan(app.layout("Saved job ID")!.y);
    expect(open.y + open.height).toBeLessThanOrEqual(height);
    await app.mockMouse.click(open.x + 1, open.y + 1);
    await app.waitFor("text:Load sections");
    await app.press("← Completed");
    await app.press("Validate");
    await app.waitFor("text:[!] Corpus validation failed");
    if (height >= 40) expect(app.texts()).toContain("Missing feature");
    await app.press("← Completed");
    await app.waitFor("text:✓ Succeeded");
    expect(app.texts()).toContain("Validate");
  });
}

test("arrows move between the main panel and selected source at both widths", async () => {
  for (const width of [97, 128]) {
    const app = await openFaked(fakes, width, 40);
    await app.keyboard.press("1");
    await app.keyboard.press("left");
    expect(app.renderer.currentFocusedRenderable?.id).toBe("label:Alpha.epub");
    await app.keyboard.press("down");
    expect(app.renderer.currentFocusedRenderable?.id).toBe("label:paper.pdf");
    await app.keyboard.press("enter");
    await app.keyboard.press("right");
    expect(app.renderer.currentFocusedRenderable?.id).not.toBe("label:paper.pdf");
    await app.keyboard.press("left");
    expect(app.renderer.currentFocusedRenderable?.id).toBe("label:paper.pdf");
    expect(app.texts()).toContain("[c] Convert 1 selected");
  }
});

test("light Import renders readable colors as keyboard focus moves", async () => {
  const previous = colorScheme();
  setColorScheme("light");
  try {
    const app = await openFaked();
    const key = app.keyboard.press;
    function colors(text: string) {
      const span = app.captureSpans().lines.flatMap(line => line.spans)
        .find(span => span.text.trim() === text);
      if (!span) throw new Error("Missing rendered text " + text + "\n" + app.texts());
      return [span.fg, span.bg].map(color => "#" + color.toInts().slice(0, 3)
        .map(channel => channel.toString(16).padStart(2, "0")).join(""));
    }

    await key("1");
    await key("left");
    expect(colors("[ ] Alpha.epub")).toEqual(["#1c1b1b", "#d9d0ff"]);
    await key("enter");
    expect(colors("[x] Alpha.epub")).toEqual(["#211e2a", "#d9d0ff"]);
    await key("down");
    expect(colors("[x] Alpha.epub")).toEqual(["#211e2a", "#f6f3f2"]);
    expect(colors("[ ] paper.pdf")).toEqual(["#1c1b1b", "#d9d0ff"]);

    await key("enter");
    expect(colors("[x] Alpha.epub")).toEqual(["#211e2a", "#f6f3f2"]);
    expect(colors("[x] paper.pdf")).toEqual(["#211e2a", "#d9d0ff"]);
    await key("enter");
    await key("up");
    await key("enter");
    await key("o");
    await app.waitFor("text:Books/");
    await app.type("label:Filter this folder", "");
    await key("tab");
    expect(colors("Books/")).toEqual(["#1c1b1b", "#d9d0ff"]);
    await key("tab");
    expect(colors("Books/")).toEqual(["#1c1b1b", "#acceef"]);
    expect(colors("Alpha.epub")).toEqual(["#1c1b1b", "#d9d0ff"]);
    await app.press("label:Close browser");

    await app.type("label:Source file or folder", "Books/");
    await app.waitFor("text:› Alpha.epub");
    expect(colors("› Alpha.epub")).toEqual(["#ffffff", "#2371b3"]);
    await key("down");
    expect(colors("Alpha.epub")).toEqual(["#1c1b1b", "#ffffff"]);
    expect(colors("› Beta.epub")).toEqual(["#ffffff", "#2371b3"]);
  } finally {
    setColorScheme(previous);
  }
});

test("validation inspector renders each check outcome on the workspace background", async () => {
  const initialTheme = colorScheme();
  const fixture = { ...fakes, run: (command: string, args: string[]) =>
    args[0] === "validate"
      ? { code: 1, stderr: "", stdout: JSON.stringify({ valid: false, reasons: ["Missing otype.tf"],
          checks: { archive: true, loader: false, schema: null } }) }
      : fakes.run(command, args) };
  try {
    for (const [width, height] of [[80, 24], [128, 40]]) {
      const app = await openFaked(fixture, width, height);
      await app.press("Completed");
      await app.press("Validate by path");
      await app.type("label:Corpus", "edition-tf");
      await app.press("Validate");
      if (width === 80) {
        for (let i = 0; i < 30; i++) await app.mockMouse.scroll(45, 15, "down");
      }
      for (const theme of ["dark", "light"] as const) {
        setColorScheme(theme);
        await app.renderOnce();
        const spans = app.captureSpans().lines.flatMap(line => line.spans);
        const workspace = spans.find(span => span.text.includes("TUI vtest"))!;
        const colors = ["archive: pass", "loader: FAIL", "schema: n/a"].map(label => {
          const span = spans.find(span => span.text.includes(label))!;
          expect(span.bg.toString()).toBe(workspace.bg.toString());
          return span.fg.toString();
        });
        expect(new Set(colors).size).toBe(3);
        expect(app.texts()).toContain("Missing otype.tf");
      }
    }
  } finally {
    setColorScheme(initialTheme);
  }
});
