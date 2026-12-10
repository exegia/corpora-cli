mod browser;
mod completed;
mod import;
#[cfg(target_os = "macos")]
mod preview;

use std::{env, io, time::Duration};

use crossterm::{
    event::{
        self, DisableBracketedPaste, DisableMouseCapture, EnableBracketedPaste, EnableMouseCapture,
        Event, KeyCode, KeyEvent, KeyEventKind, KeyModifiers, MouseEventKind,
    },
    execute,
};
use ratatui::{
    layout::{Constraint, Layout, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Paragraph},
    Frame,
};

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Tab {
    Import,
    Queue,
    Completed,
}

impl Tab {
    const ALL: [Self; 3] = [Self::Import, Self::Queue, Self::Completed];

    fn label(self) -> &'static str {
        match self {
            Self::Import => "[1] Import",
            Self::Queue => "[2] Queue",
            Self::Completed => "[3] Completed",
        }
    }
}

fn surface_color(light: bool) -> Color {
    if light {
        Color::Rgb(255, 255, 255)
    } else {
        Color::Rgb(10, 10, 10)
    }
}

fn border_color(light: bool) -> Color {
    if light {
        Color::Rgb(172, 170, 180)
    } else {
        Color::Rgb(91, 90, 103)
    }
}

pub enum Action {
    Browse(String),
    Retry(serde_json::Value),
}

struct App {
    picker: Option<completed::picker::CorpusPicker>,
    validate_hit: Rect,
    tab: Tab,
    import: import::Import,
    completed: completed::Completed,
    browser: Option<browser::Browser>,
    light: bool,
    help: bool,
    tabs_focused: bool,
    tab_hits: [Rect; 3],
    version: String,
    header: Rect,
    cwd: String,
}

impl App {
    fn new() -> Self {
        Self {
            picker: None,
            validate_hit: Rect::default(),
            tab: Tab::Import,
            import: import::Import::new(),
            completed: completed::Completed::new(),
            browser: None,
            light: false,
            help: false,
            tabs_focused: false,
            tab_hits: [Rect::default(); 3],
            version: env::var("CORPORA_TUI_VERSION").unwrap_or_else(|_| "dev".into()),
            header: Rect::default(),
            cwd: env::var("CORPORA_TUI_CWD").unwrap_or_default(),
        }
    }
    fn select(&mut self, tab: Tab) {
        self.browser = None;
        self.tabs_focused = false;
        self.tab = tab;
        if tab == Tab::Completed {
            self.completed.refresh();
        }
    }
    fn apply(&mut self, action: Action) {
        match action {
            Action::Browse(path) => self.browser = Some(browser::Browser::new(path)),
            Action::Retry(req) => {
                if let Some(tab) = self.import.retry_request(&req) {
                    self.select(tab);
                } else {
                    self.completed.retry_busy();
                }
            }
        }
    }
    fn busy(&self) -> bool {
        self.picker.as_ref().is_some_and(|p| p.busy())
            || self.import.busy()
            || self.completed.busy()
            || self.browser.as_ref().is_some_and(|b| b.busy())
    }
    fn tick(&mut self) -> bool {
        let picker_busy = self.picker.as_ref().is_some_and(|p| p.busy());
        if let Some(p) = &mut self.picker {
            p.tick();
        }
        let mut changed = picker_busy || self.import.busy() || self.completed.busy();
        let next = self.import.tick();
        for row in self.import.unsaved.drain(..) {
            self.completed.remember_unsaved(row);
        }
        if let Some(tab) = next.filter(|_| self.picker.is_none()) {
            self.select(tab)
        }
        if let Some(action) = self.completed.tick() {
            if self.tab == Tab::Completed && self.browser.is_none() {
                self.apply(action)
            }
        }
        if let Some(browser) = &mut self.browser {
            changed |= browser.tick();
        }
        changed
    }
    fn editing(&self) -> bool {
        if self.browser.is_some() {
            return false;
        }
        match self.tab {
            Tab::Completed => self.completed.editing(),
            Tab::Import => self.import.editing(),
            Tab::Queue => false,
        }
    }
    fn key(&mut self, key: KeyEvent) -> bool {
        if key.kind == KeyEventKind::Release {
            return true;
        }
        if key.modifiers.contains(KeyModifiers::CONTROL) && key.code == KeyCode::Char('c') {
            if self.import.is_running() {
                self.import.cancel();
                return true;
            }
            return false;
        }
        if key.code == KeyCode::F(4) {
            self.toggle_picker();
            return true;
        }
        if let Some(p) = &mut self.picker {
            if p.key(key) {
                self.picker = None;
            }
            return true;
        }
        if self.help {
            self.help = false;
            return true;
        }
        if !self.editing() {
            if self.tabs_focused {
                match key.code {
                    KeyCode::Left | KeyCode::Right => {
                        let step = if key.code == KeyCode::Left { 2 } else { 1 };
                        self.select(Tab::ALL[(self.tab as usize + step) % Tab::ALL.len()]);
                        self.tabs_focused = true;
                        return true;
                    }
                    KeyCode::Down | KeyCode::Enter | KeyCode::Tab | KeyCode::Esc => {
                        self.tabs_focused = false;
                        return true;
                    }
                    KeyCode::Up => return true,
                    _ => {}
                }
            } else if key.code == KeyCode::Up {
                let at_top = if let Some(browser) = &self.browser {
                    browser.at_top()
                } else if self.tab == Tab::Completed {
                    self.completed.at_top()
                } else {
                    self.import.at_top(self.tab == Tab::Queue)
                };
                if at_top {
                    self.tabs_focused = true;
                    return true;
                }
            }
            match key.code {
                KeyCode::Char('1') => {
                    self.select(Tab::Import);
                    return true;
                }
                KeyCode::Char('2') => {
                    self.select(Tab::Queue);
                    return true;
                }
                KeyCode::Char('3') => {
                    self.select(Tab::Completed);
                    return true;
                }
                KeyCode::Char('t') => {
                    self.light = !self.light;
                    return true;
                }
                KeyCode::Char('?') => {
                    self.help = true;
                    return true;
                }
                _ => {}
            }
        }
        if let Some(browser) = &mut self.browser {
            if browser.key(key) {
                self.browser = None;
            }
        } else if self.tab == Tab::Completed {
            if let Some(action) = self.completed.key(key) {
                self.apply(action);
            }
        } else if let Some(tab) = self.import.key(key, self.tab == Tab::Queue) {
            self.select(tab);
        }
        true
    }
    fn toggle_picker(&mut self) {
        if self.picker.take().is_none() {
            self.picker = Some(completed::picker::CorpusPicker::new());
        }
    }
    fn mouse(&mut self, mouse: event::MouseEvent) {
        if mouse.kind == MouseEventKind::Down(event::MouseButton::Left)
            && self.validate_hit.contains((mouse.column, mouse.row).into())
        {
            self.toggle_picker();
            return;
        }
        if let Some(p) = &mut self.picker {
            p.mouse(mouse);
            return;
        }

        if self.help {
            self.help = false;
            return;
        }
        if mouse.kind == MouseEventKind::Down(event::MouseButton::Left) {
            if let Some(index) = self
                .tab_hits
                .iter()
                .position(|r| r.contains((mouse.column, mouse.row).into()))
            {
                self.select(Tab::ALL[index]);
                self.tabs_focused = true;
                return;
            }
            self.tabs_focused = false;
            if self.header.contains((mouse.column, mouse.row).into())
                && mouse.column >= self.header.right().saturating_sub(12)
            {
                self.light = !self.light;
                return;
            }
        }
        if let Some(browser) = &mut self.browser {
            if browser.mouse(mouse) {
                self.browser = None;
            }
        } else if self.tab == Tab::Completed {
            if let Some(action) = self.completed.mouse(mouse) {
                self.apply(action);
            }
        } else if let Some(tab) = self.import.mouse(mouse, self.tab == Tab::Queue) {
            self.select(tab)
        }
    }
    fn draw(&mut self, f: &mut Frame) {
        let area = f.area();
        let (fg, accent) = if self.light {
            (Color::Rgb(28, 27, 27), Color::Rgb(67, 45, 215))
        } else {
            (Color::Rgb(229, 226, 225), Color::Rgb(160, 154, 255))
        };
        f.render_widget(
            Block::default().style(Style::default().fg(fg).bg(surface_color(self.light))),
            area,
        );
        let [header, tabs, body, footer] = Layout::vertical([
            Constraint::Length(4),
            Constraint::Length(3),
            Constraint::Min(1),
            Constraint::Length(1),
        ])
        .areas(area);
        self.header = header;
        let border = Style::default().fg(border_color(self.light));
        let brand = Line::from(vec![
            Span::styled(
                "Corpora",
                Style::default()
                    .fg(if self.light {
                        Color::Rgb(136, 82, 10)
                    } else {
                        Color::Rgb(235, 163, 51)
                    })
                    .add_modifier(Modifier::BOLD),
            ),
            Span::raw(if self.version == "dev" {
                "   dev".into()
            } else {
                format!("   v{}", self.version)
            }),
        ]);
        f.render_widget(
            Paragraph::new(vec![brand, Line::from(self.cwd.as_str())])
                .block(Block::bordered().border_style(border)),
            header,
        );
        let theme = if self.light { "[t] LIGHT" } else { "[t] DARK" };
        let toggle =
            Rect::new(header.right().saturating_sub(11), header.y + 1, 10, 1).intersection(header);
        f.render_widget(Paragraph::new(theme), toggle);
        let tab_border = if self.tabs_focused {
            Style::default().fg(accent)
        } else {
            border
        };
        let bar = Block::bordered().border_style(tab_border);
        let inner = bar.inner(tabs);
        f.render_widget(bar, tabs);
        let mut x = inner.x;
        for (index, tab) in Tab::ALL.into_iter().enumerate() {
            let label = tab.label();
            let width = (label.len() as u16 + 2).min(inner.right().saturating_sub(x));
            let hit = Rect::new(x, inner.y, width, inner.height);
            self.tab_hits[index] = hit;
            let style = if tab == self.tab {
                Style::default()
                    .fg(accent)
                    .add_modifier(Modifier::BOLD | Modifier::UNDERLINED)
            } else {
                Style::default().fg(fg)
            };
            f.render_widget(Paragraph::new(format!(" {label}")).style(style), hit);
            x += width;
        }
        if let Some(p) = &mut self.picker {
            p.draw(f, body, self.light);
        } else if self.help {
            f.render_widget(Paragraph::new("1 Import   2 Queue   3 Completed\nF4 Validate a corpus…    t Theme    Ctrl+C Quit\n\nUse the controls shown in each panel.\nPress any key to close.")
                .block(Block::bordered().border_style(border).title(" Keyboard ")), body);
        } else if let Some(browser) = &mut self.browser {
            browser.draw(f, body, self.light);
        } else if self.tab == Tab::Completed {
            self.completed.draw(f, body, self.light);
        } else {
            self.import
                .draw(f, body, self.tab == Tab::Queue, self.light);
        }
        let label = if self.picker.is_some() {
            "[F4] Back"
        } else {
            "[F4] Validate a corpus…"
        };
        let [help, button] = Layout::horizontal([
            Constraint::Min(0),
            Constraint::Length(label.chars().count() as u16),
        ])
        .areas(footer);
        self.validate_hit = button;
        f.render_widget(
            Paragraph::new(label).style(Style::default().fg(accent)),
            button,
        );
        f.render_widget(
            Paragraph::new(if self.tabs_focused {
                " ←/→ Switch tab   ↓ Enter section   [?] Help"
            } else {
                " ↑ Tabs at top   [1–3] Tabs   [?] Help   [Ctrl+C] Quit"
            }),
            help,
        );
    }
}

fn run() -> io::Result<()> {
    let mut terminal = ratatui::try_init()?;
    execute!(io::stdout(), EnableMouseCapture, EnableBracketedPaste)?;
    let mut app = App::new();
    let mut dirty = true;
    loop {
        if dirty {
            terminal.draw(|frame| app.draw(frame))?;
        }
        let busy = app.busy();
        if busy && !event::poll(Duration::from_millis(24))? {
            dirty = app.tick();
            continue;
        }
        let event = event::read()?;
        dirty = true;
        match event {
            Event::Key(key) if !app.key(key) => break,
            Event::Mouse(mouse) if mouse.kind != MouseEventKind::Moved => app.mouse(mouse),
            Event::Paste(text) if app.picker.is_some() => app.picker.as_mut().unwrap().paste(&text),
            Event::Paste(text) if app.editing() => {
                if app.tab == Tab::Completed {
                    app.completed.paste(&text)
                } else {
                    app.import.paste(&text)
                }
            }
            Event::Resize(_, _) | Event::Key(_) => {}
            _ => dirty = false,
        }
        if busy {
            dirty |= app.tick();
        }
    }
    Ok(())
}
fn main() -> io::Result<()> {
    #[cfg(target_os = "macos")]
    if std::env::args().nth(1).as_deref() == Some(browser::PREVIEW_ARG) {
        return preview::run(preview::BRIDGE, |_, _| {});
    }
    let result = run();
    let _ = execute!(io::stdout(), DisableBracketedPaste, DisableMouseCapture);
    ratatui::restore();
    result
}

#[cfg(test)]
mod shell_tests {
    use super::*;
    use ratatui::{backend::TestBackend, Terminal};

    #[test]
    fn import_editor_does_not_capture_queue_shortcuts() {
        let mut app = App::new();
        let key = |code| KeyEvent::new(code, KeyModifiers::NONE);
        app.key(key(KeyCode::Char('p')));
        assert!(app.editing());
        app.select(Tab::Queue);
        assert!(!app.editing());
        app.key(key(KeyCode::Up));
        assert!(app.tabs_focused);
        app.key(key(KeyCode::Char('3')));
        assert!(app.tab == Tab::Completed);
    }

    #[test]
    fn footer_and_f4_preserve_the_underlying_tab_and_selection() {
        let mut app = App::new();
        app.tab = Tab::Completed;
        app.completed.remember_unsaved(
            serde_json::json!({"id":"one","outcome":"succeeded","source":"selected.epub"}),
        );
        let mut terminal = Terminal::new(TestBackend::new(80, 24)).unwrap();
        terminal.draw(|f| app.draw(f)).unwrap();
        let hit = app.validate_hit;
        app.mouse(event::MouseEvent {
            kind: MouseEventKind::Down(event::MouseButton::Left),
            column: hit.x + 1,
            row: hit.y,
            modifiers: KeyModifiers::NONE,
        });
        assert!(app.picker.is_some());
        app.picker.as_mut().unwrap().paste("bundle.zip");
        app.key(KeyEvent::new(KeyCode::Esc, KeyModifiers::NONE));
        assert!(app.picker.is_none() && app.tab == Tab::Completed);
        let frame = terminal.draw(|f| app.draw(f)).unwrap();
        assert!(frame
            .buffer
            .content()
            .iter()
            .map(|c| c.symbol())
            .collect::<String>()
            .contains("selected.epub"));
        app.key(KeyEvent::new(KeyCode::F(4), KeyModifiers::NONE));
        assert!(app.picker.is_some());
    }

    #[test]
    fn numbered_tabs_follow_arrows_and_use_their_drawn_mouse_targets() {
        let mut app = App::new();
        let key = |code| KeyEvent::new(code, KeyModifiers::NONE);
        for (width, height) in [(80, 24), (128, 40)] {
            app.select(Tab::Import);
            app.light = true;
            app.version = "3.1.2-test".into();
            let mut terminal = Terminal::new(TestBackend::new(width, height)).unwrap();
            terminal.draw(|f| app.draw(f)).unwrap();
            let buffer = terminal.backend().buffer();
            let line = |y| {
                (0..width)
                    .map(|x| buffer[(x, y)].symbol())
                    .collect::<String>()
            };
            assert!(line(1).contains("Corpora   v3.1.2-test"));
            for tab in Tab::ALL {
                assert!(line(5).contains(tab.label()));
            }
            assert_eq!(buffer[(0, 0)].fg, border_color(true));
            assert_eq!(
                buffer[(width - 1, height - 1)].bg,
                Color::Rgb(255, 255, 255)
            );
            app.key(key(KeyCode::Up));
            assert!(app.tabs_focused);
            app.key(key(KeyCode::Right));
            assert!(app.tab == Tab::Queue && app.tabs_focused);
            app.key(key(KeyCode::Down));
            assert!(!app.tabs_focused);
            let hit = app.tab_hits[0];
            app.mouse(event::MouseEvent {
                kind: MouseEventKind::Down(event::MouseButton::Left),
                column: hit.right() - 1,
                row: hit.y,
                modifiers: KeyModifiers::NONE,
            });
            assert!(app.tab == Tab::Import && app.tabs_focused);
        }
    }
}
