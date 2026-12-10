# Run by generate.sh from the README asset directory.
Output explore.gif

Set Shell bash
Set FontFamily "Google Sans Code"
Set FontSize 18
Set Width 1200
Set Height 300
Set Padding 20
Set Framerate 15
Set TypingSpeed 45ms
Set Theme { "name": "corpora", "background": "#262626", "foreground": "#ffffff", "black": "#3a3a3a", "red": "#e95656", "green": "#5bc778", "yellow": "#e7b44a", "blue": "#5b97de", "magenta": "#ba7ed6", "cyan": "#5ebec9", "white": "#ffffff", "brightBlack": "#737373", "brightRed": "#ff7878", "brightGreen": "#7ee096", "brightYellow": "#ffd06e", "brightBlue": "#82b4ff", "brightMagenta": "#d4a0eb", "brightCyan": "#82d7e1", "brightWhite": "#ffffff", "cursor": "#d2a24c", "selection": "#3a3a3a" }

Hide
Type `export PS1="$ "` Enter
Type `export PATH="$CORPORA_DEMO_BIN:$PATH"` Enter
Type `cd "$CORPORA_DEMO_DIR" && clear` Enter
Sleep 1s
Show

# The worker logs every feature it loads on standard error; keep the result.
Type `corpora explore field-guide-tf -o inventory 2>/dev/null`
Sleep 600ms
Enter
Wait+Screen@3m /\ninventory/
Sleep 1200ms

Type `corpora graph field-guide-tf -o graph 2>/dev/null`
Sleep 600ms
Enter
Wait+Screen@3m /\ngraph/
Sleep 1200ms

Type `ls graph/*.html graph/*.json`
Sleep 400ms
Enter
Sleep 4s
