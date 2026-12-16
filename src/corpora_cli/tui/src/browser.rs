//! Ratatui presentation of the CLI's existing Core-backed dataset views.
use std::{
    collections::{HashMap, HashSet},
    io::{BufRead, BufReader, Read, Write},
    process::{Child, ChildStdin, ChildStdout, Command, Stdio},
    sync::{mpsc, Arc, Mutex},
    thread,
};

use crossterm::event::{KeyCode, KeyEvent, MouseButton, MouseEvent, MouseEventKind};
use ratatui::{
    layout::{Constraint, Layout, Rect},
    style::{Color, Modifier, Style},
    widgets::{Block, Borders, List, ListItem, Paragraph, Wrap},
    Frame,
};
use serde_json::{json, Value};

#[derive(Clone, Debug, Eq, Hash, PartialEq)]
enum Node {
    Root,
    Export(u64),
    Section(String),
    Passage(u64),
}

#[derive(Clone)]
struct Item {
    node: Node,
    label: String,
    branch: bool,
}

#[derive(Default)]
struct Page {
    chapter: Option<Value>,
    children: Vec<Item>,
    more: Option<u64>,
    text: String,
    html: Option<String>,
    features: String,
    origin: String,
}

fn string(value: &Value) -> String {
    value
        .as_str()
        .map(str::to_owned)
        .unwrap_or_else(|| value.to_string())
}

fn fields(value: &Value) -> String {
    value
        .as_object()
        .into_iter()
        .flatten()
        .map(|(name, value)| format!("{name}: {}", string(value)))
        .collect::<Vec<_>>()
        .join("\n")
}

// Close the active CLI operation even when stdin/stdout are waiting in the worker.
// The subprocess group also contains Core readers started by that CLI operation.
#[derive(Default)]
struct ProcessState {
    child: Option<Child>,
    closed: bool,
}

type Process = Arc<Mutex<ProcessState>>;

fn spawn(
    process: &Process,
    args: &[&str],
) -> Result<(ChildStdin, ChildStdout, ChildErrors), String> {
    let mut state = process.lock().unwrap();
    if state.closed {
        return Err("Browser closed".into());
    }
    let mut command = Command::new("corpora");
    command
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    let mut child = command
        .spawn()
        .map_err(|e| format!("Could not start corpora: {e}"))?;
    let stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let mut stderr = child.stderr.take().unwrap();
    let errors = thread::spawn(move || {
        let mut data = String::new();
        let _ = stderr.read_to_string(&mut data);
        data
    });
    state.child = Some(child);
    Ok((stdin, stdout, errors))
}

type ChildErrors = thread::JoinHandle<String>;

fn reap(process: &Process) {
    if let Some(mut child) = process.lock().unwrap().child.take() {
        let _ = child.wait();
    }
}

fn checked(data: Value) -> Result<Value, String> {
    if let Some(err) = data.get("error") {
        return Err(string(err));
    }
    Ok(data)
}

fn query(process: &Process, path: &str, extra: &[&str]) -> Result<Value, String> {
    let mut args = vec!["show", path];
    args.extend_from_slice(extra);
    args.push("--json");
    let (stdin, mut out, stderr) = spawn(process, &args)?;
    drop(stdin);
    let mut data = String::new();
    let result = out.read_to_string(&mut data);
    reap(process);
    let error = stderr.join().unwrap_or_default();
    result.map_err(|e| e.to_string())?;
    data.lines()
        .rev()
        .find_map(|line| serde_json::from_str(line).ok())
        .ok_or_else(|| {
            if error.trim().is_empty() {
                "Core returned no JSON".into()
            } else {
                error.trim().into()
            }
        })
        .and_then(checked)
}

struct ExportReader {
    input: ChildStdin,
    output: BufReader<ChildStdout>,
    errors: Option<ChildErrors>,
}

impl ExportReader {
    fn read(&mut self, node: u64, offset: u64, web: bool) -> Result<Value, String> {
        // A non-EPUB helper sends sectionBrowser and exits without reading stdin.
        let sent = writeln!(
            self.input,
            "{}",
            json!({"node":node,"offset":offset,"webPreview":web})
        )
        .and_then(|_| self.input.flush());
        let mut line = String::new();
        if self
            .output
            .read_line(&mut line)
            .map_err(|e| e.to_string())?
            == 0
        {
            let err = self
                .errors
                .take()
                .and_then(|t| t.join().ok())
                .unwrap_or_default();
            return Err(if err.trim().is_empty() {
                "The dataset reader closed.".into()
            } else {
                err.trim().into()
            });
        }
        let data = checked(
            serde_json::from_str(&line).map_err(|e| format!("Invalid dataset reply: {e}"))?,
        )?;
        if data["sectionBrowser"] != true {
            sent.map_err(|e| e.to_string())?;
        }
        Ok(data)
    }
}

fn export_page(data: &Value) -> Result<Page, String> {
    let mut page = Page::default();
    for row in data["rows"].as_array().ok_or("Missing dataset rows")? {
        page.children.push(Item {
            node: Node::Export(row["id"].as_u64().ok_or("Invalid dataset node")?),
            branch: row["branch"] == true,
            label: string(&row["label"]),
        });
    }
    page.more = data["more"].as_u64();
    if let Some(detail) = data.get("detail") {
        page.origin = format!("Node #{} · {}", detail["id"], string(&detail["origin"]));
        page.text = detail["text"].as_str().unwrap_or("").trim().to_string();
        page.html = detail["html"].as_str().map(str::to_owned);
        page.features = fields(&detail["features"]);
        if let Some(warning) = detail["featureWarning"].as_str().filter(|s| !s.is_empty()) {
            page.features.push_str(&format!("\n{warning}"));
        }
    }
    Ok(page)
}

struct SectionReader {
    nested: HashMap<Node, Vec<Item>>,
}

impl SectionReader {
    fn index(&mut self, sections: &[Value], parent: Node) {
        let mut children = Vec::new();
        for value in sections {
            let Some(reference) = value["ref"].as_str() else {
                continue;
            };
            let node = Node::Section(reference.to_owned());
            children.push(Item {
                label: value["title"].as_str().unwrap_or(reference).into(),
                node: node.clone(),
                branch: true,
            });
            if let Some(items) = value["children"].as_array() {
                self.index(items, node);
            }
        }
        self.nested.insert(parent, children);
    }

    fn read(&mut self, process: &Process, path: &str, node: &Node) -> Result<Page, String> {
        let mut page = Page::default();
        match node {
            Node::Root => {
                let data = query(process, path, &[])?;
                if let Some(items) = data["sections"]["items"].as_array() {
                    self.index(items, Node::Root);
                }
                page.children = self.nested.get(node).cloned().unwrap_or_default();
            }
            Node::Section(reference) => {
                let data = query(process, path, &["--ref", reference, "--limit", "20"])?;
                page.children = self.nested.get(node).cloned().unwrap_or_default();
                let mut preview = Vec::new();
                for passage in data["passages"].as_array().into_iter().flatten() {
                    let Some(id) = passage["node"].as_u64() else {
                        continue;
                    };
                    let label =
                        format!("{}  {}", string(&passage["ref"]), string(&passage["text"]));
                    preview.push(label.clone());
                    page.children.push(Item {
                        node: Node::Passage(id),
                        label,
                        branch: false,
                    });
                }
                page.text = preview.join("\n");
                page.origin = reference.clone();
            }
            Node::Passage(id) => {
                let data = query(process, path, &["--node", &id.to_string()])?;
                page.origin = format!("Node #{id} · {}", string(&data["otype"]));
                page.text = format!("Slots {}–{}", data["first_slot"], data["last_slot"]);
                page.features = fields(&data["features"]);
            }
            Node::Export(_) => return Err("Invalid section request".into()),
        }
        Ok(page)
    }
}

#[derive(Clone)]
struct Request {
    web: bool,
    node: Node,
    offset: u64,
}
type Reply = (Request, Result<Page, String>);

fn reader(
    path: String,
    process: Process,
    requests: mpsc::Receiver<Request>,
    replies: mpsc::Sender<Reply>,
) {
    let mut export = None;
    let mut section = None;
    for request in requests {
        let result = (|| {
            if let Some(reader) = &mut section {
                return SectionReader::read(reader, &process, &path, &request.node);
            }
            if export.is_none() {
                let (input, output, errors) = spawn(&process, &["tui-dataset", "--", &path])?;
                export = Some(ExportReader {
                    input,
                    output: BufReader::new(output),
                    errors: Some(errors),
                });
            }
            let node = match request.node {
                Node::Root => 0,
                Node::Export(id) => id,
                _ => return Err("Invalid export request".into()),
            };
            let data = export
                .as_mut()
                .unwrap()
                .read(node, request.offset, request.web)?;
            if data["sectionBrowser"] == true {
                drop(export.take());
                reap(&process);
                let reader = section.insert(SectionReader {
                    nested: HashMap::new(),
                });
                return reader.read(&process, &path, &Node::Root);
            }
            if request.web {
                return Ok(Page {
                    chapter: Some(data),
                    ..Page::default()
                });
            }
            export_page(&data)
        })();
        if replies.send((request, result)).is_err() {
            break;
        }
    }
}

#[derive(Clone)]
struct Row {
    item: Item,
    parent: Node,
    depth: usize,
    more: Option<u64>,
}

/// First argument that makes this executable run the WebKit preview helper.
pub const PREVIEW_ARG: &str = "--preview";
/// Names the gesture the test binary performs when re-run as the helper.
#[cfg(test)]
pub const PREVIEW_GESTURE: &str = "CORPORA_TEST_PREVIEW_GESTURE";

struct WebWindow {
    child: Child,
    events: mpsc::Receiver<Vec<u64>>,
}

impl Drop for WebWindow {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl WebWindow {
    /// Re-run this executable as the preview helper. Tests name the gesture
    /// their helper performs once the chapter is visible.
    fn open(chapter: Value, #[cfg(test)] gesture: &str) -> Result<Self, String> {
        let mut command = Command::new(
            std::env::current_exe().map_err(|e| format!("Could not find this executable: {e}"))?,
        );
        #[cfg(not(test))]
        command.arg(PREVIEW_ARG);
        #[cfg(test)]
        command.env(PREVIEW_GESTURE, gesture);
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("Could not start WebKit helper: {e}"))?;
        let input = child.stdin.take().unwrap();
        let output = child.stdout.take().unwrap();
        let (send, events) = mpsc::channel();
        let window = Self { child, events };
        thread::spawn(move || {
            if serde_json::to_writer(input, &chapter).is_err() {
                return;
            }
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                if let Ok(ids) = serde_json::from_str(&line) {
                    if send.send(ids).is_err() {
                        break;
                    }
                }
            }
        });
        Ok(window)
    }
}

pub struct Browser {
    window: Option<WebWindow>,
    #[cfg(test)]
    test_gesture: &'static str,
    selected_ids: Vec<u64>,
    requests: mpsc::Sender<Request>,
    replies: mpsc::Receiver<Reply>,
    process: Process,
    pages: HashMap<Node, Page>,
    expanded: HashSet<Node>,
    rows: Vec<Row>,
    cursor: usize,
    top: usize,
    pending: bool,
    error: Option<String>,
    preview_focus: bool,
    view: usize, // reading text, TEI markup, features
    scroll: u16,
    tree_area: Rect,
    preview_area: Rect,
    toolbar: Rect,
}

impl Drop for Browser {
    fn drop(&mut self) {
        let mut state = self.process.lock().unwrap();
        state.closed = true;
        if let Some(mut child) = state.child.take() {
            #[cfg(unix)]
            let _ = Command::new("/bin/kill")
                .args(["-TERM", &format!("-{}", child.id())])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Browser {
    pub fn new(path: String) -> Self {
        let (requests, rx) = mpsc::channel();
        let (tx, replies) = mpsc::channel();
        let process = Arc::new(Mutex::new(ProcessState::default()));
        let shared = process.clone();
        thread::spawn(move || reader(path, shared, rx, tx));
        let mut browser = Self::with_reader(requests, replies, process);
        browser.request(Node::Root, 0);
        browser
    }

    fn with_reader(
        requests: mpsc::Sender<Request>,
        replies: mpsc::Receiver<Reply>,
        process: Process,
    ) -> Self {
        Self {
            window: None,
            #[cfg(test)]
            test_gesture: "",
            selected_ids: Vec::new(),
            requests,
            replies,
            process,
            pages: HashMap::new(),
            expanded: HashSet::new(),
            rows: Vec::new(),
            cursor: 0,
            top: 0,
            pending: false,
            error: None,
            preview_focus: false,
            view: 0,
            scroll: 0,
            tree_area: Rect::default(),
            preview_area: Rect::default(),
            toolbar: Rect::default(),
        }
    }

    pub fn at_top(&self) -> bool {
        !self.preview_focus && self.cursor == 0
    }

    fn request(&mut self, node: Node, offset: u64) {
        if self.pending {
            return;
        }
        self.pending = self
            .requests
            .send(Request {
                node,
                offset,
                web: false,
            })
            .is_ok();
        if !self.pending {
            self.error = Some("Dataset reader unavailable".into());
        }
    }

    pub fn busy(&self) -> bool {
        self.pending || self.window.is_some()
    }

    pub fn tick(&mut self) -> bool {
        let mut changed = false;
        if let Some(window) = &mut self.window {
            while let Ok(nodes) = window.events.try_recv() {
                changed |= self.selected_ids != nodes;
                self.selected_ids = nodes;
            }
            if let Ok(Some(status)) = window.child.try_wait() {
                changed = true;
                self.window = None;
                self.selected_ids.clear();
                if !status.success() {
                    self.error = Some(format!("WebKit helper exited ({status})."));
                }
            }
        }
        while let Ok((request, result)) = self.replies.try_recv() {
            self.pending = false;
            changed = true;
            match result {
                Err(err) => {
                    if self
                        .rows
                        .get(self.cursor)
                        .is_some_and(|r| r.item.node != request.node && r.more.is_none())
                    {
                        self.load_selection();
                    } else {
                        self.error = Some(err);
                    }
                    continue;
                }
                Ok(mut page) => {
                    if let Some(chapter) = page.chapter.take() {
                        match WebWindow::open(
                            chapter,
                            #[cfg(test)]
                            self.test_gesture,
                        ) {
                            Ok(window) => {
                                self.window = Some(window);
                                self.selected_ids.clear();
                                self.error = None;
                            }
                            Err(e) => self.error = Some(e),
                        }
                        self.load_selection();
                        continue;
                    }
                    if request.offset > 0 {
                        if let Some(old) = self.pages.get_mut(&request.node) {
                            old.children.append(&mut page.children);
                            old.more = page.more;
                        }
                    } else {
                        self.pages.insert(request.node, page);
                    }
                    self.rebuild();
                    self.load_selection();
                }
            }
        }
        changed
    }

    fn rebuild(&mut self) {
        let selected = self.rows.get(self.cursor).cloned();
        self.rows.clear();
        fn append(
            node: &Node,
            depth: usize,
            pages: &HashMap<Node, Page>,
            expanded: &HashSet<Node>,
            rows: &mut Vec<Row>,
        ) {
            let Some(page) = pages.get(node) else { return };
            for item in &page.children {
                rows.push(Row {
                    item: item.clone(),
                    parent: node.clone(),
                    depth,
                    more: None,
                });
                if expanded.contains(&item.node) {
                    append(&item.node, depth + 1, pages, expanded, rows);
                }
            }
            if let Some(offset) = page.more {
                rows.push(Row {
                    item: Item {
                        node: node.clone(),
                        label: "Show more…".into(),
                        branch: false,
                    },
                    parent: node.clone(),
                    depth,
                    more: Some(offset),
                });
            }
        }
        // Preserve the selected node when an asynchronous expansion inserts rows above it.
        append(&Node::Root, 0, &self.pages, &self.expanded, &mut self.rows);
        self.cursor = selected
            .as_ref()
            .and_then(|previous| {
                self.rows.iter().position(|row| {
                    row.item.node == previous.item.node
                        && row.parent == previous.parent
                        && row.more == previous.more
                })
            })
            .unwrap_or_else(|| self.cursor.min(self.rows.len().saturating_sub(1)));
    }

    fn load_selection(&mut self) {
        let Some(row) = self.rows.get(self.cursor) else {
            return;
        };
        if row.more.is_none() && !self.pages.contains_key(&row.item.node) {
            self.request(row.item.node.clone(), 0);
        }
    }

    fn select(&mut self, index: usize) {
        if self.rows.is_empty() {
            return;
        }
        self.cursor = index.min(self.rows.len() - 1);
        self.scroll = 0;
        self.error = None;
        self.load_selection();
    }

    fn activate(&mut self, toggle: bool) {
        let Some(row) = self.rows.get(self.cursor).cloned() else {
            return;
        };
        self.error = None;
        if let Some(offset) = row.more {
            self.request(row.parent, offset);
            return;
        }
        self.load_selection();
        if row.item.branch {
            if !toggle || !self.expanded.remove(&row.item.node) {
                self.expanded.insert(row.item.node);
            }
            self.rebuild();
        }
    }

    fn left(&mut self) {
        let Some(row) = self.rows.get(self.cursor).cloned() else {
            return;
        };
        if row.more.is_none() && self.expanded.remove(&row.item.node) {
            self.rebuild();
        } else if let Some(i) = self
            .rows
            .iter()
            .position(|r| r.more.is_none() && r.item.node == row.parent)
        {
            self.select(i);
        }
    }

    fn open_web(&mut self) {
        if !cfg!(target_os = "macos") {
            self.error = Some("WebKit preview requires macOS.".into());
            return;
        }
        if self.pending {
            self.error = Some("Chapter is loading. Press w when ready.".into());
            return;
        }
        if let Some(row) = self
            .rows
            .get(self.cursor)
            .filter(|r| r.more.is_none() && matches!(r.item.node, Node::Export(_)))
        {
            self.pending = self
                .requests
                .send(Request {
                    node: row.item.node.clone(),
                    offset: 0,
                    web: true,
                })
                .is_ok();
        } else {
            self.error = Some("Select a node of the EPUB's TEI text.".into());
        }
    }

    pub fn key(&mut self, key: KeyEvent) -> bool {
        let step = self.tree_area.height.saturating_sub(2).max(1) as usize;
        match key.code {
            KeyCode::Esc | KeyCode::Backspace => return true,
            KeyCode::Tab | KeyCode::BackTab => self.preview_focus = !self.preview_focus,
            KeyCode::Char('w') => self.open_web(),
            KeyCode::Char('r') => {
                self.view = 0;
                self.scroll = 0;
            }
            KeyCode::Char('h') => {
                self.view = if self.view == 1 { 0 } else { 1 };
                self.scroll = 0;
            }
            KeyCode::Char('f') => {
                self.view = if self.view == 2 { 0 } else { 2 };
                self.scroll = 0;
            }
            KeyCode::Up | KeyCode::Char('k') if self.preview_focus => {
                self.scroll = self.scroll.saturating_sub(1)
            }
            KeyCode::Down | KeyCode::Char('j') if self.preview_focus => {
                self.scroll = self.scroll.saturating_add(1)
            }
            KeyCode::PageUp if self.preview_focus => {
                self.scroll = self
                    .scroll
                    .saturating_sub(self.preview_area.height.saturating_sub(2))
            }
            KeyCode::PageDown if self.preview_focus => {
                self.scroll = self
                    .scroll
                    .saturating_add(self.preview_area.height.saturating_sub(2))
            }
            KeyCode::Up | KeyCode::Char('k') => self.select(self.cursor.saturating_sub(1)),
            KeyCode::Down | KeyCode::Char('j') => self.select(self.cursor + 1),
            KeyCode::PageUp => self.select(self.cursor.saturating_sub(step)),
            KeyCode::PageDown => self.select(self.cursor + step),
            KeyCode::Left if self.preview_focus => self.preview_focus = false,
            KeyCode::Left => self.left(),
            KeyCode::Right if !self.preview_focus => {
                if let Some(row) = self.rows.get(self.cursor) {
                    if !row.item.branch && row.more.is_none() {
                        self.preview_focus = true;
                    } else if self.expanded.contains(&row.item.node) && row.more.is_none() {
                        if self
                            .rows
                            .get(self.cursor + 1)
                            .is_some_and(|next| next.parent == row.item.node)
                        {
                            self.select(self.cursor + 1);
                        }
                    } else {
                        self.activate(false);
                    }
                }
            }
            KeyCode::Enter | KeyCode::Char(' ') if !self.preview_focus => self.activate(true),
            _ => {}
        }
        false
    }

    pub fn mouse(&mut self, event: MouseEvent) -> bool {
        let pos = (event.column, event.row).into();
        if self.toolbar.contains(pos) && event.kind == MouseEventKind::Down(MouseButton::Left) {
            let x = event.column.saturating_sub(self.toolbar.x);
            if x < 12 {
                return true;
            }
            if x < 25 {
                self.view = 0;
            } else if x < 35 {
                self.view = 1;
            } else if x < 51 {
                self.view = 2;
            } else if x < 65 {
                self.open_web();
            }
            self.scroll = 0;
        } else if self.tree_area.contains(pos) {
            self.preview_focus = false;
            match event.kind {
                MouseEventKind::Down(MouseButton::Left) if event.row > self.tree_area.y => {
                    let index = self.top + (event.row - self.tree_area.y - 1) as usize;
                    if index < self.rows.len()
                        && event.row < self.tree_area.bottom().saturating_sub(1)
                    {
                        self.select(index);
                        self.activate(true);
                    }
                }
                MouseEventKind::ScrollDown => self.select(self.cursor + 1),
                MouseEventKind::ScrollUp => self.select(self.cursor.saturating_sub(1)),
                _ => {}
            }
        } else if self.preview_area.contains(pos) {
            self.preview_focus = true;
            match event.kind {
                MouseEventKind::ScrollDown => self.scroll = self.scroll.saturating_add(3),
                MouseEventKind::ScrollUp => self.scroll = self.scroll.saturating_sub(3),
                _ => {}
            }
        }
        false
    }

    pub fn draw(&mut self, frame: &mut Frame, area: Rect, light: bool) {
        let accent = if light {
            Color::Rgb(67, 45, 215)
        } else {
            Color::Rgb(161, 160, 255)
        };
        let border = crate::border_color(light);
        let [toolbar, body] =
            Layout::vertical([Constraint::Length(1), Constraint::Min(0)]).areas(area);
        self.toolbar = toolbar;
        frame.render_widget(
            Paragraph::new("← Completed   Reading [r]   TEI [h]   Features [f]   WebKit [w]"),
            toolbar,
        );
        let panes = if area.width < 64 {
            Layout::vertical([Constraint::Percentage(46), Constraint::Percentage(54)])
        } else {
            Layout::horizontal([Constraint::Percentage(37), Constraint::Percentage(63)])
        };
        [self.tree_area, self.preview_area] = panes.areas(body);
        let height = self.tree_area.height.saturating_sub(2).max(1) as usize;
        self.top = self
            .top
            .min(self.cursor)
            .max((self.cursor + 1).saturating_sub(height));
        let list = self
            .rows
            .iter()
            .enumerate()
            .skip(self.top)
            .take(height)
            .map(|(i, row)| {
                let prefix = if row.more.is_some() {
                    "…"
                } else if !row.item.branch {
                    " "
                } else if self.expanded.contains(&row.item.node) {
                    "▾"
                } else {
                    "▸"
                };
                let indent = " ".repeat(row.depth.min(10));
                ListItem::new(format!("{indent}{prefix} {}", row.item.label)).style(
                    if matches!(row.item.node, Node::Export(id) if self.selected_ids.contains(&id))
                    {
                        Style::default()
                            .fg(accent)
                            .add_modifier(Modifier::REVERSED | Modifier::BOLD)
                    } else if i == self.cursor {
                        Style::default()
                            .fg(accent)
                            .add_modifier(Modifier::BOLD | Modifier::UNDERLINED)
                    } else {
                        Style::default()
                    },
                )
            })
            .collect::<Vec<_>>();
        let panel = |name: &'static str, focused| {
            Block::default()
                .borders(Borders::ALL)
                .title(name)
                .border_style(Style::default().fg(if focused { accent } else { border }))
        };
        frame.render_widget(
            List::new(list).block(panel("TF hierarchy", !self.preview_focus)),
            self.tree_area,
        );
        let page = self
            .rows
            .get(self.cursor)
            .filter(|r| r.more.is_none())
            .and_then(|r| self.pages.get(&r.item.node));
        let text = if let Some(error) = &self.error {
            error.clone()
        } else if let Some(page) = page {
            let content = match self.view {
                1 => page
                    .html
                    .as_deref()
                    .unwrap_or("No TEI markup for this node."),
                2 if page.features.is_empty() => "No features available.",
                2 => &page.features,
                _ if page.text.is_empty() => "No reading text for this node.",
                _ => &page.text,
            };
            format!("{}\n\n{content}", page.origin)
        } else if self.pending {
            "Loading selection…".into()
        } else if self.rows.is_empty() {
            "This dataset has no nodes.".into()
        } else {
            "Load the next page of nodes.".into()
        };
        let text = if self.selected_ids.is_empty() {
            text
        } else {
            let nodes = self
                .selected_ids
                .iter()
                .map(|n| format!("#{n}"))
                .collect::<Vec<_>>()
                .join(", ");
            format!("WebKit selection  {nodes}\n\n{text}")
        };
        frame.render_widget(
            Paragraph::new(text)
                .wrap(Wrap { trim: false })
                .scroll((self.scroll, 0))
                .block(panel(
                    ["Reading preview", "TEI markup", "TF features"][self.view],
                    self.preview_focus,
                )),
            self.preview_area,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crossterm::event::KeyModifiers;
    use ratatui::{backend::TestBackend, Terminal};
    use std::time::{Duration, Instant};

    #[test]
    fn core_page_preserves_hierarchy_markup_and_feature_values() {
        let page = export_page(&json!({"rows":[{"id":11,"label":"heading","branch":false}],"more":48,
            "detail":{"id":5,"origin":"TEI document.tei.xml","text":"Chapter","html":"<head>Chapter</head>","features":{"count":2}}})).unwrap();
        assert_eq!(page.children[0].node, Node::Export(11));
        assert_eq!(page.more, Some(48));
        assert_eq!(page.html.as_deref(), Some("<head>Chapter</head>"));
        assert_eq!(page.features, "count: 2");
    }

    #[test]
    fn arrows_follow_tree_edges_and_preserve_selection_in_the_preview() {
        let mut browser =
            Browser::with_reader(mpsc::channel().0, mpsc::channel().1, Process::default());
        let root = Node::Export(1);
        let child = Node::Export(2);
        for (parent, node, branch) in [
            (Node::Root, root.clone(), true),
            (root.clone(), child.clone(), false),
        ] {
            browser.pages.insert(
                parent,
                Page {
                    children: vec![Item {
                        node,
                        label: "test".into(),
                        branch,
                    }],
                    ..Page::default()
                },
            );
        }
        browser.pages.insert(child, Page::default());
        browser.rebuild();
        let press = |browser: &mut Browser, code| {
            browser.key(KeyEvent::new(code, KeyModifiers::NONE));
        };
        assert!(browser.at_top());
        press(&mut browser, KeyCode::Right);
        assert!(browser.expanded.contains(&root));
        press(&mut browser, KeyCode::Right);
        assert_eq!(browser.cursor, 1);
        assert!(!browser.at_top());
        press(&mut browser, KeyCode::Right);
        assert!(browser.preview_focus);
        press(&mut browser, KeyCode::Down);
        assert_eq!((browser.cursor, browser.scroll), (1, 1));
        press(&mut browser, KeyCode::Up);
        assert_eq!(browser.scroll, 0);
        press(&mut browser, KeyCode::Left);
        assert!(!browser.preview_focus);
        assert_eq!(browser.cursor, 1);
        press(&mut browser, KeyCode::Left);
        assert!(browser.at_top());
        press(&mut browser, KeyCode::Left);
        assert!(!browser.expanded.contains(&root));
        press(&mut browser, KeyCode::Tab);
        assert!(!browser.at_top());
    }

    fn settle(browser: &mut Browser) {
        let deadline = Instant::now() + Duration::from_secs(20);
        while browser.busy() && Instant::now() < deadline {
            browser.tick();
            thread::sleep(Duration::from_millis(10));
        }
        assert!(!browser.busy(), "Timed out reading the dataset");
        assert!(browser.error.is_none(), "{:?}", browser.error);
    }

    fn select_node(browser: &mut Browser, id: u64) {
        let i = browser
            .rows
            .iter()
            .position(|r| r.item.node == Node::Export(id))
            .expect("missing Core node");
        browser.select(i);
        browser.activate(false);
        settle(browser);
    }

    fn render(browser: &mut Browser, width: u16, height: u16) -> String {
        let mut terminal = Terminal::new(TestBackend::new(width, height)).unwrap();
        terminal.draw(|f| browser.draw(f, f.area(), false)).unwrap();
        let buffer = terminal.backend().buffer();
        buffer
            .content
            .chunks(width as usize)
            .map(|row| row.iter().map(|c| c.symbol()).collect::<String>())
            .collect::<Vec<_>>()
            .join("\n")
    }

    /// The row of the given node type whose label contains `text`.
    #[cfg(target_os = "macos")]
    fn row_with(browser: &Browser, kind: &str, text: &str) -> u64 {
        browser
            .rows
            .iter()
            .find_map(|r| match r.item.node {
                Node::Export(id)
                    if r.item.label.starts_with(kind) && r.item.label.contains(text) =>
                {
                    Some(id)
                }
                _ => None,
            })
            .unwrap_or_else(|| panic!("no {kind} row contains {text:?}"))
    }

    /// Native windows from parallel tests compete for focus, which can swallow
    /// a synthetic drag, so the WebKit tests run one at a time.
    #[cfg(target_os = "macos")]
    static WEBKIT: std::sync::Mutex<()> = std::sync::Mutex::new(());

    /// Open the synthetic EPUB bundle built from `tests/make_test_epub.py`,
    /// expand chapter one and its first two paragraphs, and return the two
    /// sentences that the WebKit gestures in `preview.rs` select.
    #[cfg(target_os = "macos")]
    fn open_gesture_sentences(gesture: &'static str) -> (Browser, u64, u64) {
        let mut browser = Browser::new(std::env::var("CORPORA_TEST_EPUB_BUNDLE").unwrap());
        settle(&mut browser);
        let Node::Export(chapter) = browser.rows[0].item.node else {
            panic!("expected the EPUB page view");
        };
        select_node(&mut browser, chapter);
        for text in ["copper lantern", "salt road"] {
            let paragraph = row_with(&browser, "paragraph", text);
            select_node(&mut browser, paragraph);
        }
        let first = row_with(&browser, "sentence", "harbour bell");
        let second = row_with(&browser, "sentence", "salt road");
        browser.test_gesture = gesture;
        browser.key(KeyEvent::new(KeyCode::Char('w'), KeyModifiers::NONE));
        (browser, first, second)
    }

    #[cfg(target_os = "macos")]
    #[test]
    #[ignore = "opens native WebKit and requires CORPORA_TEST_EPUB_BUNDLE"]
    fn webkit_selects_text_within_and_across_paragraphs() {
        let _one_window = WEBKIT.lock().unwrap_or_else(|e| e.into_inner());
        let (mut browser, first, second) = open_gesture_sentences("select");
        for expected in [vec![first], vec![first, second]] {
            assert_webkit_highlights(&mut browser, expected);
        }
    }

    #[cfg(target_os = "macos")]
    #[test]
    #[ignore = "drags across two paragraphs in native WebKit and requires CORPORA_TEST_EPUB_BUNDLE"]
    fn webkit_mouse_drag_across_paragraphs() {
        let _one_window = WEBKIT.lock().unwrap_or_else(|e| e.into_inner());
        let (mut browser, first, second) = open_gesture_sentences("drag");
        assert_webkit_highlights(&mut browser, vec![first, second]);
    }

    #[cfg(target_os = "macos")]
    fn assert_webkit_highlights(browser: &mut Browser, expected: Vec<u64>) {
        let deadline = Instant::now() + Duration::from_secs(45);
        while browser.selected_ids != expected && Instant::now() < deadline {
            browser.tick();
            assert!(browser.error.is_none(), "{:?}", browser.error);
            thread::sleep(Duration::from_millis(15));
        }
        assert_eq!(browser.selected_ids, expected);
        let mut terminal = Terminal::new(TestBackend::new(150, 85)).unwrap();
        terminal.draw(|f| browser.draw(f, f.area(), false)).unwrap();
        let buffer = terminal.backend().buffer();
        let highlighted: Vec<_> = buffer
            .content
            .chunks(150)
            .filter_map(|line| {
                let label: String = line
                    .iter()
                    .filter(|c| c.modifier.contains(Modifier::REVERSED))
                    .map(|c| c.symbol())
                    .collect();
                label.split('#').next_back()?.trim().parse::<u64>().ok()
            })
            .collect();
        assert_eq!(highlighted, expected);
    }

    #[test]
    #[ignore = "requires CORPORA_TEST_EPUB_BUNDLE and the configured Core interpreter"]
    fn browse_epub_bundle_tree_tei_and_features() {
        let mut browser = Browser::new(std::env::var("CORPORA_TEST_EPUB_BUNDLE").unwrap());
        settle(&mut browser);
        let Node::Export(division) = browser.rows[0].item.node else {
            panic!("expected the EPUB page view");
        };
        select_node(&mut browser, division);
        let Some(Node::Export(child)) = browser.rows.get(1).map(|r| r.item.node.clone()) else {
            panic!("the first division has no child nodes");
        };
        select_node(&mut browser, child);
        browser.key(KeyEvent::new(KeyCode::Char('h'), KeyModifiers::NONE));
        let markup = render(&mut browser, 128, 40);
        assert!(
            markup.contains("TEI document.tei.xml") && markup.contains("TEI markup"),
            "{markup}"
        );
        browser.key(KeyEvent::new(KeyCode::Char('f'), KeyModifiers::NONE));
        let compact = render(&mut browser, 80, 24);
        assert!(
            compact.contains("TF features") && compact.contains("source_path"),
            "{compact}"
        );
    }

    #[test]
    #[ignore = "requires CORPORA_TEST_EPUB_BUNDLE and the configured Core interpreter"]
    fn raw_tf_fallback_reads_core_sections_passages_and_features() {
        let bundle =
            std::path::PathBuf::from(std::env::var_os("CORPORA_TEST_EPUB_BUNDLE").unwrap());
        let tf = bundle.join("tei-to-tf").join("tf");
        let mut browser = Browser::new(tf.to_string_lossy().into_owned());
        settle(&mut browser);
        assert!(matches!(&browser.rows[0].item.node, Node::Section(_)));
        // Expand the first section at each level until its passages show.
        let mut row = 0;
        let passage = loop {
            browser.select(row);
            browser.activate(true);
            settle(&mut browser);
            match browser.rows.get(row + 1).map(|r| &r.item.node) {
                Some(Node::Passage(_)) => break row + 1,
                Some(Node::Section(_)) => row += 1,
                _ => panic!("no passages under the first section"),
            }
        };
        browser.select(passage);
        settle(&mut browser);
        browser.key(KeyEvent::new(KeyCode::Char('f'), KeyModifiers::NONE));
        let frame = render(&mut browser, 80, 24);
        assert!(
            frame.contains("TF features") && frame.contains("source_path"),
            "{frame}"
        );
    }
}
