"""Offline byte-preservation and rejection tests for the fixed Pillow backport."""

from __future__ import annotations

import base64
import csv
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import sysconfig
from urllib.error import HTTPError
import zipfile

import pytest

from scripts.ci import audit_fastembed_compat as audit
from scripts.ci import build_pillow_backport as builder
from scripts.ci import check_private_python_proxy_health as proxy
from scripts.ci import compile_locked_python_requirements as compiler
from scripts.ci import install_locked_python_requirements as installer

INFO = "pillow-13.0.0.dist-info/"
NEW_INFO = "pillow-13.0.0+pulseplate.1.dist-info/"
EXTENSION = b"synthetic compiled replacement"
METADATA = b"Metadata-Version: 2.4\nName: pillow\nVersion: 13.0.0\n\nKeep Version: 13.0.0\n"
HEADER = b"Wheel-Version: 1.0\nGenerator: setuptools (84.0.0)\nRoot-Is-Purelib: false\n"


def _digest(content: bytes) -> str:
    encoded = base64.urlsafe_b64encode(hashlib.sha256(content).digest())
    return "sha256=" + encoded.rstrip(b"=").decode("ascii")


def _source(python: str = "313", arch: str = "x86_64", *, fault: str = "") -> bytes:
    native = f"PIL/_imagingmath.cpython-{python}-{arch}-linux-gnu.so"
    tag = f"Tag: cp{python}-cp{python}-manylinux_2_"
    wheel = HEADER + f"{tag}27_{arch}\n{tag}28_{arch}\n\n".encode()
    members = {
        "PIL/": b"",
        "PIL/__init__.py": b'raise AssertionError("wheel code executed")',
        "PIL/_version.py": b'__version__ = "13.0.0"\n',
        "PIL/_imagingmath.pyi": b"unchanged stubs",
        native: b"original",
        "pillow.libs/libpng.so": b"original library",
        INFO: b"",
        INFO + "METADATA": METADATA,
        INFO + "WHEEL": wheel,
        INFO + "licenses/": b"",
        INFO + "licenses/LICENSE": b"license",
        INFO + "sboms/": b"",
        INFO + "sboms/auditwheel.cdx.json": b'{"upstream":true}',
    }
    if fault == "metadata":
        members[INFO + "METADATA"] = b"Version: 13.0.0\n" + METADATA
    elif fault == "wheel":
        members[INFO + "WHEEL"] = wheel.replace(b"2_27", b"2_29")
    elif fault == "extension":
        members["PIL/_imagingmath.so"] = members.pop(native)
    elif fault == "signature":
        members[INFO + "RECORD.jws"] = b"stale"
    elif fault == "traversal":
        members["PIL/../other"] = b"unexpected"
    elif fault == "directory":
        members["PIL/"] = b"hidden bytes"

    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    for name, content in members.items():
        if not name.endswith("/"):
            writer.writerow((name, _digest(content), len(content)))
    writer.writerow((INFO + "RECORD", "", ""))
    members[INFO + "RECORD"] = record.getvalue().encode()
    if fault == "record":
        members[native] += b"unrecorded"
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in members.items():
            item = zipfile.ZipInfo(name, (2026, 10, 23, 12, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            mode = stat.S_IFDIR | 0o755 if name.endswith("/") else stat.S_IFREG | 0o644
            if fault == "symlink" and name == native:
                mode = stat.S_IFLNK | 0o777
            item.external_attr = mode << 16
            archive.writestr(item, content)
        if fault == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate name"):
                archive.writestr(native, b"second")
    return output.getvalue()


def _bind(
    monkeypatch: pytest.MonkeyPatch, source: bytes, python: str = "313", arch: str = "x86_64"
) -> str:
    selected = next(p for p in builder.PAIRS if (p.python, p.arch) == (python, arch))
    pair = replace(
        selected,
        source_sha256=hashlib.sha256(source).hexdigest(),
        extension_sha256=hashlib.sha256(EXTENSION).hexdigest(),
    )
    monkeypatch.setattr(builder, "PAIRS", (pair,))
    return f"pillow-13.0.0-cp{python}-cp{python}-manylinux_2_27_{arch}.manylinux_2_28_{arch}.whl"


@pytest.mark.parametrize(
    ("python", "arch"),
    [("311", "x86_64"), ("312", "x86_64"), ("313", "x86_64"), ("313", "aarch64")],
)
def test_only_permitted_bytes_change(
    monkeypatch: pytest.MonkeyPatch, python: str, arch: str
) -> None:
    source = _source(python, arch)
    name = _bind(monkeypatch, source, python, arch)
    result = builder.transform_wheel(name, source, EXTENSION)
    assert builder.transform_wheel(name, source, EXTENSION) == result
    filename, content = result
    abi = f"cp{python}-cp{python}-manylinux_2_36_{arch}"
    assert filename == f"pillow-13.0.0+pulseplate.1-{abi}.whl"
    with (
        zipfile.ZipFile(io.BytesIO(source)) as original,
        zipfile.ZipFile(io.BytesIO(content)) as derived,
    ):
        expected = {
            f"PIL/_imagingmath.cpython-{python}-{arch}-linux-gnu.so": EXTENSION,
            INFO + "METADATA": METADATA.replace(b"13.0.0", b"13.0.0+pulseplate.1", 1),
            INFO + "WHEEL": HEADER + f"Tag: {abi}\n\n".encode(),
        }
        for old, new in zip(original.infolist(), derived.infolist(), strict=True):
            assert new.filename == old.filename.replace(INFO, NEW_INFO, 1)
            assert (new.external_attr, new.date_time) == (old.external_attr, old.date_time)
            assert new.compress_type == zipfile.ZIP_STORED
            if old.filename != INFO + "RECORD":
                assert derived.read(new) == expected.get(old.filename, original.read(old))
        record = NEW_INFO + "RECORD"
        rows = list(csv.reader(io.StringIO(derived.read(record).decode())))
        files = [member.filename for member in derived.infolist() if not member.is_dir()]
        assert sorted(row[0] for row in rows) == sorted(files)
        for path, digest, size in rows:
            payload = derived.read(path)
            assert (digest, size) == (
                ("", "") if path == record else (_digest(payload), str(len(payload)))
            )


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ("duplicate", "duplicate_member"),
        ("record", "record_integrity"),
        ("metadata", "metadata_identity"),
        ("wheel", "wheel_tags"),
        ("traversal", "invalid_wheel_member"),
        ("symlink", "invalid_wheel_member"),
        ("directory", "invalid_wheel_member"),
        ("extension", "unexpected_wheel_inventory"),
        ("signature", "unexpected_wheel_inventory"),
    ],
)
def test_rejects_malformed_admitted_archive(
    monkeypatch: pytest.MonkeyPatch, fault: str, error: str
) -> None:
    source = _source(fault=fault)
    filename = _bind(monkeypatch, source)
    with pytest.raises(ValueError, match=f"^{error}$"):
        builder.transform_wheel(filename, source, EXTENSION)


def test_size_bound_before_member_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _source()
    name = _bind(monkeypatch, source)
    monkeypatch.setattr(builder, "PAYLOAD_LIMIT", 1)
    with pytest.raises(ValueError, match="^wheel_size_limit$"):
        builder.transform_wheel(name, source, EXTENSION)


def test_input_identity_before_zip_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _source()
    name = _bind(monkeypatch, source)
    with pytest.raises(ValueError, match="^unsupported_source_filename$"):
        builder.transform_wheel(name.replace("313", "314"), source, EXTENSION)
    with pytest.raises(ValueError, match="^source_identity$"):
        builder.transform_wheel(name, b"not a wheel", EXTENSION)
    with pytest.raises(ValueError, match="^extension_identity$"):
        builder.transform_wheel(name, source, EXTENSION + b"changed")


@pytest.fixture
def inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    source = _source()
    wheel = tmp_path / _bind(monkeypatch, source)
    extension = tmp_path / "compiled.so"
    output = tmp_path / "out"
    output.mkdir()
    wheel.write_bytes(source)
    extension.write_bytes(EXTENSION)
    return wheel, extension, output


def test_cli_exclusive_output(
    inputs: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    wheel, extension, output = inputs
    args = [
        "--source-wheel",
        str(wheel),
        "--extension",
        str(extension),
        "--output-dir",
        str(output),
    ]
    assert builder.main(args) == 0
    name, content = builder.transform_wheel(wheel.name, wheel.read_bytes(), EXTENSION)
    result = output / name
    assert result.read_bytes() == content
    assert result.stat().st_mode & 0o077 == 0
    assert builder.main(args) == 1
    assert "FileExistsError" in capsys.readouterr().err
    assert result.read_bytes() == content
    extension.write_bytes(b"another build")
    assert builder.main(args) == 1
    assert "extension_identity" in capsys.readouterr().err
    assert result.read_bytes() == content


@pytest.mark.parametrize("index", [0, 1, 2], ids=["source", "extension", "directory"])
def test_rejects_symlinks(inputs: tuple[Path, Path, Path], index: int) -> None:
    target = inputs[index]
    saved = target.with_name("original")
    target.rename(saved)
    target.symlink_to(saved)
    with pytest.raises(OSError):
        builder.build_wheel(*inputs)
    assert not list(inputs[2].iterdir())


def test_rejects_hardlink_and_occupied_output(inputs: tuple[Path, Path, Path]) -> None:
    wheel, extension, output = inputs
    linked = extension.with_name("link")
    linked.hardlink_to(extension)
    with pytest.raises(ValueError, match="^input_not_single_regular_file$"):
        builder.build_wheel(*inputs)
    linked.unlink()
    name, _ = builder.transform_wheel(wheel.name, wheel.read_bytes(), EXTENSION)
    (output / name).symlink_to(extension)
    with pytest.raises(FileExistsError):
        builder.build_wheel(*inputs)
    assert extension.read_bytes() == EXTENSION


def test_builder_and_installer_bind_the_same_four_extensions() -> None:
    expected = {
        ("311", "x86_64"),
        ("312", "x86_64"),
        ("313", "x86_64"),
        ("313", "aarch64"),
    }
    assert {(pair.python, pair.arch) for pair in builder.PAIRS} == expected
    assert len(builder.PAIRS) == len(installer.PILLOW_BACKPORTS) == len(expected)
    assert builder.PRIVATE_VERSION == installer.PILLOW_PRIVATE_VERSION == "13.0.0+pulseplate.1"
    for pair in builder.PAIRS:
        approved = installer.PILLOW_BACKPORTS[pair.output_filename]
        assert approved.extension_sha256 == pair.extension_sha256
        assert approved.member == pair.member
        assert len(bytes.fromhex(approved.sha256)) == len(bytes.fromhex(pair.source_sha256)) == 32
        assert approved.size > 0


def _clock(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    class Clock:
        @staticmethod
        def now(tz: timezone) -> datetime:
            assert tz is timezone.utc
            return instant

    monkeypatch.setattr(installer, "datetime", Clock)


@pytest.fixture
def private_wheel(
    inputs: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    _clock(monkeypatch, datetime(2027, 1, 21, 23, 59, 59, tzinfo=timezone.utc))
    wheel = builder.build_wheel(*inputs)
    approved = installer.PILLOW_BACKPORTS[wheel.name]
    monkeypatch.setitem(
        installer.PILLOW_BACKPORTS,
        wheel.name,
        replace(
            approved,
            size=wheel.stat().st_size,
            sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
            extension_sha256=hashlib.sha256(EXTENSION).hexdigest(),
        ),
    )
    lock = wheel.parent.parent / "requirements.txt"
    lock.write_text("pillow==13.0.0+pulseplate.1\n", encoding="utf-8")
    return wheel, lock


def _inspect(wheel: Path, lock: Path) -> installer.ValidatedWheel:
    return installer._validate_exact_wheelhouse(
        wheelhouse=wheel.parent, expected=installer._exact_locked_artifacts([lock])
    )[0]


@pytest.mark.parametrize("fault", ["wrong-size", "wrong-hash", "wrong-abi", "unknown-tag"])
def test_corrupt_wheel_rejected_before_pip(private_wheel: tuple[Path, Path], fault: str) -> None:
    wheel, lock = private_wheel
    assert _inspect(wheel, lock).path == wheel
    if fault == "wrong-size":
        wheel.write_bytes(wheel.read_bytes() + b"1")
    elif fault == "wrong-hash":
        wheel.write_bytes(b"!" + wheel.read_bytes()[1:])
    else:
        new = "cp312-cp312" if fault == "wrong-abi" else "cp314-cp314"
        wheel = wheel.rename(wheel.with_name(wheel.name.replace("cp313-cp313", new)))
    with pytest.raises(RuntimeError, match="Private Pillow wheel identity mismatch"):
        _inspect(wheel, lock)


def test_utc_expiry_blocks_only_private_wheels(
    private_wheel: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel, lock = private_wheel
    assert _inspect(wheel, lock).path == wheel
    _clock(monkeypatch, datetime(2027, 1, 22, tzinfo=timezone.utc))
    with pytest.raises(RuntimeError, match="Private Pillow backport expired"):
        _inspect(wheel, lock)
    with pytest.raises(RuntimeError, match="Private Pillow backport expired"):
        installer._private_pillow_selected([lock])
    wheel.unlink()
    public = wheel.parent / builder.PAIRS[0].source_filename
    public.write_bytes(_source())
    lock.write_text("pillow==13.0.0\n", encoding="utf-8")
    assert not installer._private_pillow_selected([lock])
    assert _inspect(public, lock).path == public


def test_unqualified_private_version_and_direct_proxy_rejected(
    private_wheel: tuple[Path, Path],
) -> None:
    _, lock = private_wheel
    with pytest.raises(RuntimeError, match="Private Pillow requires a verified wheelhouse"):
        installer.install_from_proxy(
            python_executable=sys.executable,
            requirement_files=[lock],
            constraints_file=None,
            index_url="https://packages.example.invalid/simple/",
            trusted_host=None,
        )
    lock.write_text("Pillow == 13.0.0+pulseplate.2\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Unsupported private Pillow coordinate"):
        installer._private_pillow_selected([lock])
    lock.write_text("pillow-extra==13.0.0+pulseplate.1\n", encoding="utf-8")
    assert not installer._private_pillow_selected([lock])


def test_no_sdk_direct_request_uses_verified_wheelhouse(
    private_wheel: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel, lock = private_wheel
    resources, calls = _mock_index(monkeypatch, wheel)
    _target_tags(monkeypatch, ["cp313-cp313-manylinux_2_36_x86_64"])
    monkeypatch.delenv(installer.PSYCOPG_SDK_ENV, raising=False)
    monkeypatch.setattr(
        installer,
        "resolve_private_proxy_settings",
        lambda **kwargs: ("https://packages.example.invalid/simple/", None),
    )
    observed: list[bytes] = []

    def download(command: list[str]) -> None:
        assert command[1:4] == ["-m", "pip", "download"]
        assert "--no-deps" in command
        assert "--extra-index-url" not in command
        assert not Path(command[command.index("--requirement") + 1]).read_bytes().strip()

    def guarded_install(**kwargs: object) -> int:
        assert kwargs["consume_only"] is True
        assert kwargs["index_url"] == ""
        house = kwargs["wheelhouse_dir"]
        assert isinstance(house, Path)
        observed.append((house / wheel.name).read_bytes())
        return 0

    monkeypatch.setattr(installer, "run_command", download)
    monkeypatch.setattr(installer, "install_with_guard", guarded_install)
    constraints = lock.with_name("constraints.txt")
    constraints.write_bytes(b"")
    args = [
        "--requirements-file",
        str(lock),
        "--constraints-file",
        str(constraints),
        "--install-mode",
        "direct-proxy",
    ]
    assert installer.main(args) == 0
    assert observed == [wheel.read_bytes()]
    assert len(calls) == 2 and calls[0] == PAGE and calls[1].endswith(wheel.name)
    resources[calls[1]] = b"tampered"
    assert installer.main(args) == 1
    assert len(observed) == 1


def test_isolated_dev_install_uses_only_the_staged_proxy_sibling(tmp_path: Path) -> None:
    """Run CD's isolated CLI through the real page parser to a rejected native download."""
    staged = tmp_path / "checkout" / "scripts" / "ci"
    staged.mkdir(parents=True)
    script = staged / "install_locked_python_requirements.py"
    script.write_bytes(Path(installer.__file__).read_bytes())
    sibling = staged / "check_private_python_proxy_health.py"
    links = []
    for name, wheel in installer.PILLOW_BACKPORTS.items():
        digest = wheel.sha256
        url = f"{INDEX}+f/{digest[:3]}/{digest[3:16]}/{name}#sha256={digest}"
        links.append(f'<a href="{url}">{name}</a>')
    # Preserve the sibling's full import graph and replace only the HTTP boundary.
    sibling.write_text(
        Path(proxy.__file__).read_text(encoding="utf-8")
        + "\n\ndef fetch_project_page(url, **kwargs):\n"
        + "    assert sys.flags.isolated and kwargs['authorization_header'] is None\n"
        + f"    if url == {PAGE!r}:\n"
        + f"        return 200, {''.join(links).encode()!r}\n"
        + f"    assert url.startswith({INDEX!r} + '+f/')\n"
        + "    return 200, b'invalid synthetic wheel'\n",
        encoding="utf-8",
    )
    schema = tmp_path / "checkout/tests/fixtures/dependency_security_schema.json"
    schema.parent.mkdir(parents=True)
    schema.write_text('{"min_versions":{"pillow":"13.0.0+pulseplate.1"}}', encoding="utf-8")
    lock = tmp_path / "checkout/requirements-dev.txt"
    lock.write_text("pillow==13.0.0+pulseplate.1\n", encoding="utf-8")
    constraints = lock.with_name("constraints.txt")
    constraints.write_bytes(lock.read_bytes())
    home = tmp_path / "installer-home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": os.defpath, "PIP_CONFIG_FILE": os.devnull}
    venv = tmp_path / "venv"
    subprocess.run(
        [sys.executable, "-I", "-m", "venv", str(venv)],
        env=env,
        cwd=tmp_path,
        check=True,
        timeout=60,
    )
    python = str(venv / "bin/python")
    # A second venv can share the loader binary but has its own pip provider.
    assert installer._pillow_target_filename(python) == installer._pillow_target_filename(
        sys.executable
    )
    decoy = tmp_path / sibling.name
    decoy.write_text("raise SystemExit(76)\n", encoding="utf-8")

    def launch(*flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                python,
                "-I",
                str(script),
                "--python-executable",
                python,
                "--requirements-file",
                str(lock),
                "--constraints-file",
                str(constraints),
                "--require-virtualenv",
                "--install-mode",
                "direct-proxy",
                "--index-url",
                "https://packages.pulseplate.app/root/pulseplate/+simple/",
                *flags,
            ],
            cwd=tmp_path,
            env={**env, "PYTHONPATH": str(tmp_path)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    preflight = launch("--preflight-only")
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    rejected = launch()
    assert rejected.returncode == 1, rejected.stderr
    assert "Pillow backport wheel content mismatch" in rejected.stdout, rejected.stderr
    sibling.unlink()
    sibling.symlink_to(decoy)
    missing = launch()
    assert missing.returncode == 1, missing.stderr
    assert "Missing regular private proxy health helper" in missing.stdout


def test_installer_rebinds_wheel_before_each_install(
    private_wheel: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel, lock = private_wheel
    _target_tags(monkeypatch, ["cp313-cp313-manylinux_2_36_x86_64"])
    observed: list[str] = []

    def install(command: list[str]) -> None:
        assert "--no-index" in command
        observed.append("install")

    def verify(python: str, artifact: installer.ValidatedWheel) -> None:
        assert python == sys.executable
        assert artifact.path == wheel
        observed.append("verify")

    monkeypatch.setattr(installer, "run_command", install)
    monkeypatch.setattr(installer, "_verify_installed_pillow", verify)

    def consume() -> None:
        installer.install_from_wheelhouse(
            python_executable=sys.executable,
            requirement_files=[lock],
            constraints_file=None,
            wheelhouse_dir=wheel.parent,
        )

    consume()
    assert observed == ["install", "verify"]
    wheel.write_bytes(b"unapproved")
    with pytest.raises(RuntimeError, match="Private Pillow wheel identity mismatch"):
        consume()
    wheel.unlink()
    with pytest.raises(RuntimeError, match="Expected exactly one private Pillow wheel"):
        consume()
    assert observed == ["install", "verify"]


def test_installed_extension_is_observed_without_import(
    private_wheel: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel, lock = private_wheel
    artifact = _inspect(wheel, lock)
    # A synthetic venv exercises the real isolated PathFinder probe. No pip,
    # package import or execution of the synthetic shared object is possible.
    venv = lock.parent / "target"
    python = venv / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site = venv / "lib" / version / "site-packages"
    package = site / "PIL"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "raise RuntimeError('must not import')\n", encoding="utf-8"
    )
    extension = package / ("_imagingmath" + str(sysconfig.get_config_var("EXT_SUFFIX")))
    extension.write_bytes(EXTENSION)
    metadata = site / NEW_INFO / "METADATA"
    metadata.parent.mkdir()
    with zipfile.ZipFile(wheel) as archive:
        metadata.write_bytes(archive.read(NEW_INFO + "METADATA"))
    approved = installer.PILLOW_BACKPORTS[wheel.name]
    monkeypatch.setitem(
        installer.PILLOW_BACKPORTS,
        wheel.name,
        replace(approved, member=f"PIL/{extension.name}"),
    )
    installer._verify_installed_pillow(str(python), artifact)
    extension.write_bytes(b"unqualified existing install")
    with pytest.raises(RuntimeError, match="Installed Pillow backport identity mismatch"):
        installer._verify_installed_pillow(str(python), artifact)
    extension.write_bytes(EXTENSION)
    metadata.write_bytes(b"another distribution")
    with pytest.raises(RuntimeError, match="Installed Pillow backport identity mismatch"):
        installer._verify_installed_pillow(str(python), artifact)
    extension.rename(package / "_imagingmath.so")
    with pytest.raises(RuntimeError, match="Installed Pillow extension path mismatch"):
        installer._verify_installed_pillow(str(python), artifact)


SCANNER_WARNING = (
    b"WARNING:pip_audit._cli:--no-deps is supported, but users are encouraged to fully hash "
    b"their pinned dependencies\n"
    b"WARNING:pip_audit._cli:Consider using a tool like `pip-compile`: "
    b"https://pip-tools.readthedocs.io/en/latest/#using-hashes\n"
    b"Found 1 known vulnerability in 1 package\n"
)
PRIVATE_LOCK = b"pillow==13.0.0+pulseplate.1  # retained\nnumpy==2.4.6\n"


INDEX = "https://packages.pulseplate.app/root/pulseplate-pillow-137940/"
PAGE = INDEX + "+simple/pillow/"


def _target_tags(monkeypatch: pytest.MonkeyPatch, tags: list[str]) -> None:
    from pip._vendor.packaging import tags as wheel_tags

    monkeypatch.setattr(wheel_tags, "sys_tags", lambda: iter(tags))


def _mock_index(
    monkeypatch: pytest.MonkeyPatch, override: Path | None = None
) -> tuple[dict[str, bytes], list[str]]:
    _clock(monkeypatch, datetime(2027, 1, 21, 12, tzinfo=timezone.utc))
    resources: dict[str, bytes] = {}
    anchors: list[str] = []
    calls: list[str] = []
    for filename, approved in installer.PILLOW_BACKPORTS.items():
        extension = f"fixture {approved.member}".encode()
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as wheel:
            wheel.writestr(approved.member, extension)
        body = (
            override.read_bytes()
            if override is not None and filename == override.name
            else output.getvalue()
        )
        digest = hashlib.sha256(body).hexdigest()
        encoded = filename.replace("+", "%2B") if "aarch64" in filename else filename
        link = f"{INDEX}+f/{digest[:3]}/{digest[3:16]}/{encoded}"
        resources[link] = body
        anchors.append(f'<a href="{link}#sha256={digest}">{filename}</a>')
        monkeypatch.setitem(
            installer.PILLOW_BACKPORTS,
            filename,
            replace(
                approved,
                size=len(body),
                sha256=digest,
                extension_sha256=hashlib.sha256(extension).hexdigest(),
            ),
        )
    resources[PAGE] = "\n".join(anchors).encode()

    def fetch(
        url: str, *, timeout_seconds: int, max_bytes: int, authorization_header: str | None
    ) -> tuple[int, bytes]:
        calls.append(url)
        assert authorization_header == "Basic synthetic"
        assert timeout_seconds == 60
        assert url in resources
        assert 0 < max_bytes <= 100_000
        return 200, resources[url]

    monkeypatch.setattr(installer, "_admit_private_proxy_netrc_auth", lambda **_: "Basic synthetic")
    monkeypatch.setattr(proxy, "fetch_project_page", fetch)
    return resources, calls


def _audit_input(tmp_path: Path) -> tuple[Path, Path, Path]:
    lock = tmp_path / "requirements.txt"
    lock.write_bytes(PRIVATE_LOCK)
    work = tmp_path / "work"
    work.mkdir(mode=0o700)
    return lock, tmp_path / "pip-audit.json", work


def _scanner_report() -> bytes:
    return (
        b'{"dependencies":[{"name":"pillow","version":"13.0.0","vulns":['
        b'{"id":"CVE-2026-137940","aliases":["GHSA-rr9w-vmjp-9cg9"],'
        b'"description":"Upstream advisory","fix_versions":[]}]},'
        b'{"name":"numpy","version":"2.4.6","vulns":[]}],"fixes":[]}'
    )


@pytest.fixture
def comparison(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    lock, output, work = _audit_input(tmp_path)
    _mock_index(monkeypatch)
    audit.prepare(lock, output, work)
    assert (work / "comparand.txt").read_bytes() == b"pillow==13.0.0  # retained\nnumpy==2.4.6\n"
    output.write_bytes(_scanner_report())
    output.with_suffix(".stderr.log").write_bytes(SCANNER_WARNING)
    return lock, output, work


def _validate(
    inputs: tuple[Path, Path, Path], *, status: int = 1, version: str = "pip-audit 2.10.1"
) -> bool:
    return audit.validate(
        *inputs, scanner_exit=status, scanner_version=version, auditor="/synthetic/pip-audit"
    )


def test_policy_preserves_failure_and_binds_four_wheels(
    comparison: tuple[Path, Path, Path],
) -> None:
    lock, output, _ = comparison
    assert _validate(comparison)
    assert output.read_bytes() == _scanner_report()
    assert output.with_suffix(".stderr.log").read_bytes() == SCANNER_WARNING
    assert lock.read_bytes() == PRIVATE_LOCK
    evidence = json.loads(output.with_suffix(".evidence.json").read_bytes())
    assert evidence["passed"] is False
    assert evidence["scanner_exit"] == 1
    assert evidence["findings"] == 1
    assert evidence["policy_passed"] is True
    assert evidence["pillow_disposition"] == "CVE-2026-137940"
    assert evidence["private_version_directly_audited"] is False
    assert evidence["pillow_expires_utc"] == "2027-01-22"
    assert evidence["query_coordinates"]["pillow"] == "13.0.0"
    assert evidence["original_coordinates"]["pillow"] == "13.0.0+pulseplate.1"
    assert evidence["raw_report_sha256"] == hashlib.sha256(_scanner_report()).hexdigest()
    assert evidence["raw_stderr_sha256"] == hashlib.sha256(SCANNER_WARNING).hexdigest()
    assert evidence["pillow_backport_proof"] == {
        name: {"wheel_sha256": row.sha256, "extension_sha256": row.extension_sha256}
        for name, row in installer.PILLOW_BACKPORTS.items()
    }


@pytest.mark.parametrize(
    "fault",
    [
        "zero",
        "extra",
        "duplicate",
        "duplicate-key",
        "wrong-package",
        "another-id",
        "alias",
        "fixed",
        "unknown-field",
        "missing-description",
        "empty-description",
        "omitted-row",
        "wrong-version",
        "exit-zero",
        "exit-error",
        "scanner-version",
        "stderr",
    ],
)
def test_scanner_drift_blocks_backport(comparison: tuple[Path, Path, Path], fault: str) -> None:
    _, output, _ = comparison
    report = json.loads(_scanner_report())
    pillow, numpy = report["dependencies"]
    finding = pillow["vulns"][0]
    status, version = 1, "pip-audit 2.10.1"
    if fault == "zero":
        pillow["vulns"] = []
        status = 0
    elif fault == "extra":
        numpy["vulns"] = [finding]
    elif fault == "duplicate":
        pillow["vulns"].append(finding)
    elif fault == "wrong-package":
        numpy["vulns"], pillow["vulns"] = [finding], []
    elif fault == "another-id":
        finding["id"] += "0"
    elif fault == "alias":
        finding["aliases"].append("GHSA-unrelated")
    elif fault == "fixed":
        finding["fix_versions"] = ["13.0.1"]
    elif fault == "unknown-field":
        finding["approved"] = True
    elif fault == "missing-description":
        del finding["description"]
    elif fault == "empty-description":
        finding["description"] = " "
    elif fault == "omitted-row":
        report["dependencies"].remove(numpy)
    elif fault == "wrong-version":
        pillow["version"] = "13.0.0+pulseplate.1"
    elif fault == "exit-zero":
        status = 0
    elif fault == "exit-error":
        status = 2
    elif fault == "scanner-version":
        version = "pip-audit 2.10.2"
    elif fault == "stderr":
        output.with_suffix(".stderr.log").write_bytes(SCANNER_WARNING + b"ERROR: connection\n")
    raw = json.dumps(report).encode()
    if fault == "duplicate-key":
        raw = raw.replace(b'"id":', b'"id":"another","id":')
    output.write_bytes(raw)
    assert not _validate(comparison, status=status, version=version)
    assert output.read_bytes() == raw
    evidence = json.loads(output.with_suffix(".evidence.json").read_bytes())
    assert evidence["scanner_exit"] == status
    assert evidence["policy_passed"] is False
    assert evidence["pillow_disposition"] is None


@pytest.mark.parametrize("fault", ["missing", "extra", "changed", "link", "extension", "expired"])
def test_recheck_all_staged_bytes_before_disposition(
    comparison: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    _, output, work = comparison
    directory = work / "pillow-backport"
    filename = next(name for name in installer.PILLOW_BACKPORTS if "aarch64" in name)
    selected = directory / filename
    expected: type[Exception] = audit.AuditFailure
    reason = "pillow_wheel_inventory"
    if fault == "missing":
        selected.unlink()
    elif fault == "extra":
        (directory / "extra").write_bytes(b"")
    elif fault == "changed":
        selected.write_bytes(b"changed")
        reason = "pillow_wheel_identity"
    elif fault == "link":
        backup = work / "saved"
        selected.rename(backup)
        selected.symlink_to(backup)
        expected, reason = OSError, "Too many levels"
    elif fault == "extension":
        approved = installer.PILLOW_BACKPORTS[filename]
        monkeypatch.setitem(
            installer.PILLOW_BACKPORTS, filename, replace(approved, extension_sha256="0" * 64)
        )
        reason = "pillow_extension_identity"
    elif fault == "expired":
        _clock(monkeypatch, datetime(2027, 1, 22, tzinfo=timezone.utc))
        expected, reason = RuntimeError, "Private Pillow backport expired"
    with pytest.raises(expected, match=reason):
        _validate(comparison)
    assert output.read_bytes() == _scanner_report()
    assert not output.with_suffix(".evidence.json").exists()


@pytest.mark.parametrize(
    "fault", ["missing", "extra-query", "http", "index", "host", "hash", "bytes", "double"]
)
def test_unqualified_index_prevents_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    lock, output, work = _audit_input(tmp_path)
    resources, calls = _mock_index(monkeypatch)
    page = resources[PAGE]
    error = "advertised inventory mismatch"
    if fault == "missing":
        resources[PAGE] = page.split(b"\n", 1)[1]
    elif fault == "bytes":
        resources[next(iter(resources))] = b"wrong"
        error = "wheel content mismatch"
    elif fault == "extra-query":
        resources[PAGE] = page.replace(b"#sha256=", b"?q=1#sha256=", 1)
        error = "artifact_admission_untrusted_url"
    elif fault == "http":
        resources[PAGE] = page.replace(b"https://", b"http://", 1)
        error = "artifact_admission_untrusted_url"
    elif fault == "host":
        resources[PAGE] = page.replace(b"packages.pulseplate.app", b"example.invalid", 1)
        error = "artifact_admission_untrusted_url"
    elif fault == "index":
        resources[PAGE] = page.replace(b"pulseplate-pillow-137940", b"pulseplate", 1)
        error = "Unexpected Pillow backport artifact URL"
    elif fault == "double":
        resources[PAGE] = page.replace(b"%2B", b"%252B", 1)
    elif fault == "hash":
        resources[PAGE] = page.replace(b"#sha256=", b"#sha256=00", 1)
        error = "artifact_admission_missing_sha256"
    with pytest.raises((RuntimeError, ValueError), match=error):
        audit.prepare(lock, output, work)
    assert calls == ([PAGE, next(iter(resources))] if fault == "bytes" else [PAGE])
    assert not (work / "comparand.txt").exists()
    assert not output.exists()


def test_public_pillow_cannot_use_backport_disposition(tmp_path: Path) -> None:
    lock, output, work = _audit_input(tmp_path)
    lock.write_bytes(PRIVATE_LOCK.replace(b"+pulseplate.1", b""))
    audit.prepare(lock, output, work)
    output.write_bytes(_scanner_report())
    output.with_suffix(".stderr.log").write_bytes(SCANNER_WARNING)
    assert not _validate((lock, output, work))
    evidence = json.loads(output.with_suffix(".evidence.json").read_bytes())
    assert evidence["findings"] == 1 and evidence["passed"] is False
    assert "pillow_disposition" not in evidence


def test_both_private_comparands_require_independent_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock, output, work = _audit_input(tmp_path)
    lock.write_bytes(PRIVATE_LOCK + b"fastembed==0.8.0+pulseplate.1\n")
    _mock_index(monkeypatch)
    calls: list[str] = []

    def prove(_work: Path) -> dict[str, str]:
        calls.append("prove")
        return {"source_wheel_sha256": audit.SOURCE_SHA256}

    monkeypatch.setattr(audit, "_acquire_pair", lambda _: calls.append("acquire"))
    monkeypatch.setattr(audit, "_prove_pair", prove)
    audit.prepare(lock, output, work)
    assert (work / "comparand.txt").read_bytes() == (
        b"pillow==13.0.0  # retained\nnumpy==2.4.6\nfastembed==0.8.0\n"
    )
    report = json.loads(_scanner_report())
    report["dependencies"].append({"name": "fastembed", "version": "0.8.0", "vulns": []})
    output.write_bytes(json.dumps(report).encode())
    output.with_suffix(".stderr.log").write_bytes(SCANNER_WARNING)
    assert _validate((lock, output, work))
    assert calls == ["acquire", "prove", "prove"]


@pytest.mark.parametrize(
    "coordinate",
    [
        "Pillow==13.0.0+pulseplate.1",
        "pillow[extra]==13.0.0+pulseplate.1",
        "pillow==13.0.0+pulseplate.2",
        "pillow == 13.0.0+pulseplate.1",
        'pillow==13.0.0+pulseplate.1; python_version >= "3.11"',
    ],
)
def test_private_projection_rejects_alternative_carriers(coordinate: str) -> None:
    with pytest.raises(audit.AuditFailure, match="unsupported_"):
        audit._projection(coordinate.encode())


def test_cli_decision_binds_live_index_and_complete_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lock, output, work = _audit_input(tmp_path)
    resources, calls = _mock_index(monkeypatch)
    audit.prepare(lock, output, work)
    assert calls[0] == PAGE and len(calls) == 5 and set(calls) == set(resources)
    output.write_bytes(_scanner_report())
    output.with_suffix(".stderr.log").write_bytes(SCANNER_WARNING)
    args = [
        "validate",
        "--manifest",
        str(lock),
        "--output",
        str(output),
        "--work-dir",
        str(work),
        "--scanner-exit",
        "1",
        "--scanner-version",
        "pip-audit 2.10.1",
        "--auditor",
        "/synthetic/pip-audit",
    ]
    assert audit.main(args) == 0
    assert capsys.readouterr().out == f"pillow-backport:{output}\n"
    assert calls[-1] == PAGE and len(calls) == 6
    evidence = output.with_suffix(".evidence.json").read_bytes()
    assert json.loads(evidence)["pillow_index"] == INDEX
    assert base64.b64decode(json.loads(evidence)["raw_stderr_base64"]) == SCANNER_WARNING
    assert audit.main(args) == 1
    assert capsys.readouterr().out == ""
    assert output.with_suffix(".evidence.json").read_bytes() == evidence


def test_local_wheels_do_not_replace_index_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock, output, work = _audit_input(tmp_path)
    resources, calls = _mock_index(monkeypatch)
    audit.prepare(lock, output, work)
    output.write_bytes(_scanner_report())
    output.with_suffix(".stderr.log").write_bytes(SCANNER_WARNING)
    resources[PAGE] = resources[PAGE].split(b"\n", 1)[1]
    with pytest.raises(RuntimeError, match="advertised inventory mismatch"):
        _validate((lock, output, work))
    assert calls[-1] == PAGE
    assert output.read_bytes() == _scanner_report()
    assert not output.with_suffix(".evidence.json").exists()


def test_rejects_preexisting_wheel_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock, output, work = _audit_input(tmp_path)
    _, calls = _mock_index(monkeypatch)
    (work / "pillow-backport").mkdir()
    with pytest.raises(FileExistsError):
        audit.prepare(lock, output, work)
    assert not calls and not output.exists()


def test_projection_preserves_ordinary_rows_and_original_locks(tmp_path: Path) -> None:
    ordinary = tmp_path / "ordinary.txt"
    mixed = tmp_path / "mixed.txt"
    ordinary.write_bytes(b"other==1\n")
    mixed.write_bytes(PRIVATE_LOCK)
    with installer._ordinary_download_inputs([ordinary, mixed], staged_pillow=True) as paths:
        assert paths[0] == ordinary
        assert paths[1].read_bytes() == b"numpy==2.4.6\n"
        assert mixed.read_bytes() == PRIVATE_LOCK
    assert not paths[1].exists()
    assert mixed.read_bytes() == PRIVATE_LOCK
    mixed.write_bytes(PRIVATE_LOCK.replace(b"pillow==", b"Pillow == "))
    with pytest.raises(RuntimeError, match="Invalid private Pillow download projection"):
        with installer._ordinary_download_inputs([mixed], staged_pillow=True):
            pytest.fail("private coordinate reached ordinary download")


@pytest.mark.parametrize(
    "tags", [[], ["cp311-cp311-manylinux_2_36_x86_64", "cp313-cp313-manylinux_2_36_x86_64"]]
)
def test_bad_target_does_not_acquire_private_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tags: list[str]
) -> None:
    _, calls = _mock_index(monkeypatch)
    _target_tags(monkeypatch, tags)
    with pytest.raises(RuntimeError, match="Expected one compatible private Pillow target"):
        installer.stage_pillow_backport(wheelhouse=tmp_path, python_executable=sys.executable)
    assert not calls and not list(tmp_path.iterdir())


def test_compiler_uses_isolated_index_and_only_its_captured_home(
    private_wheel: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel, lock = private_wheel
    root = lock.parent
    home, target = root / "home", root / "resolver"
    home.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    _, calls = _mock_index(monkeypatch, wheel)
    _target_tags(monkeypatch, ["cp313-cp313-manylinux_2_36_x86_64"])
    netrc_paths: list[Path] = []

    def auth(hostname: str, *, netrc_file: Path) -> str:
        assert hostname == "packages.pulseplate.app"
        netrc_paths.append(netrc_file)
        return "Basic synthetic"

    monkeypatch.setattr(proxy, "basic_auth_from_netrc", auth)
    monkeypatch.setattr(compiler, "basic_auth_from_netrc", auth)
    monkeypatch.setattr(
        installer,
        "_admit_private_proxy_netrc_auth",
        lambda **_: pytest.fail("ambient credential lookup"),
    )
    lock.write_bytes(b"pillow==13.0.0\n")
    (root / "requirements.in").write_bytes(b"pillow==13.0.0+pulseplate.1\n")
    runtime = next(
        item
        for item in compiler.compiled_dependency_surfaces()
        if item.compile_profile == "runtime"
    )
    plan = compiler._capture_lock_input_plan(
        repo_root=root,
        surface=runtime,
        upgrades=compiler._parse_upgrades("pillow==13.0.0+pulseplate.1"),
    )
    assert plan.expected_artifacts == frozenset({("pillow", "13.0.0+pulseplate.1")})
    env = {
        "HOME": str(home),
        "PIP_INDEX_URL": "https://packages.pulseplate.app/root/pulseplate/+simple/",
    }
    admitted = compiler._collect_private_proxy_artifact_hashes(
        expected_artifacts=plan.expected_artifacts, child_env=env
    )
    assert admitted == {name: row.sha256 for name, row in installer.PILLOW_BACKPORTS.items()}
    monkeypatch.setattr(
        compiler,
        "_build_download_command",
        lambda **_: pytest.fail("private package sent to ordinary pip"),
    )
    compiler._download_profile_wheels(wheelhouse=target, plans=(plan,), child_env=env)
    assert calls[:2] == [PAGE, PAGE] and len(calls) == 3 and calls[-1].endswith(wheel.name)
    assert netrc_paths == [home / ".netrc"] * 4
    artifacts = compiler._validate_wheelhouse(
        wheelhouse=target, expected_artifacts=plan.expected_artifacts, admitted_hashes=admitted
    )
    assert set(artifacts) == plan.expected_artifacts
    assert (target / wheel.name).read_bytes() == wheel.read_bytes()


def test_exact_private_health_rechecks_full_digest_inventory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resources, calls = _mock_index(monkeypatch)
    canonical = "https://packages.pulseplate.app/root/pulseplate/+simple/"
    with pytest.raises(ValueError, match="unexpected_index_path"):
        proxy.validate_index_url(INDEX + "+simple/")

    def probe() -> proxy.ProbeResult:
        return proxy.probe_project(
            index_url=canonical,
            project="pillow",
            expected_version="13.0.0+pulseplate.1",
            timeout_seconds=60,
            max_bytes=100_000,
            retries=0,
            authorization_header="Basic synthetic",
            target_python_versions=["3.11", "3.12", "3.13"],
        )

    first = probe()
    assert first.ok and first.project_url == PAGE
    resources[PAGE] = resources[PAGE].split(b"\n", 1)[1]
    second = probe()
    assert not second.ok and second.reason == "pillow_backport_admission_failed"
    assert calls == [PAGE, PAGE]


def test_private_preflight_does_not_consult_emergency_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resources, calls = _mock_index(monkeypatch)
    monkeypatch.setattr(
        installer, "load_dependency_security_floors", lambda: {"pillow": "13.0.0+pulseplate.1"}
    )
    monkeypatch.setattr(
        installer,
        "verify_emergency_artifact_for_floor",
        lambda **_: pytest.fail("unexpected emergency fallback"),
    )

    def preflight() -> None:
        installer.run_dependency_floor_preflight(
            python_executable=sys.executable,
            index_url="https://packages.pulseplate.app/root/pulseplate/+simple/",
            trusted_host=None,
            emergency_wheel_manifest=None,
        )

    preflight()
    resources[PAGE] = resources[PAGE].split(b"\n", 1)[1]
    with pytest.raises(RuntimeError, match="advertised inventory mismatch"):
        preflight()
    assert calls == [PAGE, PAGE]


@pytest.mark.parametrize("failure", ["index", "replacement", "removed", "changed"])
def test_capture_before_fallible_rechecks(
    comparison: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    lock, output, _ = comparison
    stderr = output.with_suffix(".stderr.log")
    captured = output.read_bytes()
    original_stderr = stderr.read_bytes()
    live_links = audit.pillow_backport_links

    def recheck() -> dict[str, str]:
        if failure == "removed":
            output.unlink()
        elif failure in {"replacement", "changed"}:
            output.write_bytes(b"untrusted replacement")
            stderr.write_bytes(b"later diagnostic")
        if failure != "changed":
            raise RuntimeError("synthetic transport details must stay private")
        return live_links()

    monkeypatch.setattr(audit, "pillow_backport_links", recheck)
    if failure == "changed":
        with pytest.raises(audit.AuditFailure, match="audit_input_changed_during_validation"):
            _validate(comparison)
    else:
        with pytest.raises(RuntimeError, match="synthetic transport"):
            _validate(comparison, status=73)
    diagnostic = output.with_suffix(".failure.json")
    saved = diagnostic.read_bytes()
    row = json.loads(saved)
    assert row["scanner_exit"] == (1 if failure == "changed" else 73)
    assert row["passed"] is False and row["policy_passed"] is False
    assert row["diagnostic"] == "incomplete_validation"
    assert base64.b64decode(row["raw_report_base64"], validate=True) == captured
    assert base64.b64decode(row["raw_stderr_base64"], validate=True) == original_stderr
    assert row["raw_report_sha256"] == hashlib.sha256(captured).hexdigest()
    assert row["raw_stderr_sha256"] == hashlib.sha256(original_stderr).hexdigest()
    assert b"synthetic transport" not in saved and str(lock).encode() not in saved
    assert not output.with_suffix(".evidence.json").exists()
    with pytest.raises(audit.AuditFailure, match="stale_audit_output_exists"):
        _validate(comparison)
    assert diagnostic.read_bytes() == saved


def test_missing_report_keeps_stderr_and_exit(comparison: tuple[Path, Path, Path]) -> None:
    _, output, _ = comparison
    output.unlink()
    with pytest.raises(FileNotFoundError):
        _validate(comparison, status=127)
    row = json.loads(output.with_suffix(".failure.json").read_bytes())
    assert row["scanner_exit"] == 127
    assert "raw_report_base64" not in row
    assert base64.b64decode(row["raw_stderr_base64"]) == SCANNER_WARNING


@pytest.mark.parametrize("unsafe", ["stderr-link", "stderr-large", "diagnostic-link"])
def test_diagnostic_never_follows_links_or_copies_oversized_data(
    comparison: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, unsafe: str
) -> None:
    _, output, work = comparison
    diagnostic = output.with_suffix(".failure.json")
    unrelated = work / "unrelated"
    unrelated.write_bytes(b"must remain untouched")
    stderr = output.with_suffix(".stderr.log")
    if unsafe == "diagnostic-link":
        diagnostic.symlink_to(unrelated)
        with pytest.raises(audit.AuditFailure, match="stale_audit_output_exists"):
            _validate(comparison)
        assert diagnostic.is_symlink()
    else:
        if unsafe == "stderr-link":
            stderr.unlink()
            stderr.symlink_to(unrelated)
            with pytest.raises(OSError):
                _validate(comparison)
        else:
            monkeypatch.setattr(audit, "REPORT_LIMIT", 1)
            with pytest.raises(ValueError, match="input_size_limit"):
                _validate(comparison)
        row = json.loads(diagnostic.read_bytes())
        assert row["scanner_exit"] == 1 and row["policy_passed"] is False
        assert "raw_stderr_base64" not in row
    assert unrelated.read_bytes() == b"must remain untouched"


@pytest.mark.parametrize("cause", ["http", "timeout", "response", "cleanup", "auth"])
def test_private_pillow_read_hides_transport_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], cause: str
) -> None:
    diagnostic_marker = "synthetic-private-diagnostic"
    _clock(monkeypatch, datetime(2027, 1, 21, tzinfo=timezone.utc))
    reads: list[str] = []

    def auth(**kwargs: object) -> str:
        if cause == "auth":
            raise ValueError(diagnostic_marker)
        return "Basic synthetic"

    def transport(url: str, **kwargs: object) -> tuple[int, bytes]:
        reads.append(url)
        assert kwargs["authorization_header"] == "Basic synthetic"
        if cause == "http":
            raise HTTPError(url, 403, diagnostic_marker, http.client.HTTPMessage(), None)
        if cause == "timeout":
            raise TimeoutError(diagnostic_marker)
        if cause == "response":
            raise http.client.HTTPException(diagnostic_marker)
        raise OSError(diagnostic_marker)

    monkeypatch.setattr(installer, "_admit_private_proxy_netrc_auth", auth)
    monkeypatch.setattr(proxy, "fetch_project_page", transport)
    with pytest.raises(RuntimeError, match=r"^Pillow backport read failed\.$") as failure:
        installer.pillow_backport_links()
    assert failure.value.__suppress_context__ and failure.value.__cause__ is None
    assert reads == ([] if cause == "auth" else [PAGE])
    monkeypatch.setattr(
        installer,
        "resolve_private_proxy_settings",
        lambda **_: ("https://packages.pulseplate.app/root/pulseplate/+simple/", None),
    )
    monkeypatch.setattr(
        installer, "load_dependency_security_floors", lambda: {"pillow": "13.0.0+pulseplate.1"}
    )
    assert installer.main(["--preflight-only"]) == 1
    captured = capsys.readouterr()
    assert captured.out.strip() == "ERROR: locked install failed: Pillow backport read failed."
    assert captured.err == ""
    assert diagnostic_marker not in captured.out


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        ("cp313-cp313-manylinux_2_36_aarch64", "manylinux_2_36_aarch64.whl"),
        ("cp312-cp312-manylinux_2_36_x86_64", "manylinux_2_36_x86_64.whl"),
        ("", None),
        ("cp313-cp313-linux_aarch64", None),
        ("cp313-cp313-manylinux_2_35_aarch64", None),
        ("cp313-cp313-manylinux_2_36_aarch64\ncp313-cp313-manylinux_2_36_x86_64", None),
    ],
)
def test_private_pillow_queries_external_pip_without_guessed_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reported: str, expected: str | None
) -> None:
    target = tmp_path / "python"
    target.symlink_to(sys.executable)
    _, calls = _mock_index(monkeypatch)
    _target_tags(monkeypatch, ["cp311-cp311-manylinux_2_36_x86_64"])
    monkeypatch.setattr(
        installer,
        "_supported_wheel_tags_for_python",
        lambda _: pytest.fail("used fallback tag inference"),
    )

    def observe(command: list[str], *, environment: dict[str, str], timeout: int) -> None:
        assert command[:4] == [str(target), "-I", "-S", "-c"]
        assert "from pip._vendor.packaging.tags import sys_tags" in command[4]
        assert not environment and timeout == 30
        Path(command[5]).write_text(reported, encoding="ascii")

    monkeypatch.setattr(installer, "run_command", observe)
    if expected is None:
        with pytest.raises(RuntimeError, match="private Pillow target"):
            installer.stage_pillow_backport(wheelhouse=tmp_path, python_executable=str(target))
        assert calls == []
    else:
        installer.stage_pillow_backport(wheelhouse=tmp_path, python_executable=str(target))
        (wheel,) = tmp_path.glob("*.whl")
        assert wheel.name.endswith(expected)
        assert calls[0] == PAGE and len(calls) == 2


@pytest.mark.parametrize("mode", ["wheelhouse", "direct-proxy"])
@pytest.mark.parametrize("fault", ["none", "missing", "extra", "symlink", "tampered", "abi"])
def test_existing_private_wheelhouse_is_validated_without_acquisition(
    private_wheel: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    fault: str,
) -> None:
    wheel, lock = private_wheel
    house = wheel.parent
    constraints = lock.with_name("constraints.txt")
    constraints.write_bytes(lock.read_bytes())
    monkeypatch.delenv(installer.PSYCOPG_SDK_ENV, raising=False)
    _target_tags(monkeypatch, ["cp313-cp313-manylinux_2_36_x86_64"])
    monkeypatch.setattr(
        installer,
        "resolve_private_proxy_settings",
        lambda **_: ("https://packages.pulseplate.app/root/pulseplate/+simple/", None),
    )
    monkeypatch.setattr(
        installer,
        "acquire_locked_wheelhouse",
        lambda **_: pytest.fail("existing wheelhouse triggered acquisition"),
    )
    observed: list[str] = []

    def offline(**kwargs: object) -> int:
        assert kwargs["consume_only"] is True and kwargs["wheelhouse_dir"] == house
        assert kwargs["index_url"] == ""
        installer.install_from_wheelhouse(
            python_executable=sys.executable,
            requirement_files=[lock],
            constraints_file=constraints,
            wheelhouse_dir=house,
        )
        return 0

    def install(command: list[str]) -> None:
        assert "--no-index" in command and "--index-url" not in command
        observed.append("install")

    def verify(python: str, artifact: installer.ValidatedWheel) -> None:
        assert python == sys.executable and artifact.path == wheel
        observed.append("installed-digest")

    monkeypatch.setattr(installer, "install_with_guard", offline)
    monkeypatch.setattr(installer, "run_command", install)
    monkeypatch.setattr(installer, "_verify_installed_pillow", verify)
    if fault == "missing":
        wheel.unlink()
    elif fault == "extra":
        (house / "unrelated.txt").write_bytes(b"extra")
    elif fault == "symlink":
        house = lock.with_name("alias")
        house.symlink_to(wheel.parent)
    elif fault == "tampered":
        wheel.write_bytes(b"changed")
    elif fault == "abi":
        _target_tags(monkeypatch, ["cp313-cp313-manylinux_2_36_aarch64"])

    result = installer.main(
        [
            "--python-executable",
            sys.executable,
            "--requirements-file",
            str(lock),
            "--constraints-file",
            str(constraints),
            "--install-mode",
            mode,
            "--wheelhouse-dir",
            str(house),
        ]
    )
    if fault == "none":
        assert result == 0
        assert observed == ["install", "installed-digest"]
    else:
        assert result == 1 and observed == []
        diagnostic = {
            "missing": "does not contain exactly",
            "extra": "malformed wheel filename",
            "symlink": "regular wheelhouse directory",
            "tampered": "Private Pillow wheel identity mismatch",
            "abi": "differs from the target interpreter",
        }[fault]
        assert diagnostic in capsys.readouterr().out
