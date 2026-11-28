"""lmp, a language model proxy: a small LLM gateway on loopback that answers OpenAI's APIs from a Claude or ChatGPT
subscription."""
from .daemon import main

__all__ = ["main"]
