import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _persian_source_language():
    """Existing tests assert the Persian source text; i18n tests switch the language explicitly and restore it."""
    from transia.i18n import i18n
    i18n.set_language("fa", emit=False)
    yield
    i18n.set_language("fa", emit=False)
