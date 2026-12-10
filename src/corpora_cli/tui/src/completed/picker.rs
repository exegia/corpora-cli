//! Ad hoc validation owns its input and verdict independently of the underlying workspace.
use super::*;
use crate::browser::Browser;

pub(crate) struct CorpusPicker {
    directory: PathBuf,
    entries: Vec<crate::import::Entry>,
    selection: ListState,
    path: Editor,
    input_focus: bool,
    status: String,
    result: Option<Value>,
    validation: Option<Receiver<Result<Value, String>>>,
    in_pane: bool,
    browser: Option<Browser>,
    list_area: Rect,
    input_area: Rect,
    action_area: Rect,
    result_scroll: PaneScroll,
}

impl CorpusPicker {
    pub fn new() -> Self {
        let mut picker = Self {
            directory: resolve(".").canonicalize().unwrap_or_else(|_| resolve(".")),
            entries: vec![],
            selection: ListState::default(),
            path: Editor::new(Control::Path, String::new()),
            input_focus: true,
            status: String::new(),
            result: None,
            validation: None,
            in_pane: false,
            browser: None,
            list_area: Rect::default(),
            input_area: Rect::default(),
            action_area: Rect::default(),
            result_scroll: PaneScroll::default(),
        };
        picker.visit(picker.directory.clone());
        picker
    }

    fn visit(&mut self, directory: PathBuf) {
        match crate::import::list_entries(&directory, true) {
            Ok(entries) => {
                self.directory = directory;
                self.entries = entries;
                self.selection.select(Some(0));
                self.status.clear();
            }
            Err(error) => self.status = error,
        }
    }

    fn submit(&mut self) {
        if self.path.value.trim().is_empty() || self.busy() {
            return;
        }
        let path = resolve(&self.path.value).to_string_lossy().into_owned();
        let install = self.result.as_ref().is_some_and(needs_validator);
        let pane = self.in_pane;
        let (tx, rx) = mpsc::channel();
        self.validation = Some(rx);
        self.status = if install {
            "Installing validator…"
        } else {
            "Validating dataset…"
        }
        .into();
        thread::spawn(move || {
            let data = (|| {
                if install {
                    install_validator()?;
                }
                if pane {
                    if run(&["tui-validator"])?["available"] == false {
                        return Ok(
                            json!({"code":"core_unavailable","error":"The validation tool is not installed."}),
                        );
                    }
                    run(&[
                        "rex", "run", "--where", "below", "--label", "validate", "validate", &path,
                    ])
                    .and_then(|r| {
                        r["exit_code"]
                            .as_i64()
                            .map(|code| json!({"valid":code == 0}))
                            .ok_or_else(|| "Rex returned no validation exit status".to_owned())
                    })
                } else {
                    validate(&path)
                }
            })();
            let _ = tx.send(data);
        });
        self.result_scroll.offset = 0;
    }

    fn choose(&mut self, index: usize) {
        self.selection.select(Some(index));
        match index {
            0 => {
                if let Some(parent) = self.directory.parent() {
                    self.visit(parent.to_owned());
                }
            }
            1 => self.pick(self.directory.clone()),
            n => {
                if let Some(entry) = self.entries.get(n - 2) {
                    let path = self.directory.join(&entry.name);
                    if entry.folder {
                        self.visit(path);
                    } else {
                        self.pick(path);
                    }
                }
            }
        }
    }

    fn pick(&mut self, path: PathBuf) {
        self.path = Editor::new(Control::Path, path.to_string_lossy().into_owned());
        self.submit();
    }

    pub fn paste(&mut self, text: &str) {
        if self.busy() || self.browser.is_some() {
            return;
        }
        self.input_focus = true;
        self.result = None;
        for c in text.chars().filter(|c| !c.is_control()) {
            self.path.key(KeyCode::Char(c));
        }
    }

    pub fn busy(&self) -> bool {
        self.validation.is_some() || self.browser.as_ref().is_some_and(|b| b.busy())
    }

    pub fn tick(&mut self) {
        if let Some(rx) = &self.validation {
            let response = match rx.try_recv() {
                Ok(response) => Some(response),
                Err(TryRecvError::Disconnected) => Some(Err("Validator stopped".into())),
                Err(TryRecvError::Empty) => None,
            };
            if let Some(response) = response {
                self.validation = None;
                match response {
                    Ok(data) => {
                        self.result = Some(data);
                        self.status.clear();
                    }
                    Err(error) => self.status = error,
                }
            }
        }
        if let Some(b) = &mut self.browser {
            b.tick();
        }
    }

    fn browse(&mut self) {
        if self.result.is_some() {
            self.browser = Some(Browser::new(
                resolve(&self.path.value).to_string_lossy().into_owned(),
            ));
        }
    }

    pub fn key(&mut self, key: KeyEvent) -> bool {
        if let Some(b) = &mut self.browser {
            if b.key(key) {
                self.browser = None;
            }
            return false;
        }
        if key.code == KeyCode::Esc {
            return true;
        }
        if self.busy() {
            return false;
        }
        if self.result.is_some() {
            match key.code {
                KeyCode::Enter | KeyCode::Char('i' | 'I')
                    if self.result.as_ref().is_some_and(needs_validator) =>
                {
                    self.submit()
                }
                KeyCode::Char('o') if !self.result.as_ref().is_some_and(needs_validator) => {
                    self.browse()
                }
                KeyCode::Up => {
                    self.result_scroll.step(-1);
                }
                KeyCode::Down => {
                    self.result_scroll.step(1);
                }
                KeyCode::Tab | KeyCode::Enter => {
                    self.result = None;
                    self.input_focus = true;
                }
                _ => {}
            }
        } else {
            match key.code {
                KeyCode::F(2) if in_rex() => self.in_pane = !self.in_pane,
                KeyCode::Tab | KeyCode::BackTab => self.input_focus = !self.input_focus,
                KeyCode::Enter if self.input_focus => self.submit(),
                KeyCode::Enter => self.choose(self.selection.selected().unwrap_or(0)),
                KeyCode::Up | KeyCode::Down => {
                    let i = self.selection.selected().unwrap_or(0);
                    let next = if self.input_focus {
                        i
                    } else if key.code == KeyCode::Up {
                        i.saturating_sub(1)
                    } else {
                        (i + 1).min(self.entries.len() + 1)
                    };
                    self.input_focus = false;
                    self.selection.select(Some(next));
                }
                code if self.input_focus => self.path.key(code),
                _ => {}
            }
        }
        false
    }

    pub fn mouse(&mut self, mouse: MouseEvent) {
        if let Some(b) = &mut self.browser {
            if b.mouse(mouse) {
                self.browser = None;
            }
            return;
        }
        if self.busy() || mouse.kind != MouseEventKind::Down(MouseButton::Left) {
            return;
        }
        let point = Position::new(mouse.column, mouse.row);
        if self.input_area.contains(point) {
            self.result = None;
            self.input_focus = true;
        } else if self.action_area.contains(point) {
            if self.result.is_some() && !self.result.as_ref().is_some_and(needs_validator) {
                self.browse();
            } else {
                self.submit();
            }
        } else if self.result.is_none() && self.list_area.contains(point) {
            let i = self.selection.offset() + usize::from(mouse.row - self.list_area.y);
            if i < self.entries.len() + 2 {
                self.input_focus = false;
                self.choose(i);
            }
        }
    }

    pub fn draw(&mut self, frame: &mut Frame, area: Rect, light: bool) {
        if let Some(b) = &mut self.browser {
            b.draw(frame, area, light);
            return;
        }
        let block = Block::bordered().title(" Validate a corpus… ");
        let inner = block.inner(area);
        frame.render_widget(block, area);
        let [input, location, list, status, action] = Layout::vertical([
            Constraint::Length(1),
            Constraint::Length(1),
            Constraint::Min(1),
            Constraint::Length(1),
            Constraint::Length(1),
        ])
        .areas(inner);
        self.input_area = input;
        self.list_area = list;
        self.action_area = action;
        let width = usize::from(input.width.saturating_sub(7));
        let cursor = self.path.value[..self.path.cursor].chars().count();
        let start = cursor.saturating_sub(width.saturating_sub(1));
        let text: String = self.path.value.chars().skip(start).collect();
        frame.render_widget(Paragraph::new(format!("Path: {text}")), input);
        if self.input_focus && self.result.is_none() && width > 0 {
            frame.set_cursor_position((input.x + 6 + (cursor - start) as u16, input.y));
        }
        if let Some(data) = &self.result {
            frame.render_widget(Paragraph::new("Validation result"), location);
            let mut lines = vec![];
            validation_lines(&mut lines, data, light);
            self.result_scroll.render(frame, list, lines);
            if needs_validator(data) {
                if self.busy() {
                    self.action_area = Rect::default();
                } else {
                    self.action_area = install_prompt(frame, action, light);
                }
            } else {
                frame.render_widget(Paragraph::new("[o] Open dataset   Enter Edit path"), action);
            }
        } else {
            frame.render_widget(
                Paragraph::new(self.directory.display().to_string()),
                location,
            );
            let rows =
                [
                    ListItem::new("↑ Parent folder"),
                    ListItem::new("Use this folder"),
                ]
                .into_iter()
                .chain(self.entries.iter().map(|e| {
                    ListItem::new(format!("{}{}", e.name, if e.folder { "/" } else { "" }))
                }));
            frame.render_stateful_widget(
                List::new(rows)
                    .highlight_symbol("› ")
                    .highlight_style(if self.input_focus {
                        Style::default()
                    } else {
                        Style::default().add_modifier(Modifier::REVERSED)
                    }),
                list,
                &mut self.selection,
            );
            let rex = if !in_rex() {
                ""
            } else if self.in_pane {
                "   F2 Rex: on"
            } else {
                "   F2 Rex: off"
            };
            frame.render_widget(
                Paragraph::new(format!("[ Validate path ]   Tab Path / Files{rex}")),
                action,
            );
        }
        frame.render_widget(Paragraph::new(self.status.as_str()), status);
    }
}
