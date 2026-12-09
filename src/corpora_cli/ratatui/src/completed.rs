//! Completed conversions use the same local history, owner checks and Core commands as OpenTUI.
use crate::Action;
use crossterm::event::{KeyCode, KeyEvent, MouseButton, MouseEvent, MouseEventKind};
use ratatui::{
    layout::{Constraint, Layout, Position, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, List, ListItem, ListState, Paragraph, Wrap},
    Frame,
};
use serde_json::{json, Value};
use std::{
    collections::HashSet,
    env,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::mpsc::{self, Receiver, TryRecvError},
    thread,
};

fn string<'a>(record: &'a Value, key: &str) -> &'a str {
    record.get(key).and_then(Value::as_str).unwrap_or("")
}

fn run(args: &[&str]) -> Result<Value, String> {
    let mut cmd = Command::new("corpora");
    if let Some(cwd) = env::var_os("CORPORA_TUI_CWD") {
        cmd.current_dir(cwd);
    }
    let output = cmd
        .args(args)
        .stdin(Stdio::null())
        .output()
        .map_err(|e| e.to_string())?;
    let value = String::from_utf8_lossy(&output.stdout)
        .lines()
        .rev()
        .find_map(|line| {
            serde_json::from_str::<Value>(line)
                .ok()
                .filter(Value::is_object)
        });
    if let Some(ref data) = value {
        if let Some(error) = data["error"].as_str() {
            return Err(error.to_owned());
        }
        // The validator returns exit 1 for a successfully diagnosed invalid dataset.
        if output.status.success()
            || (output.status.code() == Some(1)
                && (data["valid"].is_boolean()
                    || (args.first() == Some(&"rex") && data["exit_code"] == 1)))
        {
            return Ok(data.clone());
        }
    }
    Err(String::from_utf8_lossy(&output.stderr)
        .lines()
        .rfind(|s| !s.trim().is_empty())
        .map(str::to_owned)
        .unwrap_or_else(|| format!("corpora {}: {}", args[0], output.status)))
}

pub(super) fn retry_settings(id: &str) -> Result<Value, String> {
    let data = run(&["tui-history", "retry", &json!({"id": id}).to_string()])?;
    data.get("request")
        .filter(|r| r.is_object())
        .cloned()
        .ok_or("History returned no retry settings".into())
}

fn dataset_path(id: &str) -> Result<String, String> {
    let data = run(&["tui-history", "open", &json!({"id": id}).to_string()])?;
    data["path"]
        .as_str()
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| "History returned no dataset path".into())
}

fn in_rex() -> bool {
    env::var_os("REX_BLOCK").is_some() || env::var_os("REX_SESSION").is_some()
}

fn resolve(raw: &str) -> PathBuf {
    let input = raw.trim();
    if input == "~" || input.starts_with("~/") {
        if let Some(home) = env::var_os("HOME") {
            return PathBuf::from(home).join(input.strip_prefix("~/").unwrap_or(""));
        }
    }
    PathBuf::from(env::var_os("CORPORA_TUI_CWD").unwrap_or_default()).join(input)
}

enum Operation {
    List,
    Browse(String),
    BrowsePath(String),
    ValidateSelected(String, Option<String>),
    ValidatePath(String),
    ValidateInPane(String),
    Lookup(String),
    Download { job: String, path: String },
}

enum Reply {
    Listed(Value),
    Action(Action),
    LookedUp(Value),
    Downloaded(Value),
    Validated {
        id: Option<String>,
        data: Value,
        warning: Option<String>,
    },
}

impl Operation {
    fn execute(self) -> Result<Reply, String> {
        match self {
            Self::List => run(&["tui-history", "list", ""]).map(Reply::Listed),
            Self::BrowsePath(path) => Ok(Reply::Action(Action::Browse(path))),
            Self::Browse(id) => dataset_path(&id).map(|p| Reply::Action(Action::Browse(p))),
            Self::Lookup(job) => run(&["tui-history", "lookup", &job]).map(Reply::LookedUp),
            Self::Download { job, path } => {
                run(&["sidecar", "job", &job, "--output", &path]).map(Reply::Downloaded)
            }
            Self::ValidateSelected(id, local) => {
                let persist = local.is_none();
                let data = local
                    .map_or_else(|| dataset_path(&id), Ok)
                    .and_then(|p| validate(&p))
                    .unwrap_or_else(|e| json!({"error": e}));
                let warning = if persist {
                    run(&[
                        "tui-history",
                        "verdict",
                        &json!({"id": id, "validation": data}).to_string(),
                    ])
                    .err()
                } else {
                    None
                };
                Ok(Reply::Validated {
                    id: Some(id),
                    data,
                    warning,
                })
            }
            Self::ValidateInPane(path) => {
                let result = run(&[
                    "rex", "run", "--where", "below", "--label", "validate", "validate", &path,
                ])?;
                let code = result["exit_code"]
                    .as_i64()
                    .ok_or("Rex returned no validation exit status")?;
                Ok(Reply::Validated {
                    id: None,
                    data: json!({"valid": code == 0}),
                    warning: None,
                })
            }
            Self::ValidatePath(path) => validate(&path).map(|data| Reply::Validated {
                id: None,
                data,
                warning: None,
            }),
        }
    }
}

fn validate(path: &str) -> Result<Value, String> {
    let result = run(&["validate", path, "--json"])?;
    if !result["valid"].is_boolean() {
        return Err("Validator returned no verdict".into());
    }
    Ok(result)
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Control {
    Rows,
    Details,
    Inspector,
    Open,
    Validate,
    Retry,
    Lookup,
    Path,
    Download,
}

impl Control {
    fn footer(self) -> bool {
        matches!(self, Self::Open | Self::Retry | Self::Path | Self::Download)
    }

    fn label(self) -> &'static str {
        match self {
            Self::Open => "Open dataset",
            Self::Validate => "Validate dataset",
            Self::Retry => "Retry",
            Self::Lookup => "Saved job ID",
            Self::Path => "Validate by path",
            Self::Download => "Save ZIP as",
            Self::Rows => "Conversions",
            Self::Details => "Conversion details",
            Self::Inspector => "Output inspector",
        }
    }
}

struct Editor {
    control: Control,
    value: String,
    cursor: usize,
}

impl Editor {
    fn new(control: Control, value: String) -> Self {
        let cursor = value.len();
        Self {
            control,
            value,
            cursor,
        }
    }

    fn key(&mut self, key: KeyCode) {
        let before = self.value[..self.cursor]
            .char_indices()
            .next_back()
            .map_or(0, |(i, _)| i);
        let after = self.cursor
            + self.value[self.cursor..]
                .chars()
                .next()
                .map_or(0, char::len_utf8);
        match key {
            KeyCode::Char(c) if !c.is_control() => {
                self.value.insert(self.cursor, c);
                self.cursor += c.len_utf8();
            }
            KeyCode::Backspace => {
                self.value.drain(before..self.cursor);
                self.cursor = before;
            }
            KeyCode::Delete => {
                self.value.drain(self.cursor..after);
            }
            KeyCode::Left => self.cursor = before,
            KeyCode::Right => self.cursor = after,
            KeyCode::Home => self.cursor = 0,
            KeyCode::End => self.cursor = self.value.len(),
            _ => {}
        }
    }
}

#[derive(Default)]
struct PaneScroll {
    offset: u16,
    limit: u16,
}

impl PaneScroll {
    fn step(&mut self, delta: i16) -> bool {
        let next = self.offset.saturating_add_signed(delta).min(self.limit);
        let moved = next != self.offset;
        self.offset = next;
        moved
    }

    fn render(&mut self, frame: &mut Frame, area: Rect, lines: Vec<Line>) {
        let paragraph = Paragraph::new(lines).wrap(Wrap { trim: false });
        self.limit = paragraph
            .line_count(area.width)
            .saturating_sub(usize::from(area.height))
            .min(usize::from(u16::MAX)) as u16;
        self.offset = self.offset.min(self.limit);
        frame.render_widget(paragraph.scroll((self.offset, 0)), area);
    }
}

pub struct Completed {
    unsaved_ids: HashSet<String>,
    rows: Vec<Value>,
    list: ListState,
    focus: Control,
    details_scroll: PaneScroll,
    inspector_scroll: PaneScroll,
    wide: bool,
    last_body: Control,
    last_footer: Option<Control>,
    job: String,
    status: String,
    other_verdict: Option<(String, Value)>,
    validate_in_pane: bool,
    editor: Option<Editor>,
    reply: Option<Receiver<Result<Reply, String>>>,
    hits: Vec<(Rect, Control)>,
    list_area: Rect,
}

impl Completed {
    pub fn new() -> Self {
        Self {
            unsaved_ids: HashSet::new(),
            rows: Vec::new(),
            list: ListState::default(),
            focus: Control::Rows,
            details_scroll: PaneScroll::default(),
            inspector_scroll: PaneScroll::default(),
            wide: false,
            last_body: Control::Rows,
            last_footer: None,
            job: String::new(),
            status: String::new(),
            other_verdict: None,
            validate_in_pane: false,
            editor: None,
            reply: None,
            hits: Vec::new(),
            list_area: Rect::default(),
        }
    }

    pub fn busy(&self) -> bool {
        self.reply.is_some()
    }
    pub fn editing(&self) -> bool {
        self.editor.is_some()
    }
    pub fn remember_unsaved(&mut self, row: Value) {
        self.unsaved_ids.insert(string(&row, "id").to_owned());
        self.rows.insert(0, row);
        self.select(0);
    }
    pub fn retry_busy(&mut self) {
        self.status = "Wait for the current conversion before retrying.".into();
    }
    pub fn refresh(&mut self) {
        self.start(Operation::List, "Loading conversions…");
    }
    fn row(&self) -> Option<&Value> {
        self.list.selected().and_then(|i| self.rows.get(i))
    }
    fn succeeded(&self) -> bool {
        self.row()
            .is_some_and(|r| string(r, "outcome") == "succeeded")
    }
    fn retryable(&self) -> bool {
        !self.succeeded() && self.row().is_some_and(|r| r["request"].is_object())
    }

    fn start(&mut self, op: Operation, label: &str) {
        if self.busy() {
            return;
        }
        let (tx, rx) = mpsc::channel();
        self.status = label.into();
        self.reply = Some(rx);
        thread::spawn(move || {
            let _ = tx.send(op.execute());
        });
    }

    pub fn tick(&mut self) -> Option<Action> {
        let result = match self.reply.as_ref()?.try_recv() {
            Ok(value) => value,
            Err(TryRecvError::Empty) => return None,
            Err(TryRecvError::Disconnected) => Err("Command worker stopped".into()),
        };
        self.reply = None;
        self.status.clear();
        match result {
            Err(error) => self.status = error,
            Ok(Reply::Action(action)) => return Some(action),
            Ok(Reply::Listed(data)) => {
                let prior = self.row().map(|r| string(r, "id").to_owned());
                let stored = data["rows"].as_array().into_iter().flatten();
                for row in stored.clone() {
                    self.unsaved_ids.remove(string(row, "id"));
                }
                self.rows
                    .retain(|r| self.unsaved_ids.contains(string(r, "id")));
                self.rows.extend(stored.cloned());
                let index = self
                    .rows
                    .iter()
                    .position(|r| Some(string(r, "id")) == prior.as_deref())
                    .unwrap_or(0);
                self.select(index);
                self.status = string(&data, "warning").into();
                if self.status.is_empty() {
                    self.status = self
                        .row()
                        .map(|r| string(r, "historyWarning").to_owned())
                        .unwrap_or_default();
                }
            }
            Ok(Reply::LookedUp(data)) => {
                if data["row"].is_object() {
                    let row = &data["row"];
                    self.rows.retain(|r| r["id"] != row["id"]);
                    self.rows.insert(0, row.clone());
                    self.select(0);
                }
                self.status = format!("Job status: {}", string(&data, "status"));
            }
            Ok(Reply::Downloaded(data)) => {
                self.status = format!("Saved {} bytes to {}", data["size"], string(&data, "path"))
            }
            Ok(Reply::Validated { id, data, warning }) => {
                self.status = verdict(&data);
                if let Some(id) = id {
                    if let Some(row) = self.rows.iter_mut().find(|r| string(r, "id") == id) {
                        row["validation"] = data;
                    }
                } else {
                    let path = self
                        .other_verdict
                        .take()
                        .map(|(p, _)| p)
                        .unwrap_or_default();
                    self.other_verdict = Some((path, data));
                }
                if let Some(warning) = warning {
                    self.status.push_str(&format!(" · History: {warning}"));
                }
                self.focus = Control::Details;
                self.details_scroll.offset = 0;
                self.inspector_scroll.offset = 0;
            }
        }
        None
    }

    fn select(&mut self, index: usize) {
        self.list
            .select((!self.rows.is_empty()).then(|| index.min(self.rows.len() - 1)));
        self.job = self
            .row()
            .map(|r| string(r, "job").to_owned())
            .unwrap_or_default();
        self.other_verdict = None;
        self.details_scroll.offset = 0;
        self.inspector_scroll.offset = 0;
    }
    fn move_selection(&mut self, delta: isize) {
        self.select(
            self.list
                .selected()
                .unwrap_or(0)
                .saturating_add_signed(delta),
        );
    }
    fn controls(&self) -> Vec<Control> {
        let mut controls = vec![Control::Rows];
        if self.can_validate() {
            controls.push(Control::Validate);
        }
        controls.push(Control::Details);
        if self.wide {
            controls.push(Control::Inspector);
        }
        controls.push(Control::Lookup);
        if self.can_validate() {
            controls.push(Control::Open);
        }
        if self.retryable() && self.other_verdict.is_none() {
            controls.push(Control::Retry);
        }
        controls.push(Control::Path);
        if !self.job.is_empty() {
            controls.push(Control::Download);
        }
        controls
    }
    fn can_validate(&self) -> bool {
        self.succeeded() || self.other_verdict.is_some()
    }

    pub fn at_top(&self) -> bool {
        if self.editing() {
            return false;
        }
        match self.focus {
            Control::Rows => self.list.selected().unwrap_or(0) == 0,
            Control::Validate => true,
            Control::Details => self.details_scroll.offset == 0 && !self.can_validate(),
            Control::Inspector => self.inspector_scroll.offset == 0,
            _ => false,
        }
    }

    fn focus_lookup(&mut self) {
        self.last_body = self.focus;
        self.focus = Control::Lookup;
    }

    fn arrows(&mut self, code: KeyCode) {
        use Control::*;
        use KeyCode::{Down, Left, Right, Up};
        match (self.focus, code) {
            (Rows, Up) => self.move_selection(-1),
            (Rows, Down)
                if self
                    .list
                    .selected()
                    .is_some_and(|idx| idx + 1 < self.rows.len()) =>
            {
                self.move_selection(1)
            }
            (Rows, Down) => self.focus_lookup(),
            (Rows, Right) => {
                self.focus = if self.can_validate() {
                    Validate
                } else {
                    Details
                }
            }
            (Validate | Details, Left) => self.focus = Rows,
            (Validate | Details, Right) if self.wide => self.focus = Inspector,
            (Validate, Down) => self.focus = Details,
            (Details, Up) => {
                if !self.details_scroll.step(-1) && self.can_validate() {
                    self.focus = Validate;
                }
            }
            (Details, Down) => {
                if !self.details_scroll.step(1) {
                    self.focus_lookup();
                }
            }
            (Inspector, Left) => self.focus = Details,
            (Inspector, Up) => {
                self.inspector_scroll.step(-1);
            }
            (Inspector, Down) => {
                if !self.inspector_scroll.step(1) {
                    self.focus_lookup();
                }
            }
            (Lookup, Up) => {
                self.focus = if self.controls().contains(&self.last_body) {
                    self.last_body
                } else {
                    Rows
                };
            }
            (Lookup, Down) => {
                let mut footer = self.hits.iter().filter(|(_, c)| c.footer());
                if let Some((rect, first)) = footer.next() {
                    self.focus = footer
                        .find(|(r, c)| r.y == rect.y && Some(*c) == self.last_footer)
                        .map_or(*first, |(_, c)| *c);
                }
            }
            (control, key) if control.footer() => {
                if let Some(next) = self.footer_neighbor(control, key) {
                    self.focus = next;
                } else if key == Up {
                    self.last_footer = Some(control);
                    self.focus = Lookup;
                }
            }
            _ => {}
        }
    }

    fn footer_layout(&self, width: u16) -> Vec<(Rect, Control)> {
        let (mut x, mut y) = (0u16, 0u16);
        self.controls()
            .into_iter()
            .filter(|c| c.footer())
            .map(|control| {
                let size = width.min(control.label().len() as u16 + 4);
                if x > 0 && x.saturating_add(size) > width {
                    x = 0;
                    y += 1;
                }
                let rect = Rect::new(x, y, size, 1);
                x = x.saturating_add(size + 1);
                (rect, control)
            })
            .collect()
    }

    fn footer_neighbor(&self, control: Control, direction: KeyCode) -> Option<Control> {
        let (from, _) = self.hits.iter().find(|(_, c)| *c == control)?;
        self.hits
            .iter()
            .filter(|(r, c)| {
                c.footer()
                    && match direction {
                        KeyCode::Left => r.y == from.y && r.x < from.x,
                        KeyCode::Right => r.y == from.y && r.x > from.x,
                        KeyCode::Up => r.y.checked_add(1) == Some(from.y),
                        KeyCode::Down => from.y.checked_add(1) == Some(r.y),
                        _ => false,
                    }
            })
            .min_by_key(|(r, _)| (r.x + r.width / 2).abs_diff(from.x + from.width / 2))
            .map(|(_, c)| *c)
    }

    fn scroll_current(&mut self, delta: i16) {
        if self.focus == Control::Inspector {
            self.inspector_scroll.step(delta);
        } else {
            self.details_scroll.step(delta);
        }
    }

    fn activate(&mut self, control: Control) -> Option<Action> {
        let id = self
            .row()
            .map(|r| string(r, "id").to_owned())
            .unwrap_or_default();
        if let Some((path, _)) = &self.other_verdict {
            match control {
                Control::Open => {
                    self.start(Operation::BrowsePath(path.clone()), "Opening dataset…");
                    return None;
                }
                Control::Validate => {
                    self.start(Operation::ValidatePath(path.clone()), "Validating dataset…");
                    return None;
                }
                Control::Retry => return None,
                _ => {}
            }
        }
        let local = self
            .row()
            .filter(|r| self.unsaved_ids.contains(string(r, "id")))
            .map(|r| string(r, "path").to_owned());
        match control {
            Control::Rows | Control::Open if self.succeeded() => self.start(
                local.map_or(Operation::Browse(id), Operation::BrowsePath),
                "Opening dataset…",
            ),
            Control::Validate if self.succeeded() => self.start(
                Operation::ValidateSelected(id, local),
                "Validating dataset…",
            ),
            Control::Retry if self.retryable() => return Some(Action::Retry(self.row()?.clone())),
            Control::Lookup => self.editor = Some(Editor::new(control, self.job.clone())),
            Control::Path | Control::Download => {
                self.editor = Some(Editor::new(control, String::new()))
            }
            _ => {}
        }
        None
    }
    fn submit(&mut self, editor: Editor) {
        let text = editor.value.trim();
        if text.is_empty() {
            self.status = "Enter a value to continue.".into();
            return;
        }
        match editor.control {
            Control::Lookup => {
                self.job = text.to_owned();
                self.start(Operation::Lookup(self.job.clone()), "Checking job…");
            }
            Control::Path => {
                let path = resolve(text).to_string_lossy().into_owned();
                self.other_verdict = Some((path.clone(), Value::Null));
                if self.validate_in_pane {
                    self.start(Operation::ValidateInPane(path), "Validating in a Rex pane…");
                } else {
                    self.start(Operation::ValidatePath(path), "Validating dataset…");
                }
            }
            Control::Download => self.start(
                Operation::Download {
                    job: self.job.clone(),
                    path: resolve(text).to_string_lossy().into_owned(),
                },
                "Downloading bundle…",
            ),
            _ => {}
        }
    }
    pub fn paste(&mut self, text: &str) {
        if let Some(editor) = &mut self.editor {
            let value: String = text.chars().filter(|c| !c.is_control()).collect();
            editor.value.insert_str(editor.cursor, &value);
            editor.cursor += value.len();
        }
    }
    pub fn key(&mut self, key: KeyEvent) -> Option<Action> {
        if let Some(editor) = self.editor.as_mut() {
            match key.code {
                KeyCode::F(2) if editor.control == Control::Path && in_rex() => {
                    self.validate_in_pane = !self.validate_in_pane
                }
                KeyCode::Esc => self.editor = None,
                KeyCode::Enter => {
                    let editor = self.editor.take().unwrap();
                    self.submit(editor);
                }
                code => editor.key(code),
            }
            return None;
        }
        if self.busy() {
            return None;
        }
        match key.code {
            KeyCode::Tab | KeyCode::BackTab => {
                let controls = self.controls();
                let count = controls.len();
                let pos = controls.iter().position(|c| *c == self.focus).unwrap_or(0);
                self.focus = controls[(pos
                    + if key.code == KeyCode::Tab {
                        1
                    } else {
                        count - 1
                    })
                    % count];
            }
            KeyCode::Left | KeyCode::Right | KeyCode::Up | KeyCode::Down => self.arrows(key.code),
            KeyCode::PageDown => self.scroll_current(8),
            KeyCode::PageUp => self.scroll_current(-8),
            KeyCode::Enter => return self.activate(self.focus),
            KeyCode::Char('v') => return self.activate(Control::Validate),
            KeyCode::Char('p') => return self.activate(Control::Path),
            KeyCode::Char('j') => return self.activate(Control::Lookup),
            KeyCode::Char('d') if !self.job.is_empty() => return self.activate(Control::Download),
            KeyCode::Char('r') => return self.activate(Control::Retry),
            KeyCode::Char('o') => return self.activate(Control::Open),
            KeyCode::Esc => {
                self.other_verdict = None;
                self.details_scroll.offset = 0;
                self.inspector_scroll.offset = 0;
                self.focus = Control::Rows;
            }
            _ => {}
        }
        None
    }

    pub fn mouse(&mut self, mouse: MouseEvent) -> Option<Action> {
        if self.busy() || self.editing() {
            return None;
        }
        let point = Position::new(mouse.column, mouse.row);
        if self.list_area.contains(point) {
            self.focus = Control::Rows;
            match mouse.kind {
                MouseEventKind::ScrollUp => self.move_selection(-1),
                MouseEventKind::ScrollDown => self.move_selection(1),
                MouseEventKind::Down(MouseButton::Left) => {
                    let clicked =
                        self.list.offset() + usize::from((mouse.row - self.list_area.y) / 2);
                    if clicked < self.rows.len() {
                        self.select(clicked);
                        self.activate(Control::Rows);
                    }
                }
                _ => {}
            }
        } else if let Some((_, control)) = self.hits.iter().find(|(r, _)| r.contains(point)) {
            self.focus = *control;
            match mouse.kind {
                MouseEventKind::Down(MouseButton::Left) => return self.activate(self.focus),
                MouseEventKind::ScrollUp => self.scroll_current(-3),
                MouseEventKind::ScrollDown => self.scroll_current(3),
                _ => {}
            }
        }
        None
    }

    pub fn draw(&mut self, frame: &mut Frame, area: Rect, light: bool) {
        let accent = if light {
            Color::Rgb(67, 45, 215)
        } else {
            Color::Rgb(164, 156, 255)
        };
        let muted = if light { Color::DarkGray } else { Color::Gray };
        let footer = self.footer_layout(area.width);
        let footer_height = footer.last().map_or(1, |(r, _)| r.bottom());
        let [body, prompt, buttons, status] = Layout::vertical([
            Constraint::Min(1),
            Constraint::Length(2),
            Constraint::Length(footer_height),
            Constraint::Length(1),
        ])
        .areas(area);
        let [rail, content_area] = Layout::horizontal([
            Constraint::Length((body.width / 3).clamp(13, 28)),
            Constraint::Min(1),
        ])
        .areas(body);
        self.hits.clear();
        let block = |label, focused| {
            Block::default()
                .borders(Borders::ALL)
                .title(label)
                .border_style(Style::default().fg(if focused {
                    accent
                } else {
                    crate::border_color(light)
                }))
        };
        self.wide = body.width >= 100;
        if !self.wide && self.focus == Control::Inspector {
            self.focus = Control::Details;
        }
        let (center, inspector) = if self.wide {
            let [main, output] =
                Layout::horizontal([Constraint::Percentage(62), Constraint::Percentage(38)])
                    .areas(content_area);
            (main, Some(output))
        } else {
            (content_area, None)
        };
        let rail_block = block(" Conversions ", self.focus == Control::Rows);
        self.list_area = rail_block.inner(rail);
        let items = self
            .rows
            .iter()
            .enumerate()
            .map(|(index, row)| {
                let name = ["source", "path", "job", "id"]
                    .iter()
                    .map(|k| string(row, k))
                    .find(|v| !v.is_empty())
                    .unwrap_or("Conversion");
                let name = Path::new(name)
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or(name);
                let selected = self.list.selected() == Some(index);
                let style = if selected {
                    Style::default()
                        .fg(accent)
                        .add_modifier(Modifier::BOLD | Modifier::UNDERLINED)
                } else {
                    Style::default()
                };
                ListItem::new(vec![Line::styled(name, style), outcome(row, light)])
            })
            .collect::<Vec<_>>();
        frame.render_stateful_widget(List::new(items).block(rail_block), rail, &mut self.list);
        let details = block(
            " Conversion details ",
            matches!(self.focus, Control::Details | Control::Validate),
        );
        let inner = details.inner(center);
        frame.render_widget(details, center);
        let mut body_rect = inner;
        if (self.succeeded() || self.other_verdict.is_some()) && inner.height > 0 {
            let validate = Rect::new(inner.x, inner.y, inner.width.min(22), 1);
            self.button(frame, validate, Control::Validate, accent);
            body_rect.y += 1;
            body_rect.height -= 1;
        }
        let mut lines = Vec::new();
        let mut inspection = Vec::new();
        if let Some((name, result)) = &self.other_verdict {
            lines.push(Line::from(format!("Dataset: {name}")));
            validation_lines(&mut inspection, result, light);
        } else if let Some(row) = self.row() {
            lines.push(outcome(row, light));
            for (key, label) in [
                ("path", "Dataset"),
                ("source", "Source"),
                ("time", "Recorded"),
                ("job", "Saved job"),
                ("stage", "Stage"),
                ("reason", "Reason"),
            ] {
                if !string(row, key).is_empty() {
                    lines.push(Line::from(vec![
                        Span::styled(format!("{label}: "), Style::default().fg(muted)),
                        Span::raw(string(row, key).to_owned()),
                    ]));
                }
            }
            inspection.push(Line::styled(
                "Dataset",
                Style::default().fg(muted).add_modifier(Modifier::BOLD),
            ));
            inspection.push(Line::from(string(row, "path").to_owned()));
            if let Some(receipt) = row["receipt"].as_object() {
                inspection.push(Line::from(""));
                inspection.push(Line::styled(
                    "Saved job",
                    Style::default().add_modifier(Modifier::BOLD),
                ));
                for (k, v) in receipt {
                    inspection.push(Line::from(format!("{k}: {}", display_value(v))));
                }
            }
            validation_lines(&mut inspection, &row["validation"], light);
        } else if !self.busy() {
            lines.push(Line::from("No completed conversions yet."));
        }
        if let Some(rect) = inspector {
            let pane = block(" Output inspector ", self.focus == Control::Inspector);
            let inner = pane.inner(rect);
            frame.render_widget(pane, rect);
            self.inspector_scroll.render(frame, inner, inspection);
            self.hits.push((rect, Control::Inspector));
        } else {
            lines.extend(inspection);
        }
        self.details_scroll.render(frame, body_rect, lines);
        self.hits.push((body_rect, Control::Details));

        let editing = self.editor.as_ref();
        let label = match editing {
            Some(e) if e.control == Control::Path && in_rex() => {
                if self.validate_in_pane {
                    "Validate by path · F2 Rex pane: on"
                } else {
                    "Validate by path · F2 Rex pane: off"
                }
            }
            Some(e) => e.control.label(),
            None => "Saved job ID · Enter to look up",
        };
        frame.render_widget(
            Paragraph::new(label).style(Style::default().fg(muted)),
            prompt,
        );
        let input = Rect::new(
            prompt.x,
            prompt.y.saturating_add(1),
            prompt.width,
            prompt.height.saturating_sub(1),
        );
        let fill = Style::default().bg(crate::surface_color(light));
        let value = editing.map(|e| e.value.as_str()).unwrap_or(&self.job);
        if let Some(editor) = editing {
            let prefix = &value[..editor.cursor];
            let offset = prefix
                .chars()
                .count()
                .saturating_sub(input.width.saturating_sub(1) as usize);
            let visible: String = value.chars().skip(offset).collect();
            frame.render_widget(Paragraph::new(visible).style(fill), input);
            if input.width > 0 && input.height > 0 {
                let x = prefix.chars().count().saturating_sub(offset) as u16;
                frame.set_cursor_position(Position::new(input.x + x, input.y));
            }
        } else {
            let style = if self.focus == Control::Lookup {
                fill.fg(accent).add_modifier(Modifier::UNDERLINED)
            } else {
                fill
            };
            frame.render_widget(
                Paragraph::new(if value.is_empty() {
                    "Enter a saved job ID…"
                } else {
                    value
                })
                .style(style),
                input,
            );
        }
        self.hits.push((prompt, Control::Lookup));
        for (rect, ctrl) in footer {
            let rect = Rect::new(
                buttons.x + rect.x,
                buttons.y.saturating_add(rect.y),
                rect.width,
                1,
            )
            .intersection(buttons);
            if !rect.is_empty() {
                self.button(frame, rect, ctrl, accent);
            }
        }
        frame.render_widget(
            Paragraph::new(self.status.as_str()).style(Style::default().fg(muted)),
            status,
        );
    }

    fn button(&mut self, frame: &mut Frame, area: Rect, control: Control, accent: Color) {
        let mut style = Style::default().fg(accent);
        if self.focus == control {
            style = style.add_modifier(Modifier::BOLD | Modifier::UNDERLINED);
        }
        frame.render_widget(
            Paragraph::new(format!("[ {} ]", control.label())).style(style),
            area,
        );
        self.hits.push((area, control));
    }
}

fn display_value(value: &Value) -> String {
    value
        .as_str()
        .map_or_else(|| value.to_string(), str::to_owned)
}

fn outcome(row: &Value, light: bool) -> Line<'static> {
    let (label, color) = match string(row, "outcome") {
        "succeeded" => (
            "✓ Succeeded",
            if light {
                Color::Rgb(0, 110, 60)
            } else {
                Color::LightGreen
            },
        ),
        "failed" => ("✗ Failed", if light { Color::Red } else { Color::LightRed }),
        "cancelled" => (
            "− Cancelled",
            if light {
                Color::Rgb(140, 90, 0)
            } else {
                Color::Yellow
            },
        ),
        other => (other, Color::Gray),
    };
    Line::styled(label.to_owned(), Style::default().fg(color))
}

fn verdict(data: &Value) -> String {
    if let Some(e) = data["error"].as_str() {
        return format!("Validation: {e}");
    }
    if data["valid"].as_bool() == Some(true) {
        "Validation: valid".into()
    } else {
        "Validation: INVALID".into()
    }
}

fn validation_lines(lines: &mut Vec<Line<'static>>, data: &Value, light: bool) {
    if !data.is_object() {
        return;
    }
    lines.push(Line::from(""));
    lines.push(Line::styled(
        verdict(data),
        Style::default().add_modifier(Modifier::BOLD),
    ));
    if let Some(reasons) = data["reasons"].as_array() {
        for reason in reasons {
            lines.push(Line::from(display_value(reason)));
        }
    }
    for (key, title) in [("checks", "Checks"), ("stats", "Statistics")] {
        if let Some(items) = data[key].as_object() {
            lines.push(Line::styled(
                title,
                Style::default().add_modifier(Modifier::BOLD),
            ));
            for (name, value) in items {
                let (text, color) = match value {
                    Value::Bool(true) => (
                        "pass".to_owned(),
                        if light {
                            Color::Green
                        } else {
                            Color::LightGreen
                        },
                    ),
                    Value::Bool(false) => (
                        "FAIL".to_owned(),
                        if light { Color::Red } else { Color::LightRed },
                    ),
                    Value::Null => ("n/a".to_owned(), Color::DarkGray),
                    _ => (display_value(value), Color::Reset),
                };
                lines.push(Line::from(vec![
                    Span::raw(format!("{name}: ")),
                    Span::styled(text, Style::default().fg(color)),
                ]));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn failed_validation_keeps_the_successful_dataset_browsable() {
        let mut screen = Completed::new();
        screen.rows = vec![
            json!({"id":"good","outcome":"succeeded","job":"owner-job","validation":{"valid":false}}),
            json!({"id":"bad","outcome":"failed","request":{"source":"bad.epub"}}),
        ];
        screen.select(0);
        assert!(screen.controls().contains(&Control::Validate));
        assert!(screen.controls().contains(&Control::Open));
        assert!(screen.controls().contains(&Control::Download));
        screen.move_selection(1);
        assert!(screen.controls().contains(&Control::Retry));
        assert!(!screen.controls().contains(&Control::Open));
        assert_eq!(screen.job, "");
    }
    #[test]
    fn arrows_follow_panels_wrap_footer_and_leave_scroll_at_the_edge() {
        use crossterm::event::KeyCode::*;
        use ratatui::{backend::TestBackend, Terminal};
        for width in [40, 80, 120] {
            let mut screen = Completed::new();
            screen.rows = vec![
                json!({"id":"one", "job":"j", "outcome":"succeeded"}),
                json!({"id":"two", "job":"j", "outcome":"succeeded", "reason":"a long reason ".repeat(80)}),
            ];
            screen.select(0);
            let mut terminal = Terminal::new(TestBackend::new(width, 20)).unwrap();
            let render = |s: &mut Completed, t: &mut Terminal<TestBackend>| {
                t.draw(|f| s.draw(f, f.area(), true)).unwrap();
            };
            render(&mut screen, &mut terminal);
            assert!(screen.at_top());
            screen.arrows(Down);
            render(&mut screen, &mut terminal);
            assert!(!screen.at_top());
            screen.arrows(Right);
            assert_eq!(screen.focus, Control::Validate);
            assert!(screen.at_top());
            screen.arrows(Down);
            assert_eq!(screen.focus, Control::Details);
            assert!(screen.details_scroll.limit > 0);
            screen.arrows(Down);
            assert_eq!(screen.details_scroll.offset, 1);
            if width >= 100 {
                screen.arrows(Right);
                assert_eq!(screen.focus, Control::Inspector);
                screen.arrows(Left);
                assert_eq!(screen.focus, Control::Details);
            }
            screen.scroll_current(i16::MAX);
            screen.arrows(Down);
            assert_eq!(screen.focus, Control::Lookup);
            screen.arrows(Down);
            assert_eq!(screen.focus, Control::Open);
            screen.arrows(Right);
            assert_eq!(screen.focus, Control::Path);
            screen.arrows(if width == 40 { Down } else { Right });
            assert_eq!(screen.focus, Control::Download);
            if width == 40 {
                screen.arrows(Up);
                assert!(screen.focus.footer());
            }
            screen.arrows(Up);
            assert_eq!(screen.focus, Control::Lookup);
            screen.arrows(Up);
            assert_eq!(screen.focus, Control::Details);
        }
    }
    #[test]
    fn edits_unicode_paths_at_character_boundaries() {
        let mut editor = Editor::new(Control::Path, " /café".into());
        editor.key(KeyCode::Left);
        editor.key(KeyCode::Delete);
        editor.key(KeyCode::Char('é'));
        assert_eq!(editor.value, " /café");
        editor.key(KeyCode::Backspace);
        assert_eq!(editor.value, " /caf");
    }
}
