#!/usr/bin/env python3
"""Turn a verifier's output into the dispatcher's exit-code contract.

Reads the verifier's output on stdin, echoes it unchanged, and exits by the last `VERDICT:` line:
pass -> 0, escalate -> 3, findings or no verdict -> 1. Python 3.9+ standard library only.
"""

from __future__ import annotations

import re
import sys

CODES = {"pass": 0, "escalate": 3, "findings": 1}


def main() -> int:
    text = sys.stdin.read()
    sys.stdout.write(text)
    found = re.findall(r"VERDICT:\s*\**\s*(pass|escalate|findings)\b", text, re.I)
    if not found:
        print("\n[verdict_exit] no VERDICT line found; treating as findings")
        return 1
    return CODES[found[-1].lower()]


if __name__ == "__main__":
    raise SystemExit(main())
