"""OBS-2A companion. Two fixed, timer-driven staging observation profiles.

Only the installed local sample/forward steps need privilege. No native output,
credentials, request bodies, or dynamically selected targets enter the journal.
"""

from __future__ import annotations

import fcntl
import hashlib
import http.client
import json
import math
import os
import re
import signal
import smtplib
import socket
import ssl
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from scripts.ops import check_staging_security as security

PROJECT = Path("/srv/pulseplate-staging")
VOLUME = Path(security.STORAGE_ROOT)
SAMPLE = Path("/run/pulseplate-ops03-local.json")
HEARTBEAT = Path("/run/pulseplate-ops03-heartbeat.json")
COMPLETED = Path("/run/pulseplate-ops03-local-heartbeat.json")
ACCEPTED = Path("/var/lib/pulseplate-ops03-local-accepted.json")
# Include the 13-second sender budget and clock rounding in interval comparisons.
SEND_MARGIN = 15
FIRST_WAIT = 30 + SEND_MARGIN
REOPEN_WAIT = 300 + SEND_MARGIN
FIRING_TTL = 240
RESOLVED = Path("/run/pulseplate-ops03-local-resolved.json")
CONFIG = Path("/etc/pulseplate-ops03")
STATE = Path("/var/lib")
DOMAIN = "staging.pulseplate.app"
ALERTMANAGER = (
    "ghcr.io/katsiarynakavaleuskaya/pulseplate@"
    "sha256:d0b41c49b0aae987524941941ae154e99505baf94a75ff842e479dde2b321d96"
)
# The running Alertmanager normalizes and redacts its loaded configuration.
ALERTMANAGER_CONFIG = "sha256:5ea684f79fd0ea139d17653ab6ecc4994e1922b21417515a58e27014160e1e2b"
PROJECT_FILTER = "label=com.docker.compose.project=pulseplate-staging"
SERVICES = ("app", "worker", "caddy", "postgres", "prometheus", "alertmanager")
DO_ID = "594869239"
BACKUP_UNIT = "pulseplate-postgres-backup"
USEC_PER_SECOND = 1_000_000
UNIT = "/org/freedesktop/systemd1/unit/pulseplate_2dpostgres_2dbackup_2e"
RUNBOOK = (
    "https://github.com/Katsiarynakavaleuskaya/PulsePlate/blob/main/"
    "docs/deploy/OPERATIONAL_SIGNALS.md#daily-checkpoint"
)
RECIPIENT = "pulseplate@pm.me"
# Minimum consecutive observations and elapsed seconds, measured independently.
LOCAL = {
    "Mount": (1, 0),
    "Backup": (1, 0),
    "Api": (2, 0),
    "Ready": (2, 0),
    "Database": (2, 0),
    **{name.title(): (2, 0) for name in SERVICES},
    **{name.title() + "Restarts": (1, 0) for name in SERVICES},
    **{key + "Warning": (2, 300) for key in ("Blocks", "Inodes")},
    **{key + "Critical": (2, 120) for key in ("Blocks", "Inodes")},
}
EXTERNAL = {
    "Path": (3, 0),
    "Access": (1, 0),
    "Dns": (1, 0),
    "Tls": (1, 0),
    "Telemetry": (1, 0),
    "Provider": (1, 0),
    "Heartbeat": (1, 0),
}
PROFILES = {"local": LOCAL, "external": EXTERNAL}
Json = dict[str, Any]
Observations = dict[str, bool | None]


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError("untrusted observation")


def _atomic(path: Path, value: Json, *, public_sample: bool = False) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(json.dumps(value, allow_nan=False).encode())
            out.flush()
            if public_sample:
                os.fchmod(out.fileno(), 0o644)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _read(path: Path, *, owner: int) -> Json:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        _check(stat.S_ISREG(info.st_mode) and info.st_uid == owner)
        _check(info.st_nlink == 1 and not info.st_mode & 0o022)
        data = source.read(32769)
        _check(len(data) <= 32768)
        result = security._read_json(data.decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("invalid observation record")
        return dict(result)


def _property(kind: str, interface: str, name: str, signature: str) -> object:
    return security._systemd_property(UNIT + kind, interface, name, signature)


def _microseconds(kind: str, iface: str, name: str) -> int:
    stamp = _property(kind, iface, name, "t")
    if type(stamp) is not int or stamp <= 0:
        raise ValueError("missing systemd timestamp")
    return stamp


def _backup(now: int) -> bool | None:
    """Require the actual scheduled unit's verified dump, never a deploy copy."""
    _check(_property("timer", "Unit", "ActiveState", "s") == "active")
    _check(_property("timer", "Unit", "UnitFileState", "s") == "enabled")
    _check(_property("timer", "Timer", "Unit", "s") == BACKUP_UNIT + ".service")
    trigger = _microseconds("timer", "Timer", "LastTriggerUSec")
    observed = now * USEC_PER_SECOND
    # The observer reports whole seconds. Only its comparison admits the full second.
    next_second = observed + USEC_PER_SECOND
    _check(trigger < next_second)
    # A late trigger never moves the UTC completion window, even between polls.
    day = datetime.fromtimestamp(trigger // USEC_PER_SECOND, timezone.utc)
    due = int(day.replace(hour=2, minute=15, second=0).timestamp()) * USEC_PER_SECOND
    deadline = due + 3600 * USEC_PER_SECOND
    _check(due <= trigger < deadline)
    current = _property("service", "Unit", "ActiveState", "s")
    if current in ("activating", "active"):
        _check(observed < deadline)
        return None
    _check(current == "inactive" and _property("service", "Service", "Result", "s") == "success")
    invocation = _property("service", "Unit", "InvocationID", "ay")
    if not isinstance(invocation, list) or len(invocation) != 16:
        raise ValueError("unavailable invocation")
    _check(all(type(byte) is int and 0 <= byte <= 255 for byte in invocation) and any(invocation))
    identity = bytes(invocation).hex()
    start = _microseconds("service", "Service", "ExecMainStartTimestamp")
    end = _microseconds("service", "Service", "ExecMainExitTimestamp")
    _check(trigger <= start <= trigger + 120 * USEC_PER_SECOND)
    _check(start <= end <= deadline and end < next_second)
    # Yesterday's on-time dump expires exactly at today's 03:15 UTC deadline.
    _check(observed < deadline + 24 * 3600 * USEC_PER_SECOND)
    _check(observed - end <= 26 * 3600 * USEC_PER_SECOND)
    unit = BACKUP_UNIT + ".service"
    log = security._native(
        [
            "journalctl",
            "--no-pager",
            "--output=json",
            "--lines=8",
            "--since=@" + str(start // USEC_PER_SECOND),
            "--until=@" + str(end // USEC_PER_SECOND + 1),
            "_SYSTEMD_INVOCATION_ID=" + identity,
            "_SYSTEMD_UNIT=" + unit,
        ]
    )
    rows = [json.loads(line) for line in log.splitlines()]
    receipts = [row for row in rows if str(row.get("MESSAGE")).startswith("Backup created: ")]
    _check(len(receipts) == 1)
    row = receipts[0]
    _check(row["_SYSTEMD_UNIT"] == unit)
    _check(row["_SYSTEMD_INVOCATION_ID"] == identity)
    _check(start <= int(row["__REALTIME_TIMESTAMP"]) <= end)
    dump = Path(row["MESSAGE"].removeprefix("Backup created: "))
    _check(dump.parent == VOLUME / "backups")
    _check(
        re.fullmatch(r"pulseplate_[0-9]{8}_[0-9]{6}_[A-Za-z0-9]{8}\.dump", dump.name) is not None
    )
    st = dump.lstat()
    _check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0)
    _check(st.st_dev == VOLUME.stat().st_dev and st.st_size > 0 and not st.st_mode & 0o077)
    return start <= st.st_mtime_ns // 1000 <= end


def _service_id(name: str) -> str:
    _check(name in SERVICES)
    cid: str = security._native(
        [
            "docker",
            "ps",
            "-aq",
            "--no-trunc",
            "--filter",
            PROJECT_FILTER,
            "--filter",
            "label=com.docker.compose.service=" + name,
        ]
    ).strip()
    _check(re.fullmatch("[a-f0-9]{64}", cid) is not None)
    label = '{{index .Config.Labels "com.docker.compose.oneoff"}}'
    _check(security._native(["docker", "inspect", "-f", label, cid]).strip() == "False")
    if name == "alertmanager":
        image = security._native(["docker", "inspect", "-f", "{{.Config.Image}}", cid])
        _check(image.strip() == ALERTMANAGER)
    return cid


def _service(name: str) -> Json:
    cid = _service_id(name)
    template = (
        "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} "
        "{{.RestartCount}} {{.State.OOMKilled}}"
    )
    status, health, restarts, oom = security._native(
        ["docker", "inspect", "-f", template, cid]
    ).split()
    expected = "none" if name in ("worker", "caddy") else "healthy"
    healthy = status == "running" and health == expected and oom == "false"
    if healthy and name == "prometheus":
        security._native(
            [
                "docker",
                "exec",
                cid,
                "/bin/promtool",
                "check",
                "ready",
                "--url=http://localhost:9090",
            ]
        )
    if healthy and name == "alertmanager":
        security._native(
            [
                "docker",
                "exec",
                cid,
                "/bin/wget",
                "-q",
                "-T",
                "3",
                "-O",
                "/dev/null",
                "http://127.0.0.1:9093/-/ready",
            ]
        )
    _check(re.fullmatch("[0-9]{1,10}", restarts) is not None)
    return {"id": cid, "healthy": healthy, "restarts": int(restarts)}


def _sample(now: int) -> Json:
    """Fixed privileged census. The root-owned checker binds ext4/UUID/device/rw."""
    data: Json = {"observed": now, "services": {}}
    try:
        security.check_storage(PROJECT)
        fs = os.statvfs(VOLUME)
        _check(fs.f_blocks > 0 and fs.f_files > 0)
        data["Blocks"] = 100 * (1 - fs.f_bavail / fs.f_blocks)
        data["Inodes"] = 100 * (1 - fs.f_favail / fs.f_files)
    except (OSError, ValueError):
        data["mount_error"] = True
    else:
        try:
            data["backup"] = _backup(now)
        except (OSError, ValueError, KeyError, TypeError):
            data["backup"] = False
    for name in SERVICES:
        try:
            data["services"][name] = _service(name)
        except (OSError, ValueError):
            data["services"][name] = None
    return data


def _local(data: Json, state: Json, now: int) -> Observations:
    _check(0 <= now - data["observed"] < 40)
    result: Observations = {"Mount": bool(data.get("mount_error")), "Backup": None}
    if not result["Mount"] and data["backup"] is not None:
        result["Backup"] = not data["backup"]
    for key in ("Blocks", "Inodes"):
        for suffix, threshold in (("Warning", 75), ("Critical", 90)):
            result[key + suffix] = None if result["Mount"] else data[key] > threshold
    history = state.setdefault("history", {})
    for name in SERVICES:
        label = name.title()
        sample = data["services"][name]
        result[label] = sample is None or not sample["healthy"]
        result[label + "Restarts"] = None
        if sample is not None:
            recent = [
                row
                for row in history.get(name, [])
                if 0 < now - row[0] <= 600 and row[1] == sample["id"]
            ][-11:]
            recent.append([now, sample["id"], sample["restarts"]])
            history[name] = recent
            result[label + "Restarts"] = sample["restarts"] - recent[0][2] >= 3
    result["Api"] = _api("/health", local=True) != "ok"
    result["Ready"] = _api("/ready", local=True) != "ok"
    detail = _api("/health/db", local=True) if result["Ready"] else "ok"
    result["Database"] = {"db": True, "ok": False}.get(detail)
    return result


def _credential(name: str) -> str:
    path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / name
    value = path.read_text(encoding="ascii").rstrip("\n")
    _check(0 < len(value) < 8192 and value.isprintable())
    return value


def _tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _get(host: str, path: str, headers: dict[str, str], *, local: bool = False) -> tuple[int, Json]:
    context = _tls_context()
    conn = http.client.HTTPSConnection(host, timeout=3, context=context)
    try:
        if local:
            # Keep the canonical Host and TLS server name for the loopback origin.
            with socket.create_connection(("127.0.0.1", 443), timeout=3) as raw:
                conn.sock = context.wrap_socket(raw, server_hostname=host)
        conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        if reply.status != 200:
            return reply.status, {}
        _check(reply.headers.get_content_type() == "application/json")
        body = reply.read(65537)
        _check(len(body) <= 65536)
        obj = security._read_json(body.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("invalid response object")
        return reply.status, dict(obj)
    finally:
        conn.close()


def _api(path: str, *, local: bool) -> str:
    try:
        headers = {}
        if not local:
            headers = {
                "CF-Access-Client-Id": _credential("access-id"),
                "CF-Access-Client-Secret": _credential("access-secret"),
            }
        status, body = _get(DOMAIN, path, headers, local=local)
        if status in (301, 302, 303, 307, 308, 401, 403):
            return "access"
        if status == 503 and path == "/health/db":
            return "db"
        return "ok" if status == 200 and body.get("status") == "ok" else "path"
    except socket.gaierror:
        return "dns"
    except ssl.SSLError:
        return "tls"
    except (KeyError, FileNotFoundError, PermissionError):
        return "access"
    except (OSError, http.client.HTTPException, ValueError, RecursionError, OverflowError):
        return "path"


def _guest(now: int) -> bool:
    status, obj = _get(
        "api.digitalocean.com",
        f"/v2/monitoring/metrics/droplet/cpu?host_id={DO_ID}&start={now - 300}&end={now}",
        {"Authorization": "Bearer " + _credential("do-read")},
    )
    _check(status == 200 and obj["status"] == "success")
    _check(obj["data"]["resultType"] == "matrix")
    rows = obj["data"]["result"]
    _check(isinstance(rows, list))
    fresh = False
    for row in rows:
        _check(row["metric"]["host_id"] == DO_ID)
        for timestamp, value in row["values"]:
            _check(type(timestamp) in (int, float) and math.isfinite(timestamp))
            _check(isinstance(value, str) and math.isfinite(float(value)))
            if 0 <= now - timestamp <= 300:
                fresh = True
    return fresh


@contextmanager
def _deadline(seconds: int) -> Iterator[None]:
    """Total time on the oneshot main thread, including DNS and slow reads."""

    def expired(signum: int, frame: object) -> None:
        raise TimeoutError("observation deadline")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _external(now: int, *, clock: Callable[[], float] = time.time) -> Observations:
    try:
        with _deadline(3):
            outcome = _api("/health", local=False)
    except TimeoutError:
        outcome = "path"
    result: Observations = {
        "Path": outcome == "path" if outcome in ("path", "ok") else None,
        "Access": outcome == "access",
        "Dns": outcome == "dns",
        "Tls": outcome == "tls",
        "Provider": False,
        "Heartbeat": True,
    }
    try:
        with _deadline(3):
            result["Telemetry"] = not _guest(now)
    except (
        OSError,
        ValueError,
        http.client.HTTPException,
        TypeError,
        KeyError,
        OverflowError,
        RecursionError,
    ):
        result.update(Provider=True, Telemetry=None)
    try:
        heartbeat = _read(HEARTBEAT, owner=0)
        _check(set(heartbeat) == {"target", "observed"})
        _check(heartbeat["target"] == DO_ID and type(heartbeat["observed"]) is int)
        # The relay may have completed during either of the two network probes.
        read_at = int(clock())
        result["Heartbeat"] = read_at < now or not 0 <= read_at - heartbeat["observed"] <= 300
    except (OSError, KeyError, ValueError, RecursionError, OverflowError):
        result["Heartbeat"] = True
    return result


def _advance(profile: str, state: Json, failures: Observations, now: int) -> dict[str, int]:
    """Positive timestamps refresh an incident, negative ones close it once."""
    rules = PROFILES[profile]
    _check(set(failures) == set(rules))
    events: dict[str, int] = {}
    signals = state.setdefault("signals", {})
    previous = state.get("observed", 0)
    _check(now > previous)
    for name, (count, duration) in rules.items():
        row = signals.setdefault(name, {})
        if now - previous > 90:
            row.pop("since", None)
            row["count"] = row["healthy"] = 0
        failure = failures[name]
        # A different broken hop cannot establish that the previous one recovered.
        if name in ("Access", "Dns", "Tls") and failure is False and failures["Path"] is not False:
            failure = None
        if failure is True:
            row["healthy"] = 0
            row["count"] = min(count, row.get("count", 0) + 1)
            since = row.setdefault("since", now)
            if row["count"] >= count and now - since >= duration:
                row.setdefault("active", since)
        else:
            row.pop("since", None)
            row["count"] = 0
            row["healthy"] = min(2, row.get("healthy", 0) + 1) if failure is False else 0
        if "active" in row:
            if row["healthy"] == 2:
                events[name] = -row.pop("active")
            else:
                events[name] = row["active"]
    state.update(observed=now, events=events)
    return events


def _utc(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _alertmanager_identity(now: int) -> tuple[str, str]:
    """Bind the verified route to this container and this Alertmanager process."""
    cid = _service_id("alertmanager")
    status = security._read_json(
        security._native(
            [
                "docker",
                "exec",
                cid,
                "/bin/wget",
                "-q",
                "-T",
                "3",
                "-O",
                "-",
                "http://127.0.0.1:9093/api/v2/status",
            ]
        )
    )
    if not isinstance(status, dict):
        raise ValueError("invalid Alertmanager status")
    _check(status["versionInfo"]["version"] == "0.34.2")
    original = status["config"]["original"]
    _check(isinstance(original, str))
    _check("sha256:" + hashlib.sha256(original.encode("utf-8")).hexdigest() == ALERTMANAGER_CONFIG)
    uptime = status.get("uptime")
    if not isinstance(uptime, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
        uptime,
    ):
        raise ValueError("invalid Alertmanager generation")
    try:
        started = datetime.fromisoformat(uptime.replace("Z", "+00:00")).timestamp()
    except (ValueError, OSError, OverflowError):
        raise ValueError("invalid Alertmanager generation") from None
    _check(0 < started < now + 1)
    generation = hashlib.sha256(f"{cid}/{uptime}".encode("ascii")).hexdigest()
    return cid, generation


def _local_receipt(entry: object, now: int) -> Json:
    """Old two-field acknowledgements cannot establish generation or freshness."""
    if entry is None:
        return {}
    if isinstance(entry, list):
        _check(len(entry) == 2 and all(type(t) is int for t in entry))
        _check(0 < entry[0] <= entry[1] <= now)
        return {}
    if not isinstance(entry, dict):
        raise ValueError("invalid local receipt")
    _check(set(entry) == {"start", "generation", "first", "last", "wait", "closed"})
    _check(all(type(entry[k]) is int for k in ("start", "first", "last", "wait", "closed")))
    _check(0 < entry["start"] <= entry["first"] <= entry["last"] <= now)
    _check(entry["wait"] in (FIRST_WAIT, REOPEN_WAIT))
    _check(entry["closed"] == 0 or entry["last"] <= entry["closed"] <= now)
    _check(isinstance(entry["generation"], str))
    _check(re.fullmatch("[a-f0-9]{64}", entry["generation"]) is not None)
    return entry


def _forward(events: dict[str, int], now: int, *, observed: int) -> None:
    """Local, fixed privilege boundary. Never accept a container, message or URL as input."""
    _check(set(events) <= set(LOCAL))
    if not events:
        return
    cid, generation = _alertmanager_identity(now)
    try:
        accepted = _read(ACCEPTED, owner=0)
    except FileNotFoundError:
        accepted = {}
    _check(set(accepted) <= set(LOCAL))
    resolved: dict[str, int] = {}
    failed = False
    for name, start in events.items():
        _check(type(start) is int and 0 < abs(start) <= observed <= now)
        prior = _local_receipt(accepted.get(name), now)
        if prior.get("closed") and now - prior["closed"] < REOPEN_WAIT:
            # Preserve the resolved tick for the old group before reusing its labels.
            # A missing public close receipt cannot confirm a newer observation.
            continue
        live = (
            prior.get("start") == abs(start)
            and not prior["closed"]
            and prior["generation"] == generation
            and now - prior["last"] < FIRING_TTL - SEND_MARGIN
        )
        close = start < 0 and live and now - prior["first"] >= prior["wait"]
        if start < 0 and live and not close and prior["wait"] == FIRST_WAIT:
            continue
        # Even after observed recovery, a delayed/reopened firing must stay
        # refreshed through a group tick. Only an accepted close clears it.
        try:
            _submit(cid, name, start if close else abs(start), now, start < 0 and not close)
        except (OSError, security.SecurityError):
            failed = True
            continue
        _check(_alertmanager_identity(now) == (cid, generation))
        if close:
            prior["closed"] = now
        elif live:
            prior["last"] = now
        else:
            prior = {
                "start": abs(start),
                "generation": generation,
                "first": now,
                "last": now,
                "wait": REOPEN_WAIT if name in accepted else FIRST_WAIT,
                "closed": 0,
            }
        accepted[name] = prior
        _atomic(ACCEPTED, accepted)
        if close:
            resolved[name] = start
            _atomic(RESOLVED, {"observed": observed, "events": resolved}, public_sample=True)
    if failed:
        raise OSError("local submission incomplete")


def _submit(cid: str, name: str, start: int, now: int, delayed: bool) -> None:
    note = "Recovery already observed, delayed opening" if delayed else "Incident observed"
    security._native(
        [
            "docker",
            "exec",
            cid,
            "/bin/amtool",
            "--alertmanager.url=http://127.0.0.1:9093",
            "--timeout=3s",
            "--no-version-check",
            "alert",
            "add",
            "--start=" + _utc(abs(start)),
            "--end=" + _utc(now + FIRING_TTL if start > 0 else now),
            "--annotation=summary=" + note,
            "--annotation=runbook=" + RUNBOOK,
            "alertname=PulsePlateStaging" + name,
            "environment=staging",
            "alias=all",
            "severity=" + ("warning" if name.endswith("Warning") else "critical"),
        ]
    )


def _queue_external(events: dict[str, int], state: Json, now: int, notify: bool) -> None:
    """Persist cooldown transitions and at most one unsent summary per fixed signal."""
    last = state.setdefault("sent", {})
    pending = state.setdefault("outbox", {})
    for name, start in events.items():
        _check(name in EXTERNAL)
        if start < 0:
            last.pop(name, None)
            if name in pending and pending[name]["latest"] == -start:
                pending[name]["recovered"] = now
        elif notify and now - last.get(name, -86400) >= 86400:
            entry = pending.setdefault(name, {"first": start})
            entry.update(latest=start, recovered=None)


def _external_notice(events: dict[str, int], state: Json, now: int) -> None:
    due = state["outbox"]
    _check(set(due) <= set(EXTERNAL))
    if not due:
        return
    lines = []
    for name, entry in sorted(due.items()):
        first, latest, recovered = entry["first"], entry["latest"], entry["recovered"]
        _check(type(first) is int and type(latest) is int and 0 < first <= latest <= now)
        line = f"{name}: started {_utc(first)}"
        if latest != first:
            line += f", latest recurrence {_utc(latest)}"
        if recovered is None:
            _check(events.get(name) == latest)
            line += ", recovery unconfirmed"
        else:
            _check(type(recovered) is int and latest <= recovered <= now)
            line += f", recovered {_utc(recovered)}"
        lines.append(line)
    message = EmailMessage()
    message["From"] = "alerts@alerts.pulseplate.app"
    message["To"] = RECIPIENT
    message["Subject"] = "PulsePlate staging observation: " + ", ".join(sorted(due))
    message.set_content("\n".join([*lines, f"Observed at {_utc(now)}. Inspect {RUNBOOK}"]))
    message.add_alternative(
        "".join(f"<p>{line}</p>" for line in lines)
        + f'<p>Observed at {_utc(now)}. <a href="{RUNBOOK}">Staging runbook</a></p>',
        subtype="html",
    )
    with smtplib.SMTP_SSL("smtp.resend.com", 2465, timeout=5, context=_tls_context()) as sender:
        sender.login("resend", _credential("external-smtp"))
        _check(not sender.send_message(message))
    for name, entry in due.items():
        if entry["recovered"] is None:
            state["sent"][name] = now
    due.clear()


def _closures(events: dict[str, int]) -> dict[str, int]:
    return {name: start for name, start in events.items() if start < 0}


def _restore_unconfirmed(state: Json) -> None:
    """Reapply the original start until the privileged sender confirms this exact close."""
    pending = state.pop("pending", {})
    if not pending:
        return
    try:
        ack = _read(RESOLVED, owner=0)
    except (OSError, ValueError):
        ack = {}
    closed = ack.get("events", {}) if ack.get("observed") == state["observed"] else {}
    for name, start in pending.items():
        _check(name in LOCAL and type(start) is int and -state["observed"] <= start < 0)
        if not isinstance(closed, dict) or closed.get(name) != start:
            state["signals"][name]["active"] = -start


def _observe(profile: str, directory: Path, now: int, notify: bool) -> None:
    state_path = directory / "state.json"
    try:
        state = _read(state_path, owner=os.getuid())
    except FileNotFoundError:
        state = {}
    if profile == "local":
        _restore_unconfirmed(state)
    observations = (
        _local(_read(SAMPLE, owner=0), state, now) if profile == "local" else _external(now)
    )
    events = _advance(profile, state, observations, now)
    state["notify"] = notify
    if profile == "local":
        # Retain only incidents observed failing with delivery enabled. A dry
        # run that has already recovered must never produce a delayed opening.
        previous = state.get("eligible", {})
        eligible = {
            name: abs(start)
            for name, start in events.items()
            if previous.get(name) == abs(start)
            or (notify and start > 0 and observations[name] is True)
        }
        state["eligible"] = eligible
        state["pending"] = _closures({k: v for k, v in events.items() if k in eligible})
    if profile == "external":
        _queue_external(events, state, now, notify)
    unknown = [name for name, failed in observations.items() if failed is None]
    print(
        json.dumps(
            {
                "utc": _utc(now),
                "profile": profile,
                "active": sorted(name for name in events if events[name] > 0),
                "unknown": sorted(unknown),
                "delivery": "DELIVERY_UNPROVEN" if notify else "observe_only",
            }
        )
    )
    _atomic(state_path, state)
    if notify and profile == "external":
        with _deadline(5):
            _external_notice(events, state, now)
        _atomic(state_path, state)


def _enabled(profile: str) -> bool:
    try:
        metadata = (CONFIG / (profile + ".enabled")).lstat()
    except FileNotFoundError:
        return False
    parent = CONFIG.lstat()
    _check(stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0 and not parent.st_mode & 0o022)
    _check(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == 0)
    _check(metadata.st_nlink == 1 and not metadata.st_mode & 0o022)
    return True


def _cycle(profile: str, phase: str, now: int) -> None:
    _check(profile in PROFILES and phase in ("sample", "observe", "forward"))
    directory = STATE / ("pulseplate-ops03-" + profile)
    if phase == "sample":
        if profile == "local":
            _atomic(SAMPLE, _sample(now), public_sample=True)
        return
    notify = _enabled(profile)
    if phase == "observe":
        with (directory / "cycle.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _observe(profile, directory, now, notify)
        return
    if profile == "local":
        uid = directory.lstat().st_uid
        _check(stat.S_ISDIR(directory.lstat().st_mode) and uid != 0)
        fd = os.open(directory / "cycle.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as lock:
            _check(stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_nlink == 1)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state = _read(directory / "state.json", owner=uid)
            _check(type(state["observed"]) is int and 0 <= now - state["observed"] < 40)
            _check(state.get("notify") is notify)
            if notify:
                selected = {
                    name: start
                    for name, start in state["events"].items()
                    if state["eligible"].get(name) == abs(start)
                }
                _forward(selected, now, observed=state["observed"])
            _atomic(
                COMPLETED,
                {"observed": state["observed"], "target": DO_ID},
                public_sample=True,
            )


def main() -> int:
    started = time.monotonic()
    try:
        profile, phase = sys.argv[1:]
        _cycle(profile, phase, int(time.time()))
    except Exception:
        # Native and provider failures can contain private data.
        print("OPS03 UNKNOWN: cycle incomplete", file=sys.stderr)
        return 1
    print(f"{profile} {phase} completed in {time.monotonic() - started:.3f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
