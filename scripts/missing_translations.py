"""List interface strings that have no Russian translation yet (no GNU gettext needed).

Usage: python scripts/missing_translations.py   (needs polib from requirements-dev.txt)
Exit code 1 if something is missing.
"""

import ast
import re
import sys
from pathlib import Path

import polib

ROOT = Path(__file__).resolve().parent.parent
VAR = re.compile(r"{{\s*(\w+)\s*}}")


def template_strings(text: str):
    for quoted in re.findall(r"""{%\s*trans\s+("[^"]*"|'[^']*')""", text) + re.findall(r'_\(("[^"]*")\)', text):
        yield quoted[1:-1].replace("%", "%%")
    for body in re.findall(r"{%\s*blocktrans.*?%}(.*?){%\s*endblocktrans\s*%}", text, re.S):
        single = re.split(r"{%\s*plural\s*%}", body)[0]
        yield VAR.sub(r"%(\1)s", single.replace("%", "%%"))


def python_strings(text: str):
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"_", "gettext", "gettext_noop", "ngettext"}:
            if node.args and isinstance(node.args[0], ast.Constant):
                yield node.args[0].value


def main() -> int:
    known = {e.msgid for e in polib.pofile(str(ROOT / "locale/ru/LC_MESSAGES/django.po")) if e.translated()}
    found = set()
    for folder in ("templates", "budget/templates"):
        for path in [*(ROOT / folder).rglob("*.html"), *(ROOT / folder).rglob("*.txt")]:
            found |= set(template_strings(path.read_text(encoding="utf-8")))
    for path in (ROOT / "budget").glob("*.py"):
        found |= set(python_strings(path.read_text(encoding="utf-8")))
    missing = sorted(found - known)
    print("\n".join(missing) or "All strings are translated.")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
