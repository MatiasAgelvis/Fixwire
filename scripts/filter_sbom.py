"""Filter Syft's file components out of a CycloneDX SBOM.

Syft records every path under the scanned tree as a component of type
``file``. For a distribution SBOM that produces entries such as
``/tmp/release-smoke/lib/python3.11/site-packages/.../METADATA`` — build
paths, not dependencies. A release SBOM should name packages.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def filter_file_components(data: dict[str, Any]) -> int:
    """Drop ``type: file`` components in place and return how many went."""
    components = data.get("components") or []
    kept = [
        component
        for component in components
        if component.get("type") != "file"
    ]
    data["components"] = kept
    return len(components) - len(kept)


def main(argv: list[str] | None = None) -> int:
    paths = sys.argv[1:] if argv is None else argv
    for name in paths:
        path = Path(name)
        data = json.loads(path.read_text())
        removed = filter_file_components(data)
        path.write_text(json.dumps(data, indent=2) + "\n")
        print(f"{path}: removed {removed} file components")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
