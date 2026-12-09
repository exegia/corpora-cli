//! Import selection and conversion jobs. The Python CLI owns file-format discovery,
//! Core execution, EPUB sidecar messages, and durable conversion history.
use crate::Tab;
use crossterm::event::{KeyCode, KeyEvent, KeyModifiers, MouseButton, MouseEvent, MouseEventKind};
use ratatui::{
    layout::{Constraint, Layout, Rect},
    style::{Color, Modifier, Style},
    text::Line,
    widgets::{Block, Borders, List, ListItem, ListState, Paragraph, Wrap},
    Frame,
};
use serde_json::{json, Value};
use std::{
    collections::{HashSet, VecDeque},
    env,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        mpsc::{self, Receiver, Sender},
        Arc, Mutex,
    },
    thread,
    time::{SystemTime, UNIX_EPOCH},
};

#[derive(Clone, Debug)]
pub(crate) struct Entry {
    pub name: String,
    pub folder: bool,
}

#[derive(Clone, Debug)]
struct Request {
    source: PathBuf,
    output: PathBuf,
    repair: bool,
    save: bool,
    pane: bool,
    id: String,
    max_slots: Option<u64>,
}

impl Request {
    fn epub(&self) -> bool {
        self.source
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("epub"))
    }

    fn arguments(&self) -> Vec<String> {
        let mut args = vec![];
        if self.epub() {
            args.push("sidecar".into());
        } else if self.pane {
            args.extend(["rex", "run", "--where", "below", "--label", "convert"].map(String::from));
        }
        args.extend([
            "convert".into(),
            self.source.display().to_string(),
            "--output".into(),
            self.output.display().to_string(),
        ]);
        if self.epub() {
            if self.repair {
                args.push("--repair".into());
            }
            if let Some(slots) = self.max_slots {
                args.extend(["--max-slots".into(), slots.to_string()]);
            }
            if self.save {
                if self.id.is_empty() {
                    args.push("--save-job".into());
                } else {
                    args.extend(["--job-id".into(), self.id.clone()]);
                }
            }
        }
        args
    }
}

fn default_output(source: &Path) -> PathBuf {
    let stem = source.file_stem().unwrap_or_default().to_string_lossy();
    let name = if source
        .extension()
        .is_some_and(|s| s.eq_ignore_ascii_case("xml"))
        && stem.to_ascii_lowercase().ends_with(".tei")
    {
        &stem[..stem.len() - 4]
    } else {
        stem.as_ref()
    };
    source.with_file_name(format!("{name}-tf"))
}

enum Event {
    Listing(usize, PathBuf, Result<Vec<Entry>, String>),
    Activity(String),
    Phase(String),
    Finished(Request, Value, String),
    RetryRejected(String),
}

pub(crate) fn list_entries(directory: &Path, corpora: bool) -> Result<Vec<Entry>, String> {
    let mut cmd = Command::new("corpora");
    cmd.arg("tui-list-sources");
    if corpora {
        cmd.arg("--corpora");
    }
    let output = cmd
        .arg("--")
        .arg(directory)
        .output()
        .map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).trim().to_owned());
    }
    let doc: Value = serde_json::from_slice(&output.stdout).map_err(|e| e.to_string())?;
    doc["entries"]
        .as_array()
        .ok_or("Invalid source listing".to_owned())
        .map(|rows| {
            rows.iter()
                .filter_map(|r| {
                    Some(Entry {
                        name: r["name"].as_str()?.to_owned(),
                        folder: r["folder"].as_bool()?,
                    })
                })
                .collect()
        })
}

fn string(value: &Value, key: &str) -> String {
    value[key].as_str().unwrap_or_default().to_owned()
}

#[derive(Default)]
struct Cancellation {
    pid: Option<u32>,
    requested: bool,
}

impl Cancellation {
    fn interrupt(&mut self) {
        self.requested = true;
        if let Some(pid) = self.pid {
            // Let the CLI interrupt Core and clean its staging directory.
            let _ = Command::new("kill")
                .args(["-INT", &pid.to_string()])
                .output();
        }
    }
}

fn sidecar_error(event: &Value, diagnostic: &str, prior: &str) -> Option<String> {
    let err = event
        .get("error")
        .filter(|value| value.is_object())
        .or_else(|| (event["type"] == "error").then_some(event))?;
    if !prior.is_empty() && err["code"] != "cleanup_incomplete" {
        return None;
    }
    let mut reason = if err["code"] == "invalid_epub" && !diagnostic.is_empty() {
        diagnostic.to_owned()
    } else {
        format!("{}: {}", string(err, "code"), string(err, "message"))
    };
    if let Some(path) = err["staging_path"].as_str() {
        reason.push_str(&format!(" · staging directory {path}"));
    }
    Some(reason)
}

fn execute(
    req: &mut Request,
    tx: &Sender<Event>,
    stage: &mut String,
    cancellation: &Mutex<Cancellation>,
) -> Result<String, String> {
    let mut child = Command::new("corpora")
        .args(req.arguments())
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    {
        let mut state = cancellation.lock().unwrap();
        state.pid = Some(child.id());
        if state.requested {
            state.interrupt();
        }
    }
    let stderr = child.stderr.take().unwrap();
    let stderr_tx = tx.clone();
    let stderr_reader = thread::spawn(move || {
        let mut last = String::new();
        for line in BufReader::new(stderr).lines().map_while(Result::ok) {
            let _ = stderr_tx.send(Event::Activity(line.clone()));
            if !line.is_empty() {
                last = line;
            }
        }
        last
    });
    let mut outcome = String::new();
    let mut reason = String::new();
    let mut diagnostic = String::new();
    for line in BufReader::new(child.stdout.take().unwrap())
        .lines()
        .map_while(Result::ok)
    {
        if !req.epub() {
            let _ = tx.send(Event::Activity(line));
            continue;
        }
        let Ok(event) = serde_json::from_str::<Value>(&line) else {
            continue;
        };
        if req.save {
            if let Some(id) = event["job_id"].as_str() {
                req.id = id.into();
            }
        }
        let mut message = string(&event, "message");
        match event["type"].as_str() {
            Some("progress") => {
                *stage = string(&event, "phase");
                let _ = tx.send(Event::Phase(stage.clone()));
                message = stage.clone();
            }
            Some("finished") => outcome = string(&event, "outcome"),
            Some("diagnostic") if event["severity"] == "error" && diagnostic.is_empty() => {
                diagnostic = format!("{}: {}", string(&event, "code"), message);
                if let Some(member) = event["location"]["member"].as_str() {
                    diagnostic.push_str(&format!(" ({member})"));
                }
            }
            _ => {}
        }
        if let Some(error) = sidecar_error(&event, &diagnostic, &reason) {
            reason = error;
            message.clone_from(&reason);
        }
        if !message.is_empty() {
            let _ = tx.send(Event::Activity(message));
        }
    }
    let mut state = cancellation.lock().unwrap();
    let status = child.wait();
    state.pid = None;
    let requested = state.requested;
    drop(state);
    let status = status.map_err(|e| e.to_string())?;
    let last = stderr_reader.join().unwrap_or_default();
    if outcome == "cancelled"
        || (requested
            && reason.is_empty()
            && (status.code() == Some(130) || status.code().is_none()))
    {
        return Ok("cancelled".into());
    }
    if status.success() && (!req.epub() || outcome == "succeeded") {
        return Ok("succeeded".into());
    }
    Err([reason, diagnostic, last]
        .into_iter()
        .find(|s| !s.is_empty())
        .unwrap_or_else(|| format!("Conversion failed ({status})")))
}

fn run(
    mut req: Request,
    tx: Sender<Event>,
    cancellation: Arc<Mutex<Cancellation>>,
    retry_id: Option<String>,
) {
    if let Some(id) = retry_id {
        match super::completed::retry_settings(&id) {
            Ok(settings) => req.id = string(&settings, "id"),
            Err(error) => {
                let _ = tx.send(Event::RetryRejected(error));
                return;
            }
        }
    }
    let mut stage = "conversion".to_owned();
    let (outcome, reason) = match execute(&mut req, &tx, &mut stage, &cancellation) {
        Ok(s) if s == "cancelled" => (s, "Conversion cancelled".to_owned()),
        Ok(s) => (s, String::new()),
        Err(e) => ("failed".into(), e),
    };
    let id = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let row = json!({"id":format!("rust-{}-{id}",std::process::id()), "source":req.source, "path":req.output,
        "outcome":outcome,"stage":stage,"reason":reason,"job":req.id,
        "request":{"source":req.source,"output":req.output,"repair":req.repair,"save":req.save,"pane":req.pane,"id":req.id,"maxSlots":req.max_slots}});
    let record = Command::new("corpora")
        .args(["tui-history", "record"])
        .arg(row.to_string())
        .output();
    let warning = match record {
        Ok(result) if result.status.success() => String::new(),
        Ok(result) => format!(
            "Could not save history: {}",
            String::from_utf8_lossy(&result.stderr).trim()
        ),
        Err(e) => format!("Could not save history: {e}"),
    };
    let _ = tx.send(Event::Finished(req, row, warning));
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Field {
    Path,
    Filter,
    Output,
    Job,
}
#[derive(Clone, Copy, PartialEq, Eq)]
enum Target {
    Entry(usize),
    Prompt(Field),
    Browse,
    Parent,
    UseFolder,
    Options,
    Repair,
    Save,
    Pane,
    Convert,
    Retry,
    Log,
    Queue(usize),
}

pub struct Import {
    cwd: PathBuf,
    directory: PathBuf,
    rows: Vec<Entry>,
    index: usize,
    selected: Vec<PathBuf>,
    draft: String,
    filter: String,
    output: String,
    job: String,
    repair: bool,
    save: bool,
    pane: bool,
    options: bool,
    browsing: bool,
    editor: Option<Field>,
    cursor: usize,
    import_focus: Option<Target>,
    queue_focus: Option<Target>,
    listing: usize,
    cached: Option<(PathBuf, Vec<Entry>)>,
    completion_index: usize,
    tx: Sender<Event>,
    rx: Receiver<Event>,
    pending: VecDeque<Request>,
    current: Option<Request>,
    running: bool,
    outcome: String,
    phase: String,
    activity: VecDeque<String>,
    history_id: Option<String>,
    pub unsaved: Vec<Value>,
    show_log: bool,
    status: String,
    queue_index: usize,
    hits: Vec<(Rect, Target)>,
    loading: Option<PathBuf>,
    match_typed_path: bool,
    cancellation: Arc<Mutex<Cancellation>>,
}

impl Import {
    pub fn new() -> Self {
        let cwd = env::var_os("CORPORA_TUI_CWD")
            .map(PathBuf::from)
            .unwrap_or_else(|| env::current_dir().unwrap_or_default());
        let files: Vec<Value> = env::var("CORPORA_TUI_SOURCES")
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();
        let rows = files
            .into_iter()
            .filter_map(|r| {
                Some(Entry {
                    name: r["name"].as_str()?.into(),
                    folder: false,
                })
            })
            .collect();
        let (tx, rx) = mpsc::channel();
        Self {
            directory: cwd.clone(),
            cwd,
            rows,
            index: 0,
            selected: vec![],
            draft: String::new(),
            filter: String::new(),
            output: String::new(),
            job: String::new(),
            repair: false,
            save: false,
            pane: false,
            options: false,
            browsing: false,
            editor: None,
            cursor: 0,
            import_focus: None,
            queue_focus: None,
            listing: 0,
            cached: None,
            completion_index: 0,
            tx,
            rx,
            pending: VecDeque::new(),
            current: None,
            running: false,
            outcome: String::new(),
            phase: String::new(),
            activity: VecDeque::new(),
            history_id: None,
            unsaved: Vec::new(),
            show_log: true,
            status: String::new(),
            queue_index: 0,
            hits: vec![],
            loading: None,
            match_typed_path: false,
            cancellation: Arc::default(),
        }
    }

    pub fn editing(&self) -> bool {
        self.editor.is_some()
    }
    pub fn is_running(&self) -> bool {
        self.running
    }
    pub fn busy(&self) -> bool {
        self.running || self.loading.is_some()
    }
    pub fn cancel(&mut self) {
        if self.running {
            self.pending.clear();
            self.cancellation.lock().unwrap().interrupt();
            self.status = "Cancelling conversion…".into();
        }
    }
    pub fn paste(&mut self, text: &str) {
        let Some(field) = self.editor else { return };
        let cursor = self.cursor;
        let value = self.field_text(field);
        let offset = value
            .char_indices()
            .nth(cursor)
            .map_or(value.len(), |(i, _)| i);
        let pasted: String = text.chars().filter(|c| !c.is_control()).collect();
        value.insert_str(offset, &pasted);
        self.cursor += pasted.chars().count();
        if field == Field::Path {
            self.update_path();
        }
        if field == Field::Filter {
            self.index = 0;
        }
    }

    fn resolve(&self, text: &str) -> PathBuf {
        let text = text.trim();
        match (text.strip_prefix("~/"), env::var_os("HOME")) {
            (Some(rest), Some(home)) => PathBuf::from(home).join(rest),
            _ => self.cwd.join(text),
        }
    }
    fn filtered(&self) -> Vec<usize> {
        let needle = self.filter.to_lowercase();
        self.rows
            .iter()
            .enumerate()
            .filter_map(|(i, r)| r.name.to_lowercase().contains(&needle).then_some(i))
            .collect()
    }
    fn move_row(&mut self, delta: isize) {
        self.index = self
            .index
            .saturating_add_signed(delta)
            .min(self.filtered().len().saturating_sub(1));
    }
    fn toggle(&mut self, i: usize) {
        self.match_typed_path = false;
        let Some(entry) = self.rows.get(i) else {
            return;
        };
        let path = self.directory.join(&entry.name);
        if entry.folder {
            self.visit(path);
            return;
        }
        if let Some(pos) = self.selected.iter().position(|p| *p == path) {
            self.selected.remove(pos);
        } else {
            self.selected.push(path);
        }
        self.draft = self
            .selected
            .last()
            .map(|p| p.display().to_string())
            .unwrap_or_default();
        self.job.clear();
        self.status.clear();
    }

    fn request_listing(&mut self, dir: PathBuf) {
        if self.loading.as_ref() == Some(&dir) {
            return;
        }
        self.loading = Some(dir.clone());
        self.listing += 1;
        let id = self.listing;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let rows = list_entries(&dir, false);
            let _ = tx.send(Event::Listing(id, dir, rows));
        });
    }
    fn visit(&mut self, dir: PathBuf) {
        self.match_typed_path = false;
        self.import_focus = None;
        self.browsing = true;
        self.editor = None;
        self.filter.clear();
        self.index = 0;
        self.rows.clear();
        self.directory = dir.clone();
        self.status = "Loading folder…".into();
        self.request_listing(dir);
    }
    fn suggest(&self) -> Vec<&Entry> {
        let (dir, name) = self.path_parts();
        if let Some((cached, rows)) = &self.cached {
            if dir == *cached {
                return rows
                    .iter()
                    .filter(|r| r.name.to_lowercase().starts_with(&name.to_lowercase()))
                    .collect();
            }
        }
        vec![]
    }
    fn path_parts(&self) -> (PathBuf, String) {
        if let Some((dir, name)) = self.draft.rsplit_once('/') {
            let base = format!("{dir}/");
            (self.resolve(&base), name.into())
        } else {
            (self.cwd.clone(), self.draft.clone())
        }
    }
    fn update_path(&mut self) {
        self.match_typed_path = true;
        self.selected.clear();
        self.job.clear();
        self.completion_index = 0;
        let (dir, name) = self.path_parts();
        if let Some((cached, rows)) = &self.cached {
            if dir == *cached {
                if rows.iter().any(|r| !r.folder && r.name == name) {
                    self.selected.push(dir.join(name));
                }
                return;
            }
        }
        self.request_listing(dir);
    }
    fn field_text(&mut self, field: Field) -> &mut String {
        match field {
            Field::Path => &mut self.draft,
            Field::Filter => &mut self.filter,
            Field::Output => &mut self.output,
            Field::Job => &mut self.job,
        }
    }
    fn edit(&mut self, field: Field) {
        self.import_focus = Some(Target::Prompt(field));
        self.editor = Some(field);
        self.cursor = self.field_text(field).chars().count();
        if field == Field::Path {
            self.update_path();
        }
    }
    fn edit_key(&mut self, key: KeyEvent, field: Field) {
        if key.code == KeyCode::Esc {
            self.editor = None;
            return;
        }
        if field == Field::Path {
            let found = self.suggest();
            if !found.is_empty() {
                match key.code {
                    KeyCode::Up | KeyCode::Down => {
                        self.completion_index = if key.code == KeyCode::Down {
                            (self.completion_index + 1) % found.len()
                        } else {
                            (self.completion_index + found.len() - 1) % found.len()
                        };
                        return;
                    }
                    KeyCode::Tab => {
                        let r = found[self.completion_index.min(found.len() - 1)].clone();
                        let (dir, _) = self.path_parts();
                        let path = dir.join(r.name);
                        self.draft = path.display().to_string();
                        if r.folder {
                            self.draft.push('/');
                        }
                        self.cursor = self.draft.chars().count();
                        self.update_path();
                        if !r.folder {
                            self.editor = None;
                        }
                        return;
                    }
                    _ => {}
                }
            }
        }
        if key.code == KeyCode::Enter {
            if field == Field::Path
                && self.resolve(&self.draft).is_dir()
                && !self.draft.trim().is_empty()
            {
                self.visit(self.resolve(&self.draft));
            } else {
                self.editor = None;
            }
            return;
        }
        let mut cursor = self.cursor;
        let text = self.field_text(field);
        let offset = text
            .char_indices()
            .nth(cursor)
            .map_or(text.len(), |(i, _)| i);
        match key.code {
            KeyCode::Left => cursor = cursor.saturating_sub(1),
            KeyCode::Right => cursor = (cursor + 1).min(text.chars().count()),
            KeyCode::Home => cursor = 0,
            KeyCode::End => cursor = text.chars().count(),
            KeyCode::Char(c)
                if !key
                    .modifiers
                    .intersects(KeyModifiers::CONTROL | KeyModifiers::ALT) =>
            {
                text.insert(offset, c);
                cursor += 1;
            }
            KeyCode::Backspace if cursor > 0 => {
                let start = text[..offset].char_indices().next_back().unwrap().0;
                text.drain(start..offset);
                cursor -= 1;
            }
            KeyCode::Delete if offset < text.len() => {
                text.remove(offset);
            }
            _ => return,
        }
        self.cursor = cursor;
        if field == Field::Filter {
            self.index = 0;
        }
        if field == Field::Path {
            self.update_path();
        }
    }
    fn activate(&mut self, target: Target) -> Option<Tab> {
        match target {
            Target::Entry(i) => self.toggle(i),
            Target::Prompt(field) => self.edit(field),
            Target::Browse => self.visit(self.directory.clone()),
            Target::Parent => self.visit(
                self.directory
                    .parent()
                    .unwrap_or(&self.directory)
                    .to_owned(),
            ),
            Target::UseFolder => {
                self.match_typed_path = false;
                self.selected = vec![self.directory.clone()];
                self.draft = self.directory.display().to_string();
                self.job.clear();
                self.status.clear();
                self.browsing = false;
            }
            Target::Options => self.options = !self.options,
            Target::Repair => self.repair = !self.repair,
            Target::Save => self.save = !self.save,
            Target::Pane => self.pane = !self.pane,
            Target::Convert => return self.convert(),
            Target::Retry => return self.retry(),
            Target::Log => self.show_log = !self.show_log,
            Target::Queue(i) => self.queue_index = i,
        }
        None
    }
    fn convert(&mut self) -> Option<Tab> {
        if self.running || self.selected.is_empty() {
            return None;
        }
        let mut requests = VecDeque::new();
        let mut targets = HashSet::new();
        for source in &self.selected {
            let mut target = default_output(source);
            if !self.output.trim().is_empty() {
                let provided = self.resolve(&self.output);
                target = if self.selected.len() == 1 {
                    provided
                } else {
                    provided.join(target.file_name()?)
                };
            }
            if !targets.insert(target.clone()) {
                self.status =
                    "Selected sources share an output name. Convert them separately.".into();
                return None;
            }
            let epub = source
                .extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("epub"));
            requests.push_back(Request {
                source: source.clone(),
                output: target,
                repair: epub && self.repair,
                save: epub && self.save,
                pane: !epub && self.pane,
                id: if self.selected.len() == 1 && self.save && epub {
                    self.job.trim().into()
                } else {
                    String::new()
                },
                max_slots: None,
            });
        }
        self.pending = requests;
        self.start_next(None)
    }
    fn start_next(&mut self, retry_id: Option<String>) -> Option<Tab> {
        let req = self.pending.pop_front()?;
        self.current = Some(req.clone());
        self.running = true;
        self.activity.clear();
        self.outcome.clear();
        self.status.clear();
        self.phase = "Starting".into();
        self.queue_index = 0;
        self.queue_focus = None;
        let tx = self.tx.clone();
        self.cancellation = Arc::default();
        let cancellation = self.cancellation.clone();
        thread::spawn(move || run(req, tx, cancellation, retry_id));
        Some(Tab::Queue)
    }
    fn retry(&mut self) -> Option<Tab> {
        if self.running || self.outcome == "succeeded" {
            return None;
        }
        let req = self.current.clone()?;
        let retry_id = if req.save && !req.id.is_empty() {
            self.history_id.clone()
        } else {
            None
        };
        self.pending.push_front(req);
        self.start_next(retry_id)
    }
    pub fn retry_request(&mut self, attempt: &Value) -> Option<Tab> {
        if self.running {
            return None;
        }
        let row = &attempt["request"];
        let req = Request {
            source: self.resolve(row["source"].as_str()?),
            output: self.resolve(row["output"].as_str()?),
            repair: row["repair"] == true,
            save: row["save"] == true,
            pane: row["pane"] == true,
            id: string(row, "id"),
            max_slots: row["maxSlots"].as_u64(),
        };
        let retry_id = (req.save && !req.id.is_empty()).then(|| string(attempt, "id"));
        self.history_id = Some(string(attempt, "id"));
        self.pending.clear();
        self.pending.push_back(req);
        self.start_next(retry_id)
    }

    pub fn tick(&mut self) -> Option<Tab> {
        let mut tab = None;
        while let Ok(event) = self.rx.try_recv() {
            match event {
                Event::Listing(id, dir, result) if id == self.listing => {
                    self.loading = None;
                    match result {
                        Ok(rows) => {
                            if self.browsing
                                && self.editor != Some(Field::Path)
                                && self.directory == dir
                            {
                                self.rows = rows.clone();
                            }
                            self.cached = Some((dir, rows));
                            self.status.clear();
                            if self.match_typed_path {
                                self.update_path();
                            }
                        }
                        Err(e) => self.status = e,
                    }
                }
                Event::Listing(..) => {}
                Event::Activity(message) => {
                    if self.activity.len() >= 200 {
                        self.activity.pop_front();
                    }
                    self.activity.push_back(message);
                }
                Event::Phase(phase) => self.phase = phase,
                Event::RetryRejected(error) => {
                    self.running = false;
                    self.outcome = "failed".into();
                    self.status = error;
                }
                Event::Finished(req, mut row, warning) => {
                    self.current = Some(req);
                    self.running = false;
                    self.history_id = Some(string(&row, "id"));
                    self.outcome = string(&row, "outcome");
                    self.status = string(&row, "reason");
                    if !warning.is_empty() {
                        row["historyWarning"] = Value::String(warning.clone());
                        self.unsaved.push(row);
                        if !self.status.is_empty() {
                            self.status.push_str(" · ");
                        }
                        self.status.push_str(&warning);
                    }
                    if self.outcome == "succeeded" {
                        tab = if self.pending.is_empty() {
                            Some(Tab::Completed)
                        } else {
                            self.start_next(None)
                        };
                    }
                }
            }
        }
        tab
    }

    fn import_actions(&self) -> Vec<(String, Target)> {
        let home = self.directory.display();
        let mut actions = vec![(format!("[o] Browse files   {home}"), Target::Browse)];
        if self.browsing {
            actions.push(("[Backspace] Parent folder".into(), Target::Parent));
            actions.push(("[u] Use this folder".into(), Target::UseFolder));
        }
        actions.push((
            format!("[/] Filter files   {}", self.filter),
            Target::Prompt(Field::Filter),
        ));
        if !self.selected.is_empty() {
            actions.push((
                format!(
                    "[v] {} Conversion options",
                    if self.options { "▾" } else { "▸" }
                ),
                Target::Options,
            ));
            if self.options {
                actions.push((
                    format!(
                        "[d] Output folder   {}",
                        if self.output.is_empty() {
                            "(beside source)"
                        } else {
                            &self.output
                        }
                    ),
                    Target::Prompt(Field::Output),
                ));
                let has_epub = self.selected.iter().any(|p| {
                    p.extension()
                        .is_some_and(|ext| ext.eq_ignore_ascii_case("epub"))
                });
                if has_epub {
                    actions.push((
                        format!("[e] {} Repair EPUB", check(self.repair)),
                        Target::Repair,
                    ));
                    actions.push((
                        format!("[s] {} Save progress and ZIP to account", check(self.save)),
                        Target::Save,
                    ));
                    if self.save {
                        actions.push((
                            format!("[j] Job ID   {}", self.job),
                            Target::Prompt(Field::Job),
                        ));
                    }
                }
                if in_rex()
                    && self.selected.iter().any(|p| {
                        !p.extension()
                            .is_some_and(|ext| ext.eq_ignore_ascii_case("epub"))
                    })
                {
                    actions.push((
                        format!("[x] {} Run in Rex pane", check(self.pane)),
                        Target::Pane,
                    ));
                }
            }
        }
        actions
    }

    fn controls(&self, queue: bool) -> Vec<Target> {
        if queue {
            if self.current.is_none() || self.queue_index > 0 {
                return vec![];
            }
            let mut targets = vec![Target::Log];
            if !self.running && self.outcome != "succeeded" {
                targets.push(Target::Retry);
            }
            return targets;
        }
        let mut targets: Vec<_> = self
            .import_actions()
            .into_iter()
            .map(|(_, action)| action)
            .collect();
        targets.push(Target::Prompt(Field::Path));
        if !self.selected.is_empty() {
            targets.push(Target::Convert);
        }
        targets
    }

    pub fn at_top(&self, queue: bool) -> bool {
        if !queue && self.editor.is_some() {
            return false;
        }
        let focus = if queue {
            self.queue_focus
        } else {
            self.import_focus
        };
        match focus {
            None => {
                if queue {
                    self.queue_index == 0
                } else {
                    self.index == 0
                }
            }
            Some(target) => self.controls(queue).first() == Some(&target),
        }
    }

    fn navigate(&mut self, key: KeyCode, queue: bool) {
        let focus = if queue {
            self.queue_focus
        } else {
            self.import_focus
        };
        if focus.is_none()
            && matches!(
                key,
                KeyCode::Up | KeyCode::Down | KeyCode::PageUp | KeyCode::PageDown
            )
        {
            let delta = match key {
                KeyCode::Up => -1,
                KeyCode::PageUp => -8,
                KeyCode::PageDown => 8,
                _ => 1,
            };
            if queue {
                self.queue_index = self
                    .queue_index
                    .saturating_add_signed(delta)
                    .min(self.pending.len());
            } else {
                self.move_row(delta);
            }
            return;
        }
        let controls = self.controls(queue);
        let cursor = focus.and_then(|target| controls.iter().position(|c| *c == target));
        let next = match key {
            KeyCode::Left => None,
            KeyCode::Right => cursor.or(Some(0)),
            KeyCode::Tab => match cursor {
                None => Some(0),
                Some(i) => Some(i + 1),
            },
            KeyCode::BackTab => match cursor {
                None => controls.len().checked_sub(1),
                Some(i) => i.checked_sub(1),
            },
            KeyCode::Up | KeyCode::PageUp => cursor.map(|i| i.saturating_sub(1)),
            KeyCode::Down | KeyCode::PageDown => {
                cursor.map(|i| (i + 1).min(controls.len().saturating_sub(1)))
            }
            _ => cursor,
        }
        .and_then(|i| controls.get(i))
        .copied();
        if queue {
            self.queue_focus = next;
        } else {
            self.import_focus = next;
        }
    }
    pub fn key(&mut self, key: KeyEvent, queue: bool) -> Option<Tab> {
        if !queue {
            if let Some(field) = self.editor {
                self.edit_key(key, field);
                return None;
            }
        }
        if matches!(
            key.code,
            KeyCode::Up
                | KeyCode::Down
                | KeyCode::Left
                | KeyCode::Right
                | KeyCode::PageUp
                | KeyCode::PageDown
                | KeyCode::Tab
                | KeyCode::BackTab
        ) {
            self.navigate(key.code, queue);
            return None;
        }
        if matches!(key.code, KeyCode::Enter | KeyCode::Char(' ')) {
            let focus = if queue {
                self.queue_focus
            } else {
                self.import_focus
            };
            if let Some(target) = focus {
                if self.controls(queue).contains(&target) {
                    return self.activate(target);
                }
                return None;
            }
        }
        if queue {
            match key.code {
                KeyCode::Char('r') => return self.retry(),
                KeyCode::Char('l') => self.show_log = !self.show_log,
                _ => {}
            }
            return None;
        }
        match key.code {
            KeyCode::Char('c') => return self.convert(),
            KeyCode::Char('p') => self.edit(Field::Path),
            KeyCode::Char('/') => self.edit(Field::Filter),
            KeyCode::Char('o') => self.visit(self.directory.clone()),
            KeyCode::Backspace if self.browsing => {
                self.activate(Target::Parent);
            }
            KeyCode::Char('u') if self.browsing => {
                self.activate(Target::UseFolder);
            }
            KeyCode::Char('v') => self.options = !self.options,
            KeyCode::Char('d') => self.edit(Field::Output),
            KeyCode::Char('e') => self.repair = !self.repair,
            KeyCode::Char('s') => self.save = !self.save,
            KeyCode::Char('j') if self.save => self.edit(Field::Job),
            KeyCode::Char('x') if in_rex() => self.pane = !self.pane,
            KeyCode::Enter | KeyCode::Char(' ') => {
                if let Some(i) = self.filtered().get(self.index) {
                    self.toggle(*i);
                }
            }
            _ => {}
        }
        None
    }
    pub fn mouse(&mut self, event: MouseEvent, queue: bool) -> Option<Tab> {
        match event.kind {
            MouseEventKind::ScrollUp if queue => {
                self.queue_index = self.queue_index.saturating_sub(1)
            }
            MouseEventKind::ScrollDown if queue => {
                self.queue_index = (self.queue_index + 1).min(self.pending.len())
            }
            MouseEventKind::ScrollUp => self.move_row(-1),
            MouseEventKind::ScrollDown => self.move_row(1),
            MouseEventKind::Down(MouseButton::Left) => {
                if let Some((_, target)) = self
                    .hits
                    .iter()
                    .find(|(r, _)| r.contains((event.column, event.row).into()))
                {
                    let target = *target;
                    if let Target::Entry(i) = target {
                        self.index = self
                            .filtered()
                            .iter()
                            .position(|idx| *idx == i)
                            .unwrap_or(0);
                        self.import_focus = None;
                    } else if queue {
                        self.queue_focus = (!matches!(target, Target::Queue(_))).then_some(target);
                    } else {
                        self.import_focus = Some(target);
                    }
                    self.editor = None;
                    return self.activate(target);
                }
            }
            _ => {}
        }
        None
    }
    pub fn draw(&mut self, frame: &mut Frame, area: Rect, queue: bool, light: bool) {
        self.hits.clear();
        let palette = Palette::new(light);
        let panels =
            Layout::horizontal([Constraint::Percentage(29), Constraint::Fill(1)]).split(area);
        if queue {
            self.draw_queue(frame, panels[0], panels[1], palette);
            return;
        }
        let mut rows = Vec::new();
        let title = if self.browsing {
            "Browse files"
        } else {
            "In this folder"
        };
        let filtered = self.filtered();
        for &idx in &filtered {
            let entry = &self.rows[idx];
            let selected = self.selected.contains(&self.directory.join(&entry.name));
            let mark = if entry.folder {
                " ▸ "
            } else if selected {
                "[x] "
            } else {
                "[ ] "
            };
            rows.push(ListItem::new(format!(
                "{mark}{}{}",
                entry.name,
                if entry.folder { "/" } else { "" }
            )));
        }
        let outer = block(title, palette, self.import_focus.is_none());
        let list_area = outer.inner(panels[0]);
        let mut state =
            ListState::default().with_selected((!rows.is_empty()).then_some(self.index));
        frame.render_stateful_widget(
            List::new(rows)
                .block(outer)
                .style(palette.base)
                .highlight_style(palette.selected),
            panels[0],
            &mut state,
        );
        for (offset, idx) in filtered
            .iter()
            .skip(state.offset())
            .take(list_area.height.into())
            .enumerate()
        {
            self.hits
                .push((line_rect(list_area, offset as u16), Target::Entry(*idx)));
        }
        let body = block(
            "Source file or folder",
            palette,
            self.import_focus.is_some(),
        );
        let inner = body.inner(panels[1]);
        frame.render_widget(body, panels[1]);
        let sections = Layout::vertical([
            Constraint::Fill(1),
            Constraint::Length(3),
            Constraint::Length(3),
        ])
        .split(inner);
        let actions = self.import_actions();
        let height = usize::from(sections[0].height);
        let start = actions
            .iter()
            .position(|(_, target)| Some(*target) == self.import_focus)
            .map_or(0, |index| (index + 1).saturating_sub(height));
        for (idx, (label, action)) in actions
            .into_iter()
            .skip(start)
            .enumerate()
            .take(sections[0].height as usize)
        {
            let rect = line_rect(sections[0], idx as u16);
            frame.render_widget(
                Paragraph::new(label).style(if self.import_focus == Some(action) {
                    palette.selected
                } else {
                    palette.base
                }),
                rect,
            );
            self.hits.push((rect, action));
        }
        let field = self.editor.unwrap_or(Field::Path);
        let value = match field {
            Field::Path => &self.draft,
            Field::Filter => &self.filter,
            Field::Output => &self.output,
            Field::Job => &self.job,
        };
        let prompt_title = match field {
            Field::Path => "[p] Source path",
            Field::Filter => "Filename filter",
            Field::Output => "Output folder",
            Field::Job => "Job ID",
        };
        let prompt = block(
            prompt_title,
            palette,
            self.editor.is_some() || self.import_focus == Some(Target::Prompt(Field::Path)),
        );
        let input = prompt.inner(sections[1]);
        let placeholder = if value.is_empty() && field == Field::Path {
            "Type a file or folder path…"
        } else {
            value
        };
        let scroll = if self.editor.is_some() {
            self.cursor
                .saturating_sub(input.width.saturating_sub(1).into())
        } else {
            0
        };
        frame.render_widget(
            Paragraph::new(placeholder)
                .scroll((0, scroll as u16))
                .style(palette.prompt)
                .block(prompt),
            sections[1],
        );
        if self.editor.is_some() && !input.is_empty() {
            frame.set_cursor_position((input.x + (self.cursor - scroll) as u16, input.y));
        }
        self.hits.push((sections[1], Target::Prompt(field)));
        if self.editor == Some(Field::Path) {
            let suggestions = self.suggest();
            if let Some(entry) = suggestions.get(self.completion_index) {
                let preview = format!(
                    "Tab  {}{}   ↑↓ choose",
                    entry.name,
                    if entry.folder { "/" } else { "" }
                );
                if sections[0].height > 0 {
                    frame.render_widget(
                        Paragraph::new(preview).style(palette.selected),
                        line_rect(sections[0], sections[0].height - 1),
                    );
                }
            }
        }
        let info = if !self.status.is_empty() {
            self.status.clone()
        } else if self.selected.is_empty() {
            "Space selects a file   Enter opens a folder".into()
        } else {
            format!(
                "Save to {}",
                if self.output.is_empty() {
                    default_output(self.selected.last().unwrap())
                        .display()
                        .to_string()
                } else {
                    self.output.clone()
                }
            )
        };
        let mut footer = vec![Line::from(info)];
        if !self.selected.is_empty() {
            footer.push(Line::styled(
                format!("[c] Convert {} selected", self.selected.len()),
                if self.import_focus == Some(Target::Convert) {
                    palette.selected
                } else {
                    palette.accent
                },
            ));
        }
        frame.render_widget(Paragraph::new(footer).style(palette.base), sections[2]);
        if !self.selected.is_empty() && sections[2].height >= 2 {
            self.hits.push((line_rect(sections[2], 1), Target::Convert));
        }
    }

    fn draw_queue(&mut self, frame: &mut Frame, left: Rect, right: Rect, palette: Palette) {
        let queued = self
            .current
            .iter()
            .chain(self.pending.iter())
            .collect::<Vec<_>>();
        let title = block("Conversions", palette, self.queue_focus.is_none());
        let inner = title.inner(left);
        let labels: Vec<_> = queued
            .iter()
            .map(|q| {
                ListItem::new(
                    q.source
                        .file_name()
                        .unwrap_or_default()
                        .to_string_lossy()
                        .to_string(),
                )
            })
            .collect();
        let mut state =
            ListState::default().with_selected((!labels.is_empty()).then_some(self.queue_index));
        frame.render_stateful_widget(
            List::new(labels)
                .block(title)
                .highlight_style(palette.selected),
            left,
            &mut state,
        );
        for (offset, index) in (state.offset()..queued.len())
            .take(inner.height as usize)
            .enumerate()
        {
            self.hits
                .push((line_rect(inner, offset as u16), Target::Queue(index)));
        }
        let body = block("Conversion queue", palette, self.queue_focus.is_some());
        let inner = body.inner(right);
        frame.render_widget(body, right);
        let Some(req) = queued.get(self.queue_index) else {
            frame.render_widget(Paragraph::new("No conversions in this session."), inner);
            return;
        };
        let areas = Layout::vertical([
            Constraint::Length(4),
            Constraint::Fill(1),
            Constraint::Length(2),
        ])
        .split(inner);
        let phase = if self.queue_index > 0 {
            "Queued"
        } else if self.running {
            &self.phase
        } else {
            &self.outcome
        };
        let details = vec![
            Line::styled(phase, palette.accent),
            Line::from(req.source.display().to_string()),
            Line::from(format!("Output  {}", req.output.display())),
            Line::from(self.status.clone()),
        ];
        frame.render_widget(Paragraph::new(details).style(palette.base), areas[0]);
        if self.queue_index > 0 {
            return;
        }
        if self.show_log {
            let available = areas[1].height.saturating_sub(2) as usize;
            let lines: Vec<_> = self
                .activity
                .iter()
                .skip(self.activity.len().saturating_sub(available))
                .map(|l| Line::from(l.as_str()))
                .collect();
            frame.render_widget(
                Paragraph::new(lines)
                    .block(block("Activity", palette, false))
                    .wrap(Wrap { trim: false }),
                areas[1],
            );
        }
        if areas[2].height > 0 {
            let rect = line_rect(areas[2], 0);
            frame.render_widget(
                Paragraph::new(if self.show_log {
                    "[l] Hide activity"
                } else {
                    "[l] Show activity"
                })
                .style(if self.queue_focus == Some(Target::Log) {
                    palette.selected
                } else {
                    palette.base
                }),
                rect,
            );
            self.hits.push((rect, Target::Log));
        }
        if !self.running && self.outcome != "succeeded" && areas[2].height > 1 {
            let rect = line_rect(areas[2], 1);
            frame.render_widget(
                Paragraph::new("[r] Retry conversion").style(
                    if self.queue_focus == Some(Target::Retry) {
                        palette.selected
                    } else {
                        palette.accent
                    },
                ),
                rect,
            );
            self.hits.push((rect, Target::Retry));
        }
    }
}

fn in_rex() -> bool {
    env::var_os("REX_BLOCK").is_some() || env::var_os("REX_SESSION").is_some()
}
fn check(value: bool) -> &'static str {
    if value {
        "[x]"
    } else {
        "[ ]"
    }
}
fn line_rect(area: Rect, line: u16) -> Rect {
    Rect::new(area.x, area.y.saturating_add(line), area.width, 1)
}

#[derive(Clone, Copy)]
struct Palette {
    base: Style,
    accent: Style,
    selected: Style,
    prompt: Style,
    border: Style,
}
impl Palette {
    fn new(light: bool) -> Self {
        let fg = if light {
            Color::Rgb(28, 27, 27)
        } else {
            Color::Rgb(229, 226, 225)
        };
        let accent = if light {
            Color::Rgb(67, 45, 215)
        } else {
            Color::Rgb(150, 147, 255)
        };
        let selected = if light {
            (Color::Rgb(28, 27, 27), Color::Rgb(217, 208, 255))
        } else {
            (Color::White, Color::Rgb(67, 45, 215))
        };
        Self {
            base: Style::new().fg(fg),
            accent: Style::new().fg(accent).add_modifier(Modifier::BOLD),
            selected: Style::new().fg(selected.0).bg(selected.1),
            prompt: Style::new().fg(fg).bg(if light {
                crate::surface_color(light)
            } else {
                Color::Rgb(67, 70, 87)
            }),
            border: Style::new().fg(crate::border_color(light)),
        }
    }
}
fn block(title: &str, palette: Palette, active: bool) -> Block<'_> {
    Block::default()
        .borders(Borders::ALL)
        .title(title)
        .style(palette.base)
        .border_style(if active {
            palette.accent
        } else {
            palette.border
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn finished_envelope_keeps_cleanup_path_ahead_of_earlier_errors() {
        let event = json!({"type":"finished", "outcome":"failed", "error":{
            "code":"cleanup_incomplete","message":"Cleanup failed","staging_path":"/stage/book"}});
        assert_eq!(
            sidecar_error(&event, "invalid chapter", "conversion failed").as_deref(),
            Some("cleanup_incomplete: Cleanup failed · staging directory /stage/book")
        );
    }

    #[test]
    fn history_failure_keeps_the_completed_result_in_session() {
        let mut import = Import::new();
        let row = json!({"id":"first","outcome":"succeeded","path":"/output"});
        let req = Request {
            source: "book.epub".into(),
            output: "/output".into(),
            repair: false,
            save: false,
            pane: false,
            id: String::new(),
            max_slots: None,
        };
        import
            .tx
            .send(Event::Finished(req, row, "history is locked".into()))
            .unwrap();
        assert!(matches!(import.tick(), Some(Tab::Completed)));
        assert_eq!(import.unsaved[0]["historyWarning"], "history is locked");
        assert_eq!(import.unsaved[0]["path"], "/output");
    }

    #[test]
    fn batch_output_suffix_and_epub_sidecar_options() {
        let source = PathBuf::from("/work/BOOK.TEI.XML");
        assert_eq!(default_output(&source), PathBuf::from("/work/BOOK-tf"));
        let mut req = Request {
            source: "/work/book.epub".into(),
            output: "/out".into(),
            repair: true,
            save: true,
            pane: true,
            id: String::new(),
            max_slots: Some(123),
        };
        assert_eq!(
            req.arguments(),
            [
                "sidecar",
                "convert",
                "/work/book.epub",
                "--output",
                "/out",
                "--repair",
                "--max-slots",
                "123",
                "--save-job"
            ]
        );
        req.id = "reused".into();
        assert!(req
            .arguments()
            .ends_with(&["--job-id".into(), "reused".into()]));
        req.source = "/work/book.pdf".into();
        assert_eq!(
            req.arguments(),
            [
                "rex",
                "run",
                "--where",
                "below",
                "--label",
                "convert",
                "convert",
                "/work/book.pdf",
                "--output",
                "/out"
            ]
        );
    }
    #[test]
    fn typed_path_matches_only_verified_files_even_after_leaving_input() {
        let mut app = Import::new();
        app.cwd = PathBuf::from("/books");
        app.listing = 1;
        app.match_typed_path = true;
        app.draft = "book.epub".into();
        app.tx
            .send(Event::Listing(
                1,
                app.cwd.clone(),
                Ok(vec![
                    Entry {
                        name: "book.epub".into(),
                        folder: false,
                    },
                    Entry {
                        name: "subfolder".into(),
                        folder: true,
                    },
                ]),
            ))
            .unwrap();
        app.tick();
        assert_eq!(app.selected, vec![PathBuf::from("/books/book.epub")]);
        for draft in ["bo", "subfolder", "missing.epub", "book.epub.bak"] {
            app.draft = draft.into();
            app.update_path();
            assert!(app.selected.is_empty());
        }
    }

    #[test]
    fn colliding_batch_targets_are_rejected_before_spawning() {
        let mut app = Import::new();
        app.selected = vec!["/books/Early.epub".into(), "/books/Early.xml".into()];
        assert!(app.convert().is_none());
        assert!(!app.running);
        assert!(app.status.contains("share an output name"));
    }
    fn press(app: &mut Import, key: KeyCode, queue: bool) {
        app.key(KeyEvent::new(key, KeyModifiers::NONE), queue);
    }

    #[test]
    fn import_arrows_open_options_and_preserve_field_cursor() {
        let mut app = Import::new();
        app.selected = vec![PathBuf::from("/books/import.epub")];
        assert!(app.at_top(false));
        press(&mut app, KeyCode::Right, false);
        assert!(app.import_focus == Some(Target::Browse));
        assert!(app.at_top(false));
        press(&mut app, KeyCode::Down, false);
        assert!(!app.at_top(false));
        press(&mut app, KeyCode::Down, false);
        press(&mut app, KeyCode::Enter, false);
        assert!(app.options);
        press(&mut app, KeyCode::Down, false);
        press(&mut app, KeyCode::Enter, false);
        app.paste("book");
        press(&mut app, KeyCode::Left, false);
        press(&mut app, KeyCode::Char('s'), false);
        assert_eq!(app.output, "boosk");
        assert!(!app.at_top(false));
        press(&mut app, KeyCode::Esc, false);
        press(&mut app, KeyCode::Down, false);
        press(&mut app, KeyCode::Enter, false);
        assert!(app.repair);
        press(&mut app, KeyCode::Left, false);
        assert!(app.import_focus.is_none());
    }

    #[test]
    fn queue_actions_follow_directional_focus() {
        let mut app = Import::new();
        app.current = Some(Request {
            source: "book.epub".into(),
            output: "book-tf".into(),
            repair: false,
            save: false,
            pane: false,
            id: String::new(),
            max_slots: None,
        });
        app.outcome = "failed".to_owned();
        press(&mut app, KeyCode::Right, true);
        assert!(app.queue_focus == Some(Target::Log));
        assert!(app.at_top(true));
        press(&mut app, KeyCode::Enter, true);
        assert!(!app.show_log);
        press(&mut app, KeyCode::Down, true);
        assert!(app.queue_focus == Some(Target::Retry));
        assert!(!app.at_top(true));
        press(&mut app, KeyCode::Left, true);
        assert!(app.queue_focus.is_none());
    }
    #[test]
    fn focused_control_is_visible_and_light_path_input_is_white() {
        use ratatui::{backend::TestBackend, Terminal};
        let mut app = Import::new();
        app.selected = vec!["/books/book.epub".into()];
        let mut terminal = Terminal::new(TestBackend::new(80, 16)).unwrap();
        press(&mut app, KeyCode::Right, false);
        press(&mut app, KeyCode::Down, false);
        terminal
            .draw(|f| app.draw(f, f.area(), false, true))
            .unwrap();
        let (filter, _) = app
            .hits
            .iter()
            .find(|(_, target)| *target == Target::Prompt(Field::Filter))
            .unwrap();
        let (prompt, _) = app
            .hits
            .iter()
            .find(|(_, target)| *target == Target::Prompt(Field::Path))
            .unwrap();
        let buffer = terminal.backend().buffer();
        assert_eq!(buffer[(filter.x, filter.y)].bg, Color::Rgb(217, 208, 255));
        assert_eq!(
            buffer[(prompt.x + 1, prompt.y + 1)].bg,
            Color::Rgb(255, 255, 255)
        );
        assert_eq!(buffer[(0, 0)].fg, crate::border_color(true));
    }
}
