"""List every Persian source string in the code (the keys of the locale files). Usage: python tools/extract_strings.py [--missing en]"""
import ast, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "transia"
FA = re.compile("[\u0600-\u06FF]")


def collect() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and FA.search(n.value) and "\n" not in n.value.strip():
                out.setdefault(n.value, []).append(f"{f.relative_to(ROOT)}:{n.lineno}")
    return out


if __name__ == "__main__":
    strings = collect()
    if "--missing" in sys.argv:
        code = sys.argv[sys.argv.index("--missing") + 1]
        have = json.loads((ROOT / "locales" / f"{code}.json").read_text(encoding="utf-8"))["strings"]
        strings = {k: v for k, v in strings.items() if k not in have}
    for k, v in strings.items():
        print(json.dumps(k, ensure_ascii=False), v[0])
    print(len(strings), "strings", file=sys.stderr)
