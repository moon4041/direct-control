# AI Chat — personal website for a local AI

A self-hosted chat website for a local LLM running in [LM Studio](https://lmstudio.ai/). Open it on your PC, on your phone over WiFi, or from anywhere in the world through Tailscale. The AI can also control your computer: take screenshots, run PowerShell commands, create documents, and more.

Everything runs locally — no cloud, no API keys. The only network traffic is between your devices and this server; the server only talks to LM Studio on the same machine.

## Features

- 💬 **Streaming chat** with a local model (SSE, live tokens/sec counter, token usage under every answer)
- 🗂️ **Chat history sidebar** — like ChatGPT/Claude: create, switch, and delete conversations; the last chat opens automatically
- 🤖 **Model picker** — choose any chat model loaded in LM Studio from a dropdown right in the sidebar
- 🖥️ **Computer control** — the AI can run PowerShell commands, take screenshots, open/close apps, create Word/PowerPoint/Excel files and images, and read/write files
- ⏹ **Stop button** — kill a stuck generation or running commands from the UI
- 📊 **Stats** — messages, average speed, latency, token totals, most frequent queries, visitors
- ⚙️ **Settings panel** — interface language (English / Русский), the AI's reply language (English by default), temperature, max tokens, and a custom system prompt
- 🌍 **Geo info (optional, off by default)** — the site never sends your IP anywhere unless you enable it in `app/geo.py` (`ENABLED = True`)
- 👤 **Memory** — if you share personal details with the AI, it saves them and remembers you
- 📱 **Mobile-friendly** dark responsive UI; the chat survives tab sleep and connection drops (stream recovery)
- 🔑 **Accounts** — sign in with a name and password from any device; your chats and the AI's memory follow you, and local guest chats are merged into the account on first login
- 📤 Export chat to Markdown, copy answers with one click
- 🔒 Hardened middleware: security headers, request rate limiting, per-device chat isolation

## Screenshots

Desktop:

![Desktop chat](screenshots/desktop-chat.png)

Settings:

![Settings panel](screenshots/settings.png)

Mobile:

![Mobile chat](screenshots/mobile-chat.png)

## Requirements

- Windows (computer control uses PowerShell; other parts are cross-platform)
- [Python 3.10+](https://www.python.org/downloads/)
- [LM Studio](https://lmstudio.ai/) with the `lms` CLI available, and at least one chat model loaded

## Installation

```powershell
git clone https://github.com/moon4041/direct-control.git
cd direct-control
pip install -r requirements.txt
copy config.example.json config.json
```

Then start the server:

```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8010
```

Open <http://localhost:8010> — no login, no password. Anyone who can reach the port can chat.

The interface starts in English and the AI replies in English by default. Both can be changed in the settings panel (🎛️ in the header) — including switching the whole UI to Russian.

To make the server start automatically when Windows boots, put a shortcut to `scripts\start-server.vbs` into the Startup folder (press `Win+R`, type `shell:startup`, Enter). The script starts the server in a hidden window and writes logs to `server.log` / `server_err.log`. Note: LM Studio must be open for the AI to answer.

## Configuration (`config.json`)

All keys are optional; sensible defaults are used if `config.json` is missing.

| Key | Description | Default |
|---|---|---|
| `lms_base_url` | LM Studio OpenAI-compatible API URL | `http://127.0.0.1:1235/v1` |
| `model_name` | Force a specific model; empty = first loaded chat model | `""` |
| `system_prompt` | Base system prompt for the assistant | built-in |
| `lms_exe` | Path to the `lms` CLI if it's not in `PATH` | auto-detect |

## Access methods

The server listens on `0.0.0.0:8010`, so it is reachable from other devices in two ways.

### 1. Over WiFi / local network (LAN)

While your phone and PC are on the **same WiFi network**, open:

```
http://<computer-ip>:8010
```

Find your computer's IP with `ipconfig` (look for the IPv4 address, e.g. `192.168.0.2`):

```
http://192.168.0.2:8010
```

![Chat on phone over WiFi](screenshots/mobile-chat.png)

Notes:
- Windows Firewall may ask for permission on first run — allow it on private networks.
- This only works while you are at home / on that network.

### 2. Anywhere via Tailscale (works without WiFi)

[Tailscale](https://tailscale.com/) creates a private network between your devices, so you can reach the server from mobile data, a café, or another country — no port forwarding, no exposed IP.

1. Install Tailscale on your PC and phone, sign in with the same account.
2. Find your PC's Tailscale IP (100.x.y.z) — run `tailscale ip -4` or look in the Tailscale app.
3. Open `http://<tailscale-ip>:8010` on your phone, e.g.:

```
http://100.74.216.43:8010
```

This works even if your phone is **not** on the same WiFi — traffic goes over the internet through the encrypted Tailscale tunnel.

![Desktop chat](screenshots/desktop-chat.png)

## Settings

Click 🎛️ in the header to open the settings panel:

| Setting | What it does | Default |
|---|---|---|
| Interface language | UI language: English or Русский | English |
| AI response language | The language the AI answers in | English |
| Temperature | Creativity of the answers (0–2) | 0.7 |
| Max tokens | Cap on the answer length (0 = no cap) | 0 |
| Custom system prompt | Replaces the built-in assistant instructions | built-in |

Settings are stored in your browser (localStorage) and apply to every message you send. There is no server-side config required for any of them.

## Security notes

This version is designed for personal use on your own network / tailnet. It has no authentication — if you expose it to the open internet (e.g. port forwarding), put it behind a reverse proxy with auth, or use Tailscale instead. Built-in protections include security headers (CSP, no-sniff, frame denial), request rate limiting, and per-device chat history isolation.

## License

[MIT](LICENSE)