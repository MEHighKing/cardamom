#!/usr/bin/env python3
"""Check that a tag such as v1.2.3 matches the version everywhere it's written."""

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cardamom  # noqa: E402

wanted = sys.argv[1].removeprefix("v")
root = Path(__file__).resolve().parent.parent
listing = ET.parse(root / "data" / f"{cardamom.APP_ID}.metainfo.xml")
changes = re.findall(r"^## (\S+)(.*?)(?=^## |\Z)", (root / "CHANGELOG.md").read_text(), re.M | re.S)
found = {
    "cardamom/__init__.py": cardamom.VERSION,
    "the metainfo file": listing.find("releases/release").get("version"),
    "CHANGELOG.md": changes[0][0],
}
wrong = [f"{place} says {version}" for place, version in found.items() if version != wanted]
if wrong:
    sys.exit(f"The tag is for {wanted}, but " + ", ".join(wrong) + ".")
print(changes[0][1].strip())  # used as the release notes
