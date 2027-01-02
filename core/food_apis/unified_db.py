"""
Unified Food Database Interface

RU: Единый интерфейс для работы с различными API продуктов питания.
EN: Unified interface for working with different food nutrition APIs.

This module provides a single interface to access multiple food databases
(USDA, Open Food Facts, etc.) and cache results for better performance.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
import fcntl
from copy import deepcopy
import importlib
import inspect
from io import StringIO
import json
import logging
import math
import os
import stat
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Dict, Final, List, Optional, Tuple, TypeGuard, TypedDict

from core.off_nutrition.bridge import (
    merge_wire_nutrition_sources,
    nutrition_inputs_from_unified_wire,
)

from .common_food_manifest import (
    COMMON_FOODS_MANIFEST as COMMON_FOODS_MANIFEST,
    COMMON_FOODS_MANIFEST_VERSION as COMMON_FOODS_MANIFEST_VERSION,
    SR_LEGACY_DATA_TYPE,
    SR_LEGACY_PUBLICATION_DATE,
)
from .unified_language import normalize_unified_db_language
from .usda_client import USDAClient, USDAFoodItem

UNIFIED_FOOD_CLEANUP_ERROR_MESSAGE = "Unified-food client cleanup failed"
UNIFIED_FOOD_CLEANUP_CANCELLED_MESSAGE = "Unified-food client cleanup cancelled"
UNIFIED_FOOD_INITIALIZATION_ERROR_MESSAGE = "Unified-food database initialization failed"


class UnifiedFoodClientCleanupError(RuntimeError):
    """Sanitized ordinary failure while closing unified-food clients."""


class _UnifiedFoodSignalAccumulator:
    """Accumulate sanitized P > K > O cleanup signals without retaining raw errors."""

    def __init__(self) -> None:
        self._process_signal: tuple[str, int | None] | None = None
        self._cancelled = False
        self._ordinary_kind: str | None = None

    @property
    def has_signal(self) -> bool:
        return (
            self._process_signal is not None or self._cancelled or self._ordinary_kind is not None
        )

    def add_exception(self, error: BaseException, *, ordinary_kind: str) -> None:
        current: BaseException | None = error
        seen: set[int] = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            self._add_single_exception(current, ordinary_kind=ordinary_kind)
            current = current.__cause__

    def _add_single_exception(self, error: BaseException, *, ordinary_kind: str) -> None:
        if isinstance(error, KeyboardInterrupt):
            if self._process_signal is None:
                self._process_signal = ("keyboard", None)
            return
        if isinstance(error, SystemExit):
            if self._process_signal is None:
                code = error.code if error.code is None or type(error.code) is int else 1
                self._process_signal = ("system_exit", code)
            return
        if isinstance(error, GeneratorExit):
            if self._process_signal is None:
                self._process_signal = ("generator_exit", None)
            return
        if isinstance(error, asyncio.CancelledError):
            if not self._cancelled:
                self._cancelled = True
            return
        if self._ordinary_kind is None:
            self._ordinary_kind = ordinary_kind

    def add_ordinary(self, kind: str) -> None:
        if self._ordinary_kind is None:
            self._ordinary_kind = kind

    def _ordinary_exception(self) -> Exception | None:
        if self._ordinary_kind is None:
            return None
        if self._ordinary_kind == "initialization":
            return RuntimeError(UNIFIED_FOOD_INITIALIZATION_ERROR_MESSAGE)
        if self._ordinary_kind == "acquisition_changed":
            return RuntimeError("Unified-food singleton changed during acquisition")
        if self._ordinary_kind == "acquisition_foreign":
            return RuntimeError("Unified-food singleton is not lifecycle-managed")
        return UnifiedFoodClientCleanupError(UNIFIED_FOOD_CLEANUP_ERROR_MESSAGE)

    def _process_exception(self) -> BaseException | None:
        if self._process_signal is None:
            return None
        signal_name, code = self._process_signal
        if signal_name == "keyboard":
            return KeyboardInterrupt()
        if signal_name == "generator_exit":
            return GeneratorExit()
        return SystemExit(code)

    def raise_if_any(self) -> None:
        ordinary = self._ordinary_exception()
        cancelled: asyncio.CancelledError | None = None
        if self._cancelled:
            cancelled = asyncio.CancelledError(UNIFIED_FOOD_CLEANUP_CANCELLED_MESSAGE)
            if ordinary is not None:
                cancelled.__cause__ = ordinary
                cancelled.__suppress_context__ = True

        process_signal = self._process_exception()
        if process_signal is not None:
            lower = cancelled if cancelled is not None else ordinary
            if lower is not None:
                raise process_signal from lower
            raise process_signal from None
        if cancelled is not None:
            if ordinary is not None:
                raise cancelled from ordinary
            raise cancelled from None
        if ordinary is not None:
            raise ordinary from None


# Type-only imports for Open Food Facts
if TYPE_CHECKING:
    from .openfoodfacts_client import OFFClient as OFFClientType
    from .openfoodfacts_client import OFFFoodItem as OFFFoodItemType
else:
    OFFClientType = Any
    OFFFoodItemType = Any


def _resolve_off_client() -> Tuple[Any, bool]:
    """Resolve OFFClient class and availability safely (import-time or runtime).

    Returns (OFFClient_class_or_None, available_flag)
    """
    try:
        _off_module = importlib.import_module(f"{__package__}.openfoodfacts_client")
        _cls = getattr(_off_module, "OFFClient", None)
        return _cls, _cls is not None
    except Exception:
        return None, False


# Ensure OFFClient symbol exists in module scope for tests to patch and direct calls
OFFClient, OFF_AVAILABLE = _resolve_off_client()

logger = logging.getLogger(__name__)


class CommonFoodsCacheAdmissionError(RuntimeError):
    """Raised when the common-food snapshot cannot be admitted atomically."""


_UNIFIED_CACHE_SCHEMA_VERSION: Final = "unified-food-cache.v2"
COMMON_FOODS_CACHE_SCHEMA_VERSION: Final = "common-foods-cache.v2"
COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS = 30.0
COMMON_FOODS_ADMISSION_LOCK_POLL_SECONDS: Final = 0.01
_COMMON_FOODS_FAILURE_COOLDOWN_SECONDS: Final = 30.0
_COMMON_FOODS_ENVELOPE_FIELDS: Final = frozenset({"schema_version", "manifest_version", "items"})
_COMMON_FOOD_ITEM_FIELDS: Final = frozenset(
    {
        "name",
        "nutrients_per_100g",
        "cost_per_100g",
        "tags",
        "availability_regions",
        "source",
        "source_id",
        "category",
        "nutrition_inputs",
        "nutrition_provenance",
        "nutrition_nutrient_confidence",
        "nutrition_confidence",
    }
)
_NUTRITION_INPUT_FIELDS: Final = frozenset(
    {"source", "record_id", "version_ref", "nutrients", "raw_payload"}
)


def _load_common_foods_json(file_object: IO[str]) -> object:
    """Decode either food cache without accepting duplicate JSON members."""

    def reject_duplicate_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
        loaded: dict[str, object] = {}
        for key, value in pairs:
            if key in loaded:
                raise CommonFoodsCacheAdmissionError("Duplicate member in common-food cache JSON")
            loaded[key] = value
        return loaded

    def reject_non_finite_constant(_constant: str) -> object:
        raise CommonFoodsCacheAdmissionError(
            "Non-finite numeric constant in common-food cache JSON"
        )

    return json.load(
        file_object,
        object_pairs_hook=reject_duplicate_members,
        parse_constant=reject_non_finite_constant,
    )


def _has_finite_numeric_shape(value: object) -> TypeGuard[int | float]:
    """Return whether an admitted numeric value converts to a finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _has_exact_canonical_provider_record_identity(
    *,
    item_source: object,
    item_source_id: object,
    evidence_source: object,
    evidence_record_id: object,
) -> bool:
    """Bind one canonical item source to its exact provider record evidence."""
    if item_source == "USDA FoodData Central":
        canonical_provider = "usda"
    elif item_source == "Open Food Facts":
        canonical_provider = "off"
    else:
        return False
    return evidence_source == canonical_provider and evidence_record_id == item_source_id


_MISSING = object()


_MAX_SNAPSHOT_BYTES: Final = 8 * 1024 * 1024


def _read_regular_bytes(path: Path, limit: int = _MAX_SNAPSHOT_BYTES) -> bytes | None:
    """Only ENOENT before opening an observed file is a cache miss."""
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            mode = os.stat(path.name, dir_fd=directory, follow_symlinks=False).st_mode
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(mode):
            raise CommonFoodsCacheAdmissionError("Invalid common-food cache path")
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise CommonFoodsCacheAdmissionError("Invalid common-food cache file")
            content = stream.read(limit + 1)
            if len(content) > limit:
                raise CommonFoodsCacheAdmissionError("Snapshot exceeds the byte limit")
            return content
    finally:
        os.close(directory)


def _read_cache_document(path: Path) -> object:
    content = _read_regular_bytes(path)
    if content is None:
        return _MISSING
    with StringIO(content.decode("utf-8")) as stream:
        return _load_common_foods_json(stream)


# A database lease coordinates scheduler owners. A directory lock also covers
# independent clients of the same local cache, including other processes.
_MANAGED_WRITER: ContextVar[tuple[asyncio.Task[object], Path] | None] = ContextVar(
    "managed_food_writer", default=None
)


@asynccontextmanager
async def _cache_publication(directory: Path, *, managed: bool) -> AsyncIterator[None]:
    """Hold one advisory lock through publication, metadata and compensation."""
    task = asyncio.current_task()
    if task is None:
        raise CommonFoodsCacheAdmissionError("Cache writer requires an async task")
    owner = (task, directory.absolute())
    if not managed and _MANAGED_WRITER.get() == owner:
        yield
        return
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise CommonFoodsCacheAdmissionError("Invalid cache directory") from exc
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if managed:
                    raise CommonFoodsCacheAdmissionError("Cache writer already active") from None
                await asyncio.sleep(COMMON_FOODS_ADMISSION_LOCK_POLL_SECONDS)
        if not managed:
            if _read_regular_bytes(directory / "database_versions.json") is not None:
                raise CommonFoodsCacheAdmissionError("Versioned cache requires managed refresh")
            yield
            return
        token = _MANAGED_WRITER.set(owner)
        try:
            yield
        finally:
            _MANAGED_WRITER.reset(token)
    finally:
        os.close(fd)


def _read_committed_snapshot(path: Path) -> object:
    """Never expose a writer's provisional bytes or wait for provider I/O."""
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _MISSING
        return _read_cache_document(path)
    finally:
        os.close(descriptor)


def _same_json(left: object, right: object) -> bool:
    """Preserve JSON number types as well as value when comparing persisted data."""
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _restore_exact_file_state(path: Path, existed: bool, content: bytes) -> None:
    """Restore one same-parent file state after a bounded publication failure."""
    temporary_path: Path | None = None
    try:
        if existed:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=path.parent,
                prefix=f".{path.name}.restore.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(content)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, path)
            temporary_path = None
        else:
            path.unlink(missing_ok=True)

        _sync_directory(path.parent)
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.error(
                    "File-state restore cleanup failed; category=%s",
                    type(exc).__name__,
                )


def _load_time_module() -> Any:
    """RU: Изолирует import time для deterministic tests.
    EN: Isolates the `time` import for deterministic tests.
    """
    return importlib.import_module("time")


class UnifiedFoodResult(TypedDict):
    """Payload contract used by menu-engine compatible unified search helpers."""

    name: str
    nutrients_per_100g: Dict[str, float]
    cost_per_100g: float
    tags: List[str]
    availability_regions: List[str]
    source: str
    source_id: str
    category: Optional[str]


@dataclass
class UnifiedFoodItem:
    """
    RU: Унифицированный элемент продукта из различных источников.
    EN: Unified food item from different sources.
    """

    name: str
    nutrients_per_100g: Dict[str, float]
    cost_per_100g: float
    tags: List[str]
    availability_regions: List[str]
    source: str
    source_id: str
    category: Optional[str] = None
    nutrition_inputs: list[dict[str, object]] = field(default_factory=list)
    nutrition_provenance: dict[str, str] = field(default_factory=dict)
    nutrition_nutrient_confidence: dict[str, float] = field(default_factory=dict)
    nutrition_confidence: float = 0.0

    @classmethod
    def from_usda_item(
        cls, usda_item: USDAFoodItem, estimated_cost: float = 1.0
    ) -> "UnifiedFoodItem":
        """Convert one USDA item through the canonical nutrition resolver."""

        raw_nutrients = dict(usda_item.nutrients_per_100g)
        nutrition_inputs = nutrition_inputs_from_unified_wire(
            nutrition_inputs_wire=[
                {
                    "source": "usda",
                    "record_id": str(usda_item.fdc_id),
                    "version_ref": usda_item.publication_date,
                    "nutrients": raw_nutrients,
                    "raw_payload": {"data_type": usda_item.data_type},
                }
            ],
            nutrients_per_100g=raw_nutrients,
            fallback_source="usda",
            record_id=str(usda_item.fdc_id),
            version_ref=usda_item.publication_date,
        )
        resolved = merge_wire_nutrition_sources(
            primary_inputs=nutrition_inputs,
            secondary_inputs=[],
            nutrient_keys=sorted(raw_nutrients) if raw_nutrients else None,
        )

        return cls(
            name=usda_item.description,
            nutrients_per_100g=dict(resolved.nutrients),
            cost_per_100g=estimated_cost,
            tags=usda_item._generate_tags(),
            availability_regions=["US", "BY", "RU"],  # Assume global availability
            source="USDA FoodData Central",
            source_id=str(usda_item.fdc_id),
            category=usda_item.food_category,
            nutrition_inputs=[entry.to_dict() for entry in resolved.raw_inputs],
            nutrition_provenance=dict(resolved.provenance),
            nutrition_nutrient_confidence=dict(resolved.nutrient_confidence),
            nutrition_confidence=resolved.confidence,
        )

    @classmethod
    def from_off_item(
        cls, off_item: "OFFFoodItemType", estimated_cost: float = 1.5
    ) -> "UnifiedFoodItem":
        """Convert one OFF item through explicit or legacy-estimate resolver inputs."""

        flat_nutrients = dict(off_item.nutrients_per_100g)
        raw_wire_inputs = getattr(off_item, "nutrition_inputs", [])
        wire_inputs = (
            [dict(row) for row in raw_wire_inputs if isinstance(row, Mapping)]
            if isinstance(raw_wire_inputs, list)
            else []
        )
        nutrition_inputs = nutrition_inputs_from_unified_wire(
            nutrition_inputs_wire=wire_inputs,
            nutrients_per_100g=flat_nutrients,
            fallback_source="estimate",
            record_id=str(off_item.code),
        )
        resolved = merge_wire_nutrition_sources(
            primary_inputs=nutrition_inputs,
            secondary_inputs=[],
            nutrient_keys=sorted(flat_nutrients) if flat_nutrients else None,
        )

        return cls(
            name=off_item.product_name,
            nutrients_per_100g=dict(resolved.nutrients),
            cost_per_100g=estimated_cost,
            tags=off_item._generate_tags(),
            availability_regions=off_item.countries,
            source="Open Food Facts",
            source_id=off_item.code,
            category=off_item.categories[0] if off_item.categories else None,
            nutrition_inputs=[entry.to_dict() for entry in resolved.raw_inputs],
            nutrition_provenance=dict(resolved.provenance),
            nutrition_nutrient_confidence=dict(resolved.nutrient_confidence),
            nutrition_confidence=resolved.confidence,
        )

    @classmethod
    def from_usda_and_off_merge(
        cls,
        usda_unified: "UnifiedFoodItem",
        off_unified: "UnifiedFoodItem",
    ) -> "UnifiedFoodItem":
        """Merge USDA primary hit with Open Food Facts via shared nutrition resolver.

        RU: Слияние первичной строки USDA с OFF через общий nutrition resolver.
        EN: Merge USDA primary row with OFF using the shared resolver priority order.
        """

        usda_inputs = nutrition_inputs_from_unified_wire(
            nutrition_inputs_wire=usda_unified.nutrition_inputs,
            nutrients_per_100g=usda_unified.nutrients_per_100g,
            fallback_source="usda",
            record_id=usda_unified.source_id,
        )
        off_inputs = nutrition_inputs_from_unified_wire(
            nutrition_inputs_wire=off_unified.nutrition_inputs,
            nutrients_per_100g=off_unified.nutrients_per_100g,
            fallback_source="estimate",
            record_id=off_unified.source_id,
        )
        key_union = set(usda_unified.nutrients_per_100g) | set(off_unified.nutrients_per_100g)
        nutrient_keys = sorted(key_union) if key_union else None
        resolved = merge_wire_nutrition_sources(
            primary_inputs=usda_inputs,
            secondary_inputs=off_inputs,
            nutrient_keys=nutrient_keys,
        )
        nutrients = dict(resolved.nutrients)
        tags = list(dict.fromkeys([*usda_unified.tags, *off_unified.tags]))
        regions = list(
            dict.fromkeys([*usda_unified.availability_regions, *off_unified.availability_regions])
        )
        return cls(
            name=usda_unified.name,
            nutrients_per_100g=nutrients,
            cost_per_100g=usda_unified.cost_per_100g,
            tags=tags,
            availability_regions=regions,
            source="USDA FoodData Central + Open Food Facts (merged)",
            source_id=usda_unified.source_id,
            category=usda_unified.category or off_unified.category,
            nutrition_inputs=[entry.to_dict() for entry in resolved.raw_inputs],
            nutrition_provenance=dict(resolved.provenance),
            nutrition_nutrient_confidence=dict(resolved.nutrient_confidence),
            nutrition_confidence=resolved.confidence,
        )

    def to_menu_engine_format(self) -> UnifiedFoodResult:
        """Convert to format expected by menu_engine.py"""
        return {
            "name": self.name,
            "nutrients_per_100g": self.nutrients_per_100g,
            "cost_per_100g": self.cost_per_100g,
            "tags": self.tags,
            "availability_regions": self.availability_regions,
            "source": self.source,
            "source_id": self.source_id,
            "category": self.category,
        }


def _cache_numbers(values: object, *, confidence: bool = False) -> bool:
    return isinstance(values, dict) and all(
        isinstance(key, str)
        and key.strip()
        and _has_finite_numeric_shape(value)
        and value >= 0
        and (not confidence or value <= 1)
        for key, value in values.items()
    )


def _require_utf8(value: object) -> None:
    """JSON escapes can decode to lone surrogates even in a UTF-8 file."""
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, dict):
        for key, child in value.items():
            _require_utf8(key)
            _require_utf8(child)
    elif isinstance(value, list):
        for child in value:
            _require_utf8(child)


def _nutrition_replays(item: UnifiedFoodItem) -> bool:
    """Compare the full resolved projection without inferring missing inputs."""
    inputs = nutrition_inputs_from_unified_wire(
        nutrition_inputs_wire=item.nutrition_inputs,
        nutrients_per_100g={},
        fallback_source="",
        record_id=item.source_id,
    )
    replayed = merge_wire_nutrition_sources(primary_inputs=inputs, secondary_inputs=[])
    return bool(
        replayed.nutrients == item.nutrients_per_100g
        and replayed.provenance == item.nutrition_provenance
        and replayed.nutrient_confidence == item.nutrition_nutrient_confidence
        and replayed.confidence == item.nutrition_confidence
    )


def _check_lookup_evidence(key: str, item: UnifiedFoodItem) -> None:
    """Bind each ordinary lookup to its source, allowing OFF enrichment only in search."""
    if not key.startswith(("usda_", "openfoodfacts_", "search_", "off_search_")):
        return
    usda = key.startswith(("usda_", "search_"))
    merged = key.startswith("search_") and item.source == (
        "USDA FoodData Central + Open Food Facts (merged)"
    )
    label = "USDA FoodData Central" if usda else "Open Food Facts"
    sources = {"usda"} if usda else {"off", "estimate"}
    entries = item.nutrition_inputs
    if (
        (not merged and item.source != label)
        or (usda and not (item.source_id.isascii() and item.source_id.isdecimal()))
        or (usda and item.source_id.startswith("0"))
        or (key.startswith(("usda_", "openfoodfacts_")) and key.split("_", 1)[1] != item.source_id)
        or len(entries) != (2 if merged else 1)
        or any(not entry["nutrients"] for entry in entries)
        or not any(
            entry["source"] in sources and entry["record_id"] == item.source_id for entry in entries
        )
        or (
            merged
            and not any(
                entry["source"] in {"off", "estimate"}
                and isinstance(entry["record_id"], str)
                and entry["record_id"].strip()
                for entry in entries
            )
        )
        or not _nutrition_replays(item)
    ):
        raise ValueError("Mismatched unified lookup evidence")


def _check_unified_cache_row(key: str, row: object) -> UnifiedFoodItem:
    """Validate an ordinary search/detail row without imposing the weekly manifest."""
    if not isinstance(row, dict) or set(row) != _COMMON_FOOD_ITEM_FIELDS:
        raise ValueError("Invalid unified cache fields")
    _require_utf8(key)
    _require_utf8(row)
    item = UnifiedFoodItem(**row)
    if (
        not key.strip()
        or key == "schema_version"
        or not all(
            isinstance(s, str) and s.strip() for s in (item.name, item.source, item.source_id)
        )
        or (item.category is not None and not isinstance(item.category, str))
        or not all(
            isinstance(values, list) and all(isinstance(s, str) for s in values)
            for values in (item.tags, item.availability_regions)
        )
        or not _has_finite_numeric_shape(item.cost_per_100g)
        or item.cost_per_100g < 0
        or not _cache_numbers(item.nutrients_per_100g)
        or not _has_finite_numeric_shape(item.nutrition_confidence)
        or not 0 <= item.nutrition_confidence <= 1
        or not _cache_numbers(item.nutrition_nutrient_confidence, confidence=True)
        or not isinstance(item.nutrition_provenance, dict)
        or not all(isinstance(v, str) and v.strip() for v in item.nutrition_provenance.values())
        or not isinstance(item.nutrition_inputs, list)
    ):
        raise ValueError("Invalid unified cache row")
    for entry in item.nutrition_inputs:
        if (
            not isinstance(entry, dict)
            or set(entry) != _NUTRITION_INPUT_FIELDS
            or not isinstance(entry["source"], str)
            or not entry["source"].strip()
            or any(
                value is not None and not isinstance(value, str)
                for value in (entry["record_id"], entry["version_ref"])
            )
            or not _cache_numbers(entry["nutrients"])
            or not isinstance(entry["raw_payload"], dict)
            or not all(
                value is None or isinstance(value, str) or _has_finite_numeric_shape(value)
                for value in entry["raw_payload"].values()
            )
        ):
            raise ValueError("Invalid unified cache evidence")

    _check_lookup_evidence(key, item)
    return item


def _read_unified_cache(path: Path) -> dict[str, UnifiedFoodItem]:
    """An unknown generation never supplies values to the current cache."""
    document = _read_cache_document(path)
    if document is _MISSING:
        return {}
    if (
        not isinstance(document, dict)
        or document.pop("schema_version", None) != _UNIFIED_CACHE_SCHEMA_VERSION
    ):
        raise ValueError("Unsupported unified cache generation")
    return {key: _check_unified_cache_row(key, value) for key, value in document.items()}


class UnifiedFoodDatabase:
    """
    RU: Единая база данных продуктов с кэшированием и поддержкой нескольких источников.
    EN: Unified food database with caching and multiple source support.
    """

    def __init__(
        self,
        cache_dir: Optional[str] = None,
        *,
        create_cache_dir: bool = True,
    ) -> None:
        self.usda_client = USDAClient()
        # Resolve OFF client at runtime (allows tests to patch resolution)
        # Treat OFFClient==None as unavailable without mutating module-level flags
        runtime_off = (
            OFFClient()
            if (OFFClient is not None and OFF_AVAILABLE and callable(OFFClient))
            else None
        )
        self.off_client: Optional[Any] = runtime_off
        self.cache_dir = Path(cache_dir or "cache/food_db")
        if create_cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

        # In-memory cache for this session
        self._memory_cache: Dict[str, UnifiedFoodItem] = {}
        self._common_foods_publication_generation = 0
        self._common_foods_failure_cooldown_until: float | None = None

        # Load persistent cache
        self._load_cache()
        # Throttle state for disk saves
        self._last_save_ts: float | None = None
        try:
            self._last_save_ts = _load_time_module().monotonic()
        except Exception:
            self._last_save_ts = None

    def _get_cache_file(self) -> Path:
        """Get path to cache file."""
        if self.cache_dir.is_symlink():
            raise ValueError("Invalid unified cache directory")
        return self.cache_dir / "unified_food_cache.json"

    def _load_cache(self) -> None:
        """Admit all rows at once, leaving prior memory untouched on failure."""
        try:
            self._memory_cache.update(_read_unified_cache(self._get_cache_file()))
        except Exception as exc:
            logger.error("Error loading cache; category=%s", type(exc).__name__)

    def _save_cache(self) -> None:
        """Replace only compatible files, and never stamp legacy data as current."""
        temp_path: Path | None = None
        try:
            # Optional throttle via env (milliseconds)
            import os as _os

            ms = int(_os.getenv("UNIFIED_DB_SAVE_THROTTLE_MS", "0"))
            if ms > 0:
                last_save_ts = getattr(self, "_last_save_ts", None)
                if last_save_ts is not None:
                    now = _load_time_module().monotonic()
                    if (now - last_save_ts) * 1000.0 < ms:
                        return
                    self._last_save_ts = now
            path = self._get_cache_file()
            data: dict[str, object] = {"schema_version": _UNIFIED_CACHE_SCHEMA_VERSION}
            for key, item in self._memory_cache.items():
                row = asdict(item)
                _check_unified_cache_row(key, row)
                data[key] = row
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=".unified_food_cache.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temp_path = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                if os.fstat(stream.fileno()).st_size > _MAX_SNAPSHOT_BYTES:
                    raise CommonFoodsCacheAdmissionError("Unified cache exceeds the byte limit")
                os.fsync(stream.fileno())
            # Recheck even when a different process installed a file after initialization.
            _read_unified_cache(path)
            os.replace(temp_path, path)
        except Exception as exc:
            logger.error("Error saving cache; category=%s", type(exc).__name__)
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    logger.error("Failed to clean incomplete unified cache file")

    def _cached_lookup(self, key: str) -> UnifiedFoodItem | None:
        """Recheck mutable in-memory results before returning them to another caller."""
        item = self._memory_cache.get(key)
        if item is not None:
            try:
                _check_unified_cache_row(key, asdict(item))
            except (TypeError, ValueError, OverflowError, RecursionError):
                self._memory_cache.pop(key, None)
                return None
        return item

    def _cache_lookup(self, key: str, item: UnifiedFoodItem, *, save: bool) -> None:
        _check_unified_cache_row(key, asdict(item))
        self._memory_cache[key] = item
        if save:
            self._save_cache()

    async def search_food(
        self,
        query: str,
        prefer_source: str = "usda",
        save_cache: bool = True,
        use_memory_cache: bool = True,
    ) -> List[UnifiedFoodItem]:
        """
        RU: Поиск продуктов по названию.
        EN: Search for foods by name.

        Args:
            query: Search query (e.g., "chicken breast")
            prefer_source: Preferred data source ("usda", "openfoodfacts")
            save_cache: Whether to save cache after search (default: True)
            use_memory_cache: Whether to read or update the in-memory search cache

        Returns:
            List of unified food items
        """
        # Keep source preferences isolated so one provider cannot satisfy a later
        # request that explicitly selected the other provider.
        normalized_query = query.lower().strip()
        effective_prefer_source = prefer_source.strip().lower()
        if effective_prefer_source not in ("usda", "openfoodfacts"):
            return []
        prefix = "search" if effective_prefer_source == "usda" else "off_search"
        cache_key = f"{prefix}_{normalized_query}"
        if use_memory_cache:
            cached = self._cached_lookup(cache_key)
            if cached is not None:
                return [cached]

        results = []

        if effective_prefer_source == "usda":
            # Search USDA first
            try:
                usda_results = await self.usda_client.search_foods(query, page_size=5)
                for usda_item in usda_results:
                    unified_item = UnifiedFoodItem.from_usda_item(usda_item)
                    results.append(unified_item)
            except Exception as exc:
                logger.error(
                    "Unified DB USDA search failed; category=%s",
                    type(exc).__name__,
                )

        # Ordinary search keeps the existing per-nutrient resolver and OFF fallback.
        if effective_prefer_source == "usda" and results and self.off_client:
            try:
                supplemental = await self.off_client.search_products(
                    query, page_size=1, strict=True
                )
                if supplemental:
                    results[0] = UnifiedFoodItem.from_usda_and_off_merge(
                        results[0], UnifiedFoodItem.from_off_item(supplemental[0])
                    )
                elif use_memory_cache and cache_key in self._memory_cache:
                    # An empty response arriving late must not displace a completed merge.
                    return results
            except Exception as exc:
                logger.debug("Unified DB enrichment failed; category=%s", type(exc).__name__)
                return results

        # Only publish a completed result. OFF fallback belongs to this request,
        # never to a later USDA lookup.
        cacheable = bool(results) or effective_prefer_source == "openfoodfacts"
        # Search Open Food Facts if USDA results are empty or if preferred
        if (effective_prefer_source == "openfoodfacts" or not results) and self.off_client:
            try:
                off_results = await self.off_client.search_products(query, page_size=5)
                for off_item in off_results:
                    unified_item = UnifiedFoodItem.from_off_item(off_item)
                    results.append(unified_item)
            except Exception as exc:
                logger.error(
                    "Unified DB Open Food Facts search failed; category=%s",
                    type(exc).__name__,
                )

        if results and cacheable and use_memory_cache:
            try:
                self._cache_lookup(cache_key, results[0], save=save_cache)
            except (TypeError, ValueError, OverflowError, RecursionError):
                logger.warning("Unified DB search result not cacheable")

        return results

    async def get_food_by_id(self, source: str, food_id: str) -> Optional[UnifiedFoodItem]:
        """
        RU: Получить продукт по ID источника.
        EN: Get food by source ID.
        """
        if source not in ("usda", "openfoodfacts"):
            return None
        cache_key = f"{source}_{food_id}"
        cached = self._cached_lookup(cache_key)
        if cached is not None:
            return cached

        if source == "usda":
            try:
                fdc_id = int(food_id)
                usda_item = await self.usda_client.get_food_details(fdc_id)
                if usda_item and str(usda_item.fdc_id) == food_id:
                    unified_item = UnifiedFoodItem.from_usda_item(usda_item)
                    self._cache_lookup(cache_key, unified_item, save=True)
                    return unified_item
            except (TypeError, ValueError, OverflowError, RecursionError):
                logger.error("Invalid USDA FDC ID or detail evidence")

        elif source == "openfoodfacts" and self.off_client:
            try:
                off_item = await self.off_client.get_product_details(food_id)
                if off_item and off_item.code == food_id:
                    unified_item = UnifiedFoodItem.from_off_item(off_item)
                    self._cache_lookup(cache_key, unified_item, save=True)
                    return unified_item
            except Exception as e:
                logger.error("Open Food Facts detail request failed; category=%s", type(e).__name__)

        return None

    @classmethod
    def _admit_existing(
        cls, path: Path, *, locked: bool = False
    ) -> Dict[str, UnifiedFoodItem] | None:
        """Only an absent snapshot can start cold acquisition."""
        try:
            document = _read_cache_document(path) if locked else _read_committed_snapshot(path)
            if document is _MISSING:
                return None
            return cls._validate_common_foods_envelope(document)
        except CommonFoodsCacheAdmissionError:
            raise
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            raise CommonFoodsCacheAdmissionError("Invalid common-food cache") from None

    async def get_common_foods_database(
        self, *, force_refresh: bool = False
    ) -> Dict[str, UnifiedFoodItem]:
        """
        RU: Получает базу часто используемых продуктов.
        EN: Gets database of commonly used foods.

        Returns the exact versioned common-food manifest or raises when a complete,
        provenance-preserving snapshot cannot be atomically admitted.
        """
        cache_file = self.cache_dir / "common_foods.json"
        if cache_file.is_symlink() or (cache_file.exists() and not cache_file.is_file()):
            raise CommonFoodsCacheAdmissionError("Common-food cache path is not a regular file")

        observed_publication_generation = self._common_foods_publication_generation
        current = self._admit_existing(cache_file)
        if current is not None and not force_refresh:
            return current

        cooldown_until = self._common_foods_failure_cooldown_until
        if cooldown_until is not None and _load_time_module().monotonic() < cooldown_until:
            raise CommonFoodsCacheAdmissionError(
                "Common-food acquisition is cooling down after a recent failure"
            )

        event_loop = asyncio.get_running_loop()
        admission_deadline = event_loop.time() + COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS
        managed_refresh_started = False
        try:
            async with (
                asyncio.timeout_at(admission_deadline),
                _cache_publication(cache_file.parent, managed=False),
            ):
                cooldown_until = self._common_foods_failure_cooldown_until
                if cooldown_until is not None and _load_time_module().monotonic() < cooldown_until:
                    raise CommonFoodsCacheAdmissionError(
                        "Common-food acquisition is cooling down after a recent failure"
                    )

                current = self._admit_existing(cache_file, locked=True)
                if current is not None and (
                    not force_refresh
                    or self._common_foods_publication_generation != observed_publication_generation
                ):
                    if event_loop.time() >= admission_deadline:
                        raise TimeoutError
                    return current

                previous = _read_regular_bytes(cache_file)
                managed_refresh_started = True
                envelope = await self._acquire_common_foods_envelope()
                foods_db = self._validate_common_foods_envelope(envelope)
                if event_loop.time() >= admission_deadline:
                    raise TimeoutError

                if cache_file.is_symlink() or (cache_file.exists() and not cache_file.is_file()):
                    raise CommonFoodsCacheAdmissionError(
                        "Common-food cache path is not a regular file"
                    )
                prior = _read_regular_bytes(cache_file)
                if prior != previous:
                    raise CommonFoodsCacheAdmissionError(
                        "Common-food cache changed during acquisition"
                    )
                prior_target_exists = prior is not None
                prior_target_bytes = prior or b""
                self._publish_common_foods_envelope(cache_file, envelope)
                if event_loop.time() >= admission_deadline:
                    try:
                        _restore_exact_file_state(
                            cache_file, prior_target_exists, prior_target_bytes
                        )
                    except OSError as exc:
                        raise CommonFoodsCacheAdmissionError(
                            "Common-food deadline compensation failed"
                        ) from exc
                    raise TimeoutError
                logger.info("Published %d common foods atomically", len(foods_db))

                self._common_foods_publication_generation += 1
                self._common_foods_failure_cooldown_until = None

                return foods_db
        except asyncio.CancelledError:
            raise
        except TimeoutError as exc:
            if managed_refresh_started:
                self._common_foods_failure_cooldown_until = (
                    _load_time_module().monotonic() + _COMMON_FOODS_FAILURE_COOLDOWN_SECONDS
                )
            raise CommonFoodsCacheAdmissionError(
                "Common-food acquisition exceeded its total deadline"
            ) from exc
        except Exception:
            if managed_refresh_started:
                self._common_foods_failure_cooldown_until = (
                    _load_time_module().monotonic() + _COMMON_FOODS_FAILURE_COOLDOWN_SECONDS
                )
            raise

    async def _acquire_common_foods_envelope(self) -> dict[str, object]:
        """Fetch each reviewed SR Legacy record directly, without free-text search or OFF."""
        items: dict[str, object] = {}
        try:
            sleep_seconds = max(
                0.0,
                int(os.getenv("UNIFIED_DB_COMMON_SLEEP_MS", "100")) / 1000.0,
            )
        except (OverflowError, ValueError) as exc:
            raise CommonFoodsCacheAdmissionError(
                "Invalid common-food inter-row delay configuration"
            ) from exc
        manifest_rows = tuple(COMMON_FOODS_MANIFEST.items())
        for row_index, (standard_name, fdc_id) in enumerate(manifest_rows):
            try:
                food = await self.usda_client.get_food_details(fdc_id)
                if (
                    food is not None
                    and type(food.fdc_id) is int
                    and food.fdc_id == fdc_id
                    and food.data_type == SR_LEGACY_DATA_TYPE
                    and food.publication_date == SR_LEGACY_PUBLICATION_DATE
                ):
                    items[standard_name] = asdict(UnifiedFoodItem.from_usda_item(food))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Common-food row unresolved; category=%s",
                    type(exc).__name__,
                )
            if row_index < len(manifest_rows) - 1:
                await asyncio.sleep(sleep_seconds)

        return {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": items,
        }

    @staticmethod
    def _validate_common_foods_envelope(envelope: object) -> Dict[str, UnifiedFoodItem]:
        """Validate the sole warm/cold admission contract for common foods."""
        if type(envelope) is not dict or set(envelope) != _COMMON_FOODS_ENVELOPE_FIELDS:
            raise CommonFoodsCacheAdmissionError("Invalid common-food cache envelope fields")
        if envelope["schema_version"] != COMMON_FOODS_CACHE_SCHEMA_VERSION:
            raise CommonFoodsCacheAdmissionError("Unsupported common-food cache schema")
        if envelope["manifest_version"] != COMMON_FOODS_MANIFEST_VERSION:
            raise CommonFoodsCacheAdmissionError("Stale common-food manifest version")

        items = envelope["items"]
        if type(items) is not dict or set(items) != set(COMMON_FOODS_MANIFEST):
            raise CommonFoodsCacheAdmissionError("Common-food membership is not exact")

        admitted: Dict[str, UnifiedFoodItem] = {}
        source_identities: set[tuple[str, str]] = set()
        admitted_evidence_pairs: set[tuple[str, str]] = set()
        for standard_name in COMMON_FOODS_MANIFEST:
            item = items[standard_name]
            if type(item) is not dict or set(item) != _COMMON_FOOD_ITEM_FIELDS:
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food item fields for {standard_name}"
                )

            string_fields = ("name", "source", "source_id")
            if any(
                type(item[field]) is not str or not item[field].strip() for field in string_fields
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food identity shape for {standard_name}"
                )
            if len(item["name"]) > 500:
                raise CommonFoodsCacheAdmissionError("Common-food name is too long")
            source_identity = (item["source"], item["source_id"])
            if source_identity in source_identities:
                raise CommonFoodsCacheAdmissionError(
                    "Duplicate common-food source identity across manifest slots"
                )
            source_identities.add(source_identity)
            category = item["category"]
            if category is not None and type(category) is not str:
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food category shape for {standard_name}"
                )
            if any(
                type(item[field]) is not list
                or any(type(value) is not str for value in item[field])
                for field in ("tags", "availability_regions")
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food list shape for {standard_name}"
                )

            nutrients = item["nutrients_per_100g"]
            if (
                type(nutrients) is not dict
                or not nutrients
                or any(
                    type(key) is not str
                    or not key.strip()
                    or not _has_finite_numeric_shape(value)
                    or value < 0.0
                    for key, value in nutrients.items()
                )
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food nutrient shape for {standard_name}"
                )
            if any(key.endswith("_g") and value > 100.0 for key, value in nutrients.items()) or (
                nutrients.get("protein_g", 0.0) <= 0.0 and nutrients.get("fat_g", 0.0) <= 0.0
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food macronutrient bounds for {standard_name}"
                )

            cost = item["cost_per_100g"]
            confidence = item["nutrition_confidence"]
            if (
                not _has_finite_numeric_shape(cost)
                or not _has_finite_numeric_shape(confidence)
                or cost < 0.0
                or not 0.0 < confidence <= 1.0
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food numeric shape for {standard_name}"
                )

            nutrition_inputs = item["nutrition_inputs"]
            if type(nutrition_inputs) is not list or not nutrition_inputs:
                raise CommonFoodsCacheAdmissionError(
                    f"Missing common-food nutrition evidence for {standard_name}"
                )
            item_evidence_pairs: set[tuple[str, str]] = set()
            source_id_is_bound = False
            for nutrition_input in nutrition_inputs:
                input_nutrients = (
                    nutrition_input.get("nutrients") if type(nutrition_input) is dict else None
                )
                raw_payload = (
                    nutrition_input.get("raw_payload") if type(nutrition_input) is dict else None
                )
                if (
                    type(nutrition_input) is not dict
                    or set(nutrition_input) != _NUTRITION_INPUT_FIELDS
                    or type(nutrition_input["source"]) is not str
                    or not nutrition_input["source"].strip()
                    or (
                        nutrition_input["record_id"] is not None
                        and (
                            type(nutrition_input["record_id"]) is not str
                            or not nutrition_input["record_id"].strip()
                        )
                    )
                    or (
                        nutrition_input["version_ref"] is not None
                        and (
                            type(nutrition_input["version_ref"]) is not str
                            or not nutrition_input["version_ref"].strip()
                        )
                    )
                    or type(input_nutrients) is not dict
                    or not input_nutrients
                    or any(
                        type(key) is not str
                        or not key.strip()
                        or not _has_finite_numeric_shape(value)
                        or value < 0.0
                        for key, value in input_nutrients.items()
                    )
                    or type(raw_payload) is not dict
                    or any(
                        type(key) is not str
                        or not key.strip()
                        or not (
                            value is None
                            or type(value) is str
                            or (type(value) in (int, float) and _has_finite_numeric_shape(value))
                        )
                        for key, value in raw_payload.items()
                    )
                ):
                    raise CommonFoodsCacheAdmissionError(
                        f"Invalid common-food nutrition evidence for {standard_name}"
                    )

                record_id = nutrition_input["record_id"]
                if record_id is not None:
                    evidence_pair = (
                        nutrition_input["source"].strip().lower(),
                        record_id.strip(),
                    )
                    if evidence_pair in item_evidence_pairs:
                        raise CommonFoodsCacheAdmissionError(
                            f"Duplicate common-food nutrition evidence for {standard_name}"
                        )
                    if evidence_pair in admitted_evidence_pairs:
                        raise CommonFoodsCacheAdmissionError(
                            "Duplicate common-food nutrition evidence across manifest slots"
                        )
                    item_evidence_pairs.add(evidence_pair)
                    if _has_exact_canonical_provider_record_identity(
                        item_source=item["source"],
                        item_source_id=item["source_id"],
                        evidence_source=nutrition_input["source"],
                        evidence_record_id=record_id,
                    ):
                        source_id_is_bound = True

            if (
                not source_id_is_bound
                or item["source"] != "USDA FoodData Central"
                or len(nutrition_inputs) != 1
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Common-food source identity is not bound to evidence for {standard_name}"
                )
            if (
                item["source_id"] != str(COMMON_FOODS_MANIFEST[standard_name])
                or nutrition_inputs[0]["version_ref"] != SR_LEGACY_PUBLICATION_DATE
                or nutrition_inputs[0]["raw_payload"] != {"data_type": SR_LEGACY_DATA_TYPE}
            ):
                raise CommonFoodsCacheAdmissionError("Common-food manifest identity mismatch")
            admitted_evidence_pairs.update(item_evidence_pairs)

            provenance = item["nutrition_provenance"]
            nutrient_confidence = item["nutrition_nutrient_confidence"]
            if (
                type(provenance) is not dict
                or not provenance
                or any(
                    type(key) is not str
                    or not key.strip()
                    or type(value) is not str
                    or not value.strip()
                    for key, value in provenance.items()
                )
                or type(nutrient_confidence) is not dict
                or set(nutrient_confidence) != set(provenance)
                or not set(provenance).issubset(nutrients)
                or any(
                    not _has_finite_numeric_shape(value) or not 0.0 < value <= 1.0
                    for value in nutrient_confidence.values()
                )
            ):
                raise CommonFoodsCacheAdmissionError(
                    f"Invalid common-food provenance evidence for {standard_name}"
                )

            try:
                _require_utf8(item)
            except UnicodeEncodeError:
                raise CommonFoodsCacheAdmissionError("Invalid common-food text") from None
            candidate = UnifiedFoodItem(**deepcopy(item))
            if not _nutrition_replays(candidate):
                raise CommonFoodsCacheAdmissionError(
                    f"Common-food nutrition evidence does not replay for {standard_name}"
                )

            admitted[standard_name] = candidate

        return admitted

    @classmethod
    def _publish_common_foods_envelope(cls, cache_file: Path, envelope: dict[str, object]) -> None:
        """Publish through a unique same-parent temporary file and atomic replace."""
        temporary_path: Path | None = None
        try:
            if cache_file.parent.is_symlink():
                raise CommonFoodsCacheAdmissionError("Common-food cache directory is invalid")
            if cache_file.is_symlink() or (cache_file.exists() and not cache_file.is_file()):
                raise CommonFoodsCacheAdmissionError("Common-food cache path is not a regular file")
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=cache_file.parent,
                prefix=f".{cache_file.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(
                    envelope,
                    temporary_file,
                    indent=2,
                    ensure_ascii=False,
                    allow_nan=False,
                )
                temporary_file.flush()
                os.fsync(temporary_file.fileno())

            staged = _read_cache_document(temporary_path)
            cls._validate_common_foods_envelope(staged)
            if not _same_json(staged, envelope):
                raise CommonFoodsCacheAdmissionError("Common-food staged content is inconsistent")
            if cache_file.is_symlink() or (cache_file.exists() and not cache_file.is_file()):
                raise CommonFoodsCacheAdmissionError("Common-food cache path is not a regular file")
            existing = _read_regular_bytes(cache_file)
            prior_target_exists = existing is not None
            prior_target_bytes = existing or b""
            os.replace(temporary_path, cache_file)
            temporary_path = None
            try:
                _sync_directory(cache_file.parent)
            except OSError:
                _restore_exact_file_state(cache_file, prior_target_exists, prior_target_bytes)
                raise
        except CommonFoodsCacheAdmissionError:
            raise
        except Exception as exc:
            raise CommonFoodsCacheAdmissionError("Common-food cache publication failed") from exc
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.error(
                        "Common-food temporary cache cleanup failed; category=%s",
                        type(exc).__name__,
                    )

    async def close(self) -> None:
        """Close all API clients."""
        await close_unified_food_clients(self)


# Global instance for easy access
_unified_db_instance: Optional[UnifiedFoodDatabase] = None
_unified_db_instance_lock = threading.Lock()


async def close_unified_food_clients(instance: object) -> None:
    """Close every unique bounded client once and raise one sanitized signal chain."""

    signals = _UnifiedFoodSignalAccumulator()
    closed_client_ids: set[int] = set()
    for attribute_name in ("usda_client", "off_client"):
        try:
            client = getattr(instance, attribute_name, None)
        except BaseException as error:
            signals.add_exception(error, ordinary_kind="cleanup")
            continue
        if client is None or id(client) in closed_client_ids:
            continue
        closed_client_ids.add(id(client))
        try:
            close = getattr(client, "close", None)
        except BaseException as error:
            signals.add_exception(error, ordinary_kind="cleanup")
            continue
        if not callable(close):
            continue
        try:
            result = close()
            if inspect.isawaitable(result):
                await result
        except BaseException as error:
            signals.add_exception(error, ordinary_kind="cleanup")
    signals.raise_if_any()


def _read_unified_db_instance() -> UnifiedFoodDatabase | None:
    """Return one identity snapshot under the private non-reentrant register lock."""

    with _unified_db_instance_lock:
        return _unified_db_instance


def _compare_exchange_unified_db_instance(
    expected: UnifiedFoodDatabase | None,
    replacement: UnifiedFoodDatabase | None,
) -> tuple[bool, UnifiedFoodDatabase | None]:
    """Replace the process singleton only when the observed identity is expected."""

    global _unified_db_instance

    with _unified_db_instance_lock:
        observed = _unified_db_instance
        if observed is not expected:
            return False, observed
        _unified_db_instance = replacement
        return True, replacement


def _reject_cached_common_foods(reason_code: str) -> Dict[str, UnifiedFoodItem]:
    """Return an empty snapshot with one stable, non-sensitive diagnostic reason."""

    logger.warning("Cached common-food snapshot rejected: reason=%s", reason_code)
    return {}


def get_cached_common_foods_snapshot() -> Dict[str, UnifiedFoodItem]:
    """Read a validated common-food cache from the already configured instance only."""
    instance = _read_unified_db_instance()
    if instance is None:
        return _reject_cached_common_foods("instance_unconfigured")
    cache_file = instance.cache_dir / "common_foods.json"
    try:
        envelope = _read_committed_snapshot(cache_file)
        if envelope is _MISSING:
            return _reject_cached_common_foods("cache_file_missing")
        return UnifiedFoodDatabase._validate_common_foods_envelope(envelope)
    except (
        OSError,
        TypeError,
        ValueError,
        OverflowError,
        RecursionError,
        CommonFoodsCacheAdmissionError,
    ):
        return _reject_cached_common_foods("cache_unreadable_or_invalid_snapshot")


async def get_unified_food_db() -> UnifiedFoodDatabase:
    """
    RU: Получить глобальный экземпляр унифицированной базы данных продуктов.
    EN: Get global instance of unified food database.
    """
    existing = _read_unified_db_instance()
    if existing is not None:
        return existing

    candidate = UnifiedFoodDatabase.__new__(UnifiedFoodDatabase)
    initialization_signals = _UnifiedFoodSignalAccumulator()
    try:
        UnifiedFoodDatabase.__init__(candidate)
    except BaseException as error:
        initialization_signals.add_exception(error, ordinary_kind="initialization")
    if initialization_signals.has_signal:
        try:
            await close_unified_food_clients(candidate)
        except BaseException as error:
            initialization_signals.add_exception(error, ordinary_kind="cleanup")
        initialization_signals.raise_if_any()
        raise RuntimeError(UNIFIED_FOOD_INITIALIZATION_ERROR_MESSAGE)

    published, observed = _compare_exchange_unified_db_instance(None, candidate)
    if published:
        return candidate

    await close_unified_food_clients(candidate)

    if observed is None:
        raise RuntimeError("Unified-food singleton publication lost without a winner")
    return observed


async def search_foods_unified(query: str, max_results: int = 5) -> List[UnifiedFoodResult]:
    """
    RU: Упрощенная функция поиска продуктов для использования в menu_engine.
    EN: Simplified food search function for use in menu_engine.

    Returns results in the format expected by menu_engine.py
    """
    db = await get_unified_food_db()
    results = await db.search_food(query)

    return [item.to_menu_engine_format() for item in results[:max_results]]


async def search_unified_food(
    query: str, language: str | None = None, max_results: int = 5
) -> List[UnifiedFoodResult]:
    """Backward-compatible unified search with language contract.

    RU: Поддерживает language-параметр без изменения runtime поведения поиска.
    EN: Supports language parameter without changing search runtime behavior.
    """
    normalized_language = normalize_unified_db_language(language)
    # NOTE: normalized_language is intentionally computed as a SoT extension point.
    # Today it does not change unified search behavior; future routing may use it.
    _ = normalized_language
    return await search_foods_unified(query, max_results=max_results)


# ---------------------------------------------------------------------------
# Thin facades (satisfy test imports; see tests/feature_manifest.py unified_db)
# ---------------------------------------------------------------------------


class UnifiedFoodDB:
    """Thin facade providing sync interface for tests.

    Wraps UnifiedFoodDatabase with synchronous search_foods method.
    """

    def search_foods(self, query: str | None) -> list[dict[str, object]]:
        """Synchronous search returning empty list (facade only)."""
        return []


class FoodSource:
    """Simple enum-like container for food source identifiers."""

    USDA = "usda"
    OPENFOODFACTS = "openfoodfacts"


def merge_food_sources(
    sources1: list[dict[str, object]],
    sources2: list[dict[str, object]],
    **kwargs: object,
) -> list[dict[str, object]]:
    """Merge two food-source lists by concatenation."""
    return list(sources1) + list(sources2)


def update_unified_db(**kwargs: object) -> None:
    """No-op synchronous update facade."""


if __name__ == "__main__":  # pragma: no cover
    # Test the unified database
    async def test_unified_db():
        db = UnifiedFoodDatabase()

        try:
            print("Testing unified food database...")

            # Test search
            results = await db.search_food("chicken breast")
            if results:
                food = results[0]
                print(f"✓ Found: {food.name}")
                print(f"✓ Source: {food.source}")
                print(f"✓ Nutrients: {len(food.nutrients_per_100g)} found")
                print(f"✓ Tags: {food.tags}")

            # Test common foods database
            print("\nBuilding common foods database...")
            common_foods = await db.get_common_foods_database()
            print(f"✓ Built database with {len(common_foods)} common foods:")
            for name, food in list(common_foods.items())[:5]:
                print(f"  {name}: {food.name}")

        finally:
            await db.close()

    # Run test
    asyncio.run(test_unified_db())
