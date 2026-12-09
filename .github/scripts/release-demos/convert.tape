# Run by generate.sh from its private output directory.
Output corpora-convert.gif

Set Shell bash
Set FontFamily "Google Sans Code"
Set FontSize 18
Set Width 1200
Set Height 680
Set Padding 20
Set Framerate 24
Set TypingSpeed 55ms
Set Theme { "name": "corpora", "background": "#262626", "foreground": "#ffffff", "black": "#3a3a3a", "red": "#e95656", "green": "#5bc778", "yellow": "#e7b44a", "blue": "#5b97de", "magenta": "#ba7ed6", "cyan": "#5ebec9", "white": "#ffffff", "brightBlack": "#737373", "brightRed": "#ff7878", "brightGreen": "#7ee096", "brightYellow": "#ffd06e", "brightBlue": "#82b4ff", "brightMagenta": "#d4a0eb", "brightCyan": "#82d7e1", "brightWhite": "#ffffff", "cursor": "#d2a24c", "selection": "#3a3a3a" }

Hide
Type `export PS1="$ "` Enter
Type `export PATH="$CORPORA_DEMO_BIN:$PATH"` Enter
Type `corpora() { python -m corpora_cli.cli "$@"; }` Enter
Type `cd "$CORPORA_DEMO_DIR" && clear` Enter
Sleep 1s
Show

Type `corpora convert field-guide.epub -o field-guide-tf`
Sleep 700ms
Enter
Sleep 1s

Type `ls field-guide-tf`
Sleep 400ms
Enter
Wait+Screen@3m /manifest\.json/
Sleep 2s
