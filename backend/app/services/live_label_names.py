"""The bird names a running analysis is shown with (#1321).

The live stream carries the classifier's raw labels ("Great tit", "Parus major", "Unknown"), while
every record names its bird in the reader's language. One message reaches every reader, so a label
is named here in each language the page offers and the page picks its own; the raw label always
stays beside it.

Names come from local stores only and a name is never worth waiting for: a label that cannot be
named in time is sent as it is. Progress is published by its own task, so inference never waits on
a name and frames keep their order.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any, Optional, TypedDict

import aiosqlite
import structlog

from app.config import settings
from app.database import get_db
from app.services.bird_summary_names import reading_names, resolve_reading_names
from app.services.detection_presenter import load_cached_species_names
from app.services.species_names import SpeciesIdentityNames
from app.utils.canonical_species import UNKNOWN_BIRD_DISPLAY_LABEL, should_hide_species_label
from app.utils.language import SUPPORTED_LANGUAGES

log = structlog.get_logger()

#: How long a frame or a final result waits for a name before it is sent raw.
NAMING_TIMEOUT_SECONDS = 2.0

#: What the classifier reports for a sampled frame it could not decode before reading any other.
UNREAD_FRAME_LABEL = "Analyzing..."

#: A label and, when the model said which, the output it came from.
ReadingKey = tuple[str, Optional[int]]
DbFactory = Callable[[], AbstractAsyncContextManager[aiosqlite.Connection]]


class LabelNames(TypedDict):
    """One label's names: `common_names` is keyed by language, and `label` is what stands without them."""

    label: str
    scientific_name: Optional[str]
    common_names: dict[str, str]


def _names_no_bird(label: str) -> bool:
    return label == UNREAD_FRAME_LABEL or should_hide_species_label(
        label, extra_unknown_labels=settings.classification.unknown_bird_labels
    )


def _resolve_every_language(keys: list[ReadingKey]) -> dict[str, dict[ReadingKey, SpeciesIdentityNames]]:
    return {language: resolve_reading_names(keys, language) for language in SUPPORTED_LANGUAGES}


async def resolve_live_label_names(
    keys: Iterable[ReadingKey], *, db_factory: DbFactory | None = None
) -> dict[ReadingKey, LabelNames]:
    """Name each label as the record it belongs to names it; a label no local store knows is left out.

    The species stores are read off the event loop before the one short database read, so no pooled
    connection is held across them.
    """
    named: dict[ReadingKey, LabelNames] = {}
    birds: list[ReadingKey] = []
    for key in dict.fromkeys(keys):
        label = key[0].strip()
        if not label:
            continue
        if _names_no_bird(label):
            named[key] = {"label": UNKNOWN_BIRD_DISPLAY_LABEL, "scientific_name": None, "common_names": {}}
        else:
            birds.append(key)
    if not birds:
        return named

    by_language = await asyncio.to_thread(_resolve_every_language, birds)
    scientific_names = {found.scientific for names in by_language.values() for found in names.values()}
    cached: dict[str, dict[str, str]] = {}
    try:
        async with (db_factory or get_db)() as db:
            cached = await load_cached_species_names(db, scientific_names, SUPPORTED_LANGUAGES)
    except Exception as exc:
        log.debug("Live names kept to the species stores", error=str(exc))

    for key in birds:
        scientific: str | None = None
        common_names: dict[str, str] = {}
        for language, names in by_language.items():
            found = names.get(key)
            if found is None:
                continue
            known = cached.get(str(found.scientific or "").casefold(), {}).get(language)
            reading = reading_names(key[0], 0.0, found, known_common_name=known)
            scientific = reading["scientific_name"]
            if reading["common_name"]:
                common_names[language] = reading["common_name"]
        if scientific or common_names:
            named[key] = {"label": key[0], "scientific_name": scientific, "common_names": common_names}
    return named


def _result_key(result: Mapping[str, Any]) -> ReadingKey:
    index = result.get("index")
    return str(result.get("label") or ""), index if type(index) is int else None


def chosen_first(chosen: dict, results: list[dict]) -> list[dict]:
    """The results led by the one that was saved, which an abstaining or out-of-range first output is not."""
    return [chosen, *(result for result in results if _result_key(result) != _result_key(chosen))]


async def with_label_names(results: list[dict]) -> list[dict]:
    """Copies of a run's final results with `label_names` beside each raw label it can name."""
    if not results:
        return results
    try:
        async with asyncio.timeout(NAMING_TIMEOUT_SECONDS):
            names = await resolve_live_label_names([_result_key(result) for result in results])
    except Exception as exc:
        log.warning("Final result sent without localized names", error=str(exc) or type(exc).__name__)
        return results
    return [{**result, "label_names": names.get(_result_key(result))} for result in results]


class RunProgressStream:
    """One run's frame progress, named and broadcast in order by its own task."""

    def __init__(self, broadcast: Callable[[dict], Awaitable[None]]) -> None:
        self._broadcast = broadcast
        self._frames: asyncio.Queue[dict | None] = asyncio.Queue()
        self._naming: dict[str, asyncio.Task[LabelNames | None]] = {}
        self._late: asyncio.Task[LabelNames | None] | None = None
        self._can_name = True
        self._closed = False
        self._task = asyncio.create_task(self._run(), name="reclassification-progress-stream")

    def publish(self, frame: dict) -> None:
        """Queue one frame; never waits. A frame after `close` would reopen a finished run and is dropped."""
        if not self._closed:
            self._frames.put_nowait(frame)

    async def close(self) -> None:
        """Send what is queued, so whatever the caller broadcasts next comes after every frame."""
        if not self._closed:
            self._closed = True
            self._frames.put_nowait(None)
        await self._task

    async def __aenter__(self) -> "RunProgressStream":
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, *_exc: object) -> None:
        if exc_type is not None and issubclass(exc_type, asyncio.CancelledError):
            # A cancelled run is being shut down or replaced; nothing waits on its last frames.
            self._closed = True
            self._task.cancel()
            return
        await self.close()

    async def _run(self) -> None:
        try:
            while (frame := await self._frames.get()) is not None:
                names = await self._names_for(str(frame.get("top_label") or ""))
                try:
                    await self._broadcast(
                        {"type": "reclassification_progress", "data": {**frame, "top_label_names": names}}
                    )
                except Exception as exc:
                    log.warning("Reclassification progress not broadcast", error=str(exc))
        finally:
            for naming in self._naming.values():
                naming.cancel()

    async def _names_for(self, label: str) -> LabelNames | None:
        """This label's names, asked for once per run.

        The stores load once per process, which can outlast the wait on a busy machine. Only one frame
        waits for that: the frames behind it go out raw, and the names join once they arrive.
        """
        naming = self._naming.get(label)
        if naming is None:
            if not self._can_name or (self._late and not self._late.done()):
                return None
            naming = self._naming[label] = asyncio.create_task(self._resolve(label))
        if not naming.done() and naming is not self._late:
            await asyncio.wait({naming}, timeout=NAMING_TIMEOUT_SECONDS)
            if not naming.done():
                self._late = naming
                log.warning("Frames sent without localized names until the name stores answer")
        return naming.result() if naming.done() else None

    async def _resolve(self, label: str) -> LabelNames | None:
        """One fault leaves the rest of the run's labels raw."""
        try:
            return (await resolve_live_label_names([(label, None)])).get((label, None))
        except Exception as exc:
            self._can_name = False
            log.warning("Frames sent without localized names", error=str(exc) or type(exc).__name__)
            return None
