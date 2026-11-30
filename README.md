# ScreenSight

![ScreenSight](docs/images/thumbnail.png)

**Let *any* coding agent see your screen — not just Claude Code.**

MCP server + CLI fallback + a standalone watch daemon. No API key required; runs on whatever subscription/session the agent already has.

ScreenSight generalizes screen-awareness beyond a single agent. It ships as:

- **MCP server** — works in Cursor, Windsurf, Cline, Claude Code, Codex CLI, and any MCP-capable agent
- **CLI** works for Aider, raw shell agents, or any environment that can run a command
- **Watch daemon**  a long-lived background process for interval capture with automatic stop

Inspired by [ScreenPipe](https://github.com/mediar-ai/screenpipe) — this is the agent-agnostic version.

📖 **Full documentation: [harshitboots.github.io/ScreenSight](https://harshitboots.github.io/ScreenSight/)**

## ⬇️ Download for Windows

### **[Download ScreenSight.exe](https://github.com/harshitboots/ScreenSight/releases/latest/download/ScreenSight.exe)**

1. Download and double-click **ScreenSight.exe**. It installs itself (no admin, no Python
   needed), adds a Desktop and Start-menu icon, and opens the chat window.
2. Click ⚙ and pick your AI: Claude Code, Anthropic, OpenAI, Gemini, OpenRouter, Ollama, or any
   OpenAI-compatible endpoint. Paste an API key if that provider needs one.
3. Flip **Screen sharing** on, pick your monitor and ask *"what do I click next?"*.
   Press **Ctrl+Alt+Space** anywhere to bring the window back.

> **"Windows protected your PC"?** The app isn't code-signed yet. Click **More info → Run anyway**.
> To update, download and run the new exe; to remove it, use **Settings → Apps → Installed apps → ScreenSight → Uninstall**.

**Developers (Python 3.10+, any OS):**

```bash
pip install "screensight[app] @ https://github.com/harshitboots/ScreenSight/archive/refs/heads/main.zip"
screensight app --install      # Desktop + Start-menu shortcuts (Windows)
```

## Install

### From source (recommended)

```bash
git clone https://github.com/harshitboots/ScreenSight.git screensight
cd screensight

# Linux / macOS
bash install.sh

# Windows
.\install.ps1
```

### With pip directly

```bash
pip install .
```

### With pipx

```bash
pipx install .
```

Requires **Python 3.10+**.

## Desktop app (chat window + tray icon)

Prefer clicking to typing commands? ScreenSight ships a small desktop app: a chat window
docked to the side of your screen, like Copilot, where you ask Claude about whatever you're
looking at ("what do I click next?", "why did this fail?").

```powershell
pip install "screensight[app]"
screensight app --install      # Desktop + Start-menu shortcuts (add --login to start with Windows)
screensight app                # or double-click the ScreenSight icon
```

- **Share switch:** flip it on and pick a monitor; every message you send can include a
  screenshot of that monitor (the window hides itself while capturing).
- **Tray icon:** green = sharing on, grey = off. Right-click to toggle or quit
  (quitting always turns sharing off).
- **Ctrl+Alt+Space** opens the window from anywhere; the 🎤 button dictates your message.
- **Pick your AI** (⚙ Settings): Claude Code (your subscription, no key), Anthropic API,
  OpenAI, Google Gemini, OpenRouter, Ollama (local and free), any OpenAI-compatible endpoint
  (LM Studio, Groq, …) or Codex CLI (beta). Choose any model per provider; **Load list**
  fetches the provider's live model list. Use a model that accepts images for screen sharing.
- **API keys** are encrypted with your Windows account (DPAPI) in `~/.screensight/keys.json`
  and never shown again in full. `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`
  and `OPENROUTER_API_KEY` are used if set.
- **Private by design:** screenshots go only to the provider you pick, only with messages you
  send. The conversation lives in memory; Claude Code runs with no tools and no transcript.

## MCP Configuration

Add this block to your agent's config file:

```json
{
  "mcpServers": {
    "screensight": {
      "command": "screensight-mcp"
    }
  }
}
```

| Agent | Config file location |
|-------|---------------------|
| Claude Code | `~/.claude.json` or project `.mcp.json` |
| Cursor | `~/.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline | VS Code settings under `cline.mcpServers` |
| Codex CLI | `~/.codex/config.json` |
| Aider / no MCP | No config needed — use the CLI directly |

### MCP Tools (8 total)

| Tool | Description |
|------|-------------|
| `screen_enable` | Turn ON the master switch |
| `screen_disable` | Turn OFF the master switch |
| `screen_status` | Check whether capture is enabled |
| `screen_capture` | Capture screen, returns image + window title |
| `screen_watch_start` | Start bounded watch daemon |
| `screen_watch_stop` | Stop watch daemon |
| `screen_watch_latest` | Get daemon status and frame count |
| `screen_list_displays` | List available monitors |

## CLI Usage

```bash
screensight on                          # Enable capture
screensight off                         # Disable capture (deletes frame)
screensight status                      # Check switch state
screensight capture                     # Capture primary display
screensight capture --display 1         # Capture specific display
screensight watch --interval 5          # Watch every 5s (default)
screensight watch --interval 3 --max-frames 20
screensight watch-stop                  # Stop watch daemon
screensight watch-status                # Check daemon status
screensight displays                    # List monitors
```

### Example output

```json
// screensight capture
{
  "path": "C:\\Users\\you\\.screensight\\frame.jpg",
  "sha256": "3d950ca5b88301d1f259bab41a35d6f0ffedd0694ead17c50e28aa4660d6dcf1",
  "active_window_title": "main.py - myproject - Visual Studio Code"
}
```

```json
// screensight watch-status
{
  "frames_analyzed": 3,
  "last_hash": "15dc34902d50de22a1146a9d8b9dd732f9e5c60d9dfbb41bc5b7f5a72e5bbb8b",
  "interval": 5,
  "max_frames": 10,
  "status": "running",
  "running": true
}
```

### Exit codes

| Code | Meaning |
|------|---------|
| `0` | Success |
| `3` | Master switch is off, or capture failed |

## Privacy

ScreenSight is designed with privacy as a first-class concern. Nothing is captured unless you explicitly enable it.

### 1. Off by default

The master switch (`~/.screensight/state.json`) gates every capture. The check happens inside `core.capture_once()` — not in a prompt or tool description — so no instruction injection can bypass it.

```bash
screensight status   # Check if it's on
screensight on       # Enable capture
screensight off      # Disable capture + delete frame
```

### 2. Sensitive-app blocklist

Before a frame is saved, the active window title is checked against a blocklist. Matches abort the capture — nothing is saved, nothing is sent.

**Default blocklist:**
- 1Password, Bitwarden, KeePass, LastPass
- Keychain Access
- Private browsing / Incognito windows
- Any window with "password" in the title

**Customize:** Edit `~/.screensight/redact_zones.json`:

```json
{
  "blocklist": ["1password", "bitwarden", "my-bank-app"],
  "zones": []
}
```

### 3. Zone redaction

Define fixed screen rectangles that always get blacked out before the frame is saved. Useful for permanent on-screen elements like clock widgets, note apps, or banking tools.

```json
{
  "zones": [
    {"x": 0, "y": 0, "w": 200, "h": 100, "label": "top-left corner"}
  ]
}
```

### 4. Frame hygiene

- One frame file: `~/.screensight/frame.jpg`
- Overwritten on every capture — never accumulates
- Deleted on `screensight off`
- Daemon status: `~/.screensight/daemon.json`
- Daemon PID: `~/.screensight/daemon.pid`

### 5. Watch mode self-limits

- Default max: 10 changed frames per watch session
- Auto-stops after `--max-frames` reached
- Turns off the master switch when it exits
- Prevents idle daemons from quietly burning tokens

### 6. Downscale to 1568px

Images are downscaled to 1568px long edge before leaving disk — the point past which more pixels don't help a vision model. Keeps token cost low for all consumers.

## Project structure

```
src/screensight/
  __init__.py          # Package init
  __main__.py          # CLI entry point (argparse)
  config.py            # Paths, constants, blocklist defaults
  state.py             # Master on/off switch
  core.py              # capture_once() — single entrypoint
  privacy.py           # Blocklist check, downscale + zone redaction
  diff.py              # SHA-256 hashing, change detection
  watch.py             # Daemon (start/stop/status + loop)
  mcp_server.py        # FastMCP server (8 tools)
  capture/
    base.py            # CaptureBackend ABC
    macos.py           # macOS (screencapture + osascript)
    linux.py           # Linux (grim / gnome-screenshot / import)
    windows.py         # Windows + WSL (PowerShell + System.Drawing)

tests/
  test_state.py        # On/off round trip
  test_privacy.py      # Blocklist matching, zone scaling
  test_diff.py         # Hash stability, change detection
  test_core.py         # capture_once() with mocked backend
  test_wsl.py          # WSL capture backend tests
```

## Comparison

| Feature | ScreenSight | ScreenPipe | Agent-specific tools |
|---------|:-----------:|:----------:|:--------------------:|
| Works with any MCP agent | ✅ | ❌ | ❌ |
| CLI fallback (no MCP needed) | ✅ | ❌ | Varies |
| Watch daemon with auto-stop | ✅ | ✅ | ❌ |
| Master switch (off by default) | ✅ | ❌ | Varies |
| Blocklist + zone redaction | ✅ | ❌ | ❌ |
| No API key required | ✅ | ✅ | Varies |
| Cross-platform | ✅ | ✅ | Varies |
| 1568px downscale for tokens | ✅ | ❌ | ❌ |
| Frame cleanup on off | ✅ | ❌ | ❌ |
| Open source | ✅ | ✅ | Varies |

## Development

```bash
# Create venv and install in editable mode
python -m venv .venv
source .venv/bin/activate        # Linux/macOS
.\.venv\Scripts\Activate.ps1     # Windows

pip install -e .
pip install pytest               # For running tests

# Run tests
pytest tests/ -v

# Run the MCP server for testing
screensight-mcp                  # Starts on stdio
fastmcp dev screensight.mcp_server:mcp   # Or via fastmcp dev
```

## Platform support

| Platform | Status | Backend |
|----------|--------|---------|
| Windows | ✅ Tested | PowerShell + System.Drawing |
| macOS | ⚠️ Untested | screencapture + osascript |
| Linux | ⚠️ Untested | grim / gnome-screenshot / import + xdotool |
| WSL2 | ✅ Tested | PowerShell (captures Windows host desktop) |

### WSL2 Support

ScreenSight supports capturing the Windows host screen from inside WSL2. This requires:

**Prerequisites:**
- WSL2 (not WSL1) with a recent Ubuntu/Debian distribution
- `powershell.exe` accessible from WSL PATH (usually automatic)
- `wslpath` utility (included in most WSL2 distributions)

**How it works:**
1. Detects WSL environment via `platform.uname().release` containing "microsoft"
2. Invokes `powershell.exe` to capture the Windows desktop using System.Drawing
3. Converts the Windows temp path to WSL path via `wslpath`
4. Copies the frame bytes across the filesystem boundary
5. Cleans up the Windows temp file

**Known limitations:**
- WSL1 is not supported (different path translation mechanism)
- Some display configurations may not list correctly
- PowerShell execution policy may block scripts (use `-ExecutionPolicy Bypass` if needed)

**Troubleshooting:**
```bash
# Verify WSL2 is running
wsl.exe --list --verbose

# Test PowerShell access from WSL
powershell.exe -NoProfile -Command "echo hello"

# Test wslpath
wslpath -u "C:\\Users"
```

## Contributing

Contributions are welcome — bug fixes, backend improvements, and especially
**test reports from macOS / Linux / WSL** (all currently ⚠️ untested).

- Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, the test workflow, and the six privacy invariants
- [PROJECT.md](PROJECT.md), [ARCHITECTURE.md](ARCHITECTURE.md), and [AGENTS.md](AGENTS.md) explain the design
- Report bugs or platform results via the [issue templates](.github/ISSUE_TEMPLATE)
- Security issues: see [SECURITY.md](SECURITY.md) (report privately, not in public issues)
- Need help? See [SUPPORT.md](SUPPORT.md)

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

MIT

