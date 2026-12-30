"""Asks GitHub whether there's a newer release. Only runs when someone presses the button."""

import json
import re
import urllib.error
import urllib.request

from . import APP_NAME, VERSION
from .api import ApiError, Offline

LATEST = "https://api.github.com/repos/MEHighKing/cardamom/releases/latest"
RELEASES = "https://github.com/MEHighKing/cardamom/releases/latest"
MAX_BYTES = 1_000_000


def newer_version(url=LATEST):
    """The latest release's version if it's newer than this one, otherwise None."""
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"{APP_NAME}/{VERSION}"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(MAX_BYTES)
    except urllib.error.HTTPError as error:
        with error:
            if error.code in (403, 429):
                message = "GitHub is limiting requests from your network. Try again in an hour."
            else:
                message = f"GitHub couldn’t answer that (error {error.code})."
            raise ApiError(error.code, message) from error
    except (OSError, ValueError) as error:
        raise Offline(str(error)) from error
    try:
        latest = json.loads(body)["tag_name"]
        return latest.removeprefix("v") if _parts(latest) > _parts(VERSION) else None
    except (ValueError, KeyError, TypeError) as error:
        raise ApiError(200, "GitHub’s answer didn’t make sense.") from error


def _parts(version):
    match = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", version)
    if not match:
        raise ValueError(version)
    return tuple(map(int, match.groups()))
