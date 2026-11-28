"""~/.lmg, where lmp keeps what is yours rather than the tool's: its key, settings, logs, daemon state, and the folder
Claude Code runs in. It is still ~/.lmg, the folder lmg used before lmp and lma were split, so the key, logs, Claude
memory and a daemon lmg started carry over. Found from the home folder, so every command and checkout shares it."""
import pathlib

HOME = pathlib.Path.home() / ".lmg"
