# lmp

lmp, a language model proxy, is a small LLM gateway that communicates via OpenAI's Responses and Chat Completions APIs.

## Install

At least one of Claude Code or Codex must be installed and logged in before lmp can use it.

```bash
npm i -g @anthropic-ai/claude-code
npm i -g @openai/codex
```

Then log in to your account.

```bash
claude auth login
codex login
```

Keep the login in `~/.codex/auth.json` by setting `cli_auth_credentials_store = "file"` in `~/.codex/config.toml`.

Then install lmp.

```bash
uv tool install git+https://github.com/chigkim/lmp
```

| Command | What it does |
| --- | --- |
| `lmp [run]` | Serve in this console until Ctrl-C. |
| `lmp start` | Serve in the background; returns once it is listening. |
| `lmp stop` | Stop the background gateway and everything it started. |
| `lmp restart` | Stop, then start. |
| `lmp status` | Exit 0 when running, 3 when not. |
| `lmp models` | The models each harness lists, as `/v1/models` would; the gateway need not be running. |
| `lmp-tray` | A tray icon that starts, stops and watches the gateway, and shows what each plan has left. |

It serves `/v1/responses`, `/v1/chat/completions` and `/v1/models`.

The host, port, API key and logging can be configured in `~/.lmp/config.toml`. The `GATEWAY_API_KEY` environment variable overrides the API key.

Point any OpenAI-compatible client at `http://127.0.0.1:8797/v1`, with `lm-proxy` as its API key unless you changed it. On a host other than loopback, lmp refuses to start with the default key.

## Tray

`lmp-tray` puts an icon in the Windows notification area or the macOS menu bar.

On Windows, `lmp-tray` is a windowless program: start it from the Start menu's Run box or a shortcut, and put a shortcut in `shell:startup` to start it at login.

On macOS, run `lmp-tray &` from a terminal, or add it to Login Items.
