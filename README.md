# Codex Peek

A small macOS sidebar for local Codex sessions. See what's running, how long each subagent has worked, and how much context each session has left.

## Install

Open a local chat in Codex for Mac. Install Apple's Command Line Tools with `xcode-select --install` if needed. Then run in Terminal:

```sh
git clone https://github.com/LuozhuZhang/codex-peek.git
cd codex-peek
make install
```

This opens **Codex Peek** from `~/Applications` and installs the **Peek** plugin. Use the Mac window to keep the sidebar visible across chats. If the plugin is missing, restart Codex after your work finishes.

Hover over a subagent for a short progress update or result. Finished runs move to **History** or fold under their running session. To update, close Peek and run `git pull --ff-only && make install` in the same folder.

<img src="preview.png" width="340" alt="Example of running sessions and subagents">

Peek reads the local Codex index and usage events. Each Mac shows its own activity. The storage format is unofficial and can change with Codex updates.
