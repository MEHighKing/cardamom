"""What Cardamom remembers between runs.

The session goes in the system keyring. Only the server address and the last
board you had open go in a plain settings file.
"""

import json
import os
from pathlib import Path

import gi

from . import APP_ID, APP_NAME

try:
    gi.require_version("Secret", "1")
    from gi.repository import GLib, Secret

    SCHEMA = Secret.Schema.new(
        APP_ID, Secret.SchemaFlags.NONE, {"server": Secret.SchemaAttributeType.STRING})
except (ImportError, ValueError):
    Secret = None


def load_session(server):
    if not Secret:
        return None
    try:
        return Secret.password_lookup_sync(SCHEMA, {"server": server}, None)
    except GLib.Error:
        return None


def save_session(server, token):
    """Return False when there is no working keyring."""
    if not Secret:
        return False
    try:
        return Secret.password_store_sync(
            SCHEMA, {"server": server}, Secret.COLLECTION_DEFAULT,
            f"{APP_NAME} session for {server}", token, None)
    except GLib.Error:
        return False


def clear_session(server):
    if Secret:
        try:
            Secret.password_clear_sync(SCHEMA, {"server": server}, None)
        except GLib.Error:
            pass


def _settings_path():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "cardamom" / "settings.json"


def load_settings():
    try:
        data = json.loads(_settings_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(settings):
    path = _settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2))
    except OSError:
        pass
