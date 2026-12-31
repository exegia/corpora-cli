// Writes a post about a release and leaves it as a draft in the emmanuel.live dashboard. It can't publish.
// Installed by the release-post skill as .github/release-post/draft.mjs and run by .github/workflows/release-post.yml.
// Settings are in .github/release-post/config.json. Needs Node 22 or later and Chrome, which GitHub's Ubuntu runners have.
//
// Every word comes from the release notes, the pull requests they list and the config file. No AI model writes
// anything, so a stray instruction in a commit title can't do more than look odd in a draft.
//
// To see a draft without sending it: node draft.mjs --repo owner/name --tag v1.2.3 --out folder
import { execFileSync, spawn } from "node:child_process";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const defaultAddress = "https://admin.emmanuel.live/api/releases";
const budget = 4 * 1024 * 1024;

// --- Words ---------------------------------------------------------------------------------------

/** One line of Markdown or HTML as plain words, with no long dash. */
export function plain(text) {
  return text
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/<[^>]+>/g, "")
    .replace(/(\*\*|__|`)(.+?)\1/g, "$2")
    .replace(/(?<![\w*])\*([^*]+)\*(?![\w*])/g, "$1")
    .replace(/\s*\u2014\s*| \u2013 /g, ", ")
    .replace(/\s+/g, " ")
    .trim();
}
/** Plain words as Markdown that shows exactly those words. */
export const escapeMarkdown = (text) => text.replace(/[\\`*[\]<>]/g, "\\$&").replace(/(?<!\w)_|_(?!\w)/g, "\\_");
const upper = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const sentence = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);

const verbs = new Set(
  ("accept add allow apply ask attach avoid block bring build bump cache change check choose clean close collect combine compose connect convert copy " +
    "count create cut derive detect disable draw drop embed enable enforce expand export expose extend extract fall fetch find fix follow generate give " +
    "group guard handle hide highlight honor import improve include index install integrate introduce invert join keep let limit link list load lock lower " +
    "make mark match merge migrate mirror move name open pack parse pass pin play port prepare preserve prevent print publish raise read rebuild recognize " +
    "record reduce refresh reject reload remember remove rename render reorder repair replace report require reset resolve restore restrict retry return " +
    "reuse rework rewrite run save scan search select send separate serve set ship shorten show simplify skip sort speed split start stop store stream " +
    "support surface switch sync take test track translate treat trim turn unify unlock update upgrade use validate verify warn widen wrap write").split(" "),
);
const third = (verb) => (/(s|x|z|ch|sh|o)$/.test(verb) ? `${verb}es` : /[^aeiou]y$/.test(verb) ? `${verb.slice(0, -1)}ies` : `${verb}s`);
/** "add a panel" reads as an order to visitors, so it becomes "Adds a panel". Anything else stays as written. */
export function says(change) {
  const [first, ...rest] = change.split(" ");
  const verb = first.toLowerCase();
  // "Fix the button and widen the caret" has a second verb that would have to change too, so it's left alone.
  const another = [...change.matchAll(/(?:,|\band|\bthen)\s+(\w+)\s+(?:the|a|an|its|their|all|every)\b/gi)].some(([, word]) => verbs.has(word.toLowerCase()));
  return upper(verbs.has(verb) && !another ? [third(verb), ...rest].join(" ") : change);
}

/** The first whole sentences that fit. */
export function cutSentences(text, max) {
  let kept = "";
  for (const part of text.match(/[^.!?]+(?:[.!?]+(?=\s|$)|[.!?]+(?=\S)[^.!?]*)*[.!?]*\s*/g) ?? []) {
    if ((kept + part).trim().length > max) break;
    kept += part;
  }
  return kept.trim();
}

// --- What changed --------------------------------------------------------------------------------

const typed = /^(\w+)(?:\(([^)]*)\))?(!)?:\s+(.+)$/;
const kinds = { feat: "new", feature: "new", fix: "fixed", bugfix: "fixed", hotfix: "fixed", perf: "new" };
const inside = new Set("build chore ci docs doc refactor release style test tests revert deps wip merge".split(" "));

function kindOfHeading(heading) {
  if (/feature|enhancement|added|\bnew\b(?! contributors)|performance/i.test(heading)) return "new";
  if (/fix|bug/i.test(heading)) return "fixed";
  if (/maintenance|chore|depend|doc|internal|contributor|\bci\b|refactor|test|build/i.test(heading)) return null;
  return undefined;
}

/**
 * The changes in release notes that a user of the project would notice: features and fixes. Reads GitHub's generated
 * notes with Conventional Commit titles, and changelogs grouped under headings like "Features" and "Bug fixes".
 */
export function readNotes(notes) {
  const changes = [];
  const reverted = [];
  const highlights = [];
  let heading = "";
  for (const line of notes.replace(/\r\n?/g, "\n").replace(/<!--[\s\S]*?-->/g, "").split("\n")) {
    const title = /^#{1,6}\s+(.+)$/.exec(line);
    if (title) {
      heading = title[1];
      continue;
    }
    if (/highlight|summary|overview/i.test(heading)) {
      if (line.trim()) highlights.push(plain(line.replace(/^\s*[*+-]\s+/, "")));
      continue;
    }
    const item = /^[*+-]\s+(.+)$/.exec(line);
    if (!item) continue;
    const by = /^(.*?)\s+by @(\S+?)(?: with .*?)?\s+in (https:\/\/\S+\/pull\/(\d+))\s*$/.exec(item[1]);
    const text = (by ? by[1] : item[1]).replace(/\*\*([^*]+?):\*\*\s*/, "").trim();
    const number = by ? Number(by[4]) : Number(/\(#(\d+)\)\s*$/.exec(text)?.[1]) || null;
    const words = text.replace(/\s*\(#\d+\)\s*$/, "").replace(/^[\p{Extended_Pictographic}\uFE0F\s]+/u, "");
    const undone = /^revert:?\s+"?(.+?)"?$/i.exec(words);
    if (undone) {
      reverted.push(undone[1].replace(/…$/, ""));
      continue;
    }
    const parts = typed.exec(words);
    const type = parts?.[1].toLowerCase();
    const known = type !== undefined && (Object.hasOwn(kinds, type) || inside.has(type));
    const kind = known ? (kinds[type] ?? null) : kindOfHeading(heading);
    const robot = by && /\[bot\]$/.test(by[2]) && !known;
    changes.push({ title: words, text: plain(known ? parts[4] : words), kind: robot ? null : kind, breaking: Boolean(known && parts[3]), number, scope: known ? (parts[2] ?? "") : "" });
  }
  // Notes without types or known headings say nothing about what a user would notice, so every line counts.
  if (changes.every(({ kind }) => kind === undefined)) for (const change of changes) change.kind = "new";
  // A revert takes out one earlier change with that title.
  for (const title of reverted) {
    const at = changes.findIndex((change) => change.title.startsWith(title));
    if (at !== -1) changes.splice(at, 1);
  }
  const seen = new Set();
  // Work on the repository itself, whatever type its title has.
  const ours = /\b(PRs?|CI|lint(er|ing)?|changelog|workflows?|dependabot)\b/;
  const noticed = changes.filter(({ kind, text, scope }) => kind && text && !/^(deps|ci|release)$/.test(scope) && !ours.test(text) && !seen.has(text.toLowerCase()) && seen.add(text.toLowerCase()));
  return { changes: noticed, highlights: highlights.filter(Boolean) };
}

/** What a pull request says it does: its "After" paragraph, or else its first one. Whole sentences only. */
export function explain(body, title = "") {
  const paragraphs = (body ?? "")
    .replace(/\r\n?/g, "\n")
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/```[\s\S]*?```/g, "")
    .split(/\n\s*\n/)
    .map((block) => block.trim());
  const after = paragraphs.find((block) => /^\**after:?\**:?\s/i.test(block));
  const first = paragraphs.find((block) => block && !/^(#|[*+-]\s|\d+\.\s|\||>|---|\**before\b|!\[|refs?\b|closes?\b|fixes?\b)/i.test(block) && plain(block).length >= 40);
  const text = plain((after ?? first ?? "").replace(/^\**after:?\**:?\s*/i, ""));
  // Sentences about the work on it, not about the result.
  const kept = (text.match(/.+?[.!?](?=\s|$)/g) ?? [])
    .map((part) => part.trim())
    .filter((part) => !/#\d+|\bPRs?\b|pull request|\btests?\b|\bCI\b|\b(MINOR|MAJOR|PATCH)\b|validat(ed|ion:)|credential|\bM\d\b/i.test(part));
  // The first sentence often only repeats the title.
  const start = (words) => words.toLowerCase().split(/\s+/).slice(0, 3).join(" ");
  if (kept.length && start(kept[0]) === start(title)) kept.shift();
  return upper(cutSentences(kept.join(" "), 280));
}

// --- The post ------------------------------------------------------------------------------------

export const versionOf = (release) => (/^v?\d/.test(release.tag_name) ? release.tag_name.replace(/^v/, "") : release.tag_name);

/** The whole draft, or null when the release has nothing a visitor would notice. `pulls` maps numbers to descriptions. */
export function writePost({ release, repository, isPrivate, config, pulls = new Map() }) {
  const notes = readNotes(release.body ?? "");
  const { changes } = notes;
  // Only the titles of changes leave a private repository, so its highlights, which are free text, stay there.
  const highlights = isPrivate ? [] : notes.highlights;
  if (!changes.length && !highlights.length) return null;
  const title = `${config.project} ${versionOf(release)}`;
  const lines = [sentence(`${escapeMarkdown(config.project)} is ${escapeMarkdown(plain(config.about))}`)];
  if (highlights.length) lines.push(sentence(escapeMarkdown(highlights.join(" "))));

  const most = 8;
  const section = (heading, kind) => {
    const list = changes.filter((change) => change.kind === kind);
    if (!list.length) return;
    const items = list.slice(0, most).map(({ text, number, breaking }) => {
      // A private repository's descriptions stay there. Only the titles in its release notes are used.
      const more = isPrivate || !number ? "" : explain(pulls.get(number), text);
      const warning = breaking ? " It changes how existing code has to use it." : "";
      return `- **${escapeMarkdown(sentence(says(text)))}**${more ? ` ${escapeMarkdown(more)}` : ""}${warning}`;
    });
    lines.push(`## ${heading}`, items.join("\n"));
    if (list.length > most) lines.push(isPrivate ? "There are smaller changes too." : "The release notes list the rest.");
  };
  section("What's new", "new");
  section("Fixed", "fixed");

  const main = changes.find(({ kind }) => kind === "new") ?? changes[0];
  const news = main ? says(main.text) : highlights[0];
  const rest = changes.length > 1 ? ", and more" : "";
  const intro = `${title}: ${news.charAt(0).toLowerCase()}${news.slice(1).replace(/[.!?]$/, "")}`;
  const room = 219 - rest.length;
  const cut = intro.length <= room ? intro : intro.slice(0, intro.lastIndexOf(" ", room));
  const link = isPrivate ? config.link : release.html_url;
  if (!link) throw new Error('This repository is private, so .github/release-post/config.json needs a public "link", like the project\'s site.');
  return {
    tag: release.tag_name,
    publishedAt: new Date(release.published_at).toISOString(),
    title: title.slice(0, 120),
    description: `${cut.replace(/[\s,;:]+$/, "")}${rest}.`,
    body: lines.join("\n\n"),
    link,
    tags: [...new Set([...(config.tags ?? []), "release"])].slice(0, 6),
    sources: [
      ...changes.map(({ title: text, number }) => ({ text: plain(text).slice(0, 480), url: number ? `https://github.com/${repository}/pull/${number}` : null })),
      { text: "Its one-line description, from .github/release-post/config.json", url: null },
    ].slice(-100),
    headlines: changes.slice(0, 3).map(({ text }) => says(text)),
  };
}

// --- Pictures ------------------------------------------------------------------------------------

const html = (text) => text.replace(/[&<>"]/g, (char) => `&#${char.charCodeAt(0)};`);

/** The picture for a release with nothing to photograph: its name, version and up to three changes. */
export function cardHtml({ config, version, headlines }) {
  return `<!doctype html><meta charset="utf-8"><style>
*{margin:0;box-sizing:border-box}body{width:1280px;height:720px;padding:84px 88px;display:flex;flex-direction:column;justify-content:space-between;background:#fff;color:#1d1d1f;font-family:-apple-system,"SF Pro Display",Inter,"Helvetica Neue",Arial,"Liberation Sans",sans-serif}
h1{font-size:104px;line-height:1.02;letter-spacing:-.04em;font-weight:600;overflow-wrap:anywhere}p.v{margin-top:14px;font-size:44px;color:#6e6e73;letter-spacing:-.02em}
li{list-style:none;padding:20px 0;border-top:2px solid #d2d2d7;font-size:30px;line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}ul{padding:0}
</style><div><h1>${html(config.project)}</h1><p class="v">${html(version)}</p></div><ul>${headlines.map((line) => `<li>${html(line)}</li>`).join("")}</ul>`;
}

/** Takes one picture with Chrome through its debugging port, with no packages to install. */
export async function photograph(url, { width = 1280, height = 720, format = "png", settle = 300 } = {}) {
  const profile = mkdtempSync(path.join(tmpdir(), "release-post-"));
  const chrome = spawn(
    process.env.CHROME_PATH || "google-chrome",
    ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--hide-scrollbars", "--mute-audio", ...(process.env.CHROME_FLAGS ?? "").split(" ").filter(Boolean), "about:blank"],
    { stdio: ["ignore", "ignore", "pipe"] },
  );
  let socket;
  const timer = setTimeout(() => chrome.kill("SIGKILL"), 60_000);
  try {
    const address = await new Promise((resolve, reject) => {
      let text = "";
      chrome.on("error", reject);
      chrome.on("exit", () => reject(new Error("Chrome stopped before it opened the page.")));
      chrome.stderr.on("data", (data) => {
        text += data;
        const found = /DevTools listening on (ws:\/\/\S+)/.exec(text);
        if (found) resolve(found[1]);
      });
    });
    socket = new WebSocket(address);
    await new Promise((resolve, reject) => {
      socket.onopen = resolve;
      socket.onerror = () => reject(new Error("Chrome didn't answer."));
    });
    let last = 0;
    const waiting = new Map();
    const events = [];
    const listeners = new Set();
    socket.onmessage = ({ data }) => {
      const message = JSON.parse(data);
      if (message.id) {
        const { resolve, reject } = waiting.get(message.id);
        waiting.delete(message.id);
        if (message.error) reject(new Error(message.error.message));
        else resolve(message.result);
      } else {
        events.push(message);
        for (const listener of listeners) listener(message);
      }
    };
    socket.onclose = () => { for (const { reject } of waiting.values()) reject(new Error("Chrome closed.")); };
    const send = (method, params = {}, sessionId) =>
      new Promise((resolve, reject) => {
        waiting.set(++last, { resolve, reject });
        socket.send(JSON.stringify({ id: last, method, params, sessionId }));
      });
    const { targetId } = await send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
    const page = (method, params) => send(method, params, sessionId);
    await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 2, mobile: false });
    await page("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: "light" }, { name: "prefers-reduced-motion", value: "reduce" }] });
    await page("Page.enable");
    await page("Network.enable");
    const loaded = new Promise((resolve) => {
      listeners.add(({ method }) => { if (method === "Page.loadEventFired") resolve(); });
      // A page that never finishes loading still gets its picture taken. unref() lets the script end sooner than this.
      setTimeout(resolve, 25_000).unref();
    });
    const { frameId, errorText } = await page("Page.navigate", { url });
    if (errorText) throw new Error(`The page didn't open: ${errorText}`);
    await loaded;
    const answers = events.filter(({ method, params }) => method === "Network.responseReceived" && params.type === "Document" && params.frameId === frameId);
    const status = answers.at(-1)?.params.response.status;
    if (status >= 400) throw new Error(`The page answered ${status}.`);
    await new Promise((resolve) => setTimeout(resolve, settle));
    const { data } = await page("Page.captureScreenshot", format === "png" ? { format } : { format, quality: 82 });
    return Buffer.from(data, "base64");
  } finally {
    clearTimeout(timer);
    socket?.close();
    chrome.removeAllListeners("exit");
    const gone = new Promise((resolve) => chrome.once("exit", resolve));
    chrome.kill("SIGKILL");
    await Promise.race([gone, new Promise((resolve) => setTimeout(resolve, 2000).unref())]);
    try {
      rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
    } catch {
      // A leftover temporary folder on a machine that is thrown away isn't worth failing for.
    }
  }
}

const day = (date) => date.toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });

/** A picture named in the config: a file in the repository, or a file attached to the release (also inside a zip). */
async function fetchPicture({ file, asset, path: inside }, { release, repository, github }) {
  if (file) return github.bytes(`/repos/${repository}/contents/${file.split("/").map(encodeURIComponent).join("/")}?ref=${encodeURIComponent(release.tag_name)}`, "application/vnd.github.raw+json");
  const found = release.assets.find(({ name }) => name === asset);
  if (!found) throw new Error(`The release has no file called ${asset}.`);
  if (found.size > 30 * 1024 * 1024) throw new Error(`${asset} is over 30 MB.`);
  const bytes = await github.bytes(`/repos/${repository}/releases/assets/${found.id}`, "application/octet-stream");
  if (!inside) return bytes;
  const folder = mkdtempSync(path.join(tmpdir(), "release-post-"));
  try {
    const zip = path.join(folder, "asset.zip");
    writeFileSync(zip, bytes);
    // -p prints the one file and writes nothing to disk, whatever its name says.
    return execFileSync("unzip", ["-p", zip, inside], { maxBuffer: budget });
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
}

export async function makePictures({ release, repository, config, post, github, warn, now = new Date() }) {
  const version = versionOf(release);
  let image = null;
  const wanted = config.image;
  try {
    if (wanted?.page) {
      const wait = Math.min(Math.max(Number(wanted.waitSeconds) || 0, 0), 240);
      if (wait) await new Promise((resolve) => setTimeout(resolve, wait * 1000));
      const bytes = await photograph(wanted.page, { height: 800, format: "jpeg", settle: 3000 });
      image = { bytes, alt: `${config.project} at ${new URL(wanted.page).host} on ${day(now)}.` };
    } else if (wanted) image = { bytes: await fetchPicture(wanted, { release, repository, github }), alt: plain(wanted.alt ?? `${config.project} ${version}.`) };
  } catch (error) {
    warn(`The picture in the config didn't work, so the post gets a title card instead. ${error.message}`);
  }
  if (!image || image.bytes.length > budget * 0.75) {
    const folder = mkdtempSync(path.join(tmpdir(), "release-post-"));
    try {
      const page = path.join(folder, "card.html");
      writeFileSync(page, cardHtml({ config, version, headlines: post.headlines }));
      image = { bytes: await photograph(pathToFileURL(page).href), alt: `${config.project} ${version}. ${post.headlines.map(sentence).join(" ")}`.slice(0, 300).trim() };
    } finally {
      rmSync(folder, { recursive: true, force: true });
    }
  }
  let demo = null;
  if (config.demo) {
    try {
      demo = { bytes: await fetchPicture(config.demo, { release, repository, github }), alt: plain(config.demo.alt ?? `A recording of ${config.project} ${version}.`) };
      if (image.bytes.length + demo.bytes.length > budget) {
        warn("The demo was left out, because the pictures are over 4 MB together.");
        demo = null;
      }
    } catch (error) {
      warn(`The demo was left out. ${error.message}`);
    }
  }
  return { image, demo };
}

// --- GitHub and the dashboard --------------------------------------------------------------------

export function gitHub(token, request = fetch, api = process.env.GITHUB_API_URL || "https://api.github.com") {
  const call = async (url, accept) => {
    const response = await request(api + url, {
      headers: { Accept: accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "release-post", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal: AbortSignal.timeout(60_000),
    });
    if (!response.ok) throw Object.assign(new Error(`GitHub answered ${response.status} for ${url.split("?")[0]}`), { status: response.status });
    return response;
  };
  return {
    json: async (url) => (await call(url, "application/vnd.github+json")).json(),
    bytes: async (url, accept) => Buffer.from(await (await call(url, accept)).arrayBuffer()),
  };
}

export function checkConfig(config) {
  for (const key of ["project", "about"]) if (typeof config[key] !== "string" || !config[key].trim()) throw new Error(`.github/release-post/config.json needs "${key}".`);
  return config;
}

/** GitHub's signed note that says which repository this run belongs to. It's good for a few minutes, for this address only. */
async function identity(audience) {
  const { ACTIONS_ID_TOKEN_REQUEST_URL: url, ACTIONS_ID_TOKEN_REQUEST_TOKEN: token } = process.env;
  if (!url || !token) throw new Error("The job needs `permissions: id-token: write`.");
  const response = await fetch(`${url}&audience=${encodeURIComponent(audience)}`, { headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(20_000) });
  if (!response.ok) throw new Error(`GitHub didn't give the run an identity: ${response.status}`);
  return (await response.json()).value;
}

/** What the dashboard gets as text. The headlines were only for the title card. */
function wordsOf({ post, image, demo }) {
  const words = { ...post, imageAlt: image.alt, ...(demo ? { demoAlt: demo.alt } : {}) };
  delete words.headlines;
  return words;
}

export function toForm({ post, image, demo }) {
  const form = new FormData();
  form.set("post", JSON.stringify(wordsOf({ post, image, demo })));
  form.set("image", new Blob([image.bytes]), "image");
  if (demo) form.set("demo", new Blob([demo.bytes]), "demo");
  return form;
}

/** Tries again when the dashboard doesn't answer or is busy. Sending twice is safe, because it keeps one draft per release. */
async function sendDraft(address, form) {
  for (let attempt = 1; ; attempt++) {
    let answer;
    try {
      const response = await fetch(address, { method: "POST", headers: { Authorization: `Bearer ${await identity(address)}` }, body: form, signal: AbortSignal.timeout(60_000) });
      const { message = "", review } = await response.json().catch(() => ({}));
      if (response.ok) return { message, review };
      answer = `The dashboard said ${response.status}. ${message}`;
      if (response.status < 500) throw Object.assign(new Error(answer), { final: true });
    } catch (error) {
      if (error.final) throw error;
      answer ??= `The dashboard didn't answer. ${error.message}`;
    }
    if (attempt === 3) throw new Error(answer);
    await new Promise((resolve) => setTimeout(resolve, attempt * 5000));
  }
}

// --- Running it ----------------------------------------------------------------------------------

/** Which release this run is about, and whether to send the draft. Null when there is none. */
export async function chooseRelease({ event, eventName, repository, github }) {
  const byTag = (tag) => github.json(`/repos/${repository}/releases/tags/${encodeURIComponent(tag)}`);
  const latest = () => github.json(`/repos/${repository}/releases/latest`).catch((error) => { if (error.status === 404) return null; throw error; });
  if (eventName === "release") return { release: await byTag(event.release.tag_name), send: true };
  if (eventName === "workflow_run") {
    const release = await latest();
    // The release workflow also ends well on runs that release nothing.
    const fresh = release && Date.parse(release.published_at) >= Date.parse(event.workflow_run.run_started_at);
    return { release: fresh ? release : null, send: true };
  }
  const { tag, send } = event.inputs ?? {};
  return { release: tag ? await byTag(tag) : await latest(), send: String(send) === "true" };
}

async function main(args) {
  const option = (name) => { const at = args.indexOf(`--${name}`); return at === -1 ? undefined : args[at + 1]; };
  const summary = (text) => { console.log(text); if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${text}\n\n`); };
  const warn = (text) => console.log(process.env.GITHUB_ACTIONS ? `::warning::${text.replace(/\s+/g, " ")}` : `Note: ${text}`);
  const here = import.meta.dirname;
  const config = checkConfig(JSON.parse(readFileSync(option("config") ?? path.join(here, "config.json"), "utf8")));
  const repository = option("repo") ?? process.env.GITHUB_REPOSITORY;
  if (!repository) throw new Error("Which repository? Use --repo owner/name.");
  const github = gitHub(process.env.GH_TOKEN);
  const local = option("out");
  const event = local ? { inputs: { tag: option("tag") } } : JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, "utf8"));
  const { release, send } = await chooseRelease({ event, eventName: local ? "local" : process.env.GITHUB_EVENT_NAME, repository, github });
  if (!release) return summary("No release was published, so there's no post to write.");
  if (release.draft || release.prerelease) return summary(`${release.tag_name} is a draft or a pre-release, so it gets no post.`);

  const { private: isPrivate } = await github.json(`/repos/${repository}`);
  const pulls = new Map();
  if (!isPrivate) {
    const numbers = [...new Set(readNotes(release.body ?? "").changes.map(({ number }) => number).filter(Boolean))].slice(0, 16);
    await Promise.all(numbers.map(async (number) => {
      try {
        pulls.set(number, (await github.json(`/repos/${repository}/pulls/${number}`)).body);
      } catch (error) {
        warn(`Pull request ${number} couldn't be read, so its change has a title only. ${error.message}`);
      }
    }));
  }
  const post = writePost({ release, repository, isPrivate, config, pulls });
  if (!post) return summary(`${release.tag_name} has no new feature or fix in its notes, so it gets no post.`);
  const pictures = await makePictures({ release, repository, config, post, github, warn });
  if (local) {
    mkdirSync(local, { recursive: true });
    writeFileSync(path.join(local, "post.json"), `${JSON.stringify(wordsOf({ post, ...pictures }), null, 2)}\n`);
    for (const [name, file] of Object.entries(pictures)) if (file) writeFileSync(path.join(local, name), file.bytes);
  }
  summary(`## ${post.title}\n\n${post.description}\n\n${post.body}`);
  if (!send) return summary("This was a trial, so nothing was sent.");
  const { message, review } = await sendDraft(process.env.RELEASE_POST_URL || defaultAddress, toForm({ post, ...pictures }));
  summary(review ? `${message} Review it at ${review}` : message);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(process.env.GITHUB_ACTIONS ? `::error::${error.message.replace(/\s+/g, " ")}` : error.message);
    process.exitCode = 1;
  });
}
