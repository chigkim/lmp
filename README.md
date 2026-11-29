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

Launch `lmp` to open the tray app and start the gateway. It serves `/v1/responses`, `/v1/chat/completions` and `/v1/models`.

The host, port, API key and logging can be configured in `~/.lmp/config.toml`. The `GATEWAY_API_KEY` environment variable overrides the API key.

Point any OpenAI-compatible client at `http://127.0.0.1:8797/v1`, with `lm-proxy` as its API key unless you changed it. On a host other than loopback, lmp refuses to start with the default key.

## Tray

The icon appears in the Windows notification area or the macOS menu bar. Its menu shows plan usage and reports startup and provider errors. Choose `Quit` to stop the gateway and all of its Claude sessions, including active ones.

For a Git installation made with `uv tool install`, the tray uses `git` on `PATH` to check for a different commit at startup. If it finds one, it asks whether to update now or leave it until a later launch.

On Windows, `lmp` is a windowless program: start it from the Start menu's Run box or a shortcut, and put a shortcut in `shell:startup` to start it at login. If upgrading from a version that used `lmp-tray`, update existing shortcuts to point to `lmp`.

On macOS, run `lmp &` from a terminal, or add it to Login Items.
