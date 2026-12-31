"""Media between ComfyUI's types and file bytes."""

from __future__ import annotations

import wave
from io import BytesIO

import av
import numpy as np
import torch
from comfy_api.latest import InputImpl, Types
from PIL import Image

MAX_PNG = 10 * 1024 * 1024


def image_file(image: torch.Tensor) -> tuple[bytes, str]:
    """One image ([height, width, channels], 0 to 1) as PNG, or as JPEG when the PNG would be very large."""
    array = (image.detach().cpu().float().clamp(0, 1).numpy() * 255).round().astype(np.uint8)
    picture = Image.fromarray(array[..., 0] if array.shape[-1] == 1 else array)
    out = BytesIO()
    picture.save(out, format="PNG")
    if out.tell() <= MAX_PNG:
        return out.getvalue(), "image/png"
    out = BytesIO()
    picture.convert("RGB").save(out, format="JPEG", quality=95)
    return out.getvalue(), "image/jpeg"


def image_tensor(data: bytes) -> torch.Tensor:
    """An image file as a batch of one: RGB, or RGBA when parts of it are transparent."""
    with Image.open(BytesIO(data)) as opened:
        picture = opened.convert("RGBA")
    if picture.getextrema()[3][0] == 255:
        picture = picture.convert("RGB")
    return torch.from_numpy(np.array(picture).astype(np.float32) / 255.0)[None]


def video_file(video) -> tuple[bytes, str]:
    out = BytesIO()
    video.save_to(out, format=Types.VideoContainer.MP4, codec=Types.VideoCodec.H264)
    return out.getvalue(), "video/mp4"


def video_input(data: bytes):
    return InputImpl.VideoFromFile(BytesIO(data))


def audio_file(audio: dict) -> tuple[bytes, str]:
    """ComfyUI audio ([batch, channels, samples], -1 to 1) as a 16-bit WAV file; the first of the batch."""
    samples = audio["waveform"][0].detach().cpu().float().clamp(-1, 1).numpy()
    if samples.shape[0] > 2:
        samples = samples.mean(axis=0, keepdims=True)
    out = BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(samples.shape[0])
        file.setsampwidth(2)
        file.setframerate(int(audio["sample_rate"]))
        file.writeframes((samples.T * 32767).round().astype("<i2").tobytes())
    return out.getvalue(), "audio/wav"


def audio_dict(data: bytes) -> dict:
    with av.open(BytesIO(data)) as container:
        stream = container.streams.audio[0]
        rate = stream.rate
        resampler = av.AudioResampler(format="fltp", rate=rate)
        parts = [out.to_ndarray() for frame in container.decode(stream) for out in resampler.resample(frame)]
        parts += [out.to_ndarray() for out in resampler.resample(None)]
    return {"waveform": torch.from_numpy(np.concatenate(parts, axis=1))[None], "sample_rate": rate}
