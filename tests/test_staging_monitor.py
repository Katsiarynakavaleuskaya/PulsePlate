"""OPS-03 host and independent observation contracts. No real network or daemon."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import signal
import socket
import ssl
import stat
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.ops import staging_monitor as m


def _assert_client_tls(context: object) -> None:
    assert isinstance(context, ssl.SSLContext)
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def _healthy(now: int) -> m.Json:
    return {
        "observed": now,
        "services": {name: {"id": name, "healthy": True, "restarts": 0} for name in m.SERVICES},
        "Blocks": 75,
        "Inodes": 90,
        "backup": True,
    }


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "wrong",
        "future",
        "partial",
        "timer",
        "aged",
        "failed",
        "other_run",
        "active",
        "deadline",
        "late",
        "missing",
        "bad_id",
        "grace",
        "yesterday_due",
        "yesterday_late",
        "early_trigger",
        "late_trigger",
        "before_cutoff",
        "at_cutoff",
        "after_cutoff",
        "poll_gap",
        "same_second_active",
        "same_second_done",
        "next_second_active",
        "next_second_done",
    ],
)
def test_scheduled_backup_bound_to_service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str
) -> None:
    deadline = int(datetime(2027, 1, 15, 3, 15, tzinfo=timezone.utc).timestamp())
    active = fault in ("active", "deadline", "late", "same_second_active", "next_second_active")
    now = deadline + {"active": -1, "deadline": 0, "late": 1, "at_cutoff": 0}.get(fault, 60)
    if fault in ("grace", "yesterday_late", "yesterday_due", "aged"):
        now = deadline + 86400 + {"aged": 7200, "yesterday_due": 0}.get(fault, -1)
    cutoff = deadline * 1_000_000
    start = cutoff - 3600 * 1_000_000
    if fault == "early_trigger":
        start -= 1
    elif fault == "late_trigger":
        start = cutoff + 1
    elif fault in ("poll_gap", "active", "deadline", "late"):
        start = cutoff - 20 * 1_000_000
    offsets = {
        "before_cutoff": -1,
        "at_cutoff": 0,
        "after_cutoff": 1,
        "yesterday_late": 1,
        "poll_gap": 10 * 1_000_000,
    }
    end = cutoff + offsets[fault] if fault in offsets else start + 10 * 1_000_000
    if fault.startswith(("same_second_", "next_second_")):
        now = deadline - 3600 + 51
        start = now * 1_000_000 + (1_000_000 if fault == "next_second_active" else 592_000)
        end = now * 1_000_000 + (1_000_000 if fault == "next_second_done" else 845_000)
    stamp = datetime.fromtimestamp(start // 1_000_000, timezone.utc).strftime("%Y%m%d_%H%M%S")
    dump = tmp_path / "backups" / f"pulseplate_{stamp}_aBcd1234.dump"
    properties = {
        ("timer", "Unit", "UnitFileState", "s"): "enabled",
        ("timer", "Unit", "ActiveState", "s"): "inactive" if fault == "timer" else "active",
        ("timer", "Timer", "Unit", "s"): m.BACKUP_UNIT + ".service",
        ("service", "Unit", "ActiveState", "s"): "activating" if active else "inactive",
        ("service", "Unit", "InvocationID", "ay"): [] if fault == "bad_id" else [170] * 16,
        ("service", "Service", "Result", "s"): "failed" if fault == "failed" else "success",
        ("timer", "Timer", "LastTriggerUSec", "t"): 0 if fault == "missing" else start,
        ("service", "Service", "ExecMainStartTimestamp", "t"): start,
        ("service", "Service", "ExecMainExitTimestamp", "t"): end,
    }

    def prop(path: str, iface: str, name: str, signature: str) -> object:
        assert path.startswith(m.UNIT)
        return properties[(path.removeprefix(m.UNIT), iface, name, signature)]

    def journal(args: list[str]) -> str:
        assert args[0] == "journalctl" and args[-1] == "_SYSTEMD_UNIT=" + m.BACKUP_UNIT + ".service"
        return json.dumps(
            {
                "MESSAGE": "Backup created: " + str(dump),
                "_SYSTEMD_UNIT": (
                    "deploy.service" if fault == "wrong" else m.BACKUP_UNIT + ".service"
                ),
                "_SYSTEMD_INVOCATION_ID": ("b" if fault == "other_run" else "a") * 32,
                "__REALTIME_TIMESTAMP": str(end),
            }
        )

    original = Path.lstat

    def observe(path: Path) -> Any:
        if path == dump:
            return SimpleNamespace(
                st_uid=0,
                st_mode=stat.S_IFREG | 0o600,
                st_nlink=1,
                st_size=0 if fault == "partial" else 1024,
                st_dev=tmp_path.stat().st_dev,
                st_mtime_ns=(now + 1) * 1_000_000_000 if fault == "future" else end * 1000,
            )
        return original(path)

    monkeypatch.setattr(m, "VOLUME", tmp_path)
    monkeypatch.setattr(m.security, "_systemd_property", prop)
    monkeypatch.setattr(m.security, "_native", journal)
    monkeypatch.setattr(Path, "lstat", observe)
    if fault in ("active", "same_second_active"):
        assert m._backup(now) is None
    elif fault in ("future", "none", "grace", "before_cutoff", "at_cutoff", "same_second_done"):
        assert m._backup(now) is (fault != "future")
    else:
        with pytest.raises(ValueError):
            m._backup(now)


@pytest.mark.parametrize("fault", ["none", "storage", "dump", "duplicate", "unhealthy"])
def test_fixed_host_census_and_storage_binding(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    def validate(project: Path) -> None:
        assert project == m.PROJECT
        if fault == "storage":
            raise ValueError("wrong device")

    def filesystem(path: Path) -> SimpleNamespace:
        assert path == m.VOLUME and fault != "storage"
        return SimpleNamespace(f_blocks=100, f_bavail=24, f_files=100, f_favail=9)

    def backup(now: int) -> bool:
        assert now == 400 and fault != "storage"
        if fault == "dump":
            raise OSError
        return True

    def native(args: list[str]) -> str:
        assert args[0] == "docker"
        if args[1] == "ps":
            assert m.PROJECT_FILTER in args
            idx = m.SERVICES.index(args[-1].removeprefix("label=com.docker.compose.service="))
            if idx == 0 and fault == "duplicate":
                return "a" * 64 + "\n" + "b" * 64
            return str(idx) * 64
        if args[1] == "exec":
            assert args[3] in ("/bin/promtool", "/bin/wget")
            return ""
        assert args[1] == "inspect"
        if "com.docker.compose.oneoff" in args[3]:
            return "False"
        if args[3] == "{{.Config.Image}}":
            return m.ALERTMANAGER
        if fault == "unhealthy":
            return "restarting unhealthy 4 true"
        service = m.SERVICES[int(args[-1][0])]
        health = "none" if service in ("worker", "caddy") else "healthy"
        return f"running {health} 0 false"

    monkeypatch.setattr(m.security, "check_storage", validate)
    monkeypatch.setattr(m.os, "statvfs", filesystem)
    monkeypatch.setattr(m.security, "_native", native)
    monkeypatch.setattr(m, "_backup", backup)
    monkeypatch.setattr(m, "_api", lambda *a, **kw: "ok")
    flags = m._local(m._sample(400), {}, 400)
    assert flags["Mount"] is (fault == "storage")
    if fault == "storage":
        assert flags["BlocksWarning"] is flags["InodesCritical"] is flags["Backup"] is None
    else:
        assert flags["Backup"] is (fault == "dump")
        assert flags["BlocksWarning"] and flags["InodesCritical"]
    assert flags["App"] is (fault in ("duplicate", "unhealthy"))
    assert flags["Worker"] is (fault == "unhealthy")


def test_local_distinguishes_db_and_restart_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(m, "_api", lambda path, **kw: "ok" if path == "/health" else "db")
    state: m.Json = {}
    for now, cid, restarts, alert in [
        (100, "first", 4, False),
        (160, "first", 7, True),
        (220, "second", 12, False),
        (900, "second", 16, False),
    ]:
        census = _healthy(now)
        census["services"]["worker"].update(id=cid, restarts=restarts)
        flags = m._local(census, state, now)
        assert not flags["Api"] and flags["Ready"] and flags["Database"]
        assert flags["WorkerRestarts"] is alert
        assert not flags["BlocksWarning"] and not flags["InodesCritical"]
    with pytest.raises(ValueError):
        m._local(census, state, 950)


@pytest.mark.parametrize(
    "fault,expected",
    [
        ("ok", "ok"),
        ("login", "path"),
        ("redirect", "access"),
        ("tls", "tls"),
        ("dns", "dns"),
        ("missing", "access"),
        ("db", "db"),
        ("timeout", "path"),
    ],
)
def test_https_has_no_redirect_or_secret_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str, expected: str
) -> None:
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    if fault != "missing":
        for name in ("access-id", "access-secret"):
            (tmp_path / name).write_text("synthetic")

    class Client:
        def __init__(self, host: str, timeout: int, *, context: ssl.SSLContext) -> None:
            assert host == m.DOMAIN and timeout == 3
            _assert_client_tls(context)

        def request(self, method: str, path: str, headers: dict[str, str]) -> None:
            assert method == "GET" and path == "/health/db"
            assert len(headers) == 2 and set(headers.values()) == {"synthetic"}
            if fault == "dns":
                raise socket.gaierror
            if fault == "tls":
                raise ssl.SSLError
            if fault == "timeout":
                raise TimeoutError

        def getresponse(self) -> SimpleNamespace:
            meta = Message()
            meta["Content-Type"] = "text/html" if fault == "login" else "application/json"
            return SimpleNamespace(
                status={"redirect": 302, "db": 503}.get(fault, 200),
                headers=meta,
                read=lambda n: b'{"status":"ok"}',
            )

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Client)
    assert m._api("/health/db", local=False) == expected


@pytest.mark.parametrize("fault", ["none", "stale", "provider", "stalled", "foreign", "access"])
def test_external_signals_are_independent(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    def get(host: str, path: str, headers: dict[str, str], **kw: bool) -> tuple[int, m.Json]:
        if host == m.DOMAIN:
            return (403 if fault == "access" else 503), {}
        assert host == "api.digitalocean.com" and "host_id=594869239" in path
        assert headers == {"Authorization": "Bearer synthetic"}
        if fault == "provider":
            return 403, {}
        metric = {"host_id": "foreign" if fault == "foreign" else m.DO_ID}
        values = [[100 if fault == "stale" else 950, "0.02"]]
        row = {"metric": metric, "values": values}
        return 200, {"status": "success", "data": {"resultType": "matrix", "result": [row]}}

    monkeypatch.setattr(m, "_credential", lambda name: "synthetic")
    monkeypatch.setattr(m, "_get", get)
    heartbeat = {"target": m.DO_ID, "observed": 699 if fault == "stalled" else 700}
    monkeypatch.setattr(m, "_read", lambda *a, **kw: heartbeat)
    flags = m._external(1000, clock=lambda: 1000)
    assert flags["Access"] is (fault == "access")
    assert flags["Path"] is (None if fault == "access" else True)
    assert flags["Heartbeat"] is (fault == "stalled")
    if fault in ("provider", "foreign"):
        assert flags["Provider"] and flags["Telemetry"] is None
    else:
        assert flags["Telemetry"] is (fault == "stale")


def test_alertmanager_only_accepts_finite_labels(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(m, "ACCEPTED", tmp_path / "accepted")
    monkeypatch.setattr(m, "RESOLVED", tmp_path / "resolved")
    _read_receipts_as_root(monkeypatch)
    calls: list[list[str]] = []

    def native(args: list[str]) -> str:
        if args[3] == "/bin/wget":
            assert args[-1] == "http://127.0.0.1:9093/api/v2/status"
            return json.dumps(
                {
                    "config": {"original": "reviewed"},
                    "versionInfo": {"version": "0.34.2"},
                    "uptime": "1970-01-01T00:00:01Z",
                }
            )
        calls.append(args)
        return ""

    monkeypatch.setattr(m, "_service_id", lambda name: "a" * 64)
    expected = "sha256:" + hashlib.sha256(b"reviewed").hexdigest()
    monkeypatch.setattr(m, "ALERTMANAGER_CONFIG", expected)
    monkeypatch.setattr(m.security, "_native", native)
    m._forward({"Api": 60}, 65, observed=65)
    calls.clear()
    m._forward({"Backup": 123, "Api": -60}, 240, observed=240)
    assert len(calls) == 2
    assert "alertname=PulsePlateStagingBackup" in calls[0]
    assert "--end=" + m._utc(480) in calls[0]
    assert "--end=" + m._utc(240) in calls[1]
    assert "environment=staging" in calls[1] and "alias=all" in calls[1]
    assert m.RUNBOOK in calls[1][-5]
    with pytest.raises(ValueError):
        m._forward({"arbitrary": 100}, 240, observed=240)
    assert len(calls) == 2


def test_independent_sender_bounded_repeat_and_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: list[EmailMessage] = []

    class Mail:
        def __init__(self, host: str, port: int, **kw: object) -> None:
            assert host == "smtp.resend.com" and port == 2465
            _assert_client_tls(kw["context"])

        def __enter__(self) -> Mail:
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def login(self, user: str, credential: str) -> None:
            assert user == "resend" and credential == "synthetic"

        def send_message(self, message: EmailMessage) -> dict[str, object]:
            messages.append(message)
            return {}

    monkeypatch.setattr(m, "_credential", lambda name: "synthetic")
    monkeypatch.setattr(m.smtplib, "SMTP_SSL", Mail)
    state: m.Json = {}
    for now, event in ((500, 100), (560, 100), (620, -100), (710, 710)):
        m._queue_external({"Path": event}, state, now, True)
        m._external_notice({"Path": event}, state, now)
    assert len(messages) == 2
    captured = BytesParser(policy=policy.default).parsebytes(messages[0].as_bytes())
    assert isinstance(captured, EmailMessage)
    assert captured["To"] == m.RECIPIENT
    assert captured["Subject"] == "PulsePlate staging observation: Path"
    assert [part.get_content_type() for part in captured.iter_parts()] == [
        "text/plain",
        "text/html",
    ]
    for subtype in ("html", "plain"):
        body = captured.get_body((subtype,))
        assert body is not None and body.get_content().count(m.RUNBOOK) == 1
        if subtype == "html":
            assert f'href="{m.RUNBOOK}"' in body.get_content()


def test_persisted_state_is_private_and_bounded(tmp_path: Path) -> None:
    path = tmp_path / "state"
    m._atomic(path, {"observed": 4})
    assert m._read(path, owner=os.getuid()) == {"observed": 4}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(OSError):
        m._read(link, owner=os.getuid())
    path.write_bytes(b"x" * 32769)
    with pytest.raises(ValueError):
        m._read(path, owner=os.getuid())


def test_observation_retains_incidents_and_redacts_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    flags: m.Observations = dict.fromkeys(m.EXTERNAL, False)
    flags["Provider"] = True
    monkeypatch.setattr(m, "_external", lambda now: flags)
    for now in (700, 760):
        m._observe("external", tmp_path, now, False)
    assert m._read(tmp_path / "state.json", owner=os.getuid())["events"] == {"Provider": 700}
    monkeypatch.setattr(m.sys, "argv", ["observer", "foreign-secret", "observe"])
    assert m.main() == 1
    captured = capsys.readouterr()
    assert "foreign-secret" not in captured.err + captured.out
    assert "observe_only" in captured.out


def test_origin_tls_retains_host_and_sni(monkeypatch: pytest.MonkeyPatch) -> None:
    class Socket:
        def __enter__(self) -> Socket:
            return self

        def __exit__(self, *args: object) -> None:
            pass

    def dial(address: tuple[str, int], timeout: int) -> Socket:
        assert address == ("127.0.0.1", 443) and timeout == 3
        return Socket()

    contexts: list[ssl.SSLContext] = []

    def wrap(context: ssl.SSLContext, raw: Socket, *, server_hostname: str) -> str:
        assert context is contexts[0]
        assert isinstance(raw, Socket) and server_hostname == m.DOMAIN
        return "loopback"

    class Client:
        sock: str

        def __init__(self, host: str, timeout: int, *, context: ssl.SSLContext) -> None:
            assert host == m.DOMAIN and timeout == 3
            _assert_client_tls(context)
            contexts.append(context)

        def request(self, method: str, path: str, headers: dict[str, str]) -> None:
            assert self.sock == "loopback" and method == "GET" and path == "/ready"
            assert headers == {}

        def getresponse(self) -> SimpleNamespace:
            return SimpleNamespace(status=503)

        def close(self) -> None:
            pass

    monkeypatch.setattr(socket, "create_connection", dial)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    monkeypatch.setattr(http.client, "HTTPSConnection", Client)
    assert m._api("/ready", local=True) == "path"
    monkeypatch.setattr(m, "_api", lambda path, **kw: "path")
    assert m._local(_healthy(1000), {}, 1000)["Database"] is None


@pytest.mark.parametrize("fault", ["missing", "wrong", "future", "unexpected", "stale"])
def test_unconfirmed_heartbeat_is_not_zero_usage(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    def read(path: Path, owner: int) -> m.Json:
        assert path == m.HEARTBEAT and owner == 0
        if fault == "missing":
            raise FileNotFoundError
        record: m.Json = {"target": m.DO_ID, "observed": 500}
        if fault == "wrong":
            record["target"] = "elsewhere"
        elif fault == "unexpected":
            record["event"] = 0
        else:
            record["observed"] = 501 if fault == "future" else 199
        return record

    monkeypatch.setattr(m, "_api", lambda path, **kw: "ok")
    monkeypatch.setattr(m, "_guest", lambda now: True)
    monkeypatch.setattr(m, "_read", read)
    flags = m._external(500, clock=lambda: 500)
    assert flags["Heartbeat"] and not flags["Telemetry"] and not flags["Path"]


def test_local_completion_only_after_successful_forward(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    directory = tmp_path / "pulseplate-ops03-local"
    directory.mkdir()
    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m, "CONFIG", tmp_path)
    monkeypatch.setattr(m, "SAMPLE", tmp_path / "sample")
    monkeypatch.setattr(m, "COMPLETED", tmp_path / "beat")
    monkeypatch.setattr(m, "_api", lambda *a, **kw: "ok")
    original_read = m._read
    original_stat = Path.lstat

    def read(path: Path, owner: int) -> m.Json:
        if path == m.SAMPLE:
            assert owner == 0
        return original_read(path, owner=os.getuid())

    def observe(path: Path) -> Any:
        if path == directory:
            return SimpleNamespace(st_uid=1001, st_mode=stat.S_IFDIR | 0o700)
        return original_stat(path)

    def sample(now: int) -> m.Json:
        return {**_healthy(now), "backup": False}

    def down(args: list[str]) -> str:
        if args[1] == "ps":
            return "a" * 64
        assert args[1] == "inspect"
        if "oneoff" in args[3]:
            return "False"
        return "wrong-image"

    monkeypatch.setattr(m, "_read", read)
    monkeypatch.setattr(Path, "lstat", observe)
    monkeypatch.setattr(m, "_sample", sample)
    monkeypatch.setattr(m.security, "_native", down)
    for phase in ("sample", "observe", "forward"):
        m._cycle("local", phase, 1000)
    assert json.loads(m.COMPLETED.read_text()) == {"observed": 1000, "target": m.DO_ID}
    m._cycle("local", "sample", 1040)
    m._cycle("local", "observe", 1040)
    monkeypatch.setattr(m, "_enabled", lambda profile: True)
    with pytest.raises(ValueError):
        m._cycle("local", "forward", 1040)
    assert json.loads(m.COMPLETED.read_text())["observed"] == 1000
    m._cycle("local", "sample", 1060)
    m._cycle("local", "observe", 1060)
    with pytest.raises(ValueError):
        m._cycle("local", "forward", 1060)
    with pytest.raises(ValueError):
        m._cycle("local", "forward", 1100)
    assert json.loads(m.COMPLETED.read_text())["observed"] == 1000
    assert json.loads((directory / "state.json").read_text())["events"] == {"Backup": 1000}


def test_sender_failure_preserves_state_and_reports_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flags: m.Observations = dict.fromkeys(m.EXTERNAL, False)
    flags.update(Heartbeat=True, Provider=True, Telemetry=None)

    def timeout(*args: object, **kwargs: object) -> None:
        raise TimeoutError("synthetic-private-detail")

    directory = tmp_path / "pulseplate-ops03-external"
    directory.mkdir()
    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m, "_enabled", lambda profile: True)
    monkeypatch.setattr(m, "_external", lambda now: flags)
    monkeypatch.setattr(m.smtplib, "SMTP_SSL", timeout)
    monkeypatch.setattr(m.sys, "argv", ["observer", "external", "observe"])
    assert m.main() == 1
    evidence = json.loads((directory / "state.json").read_text())
    assert set(evidence["events"]) == {"Heartbeat", "Provider"} and not evidence["sent"]
    assert evidence["outbox"]["Heartbeat"]["first"] == evidence["observed"]
    printed = capsys.readouterr()
    assert "DELIVERY_UNPROVEN" in printed.out
    assert "synthetic-private-detail" not in printed.err + printed.out
    monkeypatch.setattr(m.sys, "argv", ["observer", "external", "sample"])
    assert m.main() == 0


def test_notification_marker_rejects_symlinks_and_root_paths_are_fixed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(m, "CONFIG", tmp_path)
    marker = tmp_path / "local.enabled"
    assert not m._enabled("local")
    original = Path.lstat
    marker.write_text("enabled")

    def trusted(path: Path) -> Any:
        if path == tmp_path:
            return SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        if path == marker:
            actual = original(path)
            return SimpleNamespace(
                st_uid=0, st_mode=stat.S_IFMT(actual.st_mode) | 0o600, st_nlink=1
            )
        return original(path)

    monkeypatch.setattr(Path, "lstat", trusted)
    assert m._enabled("local")
    marker.rename(tmp_path / "regular")
    marker.symlink_to(tmp_path / "regular")
    with pytest.raises(ValueError):
        m._enabled("local")
    calls: list[list[str]] = []
    monkeypatch.setattr(m.security, "_native", calls.append)
    m._forward({}, 50, observed=50)
    assert calls == []
    with pytest.raises(ValueError):
        m._cycle("local", "other", 50)


def test_external_cycle_accepts_only_admitted_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    directory = tmp_path / "pulseplate-ops03-external"
    directory.mkdir()
    marker = tmp_path / "external.enabled"
    original = Path.lstat

    def observe(path: Path) -> Any:
        if path == marker:
            return SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o600, st_nlink=1)
        if path == tmp_path:
            return SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        return original(path)

    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m, "CONFIG", tmp_path)
    monkeypatch.setattr(Path, "lstat", observe)
    monkeypatch.setattr(m, "_external", lambda now: dict.fromkeys(m.EXTERNAL, False))
    m._cycle("external", "observe", 100)
    m._cycle("external", "forward", 101)
    assert json.loads((directory / "state.json").read_text())["sent"] == {}


def test_dns_failure_cannot_prove_access_recovery() -> None:
    flags: m.Observations = dict.fromkeys(m.EXTERNAL, False)
    state: m.Json = {}
    flags.update(Access=True, Path=None)
    assert m._advance("external", state, flags, 100)["Access"] == 100
    flags.update(Access=False, Dns=True)
    for now in (160, 220):
        assert m._advance("external", state, flags, now)["Access"] == 100
    flags.update(Dns=False, Path=False)
    assert m._advance("external", state, flags, 280)["Access"] == 100
    assert m._advance("external", state, flags, 340)["Access"] == -100


def _read_receipts_as_root(monkeypatch: pytest.MonkeyPatch) -> None:
    native = m._read

    def read(path: Path, *, owner: int) -> m.Json:
        assert owner == 0 and path in (m.ACCEPTED, m.RESOLVED)
        return native(path, owner=os.getuid())

    monkeypatch.setattr(m, "_read", read)


def _trusted_sender(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(m, "ACCEPTED", tmp_path / "accepted")
    monkeypatch.setattr(m, "_service_id", lambda _: "a" * 64)
    expected = "sha256:" + hashlib.sha256(b"reviewed").hexdigest()
    monkeypatch.setattr(m, "ALERTMANAGER_CONFIG", expected)
    status = {
        "versionInfo": {"version": "0.34.2"},
        "config": {"original": "reviewed"},
        "uptime": "1970-01-01T00:00:01Z",
    }
    monkeypatch.setattr(m.security, "_native", lambda args: json.dumps(status))


@pytest.mark.parametrize("scenario", ["lost", "stale", "reboot", "partial", "disabled"])
def test_local_opening_must_be_confirmed_before_close(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scenario: str
) -> None:
    directory = tmp_path / "pulseplate-ops03-local"
    directory.mkdir()
    _trusted_sender(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m, "RESOLVED", tmp_path / "resolved")
    monkeypatch.setattr(m, "COMPLETED", tmp_path / "completed")
    flags: m.Observations = dict.fromkeys(m.LOCAL, False)
    flags.update(Backup=True, Mount=scenario == "partial")
    native_read, native_stat = m._read, Path.lstat
    enabled = scenario != "disabled"
    sent: list[tuple[str, int, int, bool]] = []

    def read(path: Path, *, owner: int) -> m.Json:
        if path == m.SAMPLE:
            return {}
        if path in (m.ACCEPTED, m.RESOLVED):
            assert owner == 0
        return native_read(path, owner=os.getuid())

    def metadata(path: Path) -> Any:
        if path == directory:
            return SimpleNamespace(st_uid=1001, st_mode=stat.S_IFDIR | 0o700)
        return native_stat(path)

    def submit(cid: str, name: str, start: int, now: int, delayed: bool) -> None:
        if name == "Backup" and now < 1120 and scenario != "reboot":
            raise OSError("unavailable")
        sent.append((name, start, now, delayed))

    monkeypatch.setattr(m, "_local", lambda *args: flags)
    monkeypatch.setattr(m, "_read", read)
    monkeypatch.setattr(m, "_submit", submit)
    monkeypatch.setattr(m, "_enabled", lambda profile: enabled)
    monkeypatch.setattr(Path, "lstat", metadata)

    def tick(now: int) -> None:
        m._cycle("local", "observe", now)
        m._cycle("local", "forward", now)

    if scenario == "stale":
        m._atomic(m.ACCEPTED, {"Backup": [800, 810]})
    for now in (1000, 1060):
        if scenario in ("reboot", "disabled"):
            tick(now)
        else:
            with pytest.raises(OSError, match="local submission incomplete"):
                tick(now)
        flags.update(Backup=False, Mount=False)
    if scenario == "reboot":
        m.ACCEPTED.unlink()
    enabled = True
    tick(1120)
    if scenario == "disabled":
        assert not sent and not m.ACCEPTED.exists()
        return
    if scenario == "partial":
        assert ("Mount", -1000, 1120, False) in sent
    assert ("Backup", 1000, 1120, True) in sent
    receipt = json.loads(m.ACCEPTED.read_text())["Backup"]
    assert receipt["start"] == 1000 and receipt["first"] == receipt["last"] == 1120
    tick(1140)
    assert not any(name == "Backup" and start < 0 for name, start, _, _ in sent)
    close_at = 1180
    if scenario == "stale":
        for now in range(1180, 1480, 60):
            tick(now)
            assert sent[-1] == ("Backup", 1000, now, True)
        close_at = 1480
    tick(close_at)
    assert sent[-1] == ("Backup", -1000, close_at, False)
    count = len(sent)
    tick(close_at + 60)
    assert len(sent) == count


@pytest.mark.parametrize("fault", ["restart", "replacement", "expiry", "during", "failed_refresh"])
def test_opening_requires_continuous_live_alertmanager(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str
) -> None:
    _trusted_sender(monkeypatch, tmp_path)
    _read_receipts_as_root(monkeypatch)
    monkeypatch.setattr(m, "RESOLVED", tmp_path / "resolved")
    cid = "a" * 64
    status = {
        "versionInfo": {"version": "0.34.2"},
        "config": {"original": "reviewed"},
        "uptime": "1970-01-01T00:00:01.123456789Z",
    }
    restarted = "1970-01-01T00:18:00+00:00"
    sent: list[tuple[int, int, bool]] = []

    def submit(container: str, name: str, start: int, now: int, delayed: bool) -> None:
        assert container == cid and name == "Backup"
        if fault == "failed_refresh" and now == 1180:
            raise OSError
        sent.append((start, now, delayed))
        if fault == "during" and now == 1120:
            status["uptime"] = restarted

    monkeypatch.setattr(m, "_service_id", lambda name: cid)
    monkeypatch.setattr(m.security, "_native", lambda args: json.dumps(status))
    monkeypatch.setattr(m, "_submit", submit)
    m._forward({"Backup": 1000}, 1000, observed=1000)
    m._forward({"Backup": 1000}, 1060, observed=1060)
    original = json.loads(m.ACCEPTED.read_text())["Backup"]
    assert (original["first"], original["last"]) == (1000, 1060)
    assert "uptime" not in original and cid not in m.ACCEPTED.read_text()
    retry = 1120
    if fault == "restart":
        status["uptime"] = restarted
    elif fault == "replacement":
        cid = "b" * 64
    elif fault == "during":
        with pytest.raises(ValueError):
            m._forward({"Backup": -1000}, 1120, observed=1120)
        assert not m.RESOLVED.exists()
        assert json.loads(m.ACCEPTED.read_text())["Backup"] == original
        retry = 1180
    else:
        if fault == "failed_refresh":
            with pytest.raises(OSError):
                m._forward({"Backup": 1000}, 1180, observed=1180)
            assert json.loads(m.ACCEPTED.read_text())["Backup"] == original
        retry = 1300  # Last accepted refresh expired, regardless of the first send.
    for now in range(retry, retry + 315, 60):
        m._forward({"Backup": -1000}, now, observed=now)
        assert sent[-1] == (1000, now, True)
        entry = json.loads(m.ACCEPTED.read_text())["Backup"]
        assert (entry["first"], entry["last"]) == (retry, now)
        assert not m.RESOLVED.exists()
    m._forward({"Backup": -1000}, retry + 315, observed=retry + 315)
    assert sent[-1] == (-1000, retry + 315, False)
    assert json.loads(m.RESOLVED.read_text())["events"] == {"Backup": -1000}


@pytest.mark.parametrize(
    "uptime", [None, True, "later", "1970-02-31T00:00:01Z", "2099-01-01T00:00:01Z"]
)
def test_invalid_generation_cannot_confirm_submission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, uptime: object
) -> None:
    _trusted_sender(monkeypatch, tmp_path)
    status = {
        "versionInfo": {"version": "0.34.2"},
        "config": {"original": "reviewed"},
        "uptime": uptime,
    }
    monkeypatch.setattr(m.security, "_native", lambda args: json.dumps(status))
    with pytest.raises(ValueError):
        m._forward({"Backup": 100}, 100, observed=100)
    assert not m.ACCEPTED.exists()


@pytest.mark.parametrize("entry", [True, {"start": 20}, [20, 200]])
def test_invalid_receipt_never_grants_credit(entry: object) -> None:
    with pytest.raises(ValueError):
        m._local_receipt(entry, 100)


def test_same_labels_wait_for_resolution_and_refresh_recovered_reopening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _trusted_sender(monkeypatch, tmp_path)
    _read_receipts_as_root(monkeypatch)
    monkeypatch.setattr(m, "RESOLVED", tmp_path / "resolved")
    flags: m.Observations = dict.fromkeys(m.LOCAL, False)
    sent: list[tuple[str, int, int, bool]] = []
    directory = tmp_path / "observer"
    directory.mkdir()
    read = m._read

    def observe(path: Path, *, owner: int) -> m.Json:
        if path == m.SAMPLE:
            return {}
        if path.parent == directory:
            return dict(json.loads(path.read_text()))
        return read(path, owner=owner)

    def submit(cid: str, name: str, start: int, now: int, delayed: bool) -> None:
        sent.append((name, start, now, delayed))

    def tick(now: int, backup: bool | None) -> None:
        flags["Backup"] = backup
        m._observe("local", directory, now, True)
        state = json.loads((directory / "state.json").read_text())
        m._forward(state["events"], now, observed=now)

    monkeypatch.setattr(m, "_read", observe)
    monkeypatch.setattr(m, "_local", lambda *args: flags)
    monkeypatch.setattr(m, "_submit", submit)
    tick(1000, True)
    tick(1060, False)
    tick(1120, False)
    assert sent[-1] == ("Backup", -1000, 1120, False)
    flags["Mount"] = True
    tick(1180, True)
    tick(1240, False)
    tick(1300, False)
    tick(1360, None)
    tick(1420, False)
    tick(1434, False)
    assert sent[-1] == ("Mount", 1180, 1434, False)
    assert not [row for row in sent if row[0] == "Backup" and row[2] > 1120]
    for now in range(1435, 1750, 60):
        tick(now, False)
        assert sent[-1] == ("Backup", 1180, now, True)
        record = json.loads(m.ACCEPTED.read_text())["Backup"]
        assert record["first"] == 1435 and record["last"] == now
    tick(1750, False)
    assert sent[-1] == ("Backup", -1180, 1750, False)
    tick(1810, False)
    assert sent[-1] == ("Mount", 1180, 1810, False)
    assert set(json.loads(m.ACCEPTED.read_text())) == {"Backup", "Mount"}


@pytest.mark.parametrize("next_status", ["healthy", "unknown", "failed"])
def test_unconfirmed_local_close_retried_only_with_healthy_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, next_status: str
) -> None:
    directory = tmp_path / "pulseplate-ops03-local"
    directory.mkdir()
    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m, "RESOLVED", tmp_path / "ack")
    monkeypatch.setattr(m, "COMPLETED", tmp_path / "heartbeat")
    monkeypatch.setattr(m, "_enabled", lambda profile: True)
    native_read = m._read
    native_stat = Path.lstat
    flags: m.Observations = dict.fromkeys(m.LOCAL, False)
    flags["Backup"] = True
    forwarded: list[dict[str, int]] = []

    def read(path: Path, owner: int) -> m.Json:
        if path == m.SAMPLE:
            return {}
        if path == m.RESOLVED:
            assert owner == 0
        return native_read(path, owner=os.getuid())

    def metadata(path: Path) -> Any:
        if path == directory:
            return SimpleNamespace(st_uid=1001, st_mode=stat.S_IFDIR | 0o700)
        return native_stat(path)

    def submit(cid: str, name: str, start: int, now: int, delayed: bool) -> None:
        forwarded.append({name: start})
        if now == 1120:
            raise OSError("offline")

    monkeypatch.setattr(m, "_read", read)
    monkeypatch.setattr(Path, "lstat", metadata)
    monkeypatch.setattr(m, "_local", lambda *args: flags)
    _trusted_sender(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_submit", submit)

    def tick(now: int) -> None:
        m._cycle("local", "observe", now)
        m._cycle("local", "forward", now)

    tick(1000)
    flags["Backup"] = False
    tick(1060)
    with pytest.raises(OSError):
        tick(1120)
    assert forwarded[-1] == {"Backup": -1000}
    assert not m.RESOLVED.exists()
    assert json.loads(m.COMPLETED.read_text())["observed"] == 1060
    if next_status == "healthy":
        m._atomic(m.RESOLVED, {"observed": 1060, "events": {"Backup": -1000}})
    flags["Backup"] = {"healthy": False, "unknown": None, "failed": True}[next_status]
    tick(1180)
    if next_status != "healthy":
        assert forwarded[-1] == {"Backup": 1000}
        assert not m.RESOLVED.exists()
        flags["Backup"] = False
        tick(1240)
        assert forwarded[-1] == {"Backup": 1000}
        tick(1300)
    assert forwarded[-1] == {"Backup": -1000}
    closed_at = 1180 if next_status == "healthy" else 1300
    assert json.loads(m.RESOLVED.read_text()) == {
        "observed": closed_at,
        "events": {"Backup": -1000},
    }
    count = len(forwarded)
    tick(closed_at + 60)
    assert len(forwarded) == count


def test_provider_deadline_preserves_independent_notification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, int]] = []

    def slow_provider(now: int) -> bool:
        remaining = signal.getitimer(signal.ITIMER_REAL)[0]
        assert 0 < remaining <= 3
        signal.raise_signal(signal.SIGALRM)
        raise AssertionError("deadline did not interrupt the provider")

    def send(events: dict[str, int], state: m.Json, now: int) -> None:
        remaining = signal.getitimer(signal.ITIMER_REAL)[0]
        assert 0 < remaining <= 5
        sent.append(events)

    monkeypatch.setattr(m, "_guest", slow_provider)
    monkeypatch.setattr(m, "_api", lambda *a, **kw: "path")
    monkeypatch.setattr(m, "HEARTBEAT", tmp_path / "absent")
    monkeypatch.setattr(m, "_external_notice", send)
    for now in (100, 160, 220):
        m._observe("external", tmp_path, now, True)
    assert sent[-1] == {"Path": 100, "Provider": 100, "Heartbeat": 100}
    assert signal.getitimer(signal.ITIMER_REAL) == (0, 0)


@pytest.mark.parametrize("name", ["worker", "alertmanager"])
@pytest.mark.parametrize("oneoff", ["True", "", "<no value>", "false"])
def test_no_oneoff_substitution(monkeypatch: pytest.MonkeyPatch, name: str, oneoff: str) -> None:
    def native(args: list[str]) -> str:
        if args[1] == "ps":
            return "a" * 64
        assert args[1] == "inspect" and "com.docker.compose.oneoff" in args[3]
        return oneoff

    monkeypatch.setattr(m.security, "_native", native)
    with pytest.raises(ValueError):
        m._service(name)


@pytest.mark.parametrize("fault", ["wrong_version", "changed_receiver", "bad_status", "offline"])
def test_loaded_alertmanager_route_is_mandatory(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    def native(args: list[str]) -> str:
        if args[1] == "ps":
            return "a" * 64
        if args[1] == "inspect":
            return "False" if "oneoff" in args[3] else m.ALERTMANAGER
        assert args[1:4] == ["exec", "a" * 64, "/bin/wget"]
        assert args[-1] == "http://127.0.0.1:9093/api/v2/status"
        if fault == "offline":
            raise OSError
        if fault == "bad_status":
            return "[]"
        return json.dumps(
            {
                "versionInfo": {"version": "0.34.0" if fault == "wrong_version" else "0.34.2"},
                "uptime": "1970-01-01T00:00:01Z",
                "config": {"original": "changed" if fault == "changed_receiver" else "reviewed"},
            }
        )

    monkeypatch.setattr(m.security, "_native", native)
    expected = "sha256:" + hashlib.sha256(b"reviewed").hexdigest()
    monkeypatch.setattr(m, "ALERTMANAGER_CONFIG", expected)
    with pytest.raises((ValueError, OSError)):
        m._forward({"Api": 80}, 100, observed=100)


@pytest.mark.parametrize("stamp,stale", [(1002, False), (704, False), (703, True), (1005, True)])
def test_heartbeat_age_uses_actual_read_time(
    monkeypatch: pytest.MonkeyPatch, stamp: int, stale: bool
) -> None:
    timeline: list[str] = []

    def guest(now: int) -> bool:
        timeline.append("provider")
        return True

    def read(path: Path, owner: int) -> m.Json:
        timeline.append("relay")
        return {"target": m.DO_ID, "observed": stamp}

    def clock() -> float:
        assert timeline == ["provider", "relay"]
        return 1004.0

    monkeypatch.setattr(m, "_api", lambda *a, **kw: "ok")
    monkeypatch.setattr(m, "_guest", guest)
    monkeypatch.setattr(m, "_read", read)
    assert m._external(1000, clock=clock)["Heartbeat"] is stale


@pytest.mark.parametrize("fault", ["recursion", "overflow"])
def test_untrusted_provider_cannot_block_path_alert(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str
) -> None:
    def get(*args: object, **kwargs: object) -> tuple[int, m.Json]:
        if fault == "recursion":
            raise RecursionError
        metric = {"metric": {"host_id": m.DO_ID}, "values": [[10**400, "0"]]}
        return 200, {"status": "success", "data": {"resultType": "matrix", "result": [metric]}}

    monkeypatch.setattr(m, "_api", lambda *a, **kw: "path")
    monkeypatch.setattr(m, "_credential", lambda name: "synthetic")
    monkeypatch.setattr(m, "_get", get)
    monkeypatch.setattr(m, "HEARTBEAT", tmp_path / "missing")
    state: m.Json = {}
    for now in (100, 160, 220):
        flags = m._external(now)
        assert flags["Provider"] and flags["Telemetry"] is None
        events = m._advance("external", state, flags, now)
    assert events["Path"] == 100


@pytest.mark.parametrize("recurrence", [False, True])
def test_unsent_incidents_persist_through_close_and_restart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, recurrence: bool
) -> None:
    flags: m.Observations = dict.fromkeys(m.EXTERNAL, False)
    delivered: list[EmailMessage] = []
    connected = False

    class Mail:
        def __init__(self, *args: object, **kwargs: object) -> None:
            if not connected:
                raise TimeoutError

        def __enter__(self) -> Mail:
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def login(self, user: str, password: str) -> None:
            assert (user, password) == ("resend", "synthetic")

        def send_message(self, message: EmailMessage) -> dict[str, object]:
            delivered.append(message)
            return {}

    monkeypatch.setattr(m, "_external", lambda now: flags)
    monkeypatch.setattr(m, "_credential", lambda name: "synthetic")
    monkeypatch.setattr(m.smtplib, "SMTP_SSL", Mail)
    path = tmp_path / "state.json"

    # A was delivered. At its second healthy tick B opens while SMTP is down.
    connected = True
    flags["Provider"] = True
    m._observe("external", tmp_path, 100, True)
    flags["Provider"] = False
    m._observe("external", tmp_path, 160, True)
    assert len(delivered) == 1
    connected = False
    flags["Heartbeat"] = True
    with pytest.raises(TimeoutError):
        m._observe("external", tmp_path, 220, True)
    state = json.loads(path.read_text())
    assert state["sent"] == {} and state["outbox"]["Heartbeat"]["first"] == 220

    # A recurs immediately, and B recovers before the next successful SMTP connection.
    flags.update(Provider=True, Heartbeat=False)
    for now in (280, 340):
        with pytest.raises(TimeoutError):
            m._observe("external", tmp_path, now, True)
    state = json.loads(path.read_text())
    assert state["outbox"]["Heartbeat"]["recovered"] == 340
    assert state["outbox"]["Provider"]["first"] == 280
    flags["Heartbeat"] = recurrence
    connected = True
    m._observe("external", tmp_path, 400, True)
    assert len(delivered) == 2
    body = delivered[-1].get_body(("plain",))
    assert body is not None
    content = body.get_content()
    assert "Provider: started " + m._utc(280) in content
    assert "Heartbeat: started " + m._utc(220) in content
    if recurrence:
        assert "latest recurrence " + m._utc(400) in content
        assert "recovered " not in content
    else:
        assert "recovered " + m._utc(340) in content
    state = json.loads(path.read_text())
    assert state["outbox"] == {}
    assert ("Heartbeat" in state["sent"]) is recurrence
    m._observe("external", tmp_path, 460, True)
    assert len(delivered) == 2


def test_observe_only_incident_never_backfilled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    flags: m.Observations = dict.fromkeys(m.EXTERNAL, False)
    monkeypatch.setattr(m, "_external", lambda now: flags)
    flags["Heartbeat"] = True
    m._observe("external", tmp_path, 100, False)
    flags["Heartbeat"] = False
    for now in (160, 220):
        m._observe("external", tmp_path, now, False)
    m._observe("external", tmp_path, 280, True)
    assert json.loads((tmp_path / "state.json").read_text())["outbox"] == {}
