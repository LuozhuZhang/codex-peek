APP := build/Codex Peek.app
CONTENTS := $(APP)/Contents
DEST := $(HOME)/Applications/Codex Peek.app
CODEX := $(shell command -v codex || printf '%s' '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex')

.PHONY: app install test
app:
	mkdir -p "$(CONTENTS)/MacOS" "$(CONTENTS)/Resources/.agents/plugins" "$(CONTENTS)/Resources/plugins/peek"
	cp macos/Info.plist "$(CONTENTS)"
	cp .agents/plugins/marketplace.json "$(CONTENTS)/Resources/.agents/plugins"
	cp plugins/peek/*.py plugins/peek/*.json plugins/peek/panel.html "$(CONTENTS)/Resources/plugins/peek"
	MACOSX_DEPLOYMENT_TARGET=13.0 xcrun swiftc -O macos/Peek.swift -o "$(CONTENTS)/MacOS/Peek"
	codesign --force --sign - --timestamp=none "$(APP)"
	codesign --verify --strict "$(APP)"

install: app
	@test -x "$(CODEX)" || { echo "Install Codex first."; exit 1; }
	mkdir -p "$(HOME)/Applications"
	ditto "$(APP)" "$(DEST)"
	"$(CODEX)" plugin marketplace add "$(DEST)/Contents/Resources"
	"$(CODEX)" plugin add peek@codex-peek
	open "$(DEST)"

test:
	/usr/bin/python3 -B -m unittest discover -s tests
