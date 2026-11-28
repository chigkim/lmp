"""~/.lmp, where lmp keeps what is yours rather than the tool's: its key, settings, logs, daemon state, and the folder
Claude Code runs in, with its memory. Found from the home folder, so every command and checkout shares it."""
import pathlib

HOME = pathlib.Path.home() / ".lmp"
