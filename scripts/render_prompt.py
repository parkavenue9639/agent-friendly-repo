#!/usr/bin/env python3
"""Print a role prompt with the dispatcher's environment substituted, for headless agent commands.

Usage: render_prompt.py <role-or-path>
  <role> is looked up as .agents/prompts/<role>.md under $REPO_ROOT (or the current directory),
  then in this skill's assets/prompts/. `$NAME` and `${NAME}` are replaced from the environment;
  unknown names are left as they are. Python 3.9+ standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path
import string
import sys

SKILL_PROMPTS = Path(__file__).resolve().parent.parent / "assets" / "prompts"


def find_prompt(arg: str) -> Path:
    candidate = Path(arg)
    if candidate.suffix == ".md" and candidate.is_file():
        return candidate
    roots = [Path(os.environ.get("REPO_ROOT") or os.getcwd()) / ".agents" / "prompts", SKILL_PROMPTS]
    for root in roots:
        path = root / f"{arg}.md"
        if path.is_file():
            return path
    raise SystemExit(f"No prompt for {arg!r} in {', '.join(str(r) for r in roots)}")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    text = find_prompt(sys.argv[1]).read_text(encoding="utf-8")
    sys.stdout.write(string.Template(text).safe_substitute(os.environ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
