"""Bounded synthetic inbox consumer for DatabaseUpdateScheduler rehearsals."""

from __future__ import annotations

import hashlib
import os
import stat
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from .catalog_batch import MAX_BYTES, Batch, Catalog, Frozen, candidate, digest
from .catalog_connection import Receipt
from .catalog_postgres import RehearsalError, Store


class Approved(Frozen):
    """Independent rehearsal allowlist. Only the reviewed control channel may supply it."""

    policy: Literal["foodpg01.synthetic.v1"]
    version: int = Field(gt=0)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Notice:
    version: int
    received: int | None
    last_verified: int | None
    reason: str
    action: str
    rejected_occurrences: int | None = None
    held_identities: int | None = None
    source: str = "synthetic"


def _directory(path: Path) -> Path:
    """Check the configured path before resolution under cooperative provisioning."""
    if ".." in path.parts:
        raise OSError("source_unavailable")
    absolute = path.absolute()
    for component in (*reversed(absolute.parents), absolute):
        if not stat.S_ISDIR(component.lstat().st_mode):
            raise OSError("source_unavailable")
    if absolute.resolve(strict=True) != absolute:
        raise OSError("source_unavailable")
    return absolute


def _present(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise OSError("source_unavailable")
    return True


def _read(path: Path) -> bytes:
    def regular_file(name: str, flags: int) -> int:
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(path, "rb", opener=regular_file) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("source_unavailable")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("input_limit")
    return raw


@dataclass
class Refresh:
    directory: Path
    approvals: Path
    store: Store
    last_verified: int | None = None
    notice: Notice | None = None
    attempts: int = 0

    def _receive(self, version: int) -> Batch | None:
        approved = _directory(self.approvals)
        inbox = _directory(self.directory)
        if (
            approved.is_relative_to(inbox)
            or inbox.is_relative_to(approved)
            or approved.samefile(inbox)
        ):
            raise ValueError("shared_input_authority")
        name = f"synthetic-{version}.json"
        path = approved / name
        delivered = _present(inbox / name)
        if not _present(path):
            if delivered:
                raise ValueError("unapproved_delivery")
            return None
        approval_bytes = _read(path)
        approval = Approved.model_validate_json(approval_bytes)
        if approval_bytes != approval.model_dump_json().encode():
            raise ValueError("approval_drift")
        if not delivered:
            raise OSError("source_unavailable")
        raw = _read(inbox / name)
        if hashlib.sha256(raw).hexdigest() != approval.fingerprint:
            raise ValueError("source_drift")
        batch: Batch = Batch.model_validate_json(raw)
        if (
            batch.source != "synthetic"
            or batch.version != version
            or approval.version != version
            or raw != batch.model_dump_json().encode()
            or tuple(sorted(Counter(r.kind for r in batch.rows).items())) != approval.counts
        ):
            raise ValueError("contract_drift")
        return batch

    def _observe(self, catalog: Catalog | None) -> bool:
        self.attempts = 0
        self.last_verified = catalog.version if catalog else None
        self.notice = None
        if catalog:
            held = sum(source == "synthetic" for source, _, _ in catalog.holds)
            if held:
                rejected = sum(r.result == "rejected" for r in catalog.outcomes)
                self.notice = Notice(
                    catalog.version,
                    len(catalog.outcomes),
                    self.last_verified,
                    "records_rejected",
                    "correct_records",
                    rejected_occurrences=rejected,
                    held_identities=held,
                )
        return self.notice is None

    def __call__(self) -> bool:
        """One check per interval. A restart first observes the durable import receipt."""
        if self.notice and self.notice.action not in ("retry", "correct_records"):
            return False
        count: int | None = None
        version = (self.last_verified or 0) + 1
        try:
            latest = self.store.latest_synthetic()
            if latest is not None and isinstance(getattr(self.store, "schema", None), Receipt):
                # On restart, a matching version number alone cannot clear an uncertain write.
                version = latest.version
                try:
                    approved = self._receive(version)
                    if approved is None or digest(approved) != latest.batch_digest:
                        raise RehearsalError("commit_unknown")
                    prior = (
                        self.store.read(latest.generation - 1) if latest.generation > 1 else None
                    )
                    if digest(candidate(approved, prior)) != digest(latest):
                        raise RehearsalError("commit_unknown")
                except (OSError, ValueError):
                    # Missing or damaged prior evidence is not a new delivery failure.
                    raise RehearsalError("commit_unknown") from None
            self.last_verified = latest.version if latest else None
            version = (self.last_verified or 0) + 1
            batch = self._receive(version)
            if batch is None:
                return self._observe(latest)
            count = len(batch.rows)
            catalog = self.store.apply(batch)
        except OSError:
            reason, action = "source_unavailable", "retry"
        except ValueError:
            reason, action = "input_rejected", "review_batch"
        except SQLAlchemyError:
            reason, action = "database_unavailable", "retry"
        except RehearsalError as exc:
            code = str(exc)
            if code in ("busy", "database_unavailable"):
                reason, action = code, "retry"
            elif code == "commit_unknown":
                reason, action = code, "reconcile"
            else:
                reason, action = "catalog_rejected", "review_target"
        else:
            return self._observe(catalog)
        if action == "retry":
            self.attempts += 1
            if self.attempts >= 3:
                action = "inspect_failure"
        self.notice = Notice(version, count, self.last_verified, reason, action)
        return False
