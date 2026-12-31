"""Studio Router for ComfyUI: video, image and audio models through one API key. See README.md."""

from comfy_api.latest import ComfyExtension

from . import catalog
from .nodes import NODES

WEB_DIRECTORY = "./web"  # the settings entry for the API key


class StudioRouterExtension(ComfyExtension):
    async def on_load(self) -> None:
        await catalog.refresh()

    async def get_node_list(self):
        # Without the model list there are no nodes: ComfyUI then keeps saved ones as they are, but with empty menus it
        # would drop their settings and links.
        return [node for node in NODES if catalog.models_making(node.KIND)]


async def comfy_entrypoint() -> ComfyExtension:
    return StudioRouterExtension()


__all__ = ["WEB_DIRECTORY", "comfy_entrypoint"]
