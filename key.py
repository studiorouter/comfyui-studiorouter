"""The API key, from ComfyUI's settings. It is never a node input, so it cannot travel inside a shared workflow."""

from __future__ import annotations

import json
from pathlib import Path

import folder_paths
from comfy.cli_args import args

from .client import StudioRouterError

SETTING = "StudioRouter.ApiKey"  # registered by web/studiorouter.js


def api_key() -> str:
    if args.multi_user:
        raise StudioRouterError("The Studio Router nodes cannot tell whose API key to use when ComfyUI runs with "
                                "--multi-user.")
    settings = Path(folder_paths.get_user_directory()) / "default" / "comfy.settings.json"
    try:
        value = json.loads(settings.read_text(encoding="utf-8")).get(SETTING)
    except (OSError, ValueError, AttributeError):
        value = None
    if not isinstance(value, str) or not value.strip():
        raise StudioRouterError("Add your Studio Router API key in Settings > Studio Router, then run again. "
                                "You can create one at https://studiorouter.com/dashboard#keys")
    return value.strip()
