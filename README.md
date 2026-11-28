# lmp

lmp, a language model proxy, is a small LLM gateway on loopback. It speaks OpenAI's Responses and Chat Completions APIs, and answers them from a Claude or ChatGPT subscription instead of an API key.

It was split out of [lmg](https://github.com/chigkim/lmg). It keeps its settings and state in `~/.lmp`, where lmg used `~/.lmg`. To keep the key, logs and Claude memory, stop the gateway and move `config.toml`, `daemon/`, `logs/`, `memory/` and `prompts-PORT/` from `~/.lmg` to `~/.lmp`.

| Command | What it does |
| --- | --- |
| `lmp [run]` | Serve in this console until Ctrl-C. |
| `lmp start` | Serve in the background; returns once it is listening. |
| `lmp stop` | Stop the background gateway and everything it started. |
| `lmp restart` | Stop, then start. |
| `lmp status` | Exit 0 when running, 3 when not. |
| `lmp models` | The models each harness lists, as `/v1/models` would; the gateway need not be running. |
| `lmp-tray` | A tray icon that starts, stops and watches the gateway, and shows what each plan has left. |

## Install

Python 3.14. Install it editable, so edits to the checkout take effect at once:

```bash
uv tool install -e .
```

`lmp` and `lmp-tray` then run from any folder. A change to `pyproject.toml` needs `uv tool install -e --reinstall .`.

## Tray

`lmp-tray` puts an icon in the Windows notification area or the macOS menu bar. It takes the same `--host`, `--port` and `--config` as `lmp`, and reads the same `[proxy] host` and `port`. It reads them when it starts and on Start and Restart, not on its 3-second checks. Restart stops the gateway where it was and starts it at the address `config.toml` has now.

| Icon | Meaning |
| --- | --- |
| green | The gateway is running and its port answers. |
| red | Its process is alive but its port does not answer. |
| amber | A start, stop or restart is running. |
| grey | It is stopped. |

The menu shows the status, such as `Listening at http://127.0.0.1:8797/v1`, and has Start (on Windows also what a left click does; on macOS a click opens the menu), Stop, Restart, Open log and Open config.toml. Quitting the tray leaves the gateway as it is. What a command prints comes as a notification; the menu shows it only when the command failed, or when `config.toml` cannot be read. The tray checks every 3 seconds, so a gateway started or stopped from the command line shows up there too.

While the gateway runs, the menu also has Close N idle Claude sessions. Each session is one `claude` process. A busy session, mid-reply or waiting on tools its client is running such as an agent's turn, is left alone. That loses nothing but the warm conversation, so the client's next request starts a fresh session from its history. Restart closes every session, busy ones included. The Codex side has nothing to close, since each Codex request is one HTTP call and no process is kept. The count is asked of the gateway on every 3-second check, with the key from `GATEWAY_API_KEY` or `config.toml`.

The menu also lists every window of the Claude and Codex plans the gateway spends, one line each: percent left and when it resets, such as `Codex week, 96%, in 3d20h, at 12:46 PM on 02 Dec`. A plan that could not be read gets a line saying why. When the tray starts, and on Start and Restart, it asks each provider for its models, as `lmp models` does. A provider that lists none gets no plan lines and its plan is not read, so with Codex alone there are no Claude lines and no Close idle Claude sessions item, and with Claude alone no Codex lines. If neither lists any models, both plans are shown with why they could not be read. The tooltip shows the percent left of each window, cut at Windows' 127 characters. The plans are read when the tray starts, on Start and Restart (right after the models are asked), every 15 minutes after that (`--plans-every MINUTES`, at least 1), and when you click the first plan line, such as `Refreshed Plans 5m ago`. If a reading fails, the last one stays and the menu says the newest one failed. Codex costs nothing to read. Claude costs nothing while its usage endpoint answers, and falls back to a one-word Haiku call when it does not. The tray keeps no record of its readings.

On Windows, `lmp-tray` is a windowless program: start it from the Start menu's Run box or a shortcut, and put a shortcut in `shell:startup` to start it at login. On macOS, run `lmp-tray &` from a terminal, or add it to Login Items. The macOS side uses pystray's AppKit backend, with every change to the icon made on the main thread as AppKit requires; it has not been tested on a Mac yet.

On Windows the tray hands the foreground back to the window that had it when its menu closes, so a screen reader does not land on pystray's hidden window after Escape (the fix from the ftp tray). Programs the tray runs, such as `taskkill`, open no console window.

## The proxy

```bash
uv sync
uv run lmp start            # in the background, on http://127.0.0.1:8797/v1 unless config.toml says otherwise
uv run lmp status
uv run lmp restart          # after changing ~/.lmp/config.toml
uv run lmp stop
uv run lmp run              # or in this console, until Ctrl-C
```

Every command takes `--host ADDR`, `--port N` and `--config PATH` (default `~/.lmp/config.toml`). The address and port are `host` and `port` under `[proxy]` in `config.toml`, 127.0.0.1 and 8797 when it sets neither; `--host` and `--port` take priority. A host or port of the wrong kind, or a `config.toml` that cannot be read, is refused with exit 2 by every command except `models`. Installed as a tool, `lmp` runs without `uv run`.

What lmp keeps for you is in `~/.lmp`, whatever folder you run it from: `config.toml` (the key, address, port and log settings, written with the defaults on the first `lmp` run), `logs/` (conversation logs, relative to `config.toml`), `daemon/` (pid, lock and console log per port), plus `memory/` and `prompts-PORT/` for the Claude sessions.

The daemon is known by its port. Its pid and console output are in `~/.lmp/daemon/PORT.pid` and `PORT.log`, so `stop` and `status` work from any folder. `start` returns once the port accepts connections, or reports the exit and points at the log. `stop` kills the whole process tree, Claude children included. `status` exits 0 when running and 3 when not.

Point any OpenAI-compatible client at `http://127.0.0.1:8797/v1`, with `GATEWAY_API_KEY` as its API key. It serves `/v1/responses`, `/v1/chat/completions` and `/v1/models`.

`lmp models` prints the same list, one `provider/NAME` a line, without the gateway running (exit 1 if a harness could not answer, 3 if none did). `/v1/models` is asked of the harnesses, not written down: each alias `claude --model` offers and the model it resolves to, and the models Codex's backend lists for your login. A list is kept for 5 minutes; a harness that cannot answer leaves out its models, or keeps its last list. Any name `claude --model` or Codex accepts works whether it is listed or not.

Codex takes it as a provider in `~/.codex/config.toml`, with the key in an environment variable rather than the file:

```toml
[model_providers.lmp]
name = "lmp"
base_url = "http://127.0.0.1:8797/v1"
env_key = "LMP_KEY"
wire_api = "responses"
```

Then `codex exec -c model_provider=lmp -m anthropic/claude-haiku-4-5 "..."` runs Codex on Claude, its shell tool included, with `LMP_KEY` set to the gateway's key. Codex warns that it has no metadata for a model it does not know and carries on.

### API key

Every request needs `Authorization: Bearer KEY`, which is what an OpenAI client sends for its API key. The gateway reads `GATEWAY_API_KEY` from the environment first, then `api_key` under `[proxy]` in `~/.lmp/config.toml` (or `--config PATH`), never a file in the folder it runs in. With neither, the key is `lm-proxy`, which the generated config also sets. The key is compared in constant time and never logged.

```toml
[proxy]
api_key = "lm-proxy"
host = "127.0.0.1"   # 0.0.0.0 for every network interface
port = 8797
```

The key stops a web page in your browser from spending your plans: a browser cannot send an `Authorization` header to another site without a CORS preflight, which the gateway never answers. That holds for the default key too. To also keep out other processes on this machine, set a key of your own.

The gateway also answers two requests of its own, with the same key: `GET /lmp/sessions` gives `{"claude": {"open": N, "busy": N}}`, and `POST /lmp/sessions/close-idle` closes every idle Claude session and gives `{"closed": N}`.

### Models

A model is named `provider/model`, as in LiteLLM.

| Model | Goes to | Needs |
| --- | --- | --- |
| `anthropic/MODEL` | Claude, through the Claude Agent SDK | `claude` installed and logged in. `MODEL` is anything `claude --model` takes: `sonnet`, `opus`, `haiku`, `claude-opus-5-5`. |
| `openai/MODEL` | OpenAI, through the ChatGPT Codex backend | A Codex login in `~/.codex/auth.json` (or `$CODEX_HOME`). |

### Tools

The client runs its own tools. A tool call comes back to the client as a `function_call` (Responses) or `tool_calls` (Chat Completions), and the client sends the result back in its next request.

On the Claude side the Agent SDK only accepts tools as MCP tools, so the gateway registers the client's tools as an in-process MCP server whose handlers run nothing: a call ends the HTTP response, the handler waits, and the next request carrying that call's output hands it over. Claude Code's own tools, settings and skills are all turned off.

### Images

Both APIs accept images, as data URLs or remote URLs. The Claude side fetches a remote image and sends it as base64. It fetches only from the public internet: a URL must be `http` or `https`, a host that is or resolves to a loopback, private, link-local or other non-public address is refused, each redirect is checked again up to five, and an image over 20 MB is refused. A tool result whose image cannot be fetched is refused with the session still waiting on that call, so the client can send it again.

### Credentials

- The Codex token is read from `auth.json` on every request and never refreshed, written, logged or printed. When it expires, run any `codex` command and retry.
- Claude's login is never touched: the SDK's `claude` child uses its own. `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL` are dropped from the environment at startup, so the Claude side is the subscription or nothing.
- `claude` runs in `~/.lmp` and keeps its auto memory in `~/.lmp/memory`, set with `--settings {"autoMemoryDirectory": ...}`, so every proxy session shares one memory whatever project the client is in.
- The client's system prompt reaches `claude` as a file, `system-ID.md` in `~/.lmp/prompts-PORT`, under the folder `claude` runs in: one a session, so two at once never share one, deleted when the session ends, and swept when the gateway on that port next starts, since `stop` kills it before it can clean up. On the command line, a prompt over 32,767 characters, such as OpenCode's, could not start the child on Windows. Recognized Pi prompts use that file as an append to Claude Code's preset rather than as a full replacement; other prompts keep the original file mode.
- On Windows the SDK will not run npm's `claude.cmd` shim, so the gateway uses the `claude.exe` inside the npm package. `CLAUDE_CLI` overrides the path.

### Pi prompts

On the Claude route only, the gateway recognizes Pi's standard tagged system prompt by its complete generated preamble followed by the `<tools>`, `<rules>`, and Pi `<docs>` sections in order. It replaces the generated preamble, tool inventory, and documentation routing with Claude Code's preset. Rules remain because they can contain user or tool guidelines; project instructions, skills, working-directory context, custom sections, and text wrapped around the Pi prompt are preserved. Client tools still run through MCP, and Claude Code's native tools, settings, and skills stay disabled.

Unlike the Pi bridge, the gateway receives no structured prompt metadata, so this is a rendered-text adaptation, not an exact copy of the bridge's projection. Custom, older, or rewritten prompts that do not match the standard scaffold pass through unchanged, as do standalone summary prompts and every OpenAI request. Session matching continues to use the original client prompt. Anthropic's acceptance and billing remain determined by its service; adaptation is not a guarantee of subscription eligibility.

### Limits

- It binds to `127.0.0.1` unless `[proxy] host` or `--host` names another address, such as `0.0.0.0` for every interface. Off loopback it refuses to start with the default key, since that key is public; set `GATEWAY_API_KEY` or `[proxy] api_key`. The traffic is plain HTTP, so the key and every prompt cross the network unencrypted. `status` probes the address `config.toml` names, so give it the same `--host` that `start` got if you gave one. Anything that can reach the port and knows the key, or can read `config.toml`, can use it.
- Anthropic bills requests it identifies as a third-party app to Extra Usage instead of plan limits. An unadapted full agent harness prompt, such as Pi's, can be refused with `Third-party apps now draw from extra usage` unless Extra Usage is on; the recognized Pi scaffold is adapted as described above. The check reads the prompt's content, not the fact that it is another agent's: Pi's prompt is refused for the routing list in its `<docs>` block (extensions, themes, skills, ..., `pi packages`, MCP servers), where no one item fails alone and dropping `custom providers` or `pi packages` from that line alone lets it pass, while its opening line naming Pi passes by itself; Hermes Agent's own 15,000-character prompt, which names Nous Research, passed on Haiku 4.5 and Opus 5.5 in September 2026, as did Codex's. OpenCode's main prompt is refused like Pi's, while its short session-title prompt passes.
- A conversation with no live Claude session (after a restart, or a client that edited its history) is replayed to a fresh session as a transcript.
- Claude's thinking is not passed back. The Codex backend drops fields it does not accept, such as `temperature`.

### Request log

`~/.lmp/config.toml` (or `--config PATH`) sets it up. When the file is missing, the proxy writes it from `src/lmp/config.toml`, which logs nothing (`level = "off"`). To log, edit it, for example:

```toml
[log]
file = "logs/{session}.jsonl"  # relative to config.toml; leave out to log nothing
level = "debug"
source = "sent"         # received (default) or sent, after provider adaptation
```

`{session}` expands to `yy-mm-dd hh-mm-ss session-id`, for example `26-10-03 14-30-05 session-a1b2c3.jsonl`. Each conversation's system, request, and trace entries share one file; later turns append to it. A fixed filename such as `logs/log.jsonl` keeps the old combined log. Existing logs are not moved or split.

Send a stable `X-Session-ID` or `Session-ID` header, or `metadata.session_id`, for reliable conversation grouping. IDs are sanitized for filenames. Without an explicit ID, the gateway matches previously logged conversation-history prefixes and reuses live Claude sessions' generated IDs. Two independent conversations with identical histories cannot be distinguished reliably; ambiguous history matches start a separate file rather than merge them. Conversation lookup is process-local and bounded to 4,096 entries, so edited or truncated histories or evicted entries may start a new file. A gateway restart starts new timestamped files, even for explicit IDs. An explicit ID takes priority over inferred history and provider sessions.

Each level holds everything below it:

| Level | What each line holds |
| --- | --- |
| `off` | Nothing is written. |
| `error` | A refused or failed request: `api`, `model`, `stream`, `seconds`, `usage` and the `error`. |
| `info` | Every request, with the same fields. The default when `level` is left out. |
| `debug` | Also `input` and `output`, the reply: the Responses output items, or the Chat Completions assistant message with any tool calls. When the received conversation has only one non-system message, the system prompt and the available tools are written separately with `kind = "system"`, never inside the request entry. The entry is written when either is present; `tools` is left out when there are none. |
| `trace` | Also one line for every whole request body (`kind` `responses` or `chat` for received content, `sent` for provider-facing content) and every event the model sent (`kind` `event`). |

`source = "received"` preserves the client's last input message and original system prompt. `source = "sent"` logs the actual provider-facing input: Claude's fetched message blocks or resumed tool results, including transcript replay, or Codex's normalized last input. Claude system entries contain the exact custom prompt text, or an object naming the `claude_code` preset and its exact adapted `append` text. Received `tools` are the client's tool list as sent. Sent `tools` are what the provider got: for Claude, the MCP tools as `name` (with the `mcp__c__` prefix), `description`, and `input_schema`, with any dropped tool types left out; for Codex, the `tools` field of the posted body. The SDK's built-in preset text is not available to the gateway; this logs what the gateway supplies, not an internal model request reconstructed from the SDK. Requests refused before anything is sent have a null input and no system entry in sent mode.

A request's line has `kind` `request`. Image data URLs are cut to their type and size at every level. The key is never logged, but from `debug` up prompts and replies are, in full; `*.jsonl` is gitignored. Settings are read at startup, so a change needs a restart.

### Smoke test

With the gateway running:

```bash
uv run tools/smoke.py anthropic/haiku [image.jpg]
uv run tools/smoke.py openai/gpt-6-luna [image.jpg]
```

It checks a client-run tool round trip, a follow-up and streaming on both APIs, and an image if one is given.

## Tests

```bash
uv run python -m pytest -q
```

The tests start no harness and use no plan.
