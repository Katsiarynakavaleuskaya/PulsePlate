"""Operator-only DB-02A rehearsal. Run as a module from the repository root."""

from __future__ import annotations

import hashlib
import json
import random
import signal
import sys
import time
from pathlib import Path
from types import FrameType

from core.food_db_new import FoodDB
from core.food_sources import catalog_connection as tls
from core.food_sources import catalog_postgres as pg
from core.food_sources.catalog_batch import candidate, controls, digest
from core.food_sources.catalog_snapshot import Snapshots
from core.recipe_db_new import RecipeDB
from core.weekly_plan_new import build_week

_DATA = Path(__file__).resolve().parents[1] / "data"
_DEADLINE_SECONDS = 120
_ACTIONS = ("probe", "install", "restore", "verify", "offline")


def _offline(snapshots: Snapshots) -> dict[str, object]:
    pin = snapshots.pin()
    if digest(pin.catalog) != digest(candidate(controls(_DATA), None)):
        raise pg.RehearsalError("wrong_generation")
    baseline = FoodDB(str(_DATA / "food_db_new.csv"))
    recipes = RecipeDB(str(_DATA / "recipes_new.csv"), baseline)
    state = random.getstate()
    try:
        random.seed(19)
        reference = build_week({"kcal": 2000}, [], "en", baseline, recipes)
        random.seed(19)
        actual = build_week({"kcal": 2000}, [], "en", *pin.planner_inputs("pro_control"))
    finally:
        random.setstate(state)
    if actual != reference or len(actual["daily_menus"]) != 7 or not actual["shopping_list"]:
        raise pg.RehearsalError("week_mismatch")
    week = json.dumps(actual, sort_keys=True, separators=(",", ":")).encode()
    return {"days": 7, "week": hashlib.sha256(week).hexdigest()}


def _run(action: str) -> dict[str, object]:
    if action == "probe":
        pg.probe()
        return {}
    root = tls.directory() / "snapshots"
    if root.is_symlink():
        raise pg.RehearsalError("wrong_directory")
    snapshots = Snapshots(root)
    if action == "offline":
        return _offline(snapshots)
    if action in ("install", "restore"):
        saved = pg.prepare_tls(restored=action == "restore")
    else:
        saved = tls.receipt()
    store = pg.Store(saved)
    batch = controls(_DATA)
    catalog = store.apply(batch) if action == "install" else store.read(1)
    fingerprint = digest(catalog)
    if fingerprint != digest(candidate(batch, None)):
        raise pg.RehearsalError("control_mismatch")
    if action == "verify":
        snapshots.publish(store, 1, "pro_control", expected=fingerprint)
    return {
        "fingerprint": fingerprint,
        "structure": saved.structure,
        "records": len(catalog.entries),
    }


def _expired(signum: int, frame: FrameType | None) -> None:
    raise tls.DeadlineExceeded("deadline")


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in _ACTIONS:
        print("Choose one disposable fixture operation: " + " | ".join(_ACTIONS))
        return 2
    action = argv[0]
    start = time.monotonic()
    previous = signal.signal(signal.SIGALRM, _expired)
    signal.alarm(_DEADLINE_SECONDS)
    report: dict[str, object] = {"action": action, "result": "hold"}
    try:
        report.update(_run(action))
        report["result"] = "verified"
    except pg.RehearsalError as exc:
        report["reason"] = str(exc)
    except Exception:
        # Deliberately do not render filesystem, driver, validation or provider text.
        report["reason"] = "operation_failed"
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    elapsed = time.monotonic() - start
    if elapsed >= _DEADLINE_SECONDS:
        report = {"action": action, "result": "hold", "reason": "deadline"}
    report["elapsed_ms"] = round(elapsed * 1000)
    print(json.dumps(report, sort_keys=True))
    return int(report["result"] != "verified")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
