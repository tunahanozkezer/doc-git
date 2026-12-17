"""Git textconv helper for DocGit.

Allows plain `git diff` to display human-readable diffs for .docx, .pdf, .xlsx, .pptx, etc.
Configured automatically by `docgit init`.
"""

from __future__ import annotations

import sys
from pathlib import Path

from docgit.extractors import extract_document_from_path


def main() -> int:
    if len(sys.argv) < 2:
        return 1
    path = Path(sys.argv[1])
    if not path.exists():
        return 0
    doc = extract_document_from_path(path)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.write(doc.to_plain_text() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
