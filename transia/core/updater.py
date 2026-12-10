"""Update check against the official GitHub Releases of Transia.

Independent of the translation system. It only READS release information; it never downloads or runs anything:
the user is sent to the official releases page in the browser and decides there.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from functools import total_ordering

from PySide6.QtCore import QObject, Signal

from ..engines.errors import AuthError, EngineError, NetworkError, RateLimitError, ServerError
from ..engines.http import HttpClient

REPO = "FarjadShp/Transia"
RELEASES_URL = f"https://github.com/{REPO}/releases"
API_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
_OFFICIAL_PREFIX = f"https://github.com/{REPO}/"
_VER = re.compile(r"^[A-Za-z_\- ]*?[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.\-]+))?(?:\+[0-9A-Za-z.\-]+)?$")


@total_ordering
@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    pre: tuple = ()                 # () = stable release

    def _key(self):
        # a pre-release ranks BELOW the same version without one; identifiers: numeric < alphanumeric (SemVer 2.0 rules)
        pre = (1,) if not self.pre else (0, *[(0, int(x), "") if x.isdigit() else (1, 0, x) for x in self.pre])
        return (self.major, self.minor, self.patch, pre)

    def __eq__(self, other):
        return isinstance(other, SemVer) and self._key() == other._key()

    def __lt__(self, other):
        return self._key() < other._key()

    def __hash__(self):
        return hash(self._key())

    @property
    def stable(self) -> bool:
        return not self.pre

    def __str__(self):
        base = f"{self.major}.{self.minor}.{self.patch}"
        return base + ("-" + ".".join(self.pre) if self.pre else "")


def parse_version(text: str) -> SemVer | None:
    m = _VER.match((text or "").strip())
    if not m:
        return None
    pre = tuple(m.group(4).split(".")) if m.group(4) else ()
    return SemVer(int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0), pre)


@dataclass
class UpdateResult:
    status: str                     # "available" | "up_to_date" | "no_release" | "error"
    current: str
    latest: str = ""
    url: str = RELEASES_URL
    name: str = ""
    message: str = ""


def pick_latest_stable(releases) -> tuple[SemVer, dict] | None:
    """Newest STABLE release: drafts and pre-releases (by GitHub flag or by version suffix) are never offered."""
    best: tuple[SemVer, dict] | None = None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft") or r.get("prerelease"):
            continue
        v = parse_version(str(r.get("tag_name", "")))
        if v is None or not v.stable:
            continue
        if best is None or v > best[0]:
            best = (v, r)
    return best


def evaluate(current: str, releases) -> UpdateResult:
    cur = parse_version(current)
    if cur is None:
        return UpdateResult("error", current, message="شماره‌ی نسخه‌ی فعلی برنامه قابل تشخیص نیست.")
    best = pick_latest_stable(releases)
    if best is None:
        return UpdateResult("no_release", current, message="هنوز نسخه‌ی پایداری در GitHub منتشر نشده است.")
    v, rel = best
    url = str(rel.get("html_url", ""))
    url = url if url.startswith(_OFFICIAL_PREFIX) else RELEASES_URL
    if v > cur:
        return UpdateResult("available", current, str(v), url, str(rel.get("name") or rel.get("tag_name") or ""),
                            f"نسخه‌ی جدید {v} منتشر شده است (نسخه‌ی شما: {cur}).")
    return UpdateResult("up_to_date", current, str(v), message="برنامه‌ی شما به‌روز است.")


def check(current: str, http: HttpClient | None = None) -> UpdateResult:
    """Blocking network call: run it off the GUI thread (UpdateController does)."""
    http = http or HttpClient(timeout=(6.0, 15.0), user_agent=f"Transia/{current}")
    try:
        data = http.get_json(API_URL, headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    except NetworkError:
        return UpdateResult("error", current, message="اتصال به GitHub برقرار نشد. اینترنت خود را بررسی کنید و دوباره امتحان کنید.")
    except RateLimitError:
        return UpdateResult("error", current, message="GitHub موقتاً درخواست‌های بیشتری نمی‌پذیرد. کمی بعد دوباره امتحان کنید.")
    except AuthError as exc:
        limited = "rate limit" in str(exc).lower()
        return UpdateResult("error", current, message="GitHub موقتاً درخواست‌های بیشتری نمی‌پذیرد. کمی بعد دوباره امتحان کنید." if limited
                            else "GitHub دسترسی به فهرست نسخه‌ها را نداد.")
    except ServerError:
        return UpdateResult("error", current, message="سرور GitHub در حال حاضر پاسخ نمی‌دهد. بعداً دوباره امتحان کنید.")
    except EngineError as exc:
        if "(404)" in str(exc):
            return UpdateResult("no_release", current, message="مخزن یا نسخه‌ای در GitHub پیدا نشد.")
        return UpdateResult("error", current, message="پاسخ GitHub قابل استفاده نبود.")
    if not isinstance(data, list):
        return UpdateResult("error", current, message="پاسخ GitHub قابل استفاده نبود.")
    return evaluate(current, data)


class UpdateController(QObject):
    """GUI-side wrapper: one check at a time, result delivered by a signal (the interface never waits for the network)."""
    busy_changed = Signal(bool)
    finished = Signal(object)                   # UpdateResult

    def __init__(self, settings, current: str, http=None, parent=None):
        super().__init__(parent)
        self.settings, self.current, self._http = settings, current, http
        self.busy = False
        self.last: UpdateResult | None = None

    def check(self) -> bool:
        if self.busy:
            return False
        self.busy = True
        self.busy_changed.emit(True)

        def work():
            try:
                res = check(self.current, self._http)
            except Exception as exc:                  # never let a worker die silently
                res = UpdateResult("error", self.current, message=f"بررسی نسخه ناموفق بود ({type(exc).__name__}).")
            self.last, self.busy = res, False
            self.finished.emit(res)
            self.busy_changed.emit(False)
        threading.Thread(target=work, name="transia-update-check", daemon=True).start()
        return True

    def auto_check_enabled(self) -> bool:
        return bool(self.settings.get("updates.auto_check", False))

    def maybe_auto_check(self) -> bool:
        """Called once after start-up. Only when the user opted in (default: off)."""
        return self.check() if self.auto_check_enabled() else False
