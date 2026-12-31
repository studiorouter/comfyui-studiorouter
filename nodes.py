"""Three nodes: Studio Router Video, Image and Audio. Each shows what the chosen task and model take."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging

from comfy.model_management import InterruptProcessingException, processing_interrupted
from comfy_api.latest import IO
from comfy_execution.utils import get_executing_context

from . import catalog, convert
from .client import Client, Interrupted, StudioRouterError, delivered, new_session, usd
from .key import api_key

log = logging.getLogger("studiorouter")

SEED_MAX = 2**31 - 1
AUTO = "auto"  # an option left to the model
CHEAPEST = "cheapest"

# The names of the API's modes in the task menu. They are saved in workflows, so never change one.
TASK_NAMES = {
    "text": "text to video",
    "first_frame": "first frame",
    "first_last_frame": "first and last frame",
    "reference": "references",
    "edit": "edit video",
    "extend": "extend video",
    "upscale": "upscale video",
    "talking_photo": "talking photo",
    "talking_video": "talking video",
    "text_to_image": "text to image",
    "image_edit": "edit image",
    "text_to_audio": "text to audio",
    "revoice": "new voice for a video",
    "translate": "translate video",
    "separate": "separate tracks",
    "video_to_audio": "sound for a video",
    "add_sound": "add sound to video",
}
NO_PROMPT = {"upscale", "translate"}

# Not shown as settings: the node sets them itself, or they need a second step on the website.
HIDDEN_OPTIONS = {"seed", "output_format", "draft"}
# Sent even at their default, so the size and length on the node are always what is made.
ALWAYS_SENT = {"resolution", "duration", "aspect_ratio"}

MEDIA = {"image": IO.Image, "video": IO.Video, "audio": IO.Audio}


def _media_input(spec: dict):
    kind = MEDIA[spec["type"]]
    name, text = spec["name"], spec["description"].replace(" URL", "")
    if not spec["list"]:
        return kind.Input(name, optional=not spec["required"], tooltip=text)
    need = 1 if spec["required"] else 0
    names = [f"{spec['type']}_{i + 1}" for i in range(spec.get("max", 10))]
    template = IO.Autogrow.TemplateNames(kind.Input(spec["type"], optional=not need), names=names, min=need)
    return IO.Autogrow.Input(name, template=template, tooltip=text)


def _option_input(spec: dict):
    name, text, default = spec["name"], spec["description"], spec.get("default")
    if spec.get("values"):
        values = [str(v) for v in spec["values"]]
        if default is None and not spec.get("required"):
            values = [AUTO, *values]
        return IO.Combo.Input(name, options=values, default=values[0] if default is None else str(default), tooltip=text)
    if spec["type"] == "boolean":
        return IO.Boolean.Input(name, default=bool(default), tooltip=text)
    if spec["type"] == "string":
        return IO.String.Input(name, default=default or "", multiline=True, placeholder=name.replace("_", " "), tooltip=text)
    low, high = spec.get("min", 0), spec.get("max", SEED_MAX)
    start = low if default is None else default
    if spec["type"] == "integer":
        return IO.Int.Input(name, default=start, min=low, max=high, display_mode=IO.NumberDisplay.number, tooltip=text)
    return IO.Float.Input(name, default=start, min=low, max=high, step=0.05, tooltip=text)


def _task_media(specs: list[dict]) -> dict[str, dict]:
    """The media inputs of a task: those of all its models together, by name."""
    media: dict[str, dict] = {}
    for spec in specs:
        for item in spec["inputs"]:
            known = media.setdefault(item["name"], dict(item))
            known["max"] = max(known.get("max", 1), item.get("max", 1))
            known["required"] = known["required"] and item["required"]
    for name, item in media.items():
        item["required"] = item["required"] and all(any(i["name"] == name for i in spec["inputs"]) for spec in specs)
    return media


def _task_option(mode: str, models: list[tuple[dict, dict]]):
    """One entry of the task menu: its media inputs, then the models that can do it with their settings.

    The media inputs belong to the task and not to the model: ComfyUI loses the links of a second menu's own inputs when
    it opens a saved workflow (seen in 0.50), and like this they also stay when the user tries another model.
    """
    media = _task_media([spec for _, spec in models])
    choices = []
    for model, spec in models:
        settings = [_option_input(o) for o in spec["options"] if o["name"] not in HIDDEN_OPTIONS]
        settings.append(IO.Combo.Input(
            "provider", options=[CHEAPEST, *(p["provider"] for p in spec["providers"])], default=CHEAPEST, advanced=True,
            tooltip="Who runs the model. By default the cheapest provider for these settings."))
        choices.append(IO.DynamicCombo.Option(model["id"], settings))
    return IO.DynamicCombo.Option(_task_name(mode), [
        *(_media_input(item) for item in media.values()),
        IO.DynamicCombo.Input("model", options=choices, tooltip="The models that can do this."),
    ])


def _task_name(mode: str) -> str:
    return TASK_NAMES.get(mode, mode)


def _option_values(mode: dict, chosen: dict, seed: int) -> dict:
    """The request's `options`, from the values on the node."""
    sent = {}
    for spec in mode["options"]:
        name, default = spec["name"], spec.get("default")
        free = not spec.get("providers")
        if name == "seed":
            if seed and free:
                sent[name] = seed
        elif name == "output_format":
            lossless = next((f for f in ("png", "wav") if f in spec.get("values", [])), None)
            if lossless and free:
                sent[name] = lossless
        elif name not in HIDDEN_OPTIONS and name in chosen:
            value = chosen[name]
            if spec.get("values"):
                value = next((v for v in spec["values"] if str(v) == str(value)), None)  # numbers are text in the menu
            if value is None or value == "" or (value == default and name not in ALWAYS_SENT):
                continue
            sent[name] = value
    return sent


def _media_files(media: dict[str, dict], chosen: dict) -> dict[str, list[tuple[bytes, str]]]:
    """The connected media as files, by input name."""
    files = {}
    for name, spec in media.items():
        value = chosen.get(name)
        items = [v for v in (value.values() if isinstance(value, dict) and spec["list"] else [value]) if v is not None]
        if spec["type"] == "image":
            found = [convert.image_file(image) for batch in items for image in batch]
        else:
            found = [(convert.video_file if spec["type"] == "video" else convert.audio_file)(item) for item in items]
        if found:
            files[name] = found
    return files


def _digest(*parts) -> str:
    whole = hashlib.sha256()
    for part in parts:
        whole.update(hashlib.sha256(part if isinstance(part, bytes) else json.dumps(part, sort_keys=True).encode()).digest())
    return whole.hexdigest()


def _summary(job: dict) -> str:
    cost = job.get("cost_usd")
    lines = [f"Model: {job['model']}", f"Provider: {job['provider']}",
             f"Cost: {usd(job['estimated_cost_usd'] if cost is None else cost)}", f"Generation: {job['id']}"]
    lines += [f"{o['role'].replace('_', ' ').capitalize()}: {o['url']}" for o in job["output"]
              if o.get("role") in ("subtitles", "source_subtitles")]
    return "\n".join(lines)


def _stop_check():
    """A function that says whether the user has stopped the current run.

    ComfyUI raises its general flag only for the run that is executing a node at that moment (seen in 0.50). While every
    node of a run waits for something online, as these do, the stop is noted only on the run itself.
    """
    from server import PromptServer

    context = get_executing_context()
    queue = getattr(PromptServer.instance, "prompt_queue", None)
    executor = getattr(getattr(queue, "interrupt_prompt", None), "__self__", None)
    for run in getattr(executor, "runs", ()):
        if context is not None and getattr(run, "prompt_id", None) == context.prompt_id and hasattr(run, "interrupted"):
            return lambda: run.interrupted
    return processing_interrupted


class _Node(IO.ComfyNode):
    KIND = ""
    NODE_ID = ""
    DESCRIPTION = ""
    ALIASES: list[str] = []

    @classmethod
    def output(cls):
        raise NotImplementedError

    @classmethod
    def define_schema(cls):
        models = catalog.models_making(cls.KIND)
        tasks: dict[str, list] = {}
        for model in models:
            for mode in model["modes"]:
                tasks.setdefault(mode["mode"], []).append((model, mode))
        return IO.Schema(
            node_id=cls.NODE_ID,
            display_name=f"Studio Router {cls.KIND.capitalize()}",
            category="Studio Router",
            description=cls.DESCRIPTION,
            search_aliases=[*(m["name"] for m in models), *cls.ALIASES],
            inputs=[
                IO.String.Input("prompt", multiline=True, default="", placeholder="prompt",
                                tooltip="What to make, or how to change the inputs. Some tasks take none."),
                IO.DynamicCombo.Input("task", options=[_task_option(mode, able) for mode, able in tasks.items()],
                                      tooltip="What to do. The media inputs and the list of models follow from it."),
                IO.Int.Input("seed", default=0, min=0, max=SEED_MAX, control_after_generate=IO.ControlAfterGenerate.fixed,
                             display_mode=IO.NumberDisplay.number,
                             tooltip="Change it to get a new result from the same settings; every new result is "
                                     "charged."),
                IO.Float.Input("max_estimate_usd", default=0, min=0, max=1000, step=0.01, optional=True, advanced=True,
                               tooltip="Do not start when the estimated price is above this. 0: no limit."),
            ],
            outputs=[cls.output(), IO.String.Output("info", tooltip="Model, provider, cost and generation id.")],
            hidden=[IO.Hidden.unique_id],
        )

    @classmethod
    async def execute(cls, prompt: str, task: dict, seed: int, max_estimate_usd: float = 0) -> IO.NodeOutput:
        try:
            return await cls._run(prompt, task, seed, max_estimate_usd)
        except Interrupted:
            raise InterruptProcessingException() from None

    @classmethod
    async def _run(cls, prompt: str, task: dict, seed: int, max_estimate: float) -> IO.NodeOutput:
        key = api_key()
        models = catalog.models_making(cls.KIND)
        settings = task["model"]
        model = settings["model"]
        spec = next(m for m in models if m["id"] == model)
        mode = next(x for x in spec["modes"] if _task_name(x["mode"]) == task["task"])
        prompt = "" if mode["mode"] in NO_PROMPT else prompt.strip()

        request = {"model": model, "mode": mode["mode"], "options": _option_values(mode, settings, seed)}
        if prompt:
            request["prompt"] = prompt
        if settings.get("provider", CHEAPEST) != CHEAPEST:
            request["provider"] = settings["provider"]
        media = _task_media([x for m in models for x in m["modes"] if x["mode"] == mode["mode"]])
        files = await asyncio.to_thread(_media_files, media, task)
        digest = _digest(key, request, seed, *(part for name, found in files.items() for data, _ in found
                                               for part in (name, data)))
        async with new_session() as session:
            client = Client(session, key, _stop_check())

            async def body() -> dict:
                if not files:
                    return request
                cls._tell("Uploading the inputs")
                inputs = {}
                for name, found in files.items():
                    urls = [await client.upload(data, kind) for data, kind in found]
                    inputs[name] = urls if media[name]["list"] or len(urls) > 1 else urls[0]
                return {**request, "inputs": inputs}

            job = await client.generate(digest, body, max_estimate, cls._tell)
            outputs = [o for o in job["output"] if o["content_type"].startswith(cls.KIND + "/")]
            if not outputs:
                raise StudioRouterError(f"Generation {job['id']} has no {cls.KIND} in its result.")
            cls._tell("Downloading")
            result = cls.deliver([await client.download(o["url"]) for o in outputs])
        delivered(digest)
        summary = _summary(job)
        log.info("Studio Router: %s", summary.replace("\n", " · "))
        return IO.NodeOutput(result, summary)

    @classmethod
    def deliver(cls, files: list[bytes]):
        raise NotImplementedError

    @classmethod
    def _tell(cls, text: str) -> None:
        """Show a line of text on the node."""
        from server import PromptServer

        try:
            PromptServer.instance.send_progress_text(text, cls.hidden.unique_id)
        except Exception as error:  # only a display: never lose a paid result over it
            log.warning("Studio Router: could not show the progress: %s", error)


class StudioRouterVideo(_Node):
    KIND = "video"
    NODE_ID = "StudioRouterVideo"
    DESCRIPTION = ("Make, edit, extend or upscale a video, make a photo talk, translate a video or give it sound. "
                   "Runs on Studio Router with your API key (Settings > Studio Router).")
    ALIASES = ["text to video", "image to video", "video upscale", "lip sync", "dubbing", "sound effects", "studiorouter"]

    @classmethod
    def output(cls):
        return IO.Video.Output("video")

    @classmethod
    def deliver(cls, files):
        return convert.video_input(files[0])


class StudioRouterImage(_Node):
    KIND = "image"
    NODE_ID = "StudioRouterImage"
    DESCRIPTION = ("Make an image, or edit and combine images. "
                   "Runs on Studio Router with your API key (Settings > Studio Router).")
    ALIASES = ["text to image", "image edit", "studiorouter"]

    @classmethod
    def output(cls):
        return IO.Image.Output("image")

    @classmethod
    def deliver(cls, files):
        return convert.image_tensor(files[0])


class StudioRouterAudio(_Node):
    KIND = "audio"
    NODE_ID = "StudioRouterAudio"
    DESCRIPTION = ("Make speech, music and sound effects, make sound for a video, or split a recording into tracks. "
                   "Runs on Studio Router with your API key (Settings > Studio Router).")
    ALIASES = ["text to speech", "tts", "voice", "sound effects", "sfx", "stem separation", "studiorouter"]

    @classmethod
    def output(cls):
        return IO.Audio.Output("audio", is_output_list=True, tooltip="One track, or a list when separating tracks.")

    @classmethod
    def deliver(cls, files):
        return [convert.audio_dict(data) for data in files]


NODES = [StudioRouterVideo, StudioRouterImage, StudioRouterAudio]
