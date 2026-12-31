"""Calls to the Studio Router API: upload, estimate, generate, wait, download.

Every address is on api.studiorouter.com. The API key goes only to the API calls, never along with a download.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable

import aiohttp

API = "https://api.studiorouter.com"
FILES = API + "/files/"
BILLING_URL = "https://studiorouter.com/dashboard#credit"
VERSION = "1.0.0"

WAIT_SECONDS = 20  # how long one status request stays open
RETRY_DELAYS = (1, 3, 8, 15)
LOST_AFTER = 300  # give up on a job's status after this many seconds without an answer

RUNNING = ("queued", "running")


class StudioRouterError(Exception):
    """Shown to the user as it is."""


class Interrupted(Exception):
    """The user stopped the run."""


class _Unanswered(Exception):
    """No usable answer: a network problem, or the server is briefly unavailable. Safe to repeat."""


# Generations that were started but not delivered, by what was asked: (idempotency key, request body). Running the
# same settings again sends the same key, and the API then returns the first generation instead of starting another.
_undelivered: dict[str, tuple[str, dict]] = {}


class Client:
    def __init__(self, session: aiohttp.ClientSession, api_key: str, interrupted: Callable[[], bool]):
        self._session = session
        self._auth = {"Authorization": f"Bearer {api_key}"}
        self._interrupted = interrupted

    def _check(self) -> None:
        if self._interrupted():
            raise Interrupted

    async def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self._check()
            await asyncio.sleep(min(left, 0.5))

    async def _unless_interrupted(self, work):
        """Await `work`, but stop within half a second when the user stops the run."""
        task = asyncio.ensure_future(work)
        try:
            while not task.done():
                self._check()
                await asyncio.wait({task}, timeout=0.5)
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def _once(self, method: str, path: str, *, timeout: float = 60, headers: dict | None = None, **kwargs) -> dict:
        try:
            async with self._session.request(method, API + path, headers={**self._auth, **(headers or {})},
                                             timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False,
                                             **kwargs) as response:
                status = response.status
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise _Unanswered(type(error).__name__) from None
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {}
        if status >= 500 or (status == 429 and error.get("code") == "rate_limited"):
            raise _Unanswered(f"HTTP {status}")
        if status >= 400:
            raise _refusal(status, error)
        if not isinstance(body, dict):
            raise _Unanswered("unreadable answer")
        return body

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        """One request, repeated after a network problem. Only for requests that are safe to repeat."""
        for delay in (*RETRY_DELAYS, None):
            try:
                return await self._once(method, path, **kwargs)
            except _Unanswered as error:
                if delay is None:
                    raise StudioRouterError(f"Studio Router did not answer ({error}). Check the connection and run "
                                            "again.") from None
                await self._sleep(delay)
        raise AssertionError("unreachable")

    async def upload(self, data: bytes, content_type: str) -> str:
        answer = await self._unless_interrupted(
            self._call("POST", "/v1/files", data=data, headers={"Content-Type": content_type}, timeout=300))
        return answer["url"]

    async def generate(self, digest: str, make_body, max_estimate: float, tell: Callable[[str], None]) -> dict:
        """Start the generation (or pick up an undelivered one with the same `digest`) and wait for its end."""
        self._check()
        known = _undelivered.get(digest)
        if known:
            key, body = known
        else:
            body = await make_body()
            if max_estimate > 0:
                price = (await self._call("POST", "/v1/estimate", json=body))["estimated_cost_usd"]
                if price > max_estimate:
                    raise StudioRouterError(f"Not started: the estimated price is {usd(price)}, above max_estimate_usd "
                                            f"({usd(max_estimate)}).")
            self._check()
            key = str(uuid.uuid4())
            _undelivered[digest] = (key, body)
        try:
            job = await self._call("POST", "/v1/generations", json=body, headers={"Idempotency-Key": key})
        except _Refused:
            _undelivered.pop(digest, None)
            raise
        try:
            job = await self._wait(job, tell)
        except Interrupted:
            await self._cancel(job["id"], digest)
            raise
        if job["status"] != "succeeded":
            _undelivered.pop(digest, None)
            raise StudioRouterError((job.get("error") or {}).get("message") or "The generation did not finish.")
        return job

    async def _wait(self, job: dict, tell: Callable[[str], None]) -> dict:
        price = f"estimated {usd(job['estimated_cost_usd'])}"
        heard = time.monotonic()
        failures = 0
        while job["status"] in RUNNING:
            tell(f"{'Waiting to start' if job['status'] == 'queued' else 'Generating'} · {price}")
            try:
                job = await self._unless_interrupted(
                    self._once("GET", f"/v1/jobs/{job['id']}", params={"wait": WAIT_SECONDS}, timeout=WAIT_SECONDS + 30))
                heard = time.monotonic()
                failures = 0
                if job["status"] in RUNNING:
                    await self._sleep(1)  # in case a status request ever returns at once
            except _Unanswered:
                if time.monotonic() - heard > LOST_AFTER:
                    raise StudioRouterError(f"Lost the connection while waiting for generation {job['id']}. It goes on "
                                            "without ComfyUI: run again with the same settings to get it.") from None
                await self._sleep(RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)])
                failures += 1
        return job

    async def _cancel(self, job_id: str, digest: str) -> None:
        """Only a generation that has not started can be canceled. One that has is kept for the next run."""
        try:
            await self._once("POST", f"/v1/jobs/{job_id}/cancel", timeout=10)
        except (_Unanswered, StudioRouterError):
            return
        _undelivered.pop(digest, None)

    async def download(self, url: str) -> bytes:
        if not url.startswith(FILES):
            raise StudioRouterError("The result has an unexpected address and was not downloaded.")
        for delay in (*RETRY_DELAYS, None):
            try:
                return await self._unless_interrupted(self._fetch(url))
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if delay is None:
                    raise StudioRouterError(f"The result is ready but could not be downloaded ({type(error).__name__}). "
                                            "Run again with the same settings to get it; it is not charged twice."
                                            ) from None
                await self._sleep(delay)
        raise AssertionError("unreachable")

    async def _fetch(self, url: str) -> bytes:
        async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=900, sock_read=60),
                                     allow_redirects=False) as response:
            if response.status != 200:
                raise aiohttp.ClientPayloadError(f"HTTP {response.status}")
            return await response.read()


class _Refused(StudioRouterError):
    """The API understood the request and said no; nothing was started."""


def _refusal(status: int, error: dict) -> _Refused:
    if status == 401:
        return _Refused("Studio Router does not accept this API key. Check it in Settings > Studio Router.")
    if status == 402:
        return _Refused(f"Not enough credit on your Studio Router account. Add credit at {BILLING_URL}")
    return _Refused(error.get("message") or f"Studio Router answered with HTTP {status}.")


def delivered(digest: str) -> None:
    """The result reached ComfyUI: the same settings may start a new generation from now on."""
    _undelivered.pop(digest, None)


def new_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(trust_env=True, headers={"User-Agent": f"studiorouter-comfyui/{VERSION}"})


def usd(amount: float) -> str:
    text = f"{amount:.4f}".rstrip("0")
    whole, cents = text.split(".")
    return f"${whole}.{cents.ljust(2, '0')}"
