"""The list of models, with the inputs and settings each one takes.

It is read from Studio Router's public model list when ComfyUI starts, so new models appear without an update of this
package.
"""

from __future__ import annotations

import asyncio
import logging

import aiohttp

MODELS_URL = "https://api.studiorouter.com/v1/models"
START_TIMEOUT = 5  # seconds: ComfyUI waits for this while it starts

log = logging.getLogger("studiorouter")

# What a mode makes, where that is not what the model's type says.
MODE_OUTPUT = {"add_sound": "video", "translate": "video"}

_models: list[dict] = []


async def refresh() -> None:
    global _models
    try:
        timeout = aiohttp.ClientTimeout(total=START_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            async with session.get(MODELS_URL) as response:
                response.raise_for_status()
                _models = (await response.json())["data"]
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError) as error:
        log.warning("Studio Router: could not read the model list (%s), so its nodes are missing. "
                    "Restart ComfyUI to try again.",
                    type(error).__name__)


def models_making(kind: str) -> list[dict]:
    """The models with at least one mode that makes `kind` ("video", "image" or "audio"), with only those modes."""
    found = []
    for model in _models:
        modes = [x for x in model["modes"] if MODE_OUTPUT.get(x["mode"], model["type"]) == kind]
        if modes:
            found.append({**model, "modes": modes})
    return found
