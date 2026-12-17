"""Engine contract + registry. A new engine = one class + ``@register``."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable

from .errors import EngineError
from .http import HttpClient


@dataclass
class EngineContext:
    src_lang: str = "en"
    tgt_lang: str = "fa"
    style_prompt: str = ""
    game: str = ""
    glossary: dict[str, str] = field(default_factory=dict)
    context_lines: list[str] = field(default_factory=list)
    is_current: Callable[[], bool] = lambda: True      # False => the text is gone: engines must stop retrying/waiting


class TranslationEngine(ABC):
    id: str = ""                 # stable key in settings / TM rows
    label: str = ""              # Persian label for the UI
    needs_network: bool = True
    uses_prompt: bool = False    # LLM engines honour the custom prompt
    unofficial: bool = False     # fragile / ToS-grey: UI shows a warning
    max_batch: int = 20          # sentences per request
    auto_source: bool = False    # may the source language be "auto" (detected by the service)?
    official: bool = False       # documented public API (needs a key) vs. web endpoint used without one

    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient()

    @property
    def model_name(self) -> str:
        return ""

    @abstractmethod
    def translate_batch(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        """Return one translation (or None if it failed) per input, same order.

        Raise ``EngineError`` subclasses for whole-request failures.
        """

    def list_models(self) -> list[str]:
        """Ask the service which models are available (AI engines only)."""
        raise EngineError("این موتور فهرست مدل ندارد.")

    def health(self) -> str:
        """Short status for the UI (e.g. which endpoint is active). Empty when there is nothing to report."""
        return ""

    def warm(self) -> None:
        """Open network connections ahead of the first translation (default: nothing to do)."""

    def check(self) -> str:
        """Connectivity/credential test for the settings page. Returns a message."""
        out = self.translate_batch(["Hello"], EngineContext())
        return out[0] or ""


ENGINES: dict[str, type[TranslationEngine]] = {}


def register(cls: type[TranslationEngine]) -> type[TranslationEngine]:
    ENGINES[cls.id] = cls
    return cls
