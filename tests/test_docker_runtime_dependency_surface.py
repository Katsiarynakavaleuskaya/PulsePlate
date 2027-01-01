from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import subprocess
import traceback

import pytest

from scripts.ci import check_docker_runtime_dependency_surface as runtime_surface


def _native_image_report() -> dict[str, object]:
    return {
        "SchemaVersion": 2,
        "ArtifactName": "pulseplate:test",
        "ArtifactType": "container_image",
        "Metadata": {"ImageID": "sha256:" + "a" * 64},
        "Results": [
            {"Target": "pulseplate:test (debian 12)", "Class": "os-pkgs", "Type": "debian"}
        ],
    }


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("SchemaVersion", 2.0, "schema version"),
        ("SchemaVersion", 1, "schema version"),
        ("ArtifactName", "another:image", "selected container"),
        ("ArtifactType", "filesystem", "selected container"),
        ("Metadata", None, "metadata"),
        ("Metadata", {"ImageID": "sha256:" + "b" * 64}, "image ID"),
        ("Results", [], "no package"),
        ("Results", {}, "no package"),
        ("Results", [None], "must be an object"),
        ("Results", [{}], "identity is missing"),
        ("Results", [{"Target": "x", "Class": "lang-pkgs", "Type": "python-pkg"}], "OS package"),
        (
            "Results",
            [{"Target": "x", "Class": "os-pkgs", "Type": "debian", "Vulnerabilities": None}],
            "array",
        ),
    ),
)
def test_native_trivy_report_rejects_missing_or_wrong_image_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str, value: object, message: str
) -> None:
    report = _native_image_report()
    report[field] = value
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(
        runtime_surface,
        "_run_docker",
        lambda args: subprocess.CompletedProcess(
            args, 0, stdout="sha256:" + "a" * 64 + "\n", stderr=""
        ),
    )
    with pytest.raises(ValueError, match=message):
        runtime_surface.validate_trivy_image_report("pulseplate:test", path)


@pytest.mark.parametrize("raw", ("", "{", "[]", "null"))
def test_native_trivy_report_rejects_empty_or_invalid_documents(tmp_path: Path, raw: str) -> None:
    path = tmp_path / "report.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError):
        runtime_surface.validate_trivy_image_report("pulseplate:test", path)


def test_native_trivy_report_preserves_valid_findings_and_binds_live_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _native_image_report()
    report["Results"] = [
        {
            "Target": "image",
            "Type": "debian",
            "Class": "os-pkgs",
            "Vulnerabilities": [{"VulnerabilityID": "CVE-test", "Severity": "HIGH"}],
        }
    ]
    path = tmp_path / "report.json"
    original = json.dumps(report)
    path.write_text(original, encoding="utf-8")
    calls: list[list[str]] = []

    def inspect(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="sha256:" + "a" * 64 + "\n", stderr="")

    monkeypatch.setattr(runtime_surface, "_run_docker", inspect)
    runtime_surface.validate_trivy_image_report("pulseplate:test", path)
    assert calls == [["image", "inspect", "--format", "{{.Id}}", "pulseplate:test"]]
    assert path.read_text() == original, "valid finding evidence must not be rewritten as clean"
    alias = tmp_path / "alias.json"
    alias.symlink_to(path)
    with pytest.raises(ValueError, match="symlink"):
        runtime_surface.validate_trivy_image_report("pulseplate:test", alias)
    with pytest.raises(ValueError, match="regular"):
        runtime_surface.validate_trivy_image_report("pulseplate:test", tmp_path)


def test_run_docker_uses_timeout_and_absolute_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="[]", stderr="")

    monkeypatch.setattr(runtime_surface, "DOCKER_BINARY", "/usr/bin/docker")
    monkeypatch.setattr(runtime_surface.subprocess, "run", _fake_run)

    runtime_surface._run_docker(["run", "--rm", "pulseplate:test", "python", "-V"])

    assert captured["args"] == (
        ["/usr/bin/docker", "run", "--rm", "pulseplate:test", "python", "-V"],
    )
    assert captured["kwargs"]["check"] is True
    assert captured["kwargs"]["capture_output"] is True
    assert captured["kwargs"]["text"] is True
    assert captured["kwargs"]["timeout"] == runtime_surface.DOCKER_TIMEOUT_SECONDS


def test_run_docker_raises_when_docker_binary_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_surface, "DOCKER_BINARY", None)

    with pytest.raises(RuntimeError, match="Docker-enabled environment"):
        runtime_surface._run_docker(["run", "--rm", "pulseplate:test", "python", "-V"])


def test_run_docker_wraps_called_process_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_surface, "DOCKER_BINARY", "/usr/bin/docker")

    def _fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(
            returncode=125,
            cmd=["/usr/bin/docker", "run", "--rm", "pulseplate:test"],
            stderr="image not found",
        )

    monkeypatch.setattr(runtime_surface.subprocess, "run", _fake_run)

    with pytest.raises(RuntimeError, match="returncode=125"):
        runtime_surface._run_docker(["run", "--rm", "pulseplate:test", "python", "-V"])


@pytest.mark.parametrize("argv_kind", ["logs", "readiness"])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "invalid-stdout",
        "invalid-stderr",
        "nonzero",
        "timeout",
        "nonzero-no-output",
        "timeout-no-output",
    ],
)
def test_run_docker_preserves_native_log_framing_and_hides_private_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str | None, argv_kind: str
) -> None:
    sentinel = b"synthetic-private-transport-sentinel"
    requested_fault, fault = fault, None
    kwargs_seen: list[dict[str, object]] = []
    command = (
        ["logs", "synthetic-owned-container"]
        if argv_kind == "logs"
        else [
            "exec",
            "synthetic-owned-container",
            "/bin/busybox",
            "sh",
            "-c",
            "synthetic readiness",
        ]
    )

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        kwargs_seen.append(kwargs)
        assert args == ["/usr/bin/docker", *command]
        if fault == "nonzero-no-output":
            raise subprocess.CalledProcessError(1, args)
        if fault == "timeout-no-output":
            raise subprocess.TimeoutExpired(args, 60)
        if fault == "nonzero":
            raise subprocess.CalledProcessError(1, args, output=sentinel, stderr=sentinel)
        if fault == "timeout":
            raise subprocess.TimeoutExpired(args, 60, output=sentinel, stderr=sentinel)
        stdout, stderr = b"first\r\nsecond\rlast\n", b"diagnostic\r\n"
        if fault == "invalid-stdout":
            stdout = sentinel + b"\xff"
        if fault == "invalid-stderr":
            stderr = sentinel + b"\xff"
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(runtime_surface, "DOCKER_BINARY", "/usr/bin/docker")
    monkeypatch.setattr(runtime_surface.subprocess, "run", fake_run)
    baseline = runtime_surface._run_docker(command, preserve_newlines=True)
    assert baseline.stdout == "first\r\nsecond\rlast\n"
    assert baseline.stderr == "diagnostic\r\n"
    assert kwargs_seen[-1] == {
        "check": True,
        "capture_output": True,
        "text": False,
        "timeout": runtime_surface.DOCKER_TIMEOUT_SECONDS,
    }
    fault = requested_fault
    if fault is not None:
        message = (
            "UTF-8"
            if fault.startswith("invalid-")
            else "returncode=1" if fault.startswith("nonzero") else "timed out"
        )
        with pytest.raises(RuntimeError, match=message) as caught:
            runtime_surface._run_docker(command, preserve_newlines=True)
        rendered = "".join(traceback.format_exception(caught.value))
        assert sentinel.decode() not in rendered
        assert "CalledProcessError" not in rendered
        assert "TimeoutExpired" not in rendered
        assert "UnicodeDecodeError" not in rendered
        assert caught.value.__cause__ is None
        assert caught.value.__suppress_context__ is True
        # Suppression is a rendering boundary; exception memory is not erased.
        assert caught.value.__context__ is not None
        if fault.endswith("-no-output"):
            assert "Docker stdout capture unavailable" in caught.value.__notes__
            assert "Docker stderr capture unavailable" in caught.value.__notes__
        else:
            outputs = (
                (sentinel + b"\xff", b"diagnostic\r\n")
                if fault == "invalid-stdout"
                else (
                    (b"first\r\nsecond\rlast\n", sentinel + b"\xff")
                    if fault == "invalid-stderr"
                    else (sentinel, sentinel)
                )
            )
            for channel, output in zip(("stdout", "stderr"), outputs):
                assert (
                    "Docker "
                    + channel
                    + " bytes="
                    + str(len(output))
                    + " sha256="
                    + hashlib.sha256(output).hexdigest()
                    in caught.value.__notes__
                )
        path = tmp_path / "rendered-failure.txt"
        path.write_text(rendered)
        assert sentinel not in path.read_bytes()


def test_run_docker_default_timeout_keeps_existing_diagnostic_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert kwargs["text"] is True
        raise subprocess.TimeoutExpired(
            args, 60, output="existing output", stderr="existing stderr"
        )

    monkeypatch.setattr(runtime_surface, "DOCKER_BINARY", "/usr/bin/docker")
    monkeypatch.setattr(runtime_surface.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="timed out after 60s") as caught:
        runtime_surface._run_docker(["inspect", "synthetic-owned-container"])
    assert isinstance(caught.value.__cause__, subprocess.TimeoutExpired)


def test_parse_installed_packages_normalizes_names() -> None:
    payload = json.dumps(["Sentence_Transformers", "FastAPI", "FastAPI"])

    assert runtime_surface.parse_installed_packages(payload) == (
        "fastapi",
        "sentence-transformers",
    )


def test_parse_installed_packages_rejects_invalid_payload() -> None:
    with pytest.raises(ValueError, match="JSON list of strings"):
        runtime_surface.parse_installed_packages(json.dumps({"fastapi": "0.135.1"}))


def test_parse_installed_debian_packages_normalizes_inventory() -> None:
    payload = (
        "ii \tlibGnuTLS30:amd64\t3.7.9-2+deb12u6\n"
        "rc \tapt\t\n"
        "ii \topenssl\t3.0.17-1~deb12u3\n"
    )

    assert runtime_surface.parse_installed_debian_packages(payload) == {
        "libgnutls30": "3.7.9-2+deb12u6",
        "openssl": "3.0.17-1~deb12u3",
    }


def test_parse_installed_debian_packages_rejects_invalid_payload() -> None:
    with pytest.raises(ValueError, match="'<status>\\\\t<name>\\\\t<version>'"):
        runtime_surface.parse_installed_debian_packages("libgnutls30 3.7.9-2+deb12u6\n")


def test_find_blocked_packages_flags_ci_and_vector_stack() -> None:
    installed = (
        "bandit",
        "fastapi",
        "huggingface-hub",
        "pytest",
        "sentence-transformers",
        "torch",
        "uvicorn",
    )

    assert runtime_surface.find_blocked_packages(
        installed,
        ("bandit", "pytest", "sentence-transformers", "torch", "huggingface-hub"),
    ) == (
        "bandit",
        "huggingface-hub",
        "pytest",
        "sentence-transformers",
        "torch",
    )


def test_find_blocked_debian_packages_flags_exact_package_names() -> None:
    installed = {
        "gzip": "1.12-1",
        "libc6": "2.36-9+deb12u13",
        "libgnutls30": "3.7.9-2+deb12u6",
        "libsqlite3-0": "3.40.1-2+deb12u2",
        "openssl": "3.0.17-1~deb12u3",
        "perl-base": "5.36.0-7+deb12u3",
        "perl-modules-5.36": "5.36.0-7+deb12u3",
    }

    assert runtime_surface.find_blocked_debian_packages(
        installed,
        ("gzip", "libgnutls30", "libsqlite3-0", "missing-package", "perl-base"),
        ("perl-modules-",),
    ) == (
        "gzip=1.12-1",
        "libgnutls30=3.7.9-2+deb12u6",
        "libsqlite3-0=3.40.1-2+deb12u2",
        "perl-base=5.36.0-7+deb12u3",
        "perl-modules-5.36=5.36.0-7+deb12u3",
    )


def test_build_result_uses_inspected_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime_surface,
        "inspect_image_packages",
        lambda _image: ("fastapi", "pytest", "torch", "uvicorn"),
    )

    result = runtime_surface.build_result("pulseplate:test", ("pytest", "torch"))

    assert result.image == "pulseplate:test"
    assert result.installed_count == 4
    assert result.blocked == ("pytest", "torch")
    assert result.passed is False


def test_build_result_fails_for_blocked_debian_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime_surface,
        "inspect_image_packages",
        lambda _image: ("fastapi", "uvicorn"),
    )
    monkeypatch.setattr(
        runtime_surface,
        "inspect_image_debian_packages",
        lambda _image: {
            "apt": "2.6.1",
            "gzip": "1.12-1",
            "gpgv": "2.2.40-1.1",
            "libgnutls30": "3.7.9-2+deb12u6",
            "libsqlite3-0": "3.40.1-2+deb12u2",
            "openssl": "3.0.17-1~deb12u3",
            "perl-base": "5.36.0-7+deb12u3",
            "perl-modules-5.36": "5.36.0-7+deb12u3",
        },
    )

    result = runtime_surface.build_result(
        "pulseplate:test",
        ("pytest",),
        ("apt", "gzip", "gpgv", "libgnutls30", "libsqlite3-0", "perl-base"),
        ("perl-modules-",),
    )

    assert result.blocked == ()
    assert result.installed_debian_count == 8
    assert result.blocked_debian_packages == (
        "apt=2.6.1",
        "gpgv=2.2.40-1.1",
        "gzip=1.12-1",
        "libgnutls30=3.7.9-2+deb12u6",
        "libsqlite3-0=3.40.1-2+deb12u2",
        "perl-base=5.36.0-7+deb12u3",
        "perl-modules-5.36=5.36.0-7+deb12u3",
    )
    assert result.passed is False


def test_main_writes_json_and_returns_failure_for_blocked_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _fake_build_result(
        _image: str,
        _blocked: tuple[str, ...],
        _blocked_debian: tuple[str, ...],
        _blocked_debian_prefixes: tuple[str, ...],
    ) -> runtime_surface.DependencySurfaceResult:
        return runtime_surface.DependencySurfaceResult(
            image="pulseplate:test",
            installed_count=3,
            blocked=("pytest",),
            passed=False,
        )

    monkeypatch.setattr(
        runtime_surface,
        "build_result",
        _fake_build_result,
    )

    output_path = tmp_path / "runtime-surface.json"
    exit_code = runtime_surface.main(
        ["--image", "pulseplate:test", "--output-json", str(output_path)]
    )

    assert exit_code == 1
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["blocked"] == ["pytest"]
    assert payload["passed"] is False
    captured = capsys.readouterr()
    assert "pytest" in captured.err
    assert captured.out == ""


def test_main_extends_default_blocked_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def _fake_build_result(
        image: str,
        blocked_prefixes: tuple[str, ...],
        blocked_debian_packages: tuple[str, ...],
        blocked_debian_prefixes: tuple[str, ...],
    ) -> runtime_surface.DependencySurfaceResult:
        captured["image"] = image
        captured["blocked_prefixes"] = blocked_prefixes
        captured["blocked_debian_packages"] = blocked_debian_packages
        captured["blocked_debian_prefixes"] = blocked_debian_prefixes
        return runtime_surface.DependencySurfaceResult(
            image=image,
            installed_count=0,
            blocked=(),
            passed=True,
        )

    monkeypatch.setattr(runtime_surface, "build_result", _fake_build_result)

    exit_code = runtime_surface.main(
        ["--image", "pulseplate:test", "--blocked-prefix", "custom-guard"]
    )

    assert exit_code == 0
    assert captured["image"] == "pulseplate:test"
    assert captured["blocked_prefixes"] == runtime_surface.DEFAULT_BLOCKED_PREFIXES + (
        "custom-guard",
    )
    assert captured["blocked_debian_packages"] == ()
    assert captured["blocked_debian_prefixes"] == ()


def test_main_accepts_blocked_debian_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def _fake_build_result(
        image: str,
        blocked_prefixes: tuple[str, ...],
        blocked_debian_packages: tuple[str, ...],
        blocked_debian_prefixes: tuple[str, ...],
    ) -> runtime_surface.DependencySurfaceResult:
        captured["image"] = image
        captured["blocked_prefixes"] = blocked_prefixes
        captured["blocked_debian_packages"] = blocked_debian_packages
        captured["blocked_debian_prefixes"] = blocked_debian_prefixes
        return runtime_surface.DependencySurfaceResult(
            image=image,
            installed_count=0,
            blocked=(),
            passed=True,
        )

    monkeypatch.setattr(runtime_surface, "build_result", _fake_build_result)

    exit_code = runtime_surface.main(
        [
            "--image",
            "pulseplate:test",
            "--blocked-debian-package",
            "apt",
            "--blocked-debian-package",
            "gzip",
            "--blocked-debian-package",
            "gpgv",
            "--blocked-debian-package",
            "libgnutls30",
            "--blocked-debian-package",
            "libsqlite3-0",
            "--blocked-debian-package",
            "perl-base",
            "--blocked-debian-prefix",
            "perl-modules-",
        ]
    )

    assert exit_code == 0
    assert captured["image"] == "pulseplate:test"
    assert captured["blocked_prefixes"] == runtime_surface.DEFAULT_BLOCKED_PREFIXES
    assert captured["blocked_debian_packages"] == (
        "apt",
        "gzip",
        "gpgv",
        "libgnutls30",
        "libsqlite3-0",
        "perl-base",
    )
    assert captured["blocked_debian_prefixes"] == ("perl-modules-",)


@pytest.mark.parametrize("with_report", [False, True])
def test_main_returns_success_for_clean_runtime(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    with_report: bool,
) -> None:
    def _fake_build_result(
        _image: str,
        _blocked: tuple[str, ...],
        _blocked_debian: tuple[str, ...],
        _blocked_debian_prefixes: tuple[str, ...],
    ) -> runtime_surface.DependencySurfaceResult:
        return runtime_surface.DependencySurfaceResult(
            image="pulseplate:test",
            installed_count=2,
            blocked=(),
            passed=True,
        )

    monkeypatch.setattr(
        runtime_surface,
        "build_result",
        _fake_build_result,
    )

    argv = ["--image", "pulseplate:test"]
    if with_report:
        path = tmp_path / "report.json"
        path.write_text(json.dumps(_native_image_report()))
        monkeypatch.setattr(
            runtime_surface,
            "_run_docker",
            lambda args: subprocess.CompletedProcess(
                args, 0, stdout="sha256:" + "a" * 64 + "\n", stderr=""
            ),
        )
        argv.extend(["--trivy-report", str(path)])
    exit_code = runtime_surface.main(argv)

    assert exit_code == 0
    assert '"passed": true' in capsys.readouterr().out


def test_main_invalid_report_cannot_emit_clean_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "report.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="schema version"):
        runtime_surface.main(["--image", "pulseplate:test", "--trivy-report", str(path)])
    assert capsys.readouterr().out == ""


# Exact public original/patched tree listings from the qualified source carrier.
# Other fixture projections are deliberately small, synthetic test evidence,
# never a substitute for execution of the actual producer.
_CADDY_ORIGINAL_LISTING = (
    b"02a6f9e68de0e988d9d1ec025ee88f9762c632363f8cf6923813a1337e3366aa  ./enco"
    b"ding.go\n0a214aff7fa3efb30b5b64f6165d25ee686d081b48c2adffdd0acb06da413e85"
    b"  ./jwt/builder.go\n0a3842b88d6007dee4259f87a64607ea348e651c0ba66f0f28e27"
    b"3fd424f2866  ./json/scanner.go\n0a999edb648b3e8ac082d4bf3a5e51d14d57881a8"
    b"3d85fc9c7803a428336b90b  ./go.sum\n0b64d2ef9370826cd2aaa348a39b59af4f4c3a"
    b"7a7df7997a0935ea330e55a395  ./json/stream.go\n0e400cc0c518ad187ef5bdcaf01"
    b"b8e233f48b09e22ca9f3cbdd345789c9b9ba9  ./jwt/jwt_test.go\n10468f9aabd1604"
    b"255cb71564047fd23e9cb1f9317e2f145c1f6f11a6de81af8  ./cipher/key_wrap.go\n"
    b"143ad295ca0f4325cf6e31dade7dd7b9d12b783729b6d4cdf270cbc6f404c3cf  ./cryp"
    b"tosigner/cryptosigner.go\n14f403591026951c84d3e11a2a328c2785d393e0372a4bb"
    b"f59a4ffff383582b5  ./cipher/ecdh_es.go\n174f0fd50efe52d28eed1cfdee3fe2469"
    b"796cbcd701f1cad8f1302755fbb438e  ./cipher/key_wrap_test.go\n197089ee2ea3e"
    b"bc03132822408e7b7e5e78b8da7105614f8ee66cfea5a4ee406  ./cipher/ecdh_es_te"
    b"st.go\n23e11f7623387ce280eef8fc6d072eed22b7c18ec885a8c0636c7f616fe54bbe  "
    b"./cryptosigner/cryptosigner_test.go\n257ee0dc596476a56a720078bcf1ada5eafe"
    b"cdb1d1442dd927d67aba86f0da88  ./opaque.go\n25fe48ba1962bd1a2fa1308de37fe1"
    b"0c0e921f7e71562a911b2f26e9e56829b4  ./README.md\n26a336cffe4ff245ccaedb39"
    b"70f6df8de397091b15c3df0af5ac0a05271ef803  ./json/testdata/code.json.gz\n2"
    b"882d3fd7bfebb18bfd0de0c76f6786d9b6e6e60d1b0395478c6648ed0be9c4a  ./jwe_t"
    b"est.go\n2b8768b473ecf66b8e2319e912a9370d433ecc01c75c33aeaaf532d6912b1fc4 "
    b" ./json/decode.go\n2e878e0eafe5d382fcf79cbb07224805b95410edc2c3bcf23f8bf3"
    b"ce93f919af  ./json/stream_test.go\n2fa51c15e906895f21a9055bab4571573a6809"
    b"1b795335a814f0d4ba87403658  ./json/tags.go\n31060827a46e11767fa0cd9f9bc8f"
    b"70a712553b177fecc0a521b54884c8733c8  ./jwt/jwt.go\n3572a4f5f4abe2efa08e85"
    b"2c42961d84a7d8b1ef4cdbe344d80b896b1ec884cb  ./.gitignore\n37a0d67f0c94887"
    b"7ecd56a6349272794d3b6ef2d8da0acc7adb5898bf7b7959f  ./json/number_test.go"
    b"\n3802ca5b8f811f72d33eb662cbbdf53d3b7aa4bcbb6b6c6ddd7695a54e3a3d40  ./sha"
    b"red.go\n3a0dcc8891aae5fededb80eeebd1b4aa693c26f70dc826ca44d5a4732586bf7e "
    b" ./json/scanner_test.go\n3c013eb9024bd574fe571cc33bc1a72ba96ed67ecddb3a42"
    b"fad0bf32eaf247ac  ./json/encode.go\n4595e9de6d2f74e3128b142a71dd2cc8675ed"
    b"cf46662cba38a438332a373b969  ./symmetric.go\n4dba0d8e1276339baa02a1e4bd04"
    b"78c37bb59a7f1a5824e487d0243d08cb434a  ./json/encode_test.go\n507fe1006b27"
    b"5a2230b291b907faceb6b26050786d6e37718cb75b903c4a89da  ./cipher/concat_kd"
    b"f_test.go\n56e9bde510f6e1e7b2cb32ce1d1bbd8fee6014d0fccbfa183fd5f3933734e4"
    b"75  ./.golangci.yml\n5a43f58e957d0c9a7f014f202d312a1d24601b0c42d078dc3915"
    b"c1b048198d9c  ./json/tagkey_test.go\n5ada1044bdb8009a237d3b1eb2aa33205748"
    b"1900e623dd07dff427877dee5594  ./symmetric_test.go\n5bdd0358dee976cb1350ea"
    b"e8b29e130019a98924b8d1a2527cbc30200b9aee6a  ./cipher/cbc_hmac.go\n5dee9c2"
    b"0054bb2d26cc0acb25599386180041c76ccda005b5bf8071cae5ba062  ./.travis.yml"
    b"\n5f80eabb79f50a108c53e972e2f89af71b04e31fe9a783343271c808e1332de7  ./jwt"
    b"/validation_test.go\n5ff43da49987e3fd676683b9bcd6b52a525b28a858a04f6dfc70"
    b"bfdb72271dbf  ./SECURITY.md\n6396d58d5ff3f9d0d5c13fd044e02979c1124cdec5e7"
    b"7f5f00321987d0a670f4  ./json/decode_test.go\n660b09b92bc545be28a5c8c9ffeb"
    b"21fef91495c4288ee856316fcb439506f61f  ./encoding_test.go\n6cc24876cea42cf"
    b"11503f87ac68456d9169d5e6fec757efaf9e4fd46bc74fb0b  ./jws.go\n6fac52914eaa"
    b"78b327cade7a9d273d08b9f69d76a5a16ae168769ba71c32d9e7  ./jwt/claims.go\n70"
    b"d2eeb241106fb449aa5ec10b2a8febd0628b27b9ec30165d11cc74a5aadbcc  ./jwt/er"
    b"rors.go\n712a24fce3600ea60af382a29a9485b9da11c4847ff9a37093df45fab6ae6976"
    b"  ./asymmetric.go\n7395f1f05012f0619395dcfc6ae7ac60e349381dc80f99ba23866e"
    b"b5cf1af11d  ./crypter.go\n74099b655f22259349f0423db89229b94fab976a87ce79d"
    b"bfc912305810f5159  ./crypter_test.go\n743f093462330cf7735eba6fa5aee42ecbb"
    b"9cada72cd4597af56489d5604c4dd  ./.github/workflows/go.yml\n795808acfd20ae"
    b"d2fb30909b3502ac75d98552b1a8826080e9ecb5d4911792ed  ./jwt/validation.go\n"
    b"7995b124e19d45cb751265c0f878bbd4c36ec1c5df893cf7091865277e068a06  ./opaq"
    b"ue_test.go\n79f510a4b97fa2e34ec37932cab57e64dfdc9fa6c314654d1ccc2dd93898a"
    b"532  ./jwk.go\n84608a8c5a5f7fde7ec993a5c3fcecc5a0c7e1781b11c651c9aecd83c4"
    b"24b20a  ./cipher/concat_kdf.go\n86a795ba34eafb4e240d34c7455f33ba4d398051b"
    b"03735e706b15e98578e96ab  ./cipher/cbc_hmac_test.go\n88d7ad7d296a07e7c8dab"
    b"39dde6f2c3bc38e126fd5352ae8b2b34a3d6fe06790  ./CHANGELOG.md\n8a138c7825a1"
    b"375edbc6cce6037b38d10bb8db7ebddc7b886e22a9460501aca3  ./go.mod\n8c5072a0d"
    b"dab5e05bf0e9ecb60695f6da78b09508e9cd8559b4db12aa1e6350b  ./json/tags_tes"
    b"t.go\n9019582c69a7c113189a092587bee1c59480880eb7d62aca5c7f7f3a52bf07fe  ."
    b"/CONTRIBUTING.md\n904beb59428b5bd472debed7bc9c799b7cffeb426fc4395ee78973b"
    b"88597f8a8  ./jwe.go\n934f594b8b60c11e0042bb8b0797b60465a51747458ccb0a2ae7"
    b"10523c61359c  ./asymmetric_test.go\n9af8857427e52d3156a15ddfb06e3f716a917"
    b"f69545f577e3c26fd0f06e0fe1b  ./jwt/doc.go\n9ca9a84359e3c263e96ce44d34ecf3"
    b"4a0d875fe37e4f88d98ac7bcd04aaf10b6  ./doc.go\na28903619096f04e818a2f2b68a"
    b"12551eb41b2c055b0560d94283b2314b2a55f  ./jwt/claims_test.go\na28c81d1fc9d"
    b"19662b03bf8beffd10a6a9650b89c20236bf1ae3f1f102278103  ./jwk_test.go\nb6d5"
    b"207cc192ac3d178fd4f02113b2bfb4dbae4bedc42bb9214321fd9ac2f9f9  ./jwt/exam"
    b"ple_test.go\nc506df0ba7f7cd747310d4aa8b2f25e069558b26a3ecc987dc93caa49797"
    b"71ae  ./signing_test.go\nc7997868ae6ced7fa7977ceb3219f19ec2610159d71e120d"
    b"c556e0288f631ffe  ./doc_test.go\nca568aaa205684c00dae8278198ba11837d98a11"
    b"47c7f36207489eb8e74187d6  ./jws_test.go\ncf6dcd3750dce8f3050bd03fc4227748"
    b"87f95b55b4180732fd8edb70c2248eb5  ./signing.go\ncfc7749b96f63bd31c3c42b5c"
    b"471bf756814053e847c10f3eb003417bc523d30  ./LICENSE\nd5d4622a4b5779d533d24"
    b"3e51ac456f10ba7b1c0c2c6f7daa4a2cadf1fc63be3  ./utils_test.go\nd8bc4201d19"
    b"cd6c93e18bd88e277ac2cdfa607f4209c743be3df35348c02b480  ./json/bench_test"
    b".go\ndd26a7abddd02e2d0aba97805b31f248ef7835d9e10da289b22e3b8ab78b324d  ./"
    b"json/LICENSE\ne5c0051f54aec2c7bacdcd3b216bc3f9c8d1a3f9c4583370e74ea9137b0"
    b"849b8  ./json/README.md\nfbd43c0566800186453a90a743bf7895baf14560a2e5ead2"
    b"40b2c70fec696638  ./jwt/builder_test.go\nfe95485e51867d61a5b6096bb8288fc6"
    b"af2ee057f700688354b04dc71d44f5de  ./json/indent.go\n"
)
_CADDY_PATCHED_LISTING = (
    b"02a6f9e68de0e988d9d1ec025ee88f9762c632363f8cf6923813a1337e3366aa  ./enco"
    b"ding.go\n04a64f7c2edfaf04c9b6d85101f86646bf07cf325939e6c1ed8eacdfa8aa5a94"
    b"  ./jwk_test.go\n083013cc521bb95c1d439bff2fd8d65f981a10c49bb789175649d7db"
    b"ec44d4fb  ./shared.go\n0a214aff7fa3efb30b5b64f6165d25ee686d081b48c2adffdd"
    b"0acb06da413e85  ./jwt/builder.go\n0a3842b88d6007dee4259f87a64607ea348e651"
    b"c0ba66f0f28e273fd424f2866  ./json/scanner.go\n0a999edb648b3e8ac082d4bf3a5"
    b"e51d14d57881a83d85fc9c7803a428336b90b  ./go.sum\n0b64d2ef9370826cd2aaa348"
    b"a39b59af4f4c3a7a7df7997a0935ea330e55a395  ./json/stream.go\n0e400cc0c518a"
    b"d187ef5bdcaf01b8e233f48b09e22ca9f3cbdd345789c9b9ba9  ./jwt/jwt_test.go\n1"
    b"0468f9aabd1604255cb71564047fd23e9cb1f9317e2f145c1f6f11a6de81af8  ./ciphe"
    b"r/key_wrap.go\n143ad295ca0f4325cf6e31dade7dd7b9d12b783729b6d4cdf270cbc6f4"
    b"04c3cf  ./cryptosigner/cryptosigner.go\n14f403591026951c84d3e11a2a328c278"
    b"5d393e0372a4bbf59a4ffff383582b5  ./cipher/ecdh_es.go\n174f0fd50efe52d28ee"
    b"d1cfdee3fe2469796cbcd701f1cad8f1302755fbb438e  ./cipher/key_wrap_test.go"
    b"\n197089ee2ea3ebc03132822408e7b7e5e78b8da7105614f8ee66cfea5a4ee406  ./cip"
    b"her/ecdh_es_test.go\n23e11f7623387ce280eef8fc6d072eed22b7c18ec885a8c0636c"
    b"7f616fe54bbe  ./cryptosigner/cryptosigner_test.go\n257ee0dc596476a56a7200"
    b"78bcf1ada5eafecdb1d1442dd927d67aba86f0da88  ./opaque.go\n25fe48ba1962bd1a"
    b"2fa1308de37fe10c0e921f7e71562a911b2f26e9e56829b4  ./README.md\n26a336cffe"
    b"4ff245ccaedb3970f6df8de397091b15c3df0af5ac0a05271ef803  ./json/testdata/"
    b"code.json.gz\n2b5aa10053904d326773992068294ccb96e93cda48fe870610965bd305a"
    b"4d5ae  ./shared_test.go\n2b8768b473ecf66b8e2319e912a9370d433ecc01c75c33ae"
    b"aaf532d6912b1fc4  ./json/decode.go\n2e878e0eafe5d382fcf79cbb07224805b9541"
    b"0edc2c3bcf23f8bf3ce93f919af  ./json/stream_test.go\n2fa51c15e906895f21a90"
    b"55bab4571573a68091b795335a814f0d4ba87403658  ./json/tags.go\n31060827a46e"
    b"11767fa0cd9f9bc8f70a712553b177fecc0a521b54884c8733c8  ./jwt/jwt.go\n3572a"
    b"4f5f4abe2efa08e852c42961d84a7d8b1ef4cdbe344d80b896b1ec884cb  ./.gitignor"
    b"e\n37a0d67f0c948877ecd56a6349272794d3b6ef2d8da0acc7adb5898bf7b7959f  ./js"
    b"on/number_test.go\n3a0dcc8891aae5fededb80eeebd1b4aa693c26f70dc826ca44d5a4"
    b"732586bf7e  ./json/scanner_test.go\n3c013eb9024bd574fe571cc33bc1a72ba96ed"
    b"67ecddb3a42fad0bf32eaf247ac  ./json/encode.go\n4595e9de6d2f74e3128b142a71"
    b"dd2cc8675edcf46662cba38a438332a373b969  ./symmetric.go\n484359608030aa495"
    b"ffbdbf4d2029087b332145820222d6a69df3628445c3445  ./jwe_test.go\n4dba0d8e1"
    b"276339baa02a1e4bd0478c37bb59a7f1a5824e487d0243d08cb434a  ./json/encode_t"
    b"est.go\n507fe1006b275a2230b291b907faceb6b26050786d6e37718cb75b903c4a89da "
    b" ./cipher/concat_kdf_test.go\n56e9bde510f6e1e7b2cb32ce1d1bbd8fee6014d0fcc"
    b"bfa183fd5f3933734e475  ./.golangci.yml\n5a43f58e957d0c9a7f014f202d312a1d2"
    b"4601b0c42d078dc3915c1b048198d9c  ./json/tagkey_test.go\n5ada1044bdb8009a2"
    b"37d3b1eb2aa332057481900e623dd07dff427877dee5594  ./symmetric_test.go\n5bd"
    b"d0358dee976cb1350eae8b29e130019a98924b8d1a2527cbc30200b9aee6a  ./cipher/"
    b"cbc_hmac.go\n5dee9c20054bb2d26cc0acb25599386180041c76ccda005b5bf8071cae5b"
    b"a062  ./.travis.yml\n5f80eabb79f50a108c53e972e2f89af71b04e31fe9a783343271"
    b"c808e1332de7  ./jwt/validation_test.go\n5ff43da49987e3fd676683b9bcd6b52a5"
    b"25b28a858a04f6dfc70bfdb72271dbf  ./SECURITY.md\n6396d58d5ff3f9d0d5c13fd04"
    b"4e02979c1124cdec5e77f5f00321987d0a670f4  ./json/decode_test.go\n63bf71b42"
    b"b40ce2cb01bedbc254a0efc4986a7b6c0908633dd83f419684cabe7  ./jwe.go\n660b09"
    b"b92bc545be28a5c8c9ffeb21fef91495c4288ee856316fcb439506f61f  ./encoding_t"
    b"est.go\n6fac52914eaa78b327cade7a9d273d08b9f69d76a5a16ae168769ba71c32d9e7 "
    b" ./jwt/claims.go\n70d2eeb241106fb449aa5ec10b2a8febd0628b27b9ec30165d11cc7"
    b"4a5aadbcc  ./jwt/errors.go\n712a24fce3600ea60af382a29a9485b9da11c4847ff9a"
    b"37093df45fab6ae6976  ./asymmetric.go\n7395f1f05012f0619395dcfc6ae7ac60e34"
    b"9381dc80f99ba23866eb5cf1af11d  ./crypter.go\n74099b655f22259349f0423db892"
    b"29b94fab976a87ce79dbfc912305810f5159  ./crypter_test.go\n743f093462330cf7"
    b"735eba6fa5aee42ecbb9cada72cd4597af56489d5604c4dd  ./.github/workflows/go"
    b".yml\n795808acfd20aed2fb30909b3502ac75d98552b1a8826080e9ecb5d4911792ed  ."
    b"/jwt/validation.go\n7995b124e19d45cb751265c0f878bbd4c36ec1c5df893cf709186"
    b"5277e068a06  ./opaque_test.go\n84608a8c5a5f7fde7ec993a5c3fcecc5a0c7e1781b"
    b"11c651c9aecd83c424b20a  ./cipher/concat_kdf.go\n86a795ba34eafb4e240d34c74"
    b"55f33ba4d398051b03735e706b15e98578e96ab  ./cipher/cbc_hmac_test.go\n88d7a"
    b"d7d296a07e7c8dab39dde6f2c3bc38e126fd5352ae8b2b34a3d6fe06790  ./CHANGELOG"
    b".md\n8a138c7825a1375edbc6cce6037b38d10bb8db7ebddc7b886e22a9460501aca3  ./"
    b"go.mod\n8c5072a0ddab5e05bf0e9ecb60695f6da78b09508e9cd8559b4db12aa1e6350b "
    b" ./json/tags_test.go\n9019582c69a7c113189a092587bee1c59480880eb7d62aca5c7"
    b"f7f3a52bf07fe  ./CONTRIBUTING.md\n934f594b8b60c11e0042bb8b0797b60465a5174"
    b"7458ccb0a2ae710523c61359c  ./asymmetric_test.go\n9af8857427e52d3156a15ddf"
    b"b06e3f716a917f69545f577e3c26fd0f06e0fe1b  ./jwt/doc.go\n9ca9a84359e3c263e"
    b"96ce44d34ecf34a0d875fe37e4f88d98ac7bcd04aaf10b6  ./doc.go\na28903619096f0"
    b"4e818a2f2b68a12551eb41b2c055b0560d94283b2314b2a55f  ./jwt/claims_test.go"
    b"\naadb058f88a8ca84edc30aeacd5a95db5739c1cdb864d65e2131e8057c65b321  ./jws"
    b"_test.go\nb6d5207cc192ac3d178fd4f02113b2bfb4dbae4bedc42bb9214321fd9ac2f9f"
    b"9  ./jwt/example_test.go\nc21536e7ea64d1be6e66f7413417623a1a38440348fa88a"
    b"444fa3b0117125c32  ./jwk.go\nc506df0ba7f7cd747310d4aa8b2f25e069558b26a3ec"
    b"c987dc93caa4979771ae  ./signing_test.go\nc7997868ae6ced7fa7977ceb3219f19e"
    b"c2610159d71e120dc556e0288f631ffe  ./doc_test.go\ncc5e5ff2616255ff591e2d28"
    b"6ea9789d185a01d297c6949bb10795bf5aee6a58  ./jws.go\ncf6dcd3750dce8f3050bd"
    b"03fc422774887f95b55b4180732fd8edb70c2248eb5  ./signing.go\ncfc7749b96f63b"
    b"d31c3c42b5c471bf756814053e847c10f3eb003417bc523d30  ./LICENSE\nd5d4622a4b"
    b"5779d533d243e51ac456f10ba7b1c0c2c6f7daa4a2cadf1fc63be3  ./utils_test.go\n"
    b"d8bc4201d19cd6c93e18bd88e277ac2cdfa607f4209c743be3df35348c02b480  ./json"
    b"/bench_test.go\ndd26a7abddd02e2d0aba97805b31f248ef7835d9e10da289b22e3b8ab"
    b"78b324d  ./json/LICENSE\ne5c0051f54aec2c7bacdcd3b216bc3f9c8d1a3f9c4583370"
    b"e74ea9137b0849b8  ./json/README.md\nfbd43c0566800186453a90a743bf7895baf14"
    b"560a2e5ead240b2c70fec696638  ./jwt/builder_test.go\nfe95485e51867d61a5b60"
    b"96bb8288fc6af2ee057f700688354b04dc71d44f5de  ./json/indent.go\n"
)
_CADDY_FIXTURE_MODULES = (
    '[{"Path": "pulseplate.local/caddy-build", "Main": true, "Dir": "/tmp/tmp'
    '.hfKfLO", "GoMod": "/tmp/tmp.hfKfLO/go.mod", "GoVersion": "1.26.12"}, {"'
    'Path": "github.com/caddyserver/caddy/v2", "Version": "v2.11.9", "Time": '
    '"2026-06-01T19:35:02Z", "Indirect": true, "Dir": "/go/pkg/mod/github.com'
    '/caddyserver/caddy/v2@v2.11.9", "GoMod": "/go/pkg/mod/cache/download/git'
    'hub.com/caddyserver/caddy/v2/@v/v2.11.9.mod", "GoVersion": "1.25.1", "Su'
    'm": "h1:bhZtcRKQOq0fuLvEgCdPYvUxXyGn9kzjG4lh2332DTE=", "GoModSum": "h1:j'
    'ctG0eTy0tC4ST/Q7GIPKIfxox7mhSCtcwlwF82HLVM="}, {"Path": "github.com/core'
    'os/go-oidc/v3", "Version": "v3.17.0", "Time": "2025-11-21T03:32:42Z", "I'
    'ndirect": true, "Dir": "/go/pkg/mod/github.com/coreos/go-oidc/v3@v3.17.0'
    '", "GoMod": "/go/pkg/mod/cache/download/github.com/coreos/go-oidc/v3/@v/'
    'v3.17.0.mod", "GoVersion": "1.24.0", "Sum": "h1:hWBGaQfbi0iVviX4ibC7bk8O'
    'KT5qNr4klBaCHVNvehc=", "GoModSum": "h1:wqPbKFrVnE90vty060SB40FCJ8fTHTxSw'
    'yXJqZH+sI8="}, {"Path": "github.com/go-jose/go-jose/v3", "Version": "v3.'
    '0.5", "Replace": {"Path": "/opt/go-jose-v3.0.5-patched", "Dir": "/opt/go'
    '-jose-v3.0.5-patched", "GoMod": "/opt/go-jose-v3.0.5-patched/go.mod", "G'
    'oVersion": "1.12"}, "Indirect": true, "Dir": "/opt/go-jose-v3.0.5-patche'
    'd", "GoMod": "/opt/go-jose-v3.0.5-patched/go.mod", "GoVersion": "1.12"},'
    ' {"Path": "github.com/go-jose/go-jose/v4", "Version": "v4.1.6", "Time": '
    '"2026-10-14T22:46:21Z", "Indirect": true, "Dir": "/go/pkg/mod/github.com'
    '/go-jose/go-jose/v4@v4.1.6", "GoMod": "/go/pkg/mod/cache/download/github'
    '.com/go-jose/go-jose/v4/@v/v4.1.6.mod", "GoVersion": "1.24.0", "Sum": "h'
    '1:sNRkftxFJxwsILiQukqp5z83QBSmntVwmgRY7AqBDO4=", "GoModSum": "h1:x4oUasV'
    'rzR7071A4TnHLGSPpNOm2a21K9Kf04k1rs08="}, {"Path": "github.com/smallstep/'
    'certificates", "Version": "v0.30.2", "Time": "2026-03-19T11:55:22Z", "In'
    'direct": true, "Dir": "/go/pkg/mod/github.com/smallstep/certificates@v0.'
    '30.2", "GoMod": "/go/pkg/mod/cache/download/github.com/smallstep/certifi'
    'cates/@v/v0.30.2.mod", "GoVersion": "1.25.0", "Sum": "h1:1G3xBi8sJ740iA1'
    'mMPW2Svv7EIZKJ4Zf/iQtA5QlN0Y=", "GoModSum": "h1:oyaE/aEYUGDr+YiCZLAxxP22'
    'bOQqcSHTeDgp8Vv2rlY="}, {"Path": "go.step.sm/crypto", "Version": "v0.81.'
    '0", "Time": "2026-05-14T17:26:55Z", "Indirect": true, "Dir": "/go/pkg/mo'
    'd/go.step.sm/crypto@v0.81.0", "GoMod": "/go/pkg/mod/cache/download/go.st'
    'ep.sm/crypto/@v/v0.81.0.mod", "GoVersion": "1.25.1", "Sum": "h1:e+ouzpNt'
    '3Xm4dp7HGXhgYB5y4iFik3vh3phHKWmvugU=", "GoModSum": "h1:fsTizqQeASjTXnbv9'
    'O00XtRlIuXRkCdoRiJNyXGQujc="}]'
)
_CADDY_FIXTURE_IMPORTS = (
    "github.com/caddyserver/caddy/v2/cmd/caddy|/go/pkg/mod/github.com/caddyse"
    "rver/caddy/v2@v2.11.9/cmd/caddy|github.com/caddyserver/caddy/v2/modules/"
    "standard\ngithub.com/caddyserver/caddy/v2/modules/caddypki|/go/pkg/mod/gi"
    "thub.com/caddyserver/caddy/v2@v2.11.9/modules/caddypki|github.com/smalls"
    "tep/certificates/authority\ngithub.com/caddyserver/caddy/v2/modules/caddy"
    "pki/acmeserver|/go/pkg/mod/github.com/caddyserver/caddy/v2@v2.11.9/modul"
    "es/caddypki/acmeserver|github.com/caddyserver/caddy/v2/modules/caddypki "
    "github.com/smallstep/certificates/acme github.com/smallstep/certificates"
    "/authority\ngithub.com/caddyserver/caddy/v2/modules/standard|/go/pkg/mod/"
    "github.com/caddyserver/caddy/v2@v2.11.9/modules/standard|github.com/cadd"
    "yserver/caddy/v2/modules/caddypki github.com/caddyserver/caddy/v2/module"
    "s/caddypki/acmeserver\ngithub.com/coreos/go-oidc/v3/oidc|/go/pkg/mod/gith"
    "ub.com/coreos/go-oidc/v3@v3.17.0/oidc|github.com/go-jose/go-jose/v4\ngith"
    "ub.com/go-jose/go-jose/v3|/opt/go-jose-v3.0.5-patched|\ngithub.com/go-jos"
    "e/go-jose/v4|/go/pkg/mod/github.com/go-jose/go-jose/v4@v4.1.6|\ngithub.co"
    "m/smallstep/certificates/acme|/go/pkg/mod/github.com/smallstep/certifica"
    "tes@v0.30.2/acme|github.com/coreos/go-oidc/v3/oidc github.com/smallstep/"
    "certificates/authority go.step.sm/crypto/jose\ngithub.com/smallstep/certi"
    "ficates/authority|/go/pkg/mod/github.com/smallstep/certificates@v0.30.2/"
    "authority|go.step.sm/crypto/jose\ngo.step.sm/crypto/jose|/go/pkg/mod/go.s"
    "tep.sm/crypto@v0.81.0/jose|github.com/go-jose/go-jose/v3\n"
)
_CADDY_FIXTURE_BINARY = (
    b"/go/bin/caddy: go1.26.12\n\tmod\tgithub.com/caddyserver/caddy/v2\tv2.11.9\th1"
    b":bhZtcRKQOq0fuLvEgCdPYvUxXyGn9kzjG4lh2332DTE=\n\tdep\tgithub.com/coreos/go-"
    b"oidc/v3\tv3.17.0\th1:hWBGaQfbi0iVviX4ibC7bk8OKT5qNr4klBaCHVNvehc=\n\tdep\tgit"
    b"hub.com/go-jose/go-jose/v3\tv3.0.5\n\t=>\t/opt/go-jose-v3.0.5-patched\t(devel"
    b")\t\n\tdep\tgithub.com/go-jose/go-jose/v4\tv4.1.6\th1:sNRkftxFJxwsILiQukqp5z83"
    b"QBSmntVwmgRY7AqBDO4=\n\tdep\tgithub.com/smallstep/certificates\tv0.30.2\th1:1"
    b"G3xBi8sJ740iA1mMPW2Svv7EIZKJ4Zf/iQtA5QlN0Y=\n\tdep\tgo.step.sm/crypto\tv0.81"
    b".0\th1:e+ouzpNt3Xm4dp7HGXhgYB5y4iFik3vh3phHKWmvugU=\n\tbuild\t-buildmode=exe"
    b"\n\tbuild\t-compiler=gc\n\tbuild\t-trimpath=true\n\tbuild\tCGO_ENABLED=0\n\tbuild\tG"
    b"OARCH=amd64\n\tbuild\tGOOS=linux\n\tbuild\tGOAMD64=v1\n"
)


def _synthetic_stdlib_events(phase: str) -> bytes:
    """Small procedural fixture; never native execution/source proof."""
    custom = (
        {"TestPPHTTPConnectionBaseline"}
        if phase == "baseline-red"
        else (
            runtime_surface.CADDY_STDLIB_BASELINE_CUSTOM
            if phase == "baseline-controls"
            else set(runtime_surface.CADDY_STDLIB_CUSTOM_TOPS)
        )
    )
    packages = {"net/http": set(custom)}
    if phase != "baseline-red":
        packages["net/http"].update(runtime_surface.CADDY_STDLIB_UPSTREAM_TOPS)
        packages["net/http/httputil"] = {"TestReverseProxyStripHeadersPresentInConnection"}
    records = []
    for package, tops in packages.items():
        records.append({"Action": "start", "Package": package})
        for top in sorted(tops):
            records.append({"Action": "run", "Package": package, "Test": top})
            for suffix in runtime_surface.CADDY_STDLIB_CUSTOM_SUBTESTS.get(top, ()):
                name = top + "/" + suffix
                records.append({"Action": "run", "Package": package, "Test": name})
                outputs = []
                if top == "TestPPHTTPMalformedReaderControls":
                    outputs = [f"PP_READER_REJECT name={suffix} error=synthetic\n"]
                elif top == "TestPPHTTPMalformedAcceptedParity":
                    legacy = suffix == "legacy_space_field_name"
                    state = (
                        'close=false length=0 body="" error=<nil> field=["x"]'
                        if legacy
                        else 'close=true length=1 body="x" error=<nil>'
                    )
                    values = (
                        "[]"
                        if phase == "baseline-controls" or legacy
                        else (
                            '["cloſe" "\\"close\\"" "close;parameter"]'
                            if suffix == "opaque_obs_text"
                            else '["X-A"]'
                        )
                    )
                    outputs = [
                        f"PP_ACCEPTED_PARITY name={suffix} {state}\n",
                        f"PP_ACCEPTED_HEADER name={suffix} values={values}\n",
                    ]
                for output in outputs:
                    records.append(
                        {"Action": "output", "Package": package, "Test": name, "Output": output}
                    )
                records.append({"Action": "pass", "Package": package, "Test": name})
            if phase == "baseline-red":
                for output in (
                    "PP_BASELINE_SETUP_BODY_CLOSE_OK\n",
                    'PP_EXPECTED_NOMINATION_MISMATCH: got=[] want=["X-A" "X-B"]\n',
                ):
                    records.append(
                        {"Action": "output", "Package": package, "Test": top, "Output": output}
                    )
            records.append(
                {
                    "Action": "fail" if phase == "baseline-red" else "pass",
                    "Package": package,
                    "Test": top,
                }
            )
        records.append(
            {"Action": "fail" if phase == "baseline-red" else "pass", "Package": package}
        )
    return b"".join(json.dumps(row).encode() + b"\n" for row in records)


def _synthetic_stdlib_evidence(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """Exercise the real recognizer with an explicitly synthetic, tiny tree."""
    original = {
        "bin/go": runtime_surface.CADDY_GO_BINARY_SHA256,
        "src/net/http/transfer.go": runtime_surface.CADDY_STDLIB_BEFORE_SHA256,
        **runtime_surface.CADDY_STDLIB_HELPERS,
        "test/Þsample.go": "d" * 64,
    }
    baseline = {
        **original,
        "src/net/http/go_http_connection_nominations_test.go": runtime_surface.CADDY_STDLIB_FIXTURE_SHA256,
    }
    patched = {**baseline, "src/net/http/transfer.go": runtime_surface.CADDY_STDLIB_AFTER_SHA256}
    manifests = {}
    for label, entries in (("original", original), ("baseline", baseline), ("patched", patched)):
        raw = "".join(
            sorted(digest + "  ./" + path + "\n" for path, digest in entries.items())
        ).encode()
        manifests[label] = raw
        monkeypatch.setattr(
            runtime_surface,
            "CADDY_STDLIB_" + label.upper() + "_TREE",
            hashlib.sha256(raw).hexdigest(),
        )
    monkeypatch.setattr(runtime_surface, "CADDY_STDLIB_ORIGINAL_COUNT", len(original))
    data = {
        "stdlib-inputs.sha256": runtime_surface.caddy_stdlib_inputs(),
        "stdlib-test-commands.txt": runtime_surface.caddy_stdlib_commands(),
        "stdlib-original-tree.sha256": manifests["original"],
        "stdlib-original-post-build-tree.sha256": manifests["original"],
        "stdlib-baseline-tree.sha256": manifests["baseline"],
        "stdlib-patched-tree.sha256": manifests["patched"],
        "stdlib-post-tests-tree.sha256": manifests["patched"],
        "stdlib-post-build-tree.sha256": manifests["patched"],
    }
    for phase in ("baseline-red", "baseline-controls", "patched-tests"):
        data["stdlib-" + phase + ".jsonl"] = _synthetic_stdlib_events(phase)
    listing = (
        "\n".join(
            [
                *runtime_surface.CADDY_STDLIB_UPSTREAM_TOPS,
                *runtime_surface.CADDY_STDLIB_CUSTOM_TOPS,
                "TestReverseProxyStripHeadersPresentInConnection",
                "ok\tnet/http\t0.001s",
                "ok\tnet/http/httputil\t0.001s",
            ]
        )
        + "\n"
    ).encode()
    data["stdlib-test-inventory.txt"] = (
        b"BASELINE_NATIVE_LIST\n" + listing + b"PATCHED_NATIVE_LIST\n" + listing
    )
    return data


def _caddy_source_fixture(
    directory: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[bytes, str, bytes]:
    directory.mkdir()
    modules = json.loads(_CADDY_FIXTURE_MODULES)
    _synthetic_caddy_inventories(monkeypatch, modules, {row["Path"] for row in modules})
    data = {
        "patch-tool.txt": b"git version 2.52.0\n" + b"a" * 64 + b"  /usr/bin/git\n",
        "inputs.sha256": (
            runtime_surface.CADDY_PATCH_SHA256
            + "  /opt/go-jose-v3.patch\n"
            + runtime_surface.CADDY_COMPAT_SHA256
            + "  /opt/caddy_v3_compat_test.go\n"
        ).encode(),
        "modules.json": b"\n".join(
            json.dumps(row).encode() for row in json.loads(_CADDY_FIXTURE_MODULES)
        ),
        "module-graph.txt": b"pulseplate.local/caddy-build github.com/go-jose/go-jose/v3@v3.0.5\n",
        "import-graph.txt": _CADDY_FIXTURE_IMPORTS.encode(),
        "build-module.sha256": (
            b"70e3c61810f92ab892292b4e0383d5b88c44afc3a89e97ca9c335f0183be1f0c  go.mod\n"
            b"454e0275f0a0b1dd6e84ed95fffb1a698cb8bdc7f45e2589995422663a41e4e3  go.sum\n"
        ),
        "build-info.txt": _CADDY_FIXTURE_BINARY,
        "binary.sha256": b"c" * 64 + b"  /go/bin/caddy\n",
    }
    for name in ("original-tree.sha256", "copied-tree.sha256", "original-post-build-tree.sha256"):
        data[name] = _CADDY_ORIGINAL_LISTING
    for name in ("patched-tree.sha256", "post-unit-tree.sha256", "post-build-tree.sha256"):
        data[name] = _CADDY_PATCHED_LISTING
    for name, count, packages in (
        (
            "jose-tests.jsonl",
            301,
            [
                "github.com/go-jose/go-jose/v3" + tail
                for tail in ("", "/cipher", "/cryptosigner", "/json", "/jwt")
            ],
        ),
        ("compat-tests.jsonl", 19, ["pulseplate.local/caddy-build/compat"]),
    ):
        records = [{"Action": "start", "Package": package} for package in packages]
        for number in range(count):
            for action in ("run", "pass"):
                records.append(
                    {
                        "Action": action,
                        "Package": packages[number % len(packages)],
                        "Test": "TestSynthetic" + str(number),
                    }
                )
        records.extend({"Action": "pass", "Package": package} for package in packages)
        data[name] = b"\n".join(json.dumps(row).encode() for row in records) + b"\n"
    data.update(_synthetic_stdlib_evidence(monkeypatch))
    graph = data["import-graph.txt"].decode().splitlines()
    graph[0] += " fmt"
    graph.append("fmt|" + runtime_surface.CADDY_STDLIB_ROOT + "/src/fmt|")
    data["import-graph.txt"] = ("\n".join(graph) + "\n").encode()
    assert set(data) == runtime_surface.CADDY_BUILD_MEMBERS
    for name, raw in data.items():
        (directory / name).write_bytes(raw)
    recipe = (Path(__file__).resolve().parents[1] / "frontend/Dockerfile.caddy-spa").read_bytes()
    return _CADDY_FIXTURE_BINARY, "c" * 64, recipe


def _caddy_source_report() -> dict:
    original = runtime_surface.CADDY_PATCHED_ROOT
    v4 = "github.com/go-jose/go-jose/v4"
    ordinary = [
        {"Name": row["Path"], "Version": row["Version"], "ID": row["Path"] + "@" + row["Version"]}
        for row in json.loads(_CADDY_FIXTURE_MODULES)
        if row["Path"] not in ("pulseplate.local/caddy-build", "github.com/go-jose/go-jose/v3", v4)
    ]
    ordinary.append({"Name": "stdlib", "Version": "v1.26.12", "ID": "stdlib@v1.26.12"})
    return {
        "SchemaVersion": 2,
        "ArtifactType": "container_image",
        "ArtifactName": "sha256:" + "a" * 64,
        "Metadata": {
            "ImageID": "sha256:" + "a" * 64,
            "ImageConfig": {"architecture": "amd64", "os": "linux"},
        },
        "Results": [
            {
                "Target": "sha256:" + "a" * 64 + " (alpine 3.23.5)",
                "Class": "os-pkgs",
                "Type": "alpine",
                "Packages": [{"Name": "busybox", "ID": "busybox@1", "Version": "1"}],
            },
            {
                "Target": "usr/bin/caddy",
                "Class": "lang-pkgs",
                "Type": "gobinary",
                "Packages": [
                    {
                        "Name": original,
                        "ID": original,
                        "Identifier": {"PURL": "pkg:golang/opt/go-jose-v3.0.5-patched"},
                    },
                    *ordinary,
                    {"Name": v4, "ID": v4 + "@v4.1.6", "Version": "v4.1.6"},
                ],
            },
        ],
    }


_CADDY_SOURCE_REJECTION_DIAGNOSTICS = {
    "missing": "Caddy source: closed 28 members",
    "extra": "Caddy source: closed 28 members",
    "symlink": "Caddy source: regular bounded member",
    "oversized": "Caddy source: regular bounded member",
    "tree": "Caddy source: source tree identity",
    "patch": "Caddy source: patch and consumer identities",
    "test-fail": "Caddy source: test failure or unsupported event",
    "test-partial": "Caddy source: complete native test outcomes",
    "test-duplicate": "Caddy source: complete native test outcomes",
    "sum": "Caddy source: version-qualified native replacement without fabricated Sum",
    "replace-version": "Caddy source: version-qualified native replacement without fabricated Sum",
    "replace-extra": "Caddy source: one replacement",
    "replace-path": "Caddy source: version-qualified native replacement without fabricated Sum",
    "replace-mod": "Caddy source: version-qualified native replacement without fabricated Sum",
    "graph-disconnected": "Caddy source: disconnected target graph member",
    "graph-duplicate": "Caddy source: import graph identity",
    "graph-root": "Caddy source: import graph directory",
    "binary": "Caddy source: binary source binding",
    "binary-extra-replace": "Caddy source: binary one replacement",
    "binary-sum": "Caddy source: binary replacement association",
    "binary-extra-original": "Caddy source: OTel binary module roles",
    "binary-duplicate-ordinary": "Caddy source: binary duplicate module",
    "binary-role": "Caddy source: OTel binary module roles",
    "unreviewed-recipe": "Caddy source: Go 1.26.12 source recipe",
    "changed-build-lock": "Caddy source: OTel post-replacement locks",
    "coherent-stale-module": "Caddy OTel selected or linked module inventory differs",
    "recipe": "Caddy source: pre-replacement verification recipe",
}


@pytest.mark.parametrize("fault", [None, *_CADDY_SOURCE_REJECTION_DIAGNOSTICS])
def test_caddy_source_carrier_exact_replacement_and_independent_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    directory = tmp_path / "source"
    binary, digest, recipe = _caddy_source_fixture(directory, monkeypatch)
    if fault == "missing":
        (directory / "inputs.sha256").unlink()
    elif fault == "extra":
        (directory / "packages.json").write_text("{}")
    elif fault == "symlink":
        (directory / "inputs.sha256").unlink()
        (directory / "inputs.sha256").symlink_to(directory / "binary.sha256")
    elif fault == "oversized":
        (directory / "patch-tool.txt").write_bytes(b"x" * (2097152 + 1))
    elif fault == "tree":
        (directory / "post-build-tree.sha256").write_bytes(
            _CADDY_PATCHED_LISTING.replace(b"a", b"b", 1)
        )
    elif fault == "patch":
        (directory / "inputs.sha256").write_bytes(b"changed")
    elif fault in ("test-fail", "test-partial", "test-duplicate"):
        path = directory / "jose-tests.jsonl"
        records = [json.loads(line) for line in path.read_bytes().splitlines()]
        if fault == "test-fail":
            records[-1]["Action"] = "fail"
        elif fault == "test-partial":
            records.pop()
        else:
            records.append(records[-1])
        path.write_text("\n".join(json.dumps(row) for row in records))
    elif fault in ("sum", "replace-version", "replace-extra", "replace-path", "replace-mod"):
        rows = json.loads(_CADDY_FIXTURE_MODULES)
        row = next(row for row in rows if "Replace" in row)
        if fault == "sum":
            row["Sum"] = runtime_surface.CADDY_SOURCE_MODULES[row["Path"]][1]
        elif fault == "replace-version":
            row["Replace"]["Version"] = "v3.0.5"
        elif fault == "replace-extra":
            rows[0]["Replace"] = dict(row["Replace"])
        elif fault == "replace-path":
            row["Replace"]["Path"] += "-alias"
        else:
            row["Replace"]["GoMod"] += ".other"
        (directory / "modules.json").write_text("\n".join(json.dumps(row) for row in rows))
    elif fault in ("graph-disconnected", "graph-duplicate", "graph-root"):
        path = directory / "import-graph.txt"
        value = path.read_text()
        if fault == "graph-disconnected":
            value += f"unused|{runtime_surface.CADDY_STDLIB_ROOT}/src/unused|\n"
        elif fault == "graph-duplicate":
            value += value.splitlines()[0] + "\n"
        else:
            value = value.replace("/opt/go-jose-v3.0.5-patched", "/opt/other")
        path.write_text(value)
    elif fault == "binary":
        digest = "d" * 64
    elif fault == "binary-extra-replace":
        binary += b"=> /other (devel)\n"
    elif fault == "binary-sum":
        binary = binary.replace(b"v3.0.5\n", b"v3.0.5 h1:invented\n")
    elif fault == "binary-extra-original":
        binary += b"dep github.com/go-jose/go-jose/v3 v3.0.5\n"
    elif fault == "binary-duplicate-ordinary":
        row = next(
            line for line in binary.splitlines() if line.startswith(b"\tdep\tgo.step.sm/crypto\t")
        )
        binary += row + b"\n"
    elif fault == "binary-role":
        binary = binary.replace(b"\tmod\t", b"\tdep\t", 1)
    elif fault == "unreviewed-recipe":
        recipe += b"\n"
    elif fault == "changed-build-lock":
        path = directory / "build-module.sha256"
        path.write_bytes(path.read_bytes().replace(b"70e3c618", b"00e3c618"))
    elif fault == "coherent-stale-module":
        # All projections describe the same synthetic stale release.
        rows = json.loads(_CADDY_FIXTURE_MODULES)
        module = next(row for row in rows if row["Path"] == "go.step.sm/crypto")
        current_version, current_sum = module["Version"], module["Sum"]
        stale_version, stale_sum = "v0.80.0", "h1:" + "A" * 43 + "="
        old_directory = module["Dir"]
        module.update(
            Version=stale_version,
            Sum=stale_sum,
            Dir=old_directory.replace(current_version, stale_version),
            GoMod=module["GoMod"].replace(current_version, stale_version),
            GoModSum="h1:" + "B" * 43 + "=",
        )
        module.pop("Time")
        (directory / "modules.json").write_text("\n".join(json.dumps(row) for row in rows))
        graph = directory / "import-graph.txt"
        imports = graph.read_text()
        assert imports.count(old_directory + "/") == 1
        graph.write_text(imports.replace(old_directory + "/", module["Dir"] + "/", 1))
        current_row = f"\tdep\t{module['Path']}\t{current_version}\t{current_sum}\n".encode()
        stale_row = f"\tdep\t{module['Path']}\t{stale_version}\t{stale_sum}\n".encode()
        assert binary.count(current_row) == 1
        binary = binary.replace(current_row, stale_row, 1)
        (directory / "build-info.txt").write_bytes(binary)
    elif fault == "recipe":
        recipe = recipe.replace(b"go mod verify", b"go mod tidy")
        # Bind a synthetic recipe to isolate its missing pre-replacement witness.
        monkeypatch.setattr(
            runtime_surface, "CADDY_OTEL_RECIPE_SHA256", hashlib.sha256(recipe).hexdigest()
        )
    if fault is None:
        result = runtime_surface.validate_caddy_source_evidence(
            directory, binary_metadata=binary, binary_sha256=digest, recipe=recipe
        )
        assert result["v3_scanner_comparability"] == "UNKNOWN"
        assert set(result["members"]) == runtime_surface.CADDY_BUILD_MEMBERS
    else:
        diagnostic = _CADDY_SOURCE_REJECTION_DIAGNOSTICS[fault]
        with pytest.raises(ValueError, match=f"^{re.escape(diagnostic)}$"):
            runtime_surface.validate_caddy_source_evidence(
                directory, binary_metadata=binary, binary_sha256=digest, recipe=recipe
            )


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "high",
        "critical",
        "secret",
        "missing-v3",
        "versioned-v3",
        "purl",
        "missing-v4",
        "malformed-version",
        "report-hash",
        "native-error",
        "platform",
        "image",
    ],
)
def test_caddy_source_report_preserves_unknown_and_rejects_unqualified_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    directory = tmp_path / "source"
    binary, digest, recipe = _caddy_source_fixture(directory, monkeypatch)
    report = _caddy_source_report()
    packages = report["Results"][1]["Packages"]
    if fault in ("high", "critical"):
        report["Results"][0]["Vulnerabilities"] = [
            {
                "VulnerabilityID": "CVE-synthetic",
                "PkgID": "busybox@1",
                "PkgName": "busybox",
                "InstalledVersion": "1",
                "Severity": fault.upper(),
                "Status": "affected",
            }
        ]
    elif fault == "secret":
        report["Results"][0]["Secrets"] = [{"RuleID": "synthetic"}]
    elif fault == "missing-v3":
        packages.pop(0)
    elif fault == "versioned-v3":
        packages[0]["Version"] = "(devel)"
    elif fault == "purl":
        packages[0]["Identifier"]["PURL"] = "wrong"
    elif fault == "missing-v4":
        packages.pop()
    elif fault == "malformed-version":
        del packages[1]["Version"]
    elif fault == "platform":
        report["Metadata"]["ImageConfig"]["architecture"] = "arm64"
    elif fault == "image":
        report["Metadata"]["ImageID"] = "sha256:" + "b" * 64
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    monkeypatch.setattr(
        runtime_surface,
        "_run_docker",
        lambda args: subprocess.CompletedProcess(args, 0, "sha256:" + "a" * 64 + "\n", ""),
    )
    kwargs = {
        "binary_metadata": binary,
        "source_evidence": directory,
        "binary_sha256": digest,
        "recipe": recipe,
        "native_exit": 2 if fault == "native-error" else 0,
        "expected_report_sha256": (
            "0" * 64 if fault == "report-hash" else hashlib.sha256(path.read_bytes()).hexdigest()
        ),
    }
    original = path.read_bytes()
    if fault is None:
        decision = runtime_surface.validate_caddy_ci_report(report["ArtifactName"], path, **kwargs)
        assert decision["v3_scanner_comparability"] == "UNKNOWN"
        assert "accepted" not in decision and "review_by" not in decision
        assert decision["CD_release_accepted"] is False
    else:
        with pytest.raises(ValueError):
            runtime_surface.validate_caddy_ci_report("sha256:" + "a" * 64, path, **kwargs)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("historical", "advisory", "severity"),
    [
        (False, "CVE-2026-128085", "UNKNOWN"),
        (False, "CVE-2026-128085", "LOW"),
        (False, "CVE-2026-128085", "MEDIUM"),
        (False, "CVE-2026-128085", "HIGH"),
        (False, "CVE-2026-128085", "CRITICAL"),
        (False, "CVE-2026-1280850", "MEDIUM"),
        (True, "CVE-2026-128085", "MEDIUM"),
    ],
)
def test_caddy_full_report_rejects_exact_otel_advisory_after_rescore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    historical: bool,
    advisory: str,
    severity: str,
) -> None:
    directory = tmp_path / "source"
    binary, digest, recipe = _caddy_source_fixture(directory, monkeypatch)
    # Use the real module owner of sdk/trace and its selected Go checksum for each recipe.
    sdk = "go.opentelemetry.io/otel/sdk"
    if historical:
        recipe = _fixture_git(
            Path(__file__).resolve().parents[1],
            "--no-replace-objects",
            "-c",
            "protocol.allow=never",
            "show",
            "8573a3f022db1b3599721a2cf26e9d6002ec76e3:frontend/Dockerfile.caddy-spa",
        )
        assert hashlib.sha256(recipe).hexdigest() == runtime_surface.CADDY_XNET064_RECIPE_SHA256
        version, checksum = "v1.46.0", "h1:h5CNQQjEbuQXY/JfZtgt3i7HVFV3aHPO2OAwO2eTYPI="
    else:
        assert hashlib.sha256(recipe).hexdigest() == runtime_surface.CADDY_OTEL_RECIPE_SHA256
        version, checksum = "v1.47.0", "h1:zWXEr4j2lFefG87TU6Yg8a7ngfohIKFZHKp0Hf5hC6I="
    package_id = sdk + "@" + version
    location = "/go/pkg/mod/" + package_id
    modules = json.loads(_CADDY_FIXTURE_MODULES)
    modules.append({"Path": sdk, "Version": version, "Sum": checksum, "Dir": location})
    _synthetic_caddy_inventories(monkeypatch, modules, {row["Path"] for row in modules})
    (directory / "modules.json").write_text("".join(json.dumps(row) + "\n" for row in modules))
    graph = (directory / "import-graph.txt").read_text().splitlines()
    graph[0] += f" {sdk}/trace"
    graph.append(f"{sdk}/trace|{location}/trace|")
    (directory / "import-graph.txt").write_text("\n".join(graph) + "\n")
    binary = binary.replace(
        b"\n\tbuild\t", f"\n\tdep\t{sdk}\t{version}\t{checksum}\n\tbuild\t".encode(), 1
    )
    (directory / "build-info.txt").write_bytes(binary)
    report = _caddy_source_report()
    target = report["Results"][1]
    target["Packages"].append({"Name": sdk, "Version": version, "ID": package_id})
    target["Vulnerabilities"] = [
        {
            "VulnerabilityID": advisory,
            "PkgID": package_id,
            "PkgName": sdk,
            "InstalledVersion": version,
            "Severity": severity,
            "Status": "affected",
        }
    ]
    path = tmp_path / "report.json"
    original = json.dumps(report).encode()
    path.write_bytes(original)
    image = report["ArtifactName"]
    monkeypatch.setattr(
        runtime_surface,
        "_run_docker",
        lambda args: subprocess.CompletedProcess(args, 0, image + "\n", ""),
    )
    kwargs: dict[str, Any] = {
        "binary_metadata": binary,
        "source_evidence": directory,
        "binary_sha256": digest,
        "recipe": recipe,
        "native_exit": 0,
        "expected_report_sha256": hashlib.sha256(original).hexdigest(),
    }
    if not historical and advisory == "CVE-2026-128085":
        with pytest.raises(ValueError, match="^Caddy full report still contains CVE-2026-128085$"):
            runtime_surface.validate_caddy_ci_report(image, path, **kwargs)
    else:
        decision = runtime_surface.validate_caddy_ci_report(image, path, **kwargs)
        assert decision["finding_inventory"] == [
            ("usr/bin/caddy", "lang-pkgs", "gobinary", advisory, package_id, version, severity)
        ]
    assert path.read_bytes() == original


@pytest.mark.parametrize("fault", [None, "removed", "added", "metadata"])
def test_caddy_strict_conversion_preserves_every_native_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    from copy import deepcopy

    report = _caddy_source_report()
    converted = deepcopy(report)
    if fault == "removed":
        converted["Results"][1]["Packages"].pop()
    elif fault == "added":
        converted["Results"][0]["new"] = "unexplained"
    elif fault == "metadata":
        converted["Metadata"]["ImageConfig"]["os"] = "other"
    raw, output = tmp_path / "raw.json", tmp_path / "converted.json"
    raw.write_text(json.dumps(report))
    output.write_text(json.dumps(converted))
    monkeypatch.setattr(
        runtime_surface,
        "_run_docker",
        lambda args: subprocess.CompletedProcess(args, 0, "sha256:" + "a" * 64 + "\n", ""),
    )
    if fault is None:
        runtime_surface.validate_caddy_policy_projection(report["ArtifactName"], raw, output)
    else:
        with pytest.raises(ValueError):
            runtime_surface.validate_caddy_policy_projection(report["ArtifactName"], raw, output)


def test_caddy_private_environment_response_uses_literal_native_placeholders() -> None:
    config = json.loads(runtime_surface.CADDY_D_CONFIG)
    assert config == {
        "admin": {"disabled": True, "config": {"persist": False}},
        "apps": {
            "http": {
                "servers": {
                    "ci": {
                        "listen": ["127.0.0.1:18080"],
                        "automatic_https": {"disable": True},
                        "routes": [
                            {
                                "handle": [
                                    {
                                        "handler": "static_response",
                                        "body": "pulseplate-caddy-D\nHOME={env.HOME}\nTMPDIR={env.TMPDIR}\n",
                                    }
                                ]
                            }
                        ],
                    }
                }
            }
        },
    }


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "order-prepared",
        "order-runtime",
        "order-cleanup",
        "order-each",
        "response",
        "config",
        "process",
        "admin",
        "udp",
        "mount",
        "image",
        "restart",
        "cap-add-shorthand",
        "cap-add-empty",
        "cap-add-duplicate",
        "cap-add-extra",
        "cap-drop-missing",
        "cap-drop-specific",
        "diagnostic-main-stdout",
        "diagnostic-main-stderr",
        "diagnostic-cleanup-stdout",
        "diagnostic-cleanup-stderr",
        "diagnostic-both-stdout",
        "diagnostic-primary-main-stdout",
        "diagnostic-primary-cleanup-stdout",
        "diagnostic-cleanup-owner-stdout",
        "diagnostic-primary-cleanup-owner-stdout",
        "tmpfs-missing",
        "tmpfs-extra",
        "tmpfs-options",
        "bind-type",
        "bind-source",
        "extra-mount",
        "tmpfs-uid",
        "tmpfs-gid",
        "tmpfs-mode",
        "env-home-wrong",
        "env-home-missing",
        "env-home-duplicate",
        "env-tmpdir-wrong",
        "env-tmpdir-missing",
        "env-tmpdir-duplicate",
        "env-not-list",
        "process-home-wrong",
        "process-home-missing",
        "process-home-duplicate",
        "process-tmpdir-wrong",
        "process-tmpdir-missing",
        "process-tmpdir-duplicate",
        "response-unterminated",
        "directory-uid",
        "directory-gid",
        "directory-mode",
        "directory-type",
        "env-unknown",
        "env-malformed",
        "env-newline",
        "env-cr",
        "env-nul",
        "env-unicode",
        "pre-label",
        "typed-pre-duplicate",
        "typed-pre-nonstring",
        "typed-pre-unhashable",
        "typed-runtime-duplicate",
        "typed-runtime-nonstring",
        "typed-runtime-unhashable",
        "typed-cleanup-duplicate",
        "typed-cleanup-nonstring",
        "typed-cleanup-unhashable",
        "typed-pre-and-cleanup",
        "typed-runtime-and-cleanup",
        "pre-id",
        "pre-image",
        "pre-path",
        "pre-args",
        "pre-restart",
        "pre-status",
        "pre-running",
        "pre-tty",
        "pre-hostname",
        "pre-workdir",
        "post-env-unknown",
        "main-id",
        "main-tty",
        "main-pid-zero",
        "main-pid-bool",
        "main-start-empty",
        "main-start-zero",
        "response-extra",
        "response-malformed",
        "response-duplicate",
        "response-prefix",
        "response-stderr-only",
        "response-crlf",
        "response-cr",
        "response-nul",
        "response-unicode",
        "log-stdout-size",
        "log-stderr-size",
        "logs-command",
        "stat-command",
        "final-id",
        "final-image",
        "final-path",
        "final-args",
        "final-tty",
        "final-restart",
        "final-pid",
        "final-start",
        "final-running",
        "final-restarting",
        "final-oom",
        "final-missing-pid",
        "final-missing-state",
        "final-env-unknown",
        "diagnostic-stat-main-stdout",
        "diagnostic-final-main-stdout",
        "diagnostic-stat-cleanup-owner-main",
        "cleanup-command",
        "diagnostic-primary-cleanup-command",
        "response-marker-missing",
        "response-invalid-utf8",
        "config-hardcoded",
        "config-admin",
        "config-crlf",
        "argv-cr",
        "stat-crlf",
        "native-create",
        "native-preinspect",
        "native-start",
        "changed-binary",
        "native-readiness",
        "native-config",
        "native-cmdline",
        "native-tcp",
        "native-tcp6",
        "native-udp",
        "native-udp6",
        "native-main-inspect",
        "native-cleanup-inspect",
    ],
)
def test_caddy_actual_loaded_runtime_requires_complete_native_boundary_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    image = "sha256:" + "a" * 64
    container_id = "b" * 64
    binary = b"synthetic candidate executable bytes"
    binary_hash = hashlib.sha256(binary).hexdigest()
    decision = {
        "decision": "source_CVE116587_correction_with_unsuppressed_scan",
        "image": image,
        "source": {
            "binary_sha256": binary_hash,
            "compiled_module_versions": {runtime_surface.CADDY_MODULE: "v2.11.9"},
        },
        "controls": {
            "native_controls": "observed_exact_current_epoch",
            "subjects": {
                "candidate": {"image": image, "version": "v2.11.9", "binary_sha256": binary_hash},
                "official": {"image": "sha256:" + "9" * 64, "version": "v2.11.4"},
            },
        },
    }
    sentinel = "synthetic-private-observation-sentinel"
    synthetic_environment = [
        "HOME=/run/pulseplate-caddy-tmp",
        "TMPDIR=/run/pulseplate-caddy-tmp",
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "CADDY_VERSION=v2.11.9",
        "XDG_CONFIG_HOME=/config",
        "XDG_DATA_HOME=/data",
    ]
    property_lines = synthetic_environment[:2]
    expected_response = "pulseplate-caddy-D\n" + "\n".join(property_lines) + "\n"
    native_stdout = "unrelated native output\nGOTRACEBACK=none\n" + sentinel
    calls: list[list[str]] = []
    selected: dict[str, object] = {}
    inspect_outputs: list[tuple[str, str]] = []

    def docker(
        args: list[str], *, preserve_newlines: bool = False
    ) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        private_capture = args[0] == "logs" or (
            args[0] == "exec"
            and (args[3] in ("sh", "stat") or args[-1] in ("/ci.json", "/proc/1/cmdline"))
        )
        assert preserve_newlines is private_capture
        stdout, stderr = "", "inspection-diagnostic\n"
        if args[0] == "create":
            selected.clear()
            selected.update(name=args[args.index("--name") + 1], count=0, started=False)
            assert args[-3:] == ["run", "--config", "/ci.json"]
            assert "--environ" not in args
            if fault == "native-create":
                raise RuntimeError("synthetic native command failed")
            assert args[args.index("--entrypoint") + 1] == "/usr/bin/caddy"
        elif args[0] == "cp":
            assert args[1] == container_id + ":/usr/bin/caddy"
            Path(args[2]).write_bytes(b"changed" if fault == "changed-binary" else binary)
        elif args[0] == "start":
            assert args[1] == container_id
            if fault == "native-start":
                raise RuntimeError("synthetic native command failed")
            selected["started"] = True
        elif args[0] == "inspect":
            selected["count"] += 1
            phase = (
                "prepared"
                if selected["count"] == 1
                else (
                    "cleanup"
                    if not selected["started"]
                    or selected["count"] > 2
                    or selected.get("early_stop")
                    else "main"
                )
            )
            if (
                (fault == "native-preinspect" and phase == "prepared")
                or (fault == "native-main-inspect" and phase == "main")
                or (fault == "native-cleanup-inspect" and phase == "cleanup")
            ):
                raise RuntimeError("synthetic native command failed")
            observed = {
                "Id": container_id,
                "Image": image,
                "Path": "/usr/bin/caddy",
                "Args": ["run", "--config", "/ci.json"],
                "RestartCount": 0,
                "Config": {
                    "User": "65532:65532",
                    "Env": synthetic_environment.copy(),
                    "Labels": {"pulseplate.caddy-D": selected["name"]},
                    "Tty": False,
                    "Hostname": container_id[:12],
                    "WorkingDir": "/srv",
                },
                "State": {
                    "Status": "running" if selected["started"] else "created",
                    "Running": bool(selected["started"]),
                    "Restarting": False,
                    "OOMKilled": False,
                    "Pid": 4242 if selected["started"] else 0,
                    "StartedAt": (
                        "2026-10-29T12:41:08.605741313Z"
                        if selected["started"]
                        else "0001-01-01T00:00:00Z"
                    ),
                },
                "HostConfig": {
                    "NetworkMode": "none",
                    "ReadonlyRootfs": True,
                    "PortBindings": {},
                    "Privileged": False,
                    "CapAdd": ["CAP_NET_BIND_SERVICE"],
                    "CapDrop": ["ALL"],
                    "Tmpfs": {
                        "/run/pulseplate-caddy-tmp": "size=8m,uid=65532,gid=65532,mode=0700",
                        "/data": "size=8m,uid=65532,gid=65532,mode=0700",
                        "/config": "size=8m,uid=65532,gid=65532,mode=0700",
                    },
                },
                "Mounts": [
                    {
                        "Type": "bind",
                        "Destination": "/ci.json",
                        "Source": str(current_directory / "loaded-ci-config.json"),
                        "RW": False,
                    }
                ],
            }
            orders = {
                "prepared": [1, 0, 2, 3, 4, 5],
                "main": [5, 4, 3, 2, 1, 0],
                "cleanup": [2, 3, 4, 5, 0, 1],
            }
            order_phase = {
                "order-prepared": "prepared",
                "order-runtime": "main",
                "order-cleanup": "cleanup",
            }.get(fault)
            if fault == "order-each" or phase == order_phase:
                observed["Config"]["Env"] = [synthetic_environment[k] for k in orders[phase]]
            typed_phase = {"pre": "prepared", "runtime": "main", "cleanup": "cleanup"}
            if fault is not None and fault.startswith("typed-"):
                _, target, kind = fault.split("-", 2)
                if phase == typed_phase[target] or kind == "and-cleanup" and phase == "cleanup":
                    values = observed["Config"]["Env"]
                    values[-1] = {"duplicate": values[0], "nonstring": False}.get(
                        kind, {"private": sentinel}
                    )
            if fault is not None and fault.startswith("env-"):
                values = observed["Config"]["Env"]
                if fault == "env-not-list":
                    observed["Config"]["Env"] = None
                elif fault in ("env-unknown", "env-malformed"):
                    values.append(("UNKNOWN=" if fault == "env-unknown" else "") + sentinel)
                elif fault in ("env-newline", "env-cr", "env-nul", "env-unicode"):
                    control = {
                        "env-newline": "\n",
                        "env-cr": "\r",
                        "env-nul": "\0",
                        "env-unicode": "\u2028",
                    }[fault]
                    values[0] += control + sentinel
                else:
                    key = "HOME" if "home" in fault else "TMPDIR"
                    binding = key + "=/run/pulseplate-caddy-tmp"
                    if fault.endswith("-wrong"):
                        values[values.index(binding)] = key + "=/foreign"
                    elif fault.endswith("-missing"):
                        values.remove(binding)
                    else:
                        values.append(binding)
            if phase == "prepared" and fault is not None and fault.startswith("pre-"):
                field, value = {
                    "pre-label": ("Labels", {"pulseplate.caddy-D": "foreign"}),
                    "pre-id": ("Id", "invalid"),
                    "pre-image": ("Image", "sha256:" + "c" * 64),
                    "pre-path": ("Path", "/bin/sh"),
                    "pre-args": ("Args", ["environ"]),
                    "pre-restart": ("RestartCount", 1),
                    "pre-status": ("Status", "running"),
                    "pre-running": ("Running", True),
                    "pre-tty": ("Tty", True),
                    "pre-hostname": ("Hostname", "foreign"),
                    "pre-workdir": ("WorkingDir", "/foreign"),
                }[fault]
                target = (
                    observed["State"]
                    if field in ("Status", "Running")
                    else (
                        observed["Config"]
                        if field in ("Tty", "Hostname", "WorkingDir", "Labels")
                        else observed
                    )
                )
                target[field] = value
            if phase == "main":
                if fault == "image":
                    observed["Image"] = "wrong"
                if fault == "restart":
                    observed["State"]["Restarting"] = True
                if fault is not None and fault.startswith("cap-add-"):
                    observed["HostConfig"]["CapAdd"] = {
                        "cap-add-shorthand": ["NET_BIND_SERVICE"],
                        "cap-add-empty": [],
                        "cap-add-duplicate": ["CAP_NET_BIND_SERVICE", "CAP_NET_BIND_SERVICE"],
                        "cap-add-extra": ["CAP_NET_BIND_SERVICE", "CAP_SYS_ADMIN"],
                    }[fault]
                if fault in ("cap-drop-missing", "cap-drop-specific"):
                    observed["HostConfig"]["CapDrop"] = (
                        [] if fault == "cap-drop-missing" else ["CAP_CHOWN"]
                    )
                if fault is not None and fault.startswith("diagnostic-primary-"):
                    observed["HostConfig"]["CapAdd"] = ["CAP_SYS_ADMIN"]
                if fault in ("tmpfs-missing", "tmpfs-extra", "tmpfs-options"):
                    observed["HostConfig"]["Tmpfs"] = {
                        "tmpfs-missing": {},
                        "tmpfs-extra": {"/foreign": "size=8m"},
                        "tmpfs-options": {"/run/pulseplate-caddy-tmp": "wrong-options"},
                    }[fault]
                if fault in ("tmpfs-uid", "tmpfs-gid", "tmpfs-mode"):
                    key, value = {
                        "tmpfs-uid": ("uid=65532", "uid=0"),
                        "tmpfs-gid": ("gid=65532", "gid=0"),
                        "tmpfs-mode": ("mode=0700", "mode=1777"),
                    }[fault]
                    original = observed["HostConfig"]["Tmpfs"]["/run/pulseplate-caddy-tmp"]
                    observed["HostConfig"]["Tmpfs"]["/run/pulseplate-caddy-tmp"] = original.replace(
                        key, value
                    )
                if fault == "mount":
                    observed["Mounts"][0]["RW"] = True
                if fault == "bind-type":
                    observed["Mounts"][0]["Type"] = "volume"
                if fault == "bind-source":
                    observed["Mounts"][0]["Source"] = "/foreign"
                if fault == "extra-mount":
                    observed["Mounts"].append({"Destination": "/foreign", "Type": "bind"})
                if fault in (
                    "main-id",
                    "main-tty",
                    "main-pid-zero",
                    "main-pid-bool",
                    "main-start-empty",
                    "main-start-zero",
                ):
                    if fault == "main-id":
                        observed["Id"] = "c" * 64
                    elif fault == "main-tty":
                        observed["Config"]["Tty"] = True
                    elif "pid" in fault:
                        observed["State"]["Pid"] = 0 if fault == "main-pid-zero" else True
                    else:
                        observed["State"]["StartedAt"] = (
                            "" if fault == "main-start-empty" else "0001-01-01T00:00:00Z"
                        )
            if fault == "post-env-unknown" and phase != "prepared":
                observed["Config"]["Env"].append("UNKNOWN=" + sentinel)
            if phase == "cleanup":
                if fault is not None and "cleanup-owner" in fault:
                    observed["Config"]["Labels"]["pulseplate.caddy-D"] = "foreign-container"
                if fault in ("final-id", "diagnostic-final-main-stdout"):
                    observed["Id"] = "c" * 64
                if fault == "final-image":
                    observed["Image"] = "sha256:" + "c" * 64
                if fault == "final-path":
                    observed["Path"] = "/bin/sh"
                if fault == "final-args":
                    observed["Args"] = ["run", "--resume"]
                if fault == "final-tty":
                    observed["Config"]["Tty"] = True
                if fault == "final-restart":
                    observed["RestartCount"] = 1
                if fault in (
                    "final-pid",
                    "final-start",
                    "final-running",
                    "final-restarting",
                    "final-oom",
                ):
                    field, value = {
                        "final-pid": ("Pid", 4243),
                        "final-start": ("StartedAt", "2026-10-29T12:41:09.605741313Z"),
                        "final-running": ("Running", False),
                        "final-restarting": ("Restarting", True),
                        "final-oom": ("OOMKilled", True),
                    }[fault]
                    observed["State"][field] = value
                if fault == "final-missing-pid":
                    observed["State"].pop("Pid")
                if fault == "final-missing-state":
                    observed.pop("State")
                if fault == "final-env-unknown":
                    observed["Config"]["Env"].append("UNKNOWN=" + sentinel)
            stdout = json.dumps([observed])
            inspect_outputs.append((phase, stdout))
        elif args[0] == "exec":
            assert args[-1] != "/proc/1/environ", "the unsupported cross-process read must be gone"
            native_failure_target = {
                "native-readiness": "sh",
                "native-config": "/ci.json",
                "native-cmdline": "/proc/1/cmdline",
                "native-tcp": "/proc/net/tcp",
                "native-tcp6": "/proc/net/tcp6",
                "native-udp": "/proc/net/udp",
                "native-udp6": "/proc/net/udp6",
            }.get(fault)
            if native_failure_target in (args[3], args[-1]):
                selected["early_stop"] = True
                raise RuntimeError("synthetic native command failed")
            if args[3] == "sh":
                if fault == "response-invalid-utf8":
                    selected["early_stop"] = True
                    raise RuntimeError("Docker output is not valid UTF-8")
                values = property_lines.copy()
                if fault is not None and fault.startswith("process-"):
                    key = "HOME" if "home" in fault else "TMPDIR"
                    binding = key + "=/run/pulseplate-caddy-tmp"
                    if fault.endswith("-wrong"):
                        values[values.index(binding)] = key + "=" + sentinel
                    elif fault.endswith("-missing"):
                        values.remove(binding)
                    else:
                        values.append(binding)
                stdout = "pulseplate-caddy-D\n" + "\n".join(values) + "\n"
                if fault == "response":
                    stdout = "wrong"
                if fault == "response-extra":
                    stdout += "UNKNOWN=" + sentinel + "\n"
                if fault == "response-malformed":
                    stdout = stdout.replace("HOME=", "HOME:", 1)
                if fault == "response-marker-missing":
                    stdout = stdout.removeprefix("pulseplate-caddy-D\n")
                if fault == "response-unterminated":
                    stdout = stdout[:-1]
                if fault == "response-duplicate":
                    stdout += stdout
                if fault == "response-prefix":
                    stdout = sentinel + "\n" + stdout
                if fault == "response-stderr-only":
                    stderr, stdout = stdout, ""
                if fault == "response-crlf":
                    stdout = stdout.replace("\n", "\r\n")
                if fault == "response-cr":
                    stdout = stdout.replace("HOME=", "HOME=\r", 1)
                if fault == "response-nul":
                    stdout = stdout.replace("HOME=", "HOME=\0", 1)
                if fault == "response-unicode":
                    stdout = stdout.replace("HOME=", "HOME=\u2028", 1)
                selected["last_response"] = stdout
                selected["early_stop"] = stdout != expected_response
            elif args[3] == "stat":
                if fault == "stat-command":
                    raise RuntimeError("synthetic stat command failed")
                stdout = {
                    "directory-uid": "0:65532:700:directory\n",
                    "directory-gid": "65532:0:700:directory\n",
                    "directory-mode": "65532:65532:777:directory\n",
                    "directory-type": "65532:65532:700:symbolic link\n",
                    "stat-crlf": "65532:65532:700:directory\r\n",
                    "diagnostic-stat-main-stdout": "65532:65532:777:directory\n",
                    "diagnostic-stat-cleanup-owner-main": "65532:65532:777:directory\n",
                }.get(fault, "65532:65532:700:directory\n")
            elif args[-1] == "/ci.json":
                stdout = "{}" if fault == "config" else runtime_surface.CADDY_D_CONFIG.decode()
                if fault == "config-hardcoded":
                    stdout = stdout.replace("{env.HOME}", "/run/pulseplate-caddy-tmp").replace(
                        "{env.TMPDIR}", "/run/pulseplate-caddy-tmp"
                    )
                if fault == "config-admin":
                    stdout = stdout.replace('"disabled":true', '"disabled":false', 1)
                if fault == "config-crlf":
                    stdout = stdout.replace("\n", "\r\n")
                selected["early_stop"] = stdout.encode() != runtime_surface.CADDY_D_CONFIG
            elif args[-1] == "/proc/1/cmdline":
                stdout = (
                    "wrong"
                    if fault == "process"
                    else "/usr/bin/caddy\x00run\x00--config\x00/ci.json\x00"
                )
                if fault == "argv-cr":
                    stdout = stdout.replace("run", "run\r", 1)
                if fault in ("process", "argv-cr"):
                    selected["early_stop"] = True
            else:
                assert args[-1] in ["/proc/net/" + kind for kind in ("tcp", "tcp6", "udp", "udp6")]
                stdout = "header\n"
                if args[-1] == "/proc/net/tcp":
                    stdout += "0: 0100007F:46A0 00000000:0000 0A\n"
                    if fault == "admin":
                        stdout += "1: 0100007F:07E3 00000000:0000 0A\n"
                        selected["early_stop"] = True
                if args[-1] == "/proc/net/udp" and fault == "udp":
                    stdout += "0: 0100007F:1234 00000000:0000 07\n"
                    selected["early_stop"] = True
        elif args[0] == "logs":
            if fault == "logs-command":
                raise RuntimeError("synthetic logs command failed")
            stdout, stderr = native_stdout, sentinel
            if fault == "log-stdout-size":
                stdout = "x" * 65537
            if fault == "log-stderr-size":
                stderr = "x" * 65537
        elif args[0] == "rm":
            if fault in ("cleanup-command", "diagnostic-primary-cleanup-command"):
                raise RuntimeError("synthetic cleanup command failed")
        else:
            raise AssertionError("unexpected Docker command")
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(runtime_surface, "_run_docker", docker)
    requested_fault, fault = fault, None
    current_directory = tmp_path / "valid-baseline"
    current_directory.mkdir()
    baseline = runtime_surface._observe_validated_caddy_runtime(decision, current_directory)
    assert all(call[1] == container_id for call in calls if call[0] in ("start", "exec", "logs"))
    assert baseline["response"] == expected_response
    assert baseline["inspected"]["HostConfig"]["CapAdd"] == ["CAP_NET_BIND_SERVICE"]
    assert baseline["private_temporary_directory"] == "65532:65532:700:directory\n"
    assert baseline["private_temporary_environment"] == synthetic_environment[:2]
    assert baseline["startup_stdout_sha256"] == hashlib.sha256(native_stdout.encode()).hexdigest()
    assert baseline["startup_stderr_sha256"] == hashlib.sha256(sentinel.encode()).hexdigest()
    assert "startup_stderr" not in baseline
    assert "startup_stdout" not in baseline
    assert "process_environment_sha256" not in baseline
    assert sentinel not in json.dumps(baseline)
    assert calls[-1] == ["rm", "--force", selected["name"]]
    fault = requested_fault
    calls.clear()
    inspect_outputs.clear()
    current_directory = tmp_path / "case"
    current_directory.mkdir()
    capture_obstructions = {
        "diagnostic-main-stdout": {"container-inspect.stdout"},
        "diagnostic-main-stderr": {"container-inspect.stderr"},
        "diagnostic-cleanup-stdout": {"cleanup-inspect.stdout"},
        "diagnostic-cleanup-stderr": {"cleanup-inspect.stderr"},
        "diagnostic-both-stdout": {"container-inspect.stdout", "cleanup-inspect.stdout"},
        "diagnostic-primary-main-stdout": {"container-inspect.stdout"},
        "diagnostic-primary-cleanup-stdout": {"cleanup-inspect.stdout"},
        "diagnostic-cleanup-owner-stdout": {"cleanup-inspect.stdout"},
        "diagnostic-primary-cleanup-owner-stdout": {"cleanup-inspect.stdout"},
        "diagnostic-stat-main-stdout": {"container-inspect.stdout"},
        "diagnostic-final-main-stdout": {"container-inspect.stdout"},
        "diagnostic-stat-cleanup-owner-main": {"container-inspect.stdout"},
    }.get(fault, set())
    for filename in capture_obstructions:
        (current_directory / filename).mkdir()
    if fault in (None, "order-prepared", "order-runtime", "order-cleanup", "order-each"):
        result = runtime_surface._observe_validated_caddy_runtime(decision, current_directory)
        assert result["response"] == expected_response
    else:
        error_type: type[Exception] = ValueError
        if fault.startswith("typed-pre-"):
            message = "Caddy pre-start synthetic environment binding differs"
        elif fault.startswith("typed-runtime-"):
            message = "Caddy synthetic environment changed after startup"
        elif fault.startswith("typed-cleanup-"):
            message = "Caddy synthetic inspection not retained"
        elif fault.startswith("native-"):
            error_type, message = RuntimeError, "synthetic native command failed"
        elif fault == "response-invalid-utf8":
            error_type, message = RuntimeError, "Docker output is not valid UTF-8"
        elif fault.startswith("env-") or fault.startswith("pre-"):
            message = "Caddy pre-start synthetic environment binding differs"
        elif fault == "post-env-unknown":
            message = "Caddy synthetic environment changed after startup"
        elif fault == "final-env-unknown":
            message = "Caddy synthetic inspection not retained"
        elif (
            fault.startswith("diagnostic-primary-")
            or fault.startswith("cap-")
            or fault.startswith("main-")
            or fault in ("image", "restart")
        ):
            message = "Caddy native isolation/state differs"
        elif (
            fault.startswith("diagnostic-stat-")
            or fault.startswith("directory-")
            or fault == "stat-crlf"
        ):
            message = "Caddy private temporary directory owner/mode differs"
        elif fault in ("final-missing-pid", "final-missing-state"):
            error_type = KeyError
            message = "Pid" if fault == "final-missing-pid" else "State"
        elif fault.startswith("final-") or fault == "diagnostic-final-main-stdout":
            message = "Caddy final process identity differs"
        elif "cleanup-owner" in fault:
            message = "Caddy cleanup ownership differs"
        elif capture_obstructions:
            error_type, message = FileExistsError, "File exists"
        elif fault in ("logs-command", "stat-command", "cleanup-command"):
            error_type, message = (
                RuntimeError,
                "synthetic " + fault.split("-")[0] + " command failed",
            )
        elif fault.startswith(("process-", "response-")):
            message = "Caddy loaded configuration/private environment response differs"
        elif fault.startswith("log-"):
            message = "Caddy native log output exceeds retained bound"
        elif fault.startswith("config-") or fault == "argv-cr":
            message = "Caddy actual process/config binding differs"
        elif fault.startswith("tmpfs-"):
            message = "Caddy native tmpfs configuration differs"
        else:
            message = {
                "response": "Caddy loaded configuration/private environment response differs",
                "config": "Caddy actual process/config binding differs",
                "process": "Caddy actual process/config binding differs",
                "admin": "Caddy native listener/admin boundary differs",
                "udp": "Caddy native listener/admin boundary differs",
                "changed-binary": "Caddy pre-start binary differs",
                "mount": "Caddy immutable configuration mount differs",
                "bind-type": "Caddy immutable configuration mount differs",
                "bind-source": "Caddy immutable configuration mount differs",
                "extra-mount": "Caddy immutable configuration mount differs",
            }[fault]
        with pytest.raises(error_type, match=message) as caught:
            runtime_surface._observe_validated_caddy_runtime(decision, current_directory)
        if fault == "changed-binary":
            assert all(call[0] != "start" for call in calls)
        rendered = "".join(traceback.format_exception(caught.value))
        assert sentinel not in rendered
        notes = getattr(caught.value, "__notes__", [])
        expected_phase = {
            "native-create": "create",
            "native-preinspect": "pre-start-inspect",
            "changed-binary": "pre-start-binary",
            "native-start": "start",
            "native-readiness": "readiness-private-environment",
            "native-config": "config-readback",
            "native-cmdline": "process-command",
            "native-tcp": "sockets-tcp",
            "native-tcp6": "sockets-tcp6",
            "native-udp": "sockets-udp",
            "native-udp6": "sockets-udp6",
            "native-main-inspect": "runtime-inspect",
            "native-cleanup-inspect": "cleanup",
            "logs-command": "native-log-bounds",
            "stat-command": "private-directory",
            "cleanup-command": "cleanup",
            "response-invalid-utf8": "readiness-private-environment",
        }.get(fault)
        if expected_phase is not None:
            assert "Caddy runtime phase: " + expected_phase in notes
        if fault == "native-cmdline":
            raw = runtime_surface.CADDY_D_CONFIG
            assert (
                "Caddy config.stdout utf8_bytes="
                + str(len(raw))
                + " sha256="
                + hashlib.sha256(raw).hexdigest()
                in notes
            )
            assert not any(note.startswith("Caddy command.stdout ") for note in notes)
        if fault in (
            "native-readiness",
            "native-config",
            "native-main-inspect",
            "logs-command",
            "stat-command",
        ):
            assert not any(" utf8_bytes=" in note for note in notes)
        if fault in (
            "process-home-wrong",
            "process-tmpdir-wrong",
            "response-prefix",
            "response-extra",
        ):
            raw = selected["last_response"].encode()
            assert "Caddy runtime phase: readiness-private-environment" in notes
            assert (
                "Caddy response.stdout utf8_bytes="
                + str(len(raw))
                + " sha256="
                + hashlib.sha256(raw).hexdigest()
                in notes
            )
        if fault in ("config-hardcoded", "config-admin", "config-crlf"):
            assert "Caddy config_equal=False command_equal=True" in notes
        if fault == "argv-cr":
            assert "Caddy config_equal=True command_equal=False" in notes
        if fault in ("log-stdout-size", "log-stderr-size"):
            channel = "stdout" if fault == "log-stdout-size" else "stderr"
            assert "Caddy runtime phase: native-log-bounds" in notes
            assert (
                "Caddy logs."
                + channel
                + " utf8_bytes=65537 sha256="
                + hashlib.sha256(b"x" * 65537).hexdigest()
                in notes
            )
        for filename in capture_obstructions:
            assert (
                "Caddy diagnostic write failed (" + filename + "): FileExistsError"
                in caught.value.__notes__
            )
        if fault in (
            "diagnostic-primary-cleanup-owner-stdout",
            "diagnostic-stat-cleanup-owner-main",
        ):
            assert "Caddy cleanup also failed: ValueError" in caught.value.__notes__
        if fault == "diagnostic-primary-cleanup-command":
            assert "Caddy cleanup also failed: RuntimeError" in caught.value.__notes__
    if fault is not None and fault.startswith("typed-"):
        if fault.startswith("typed-pre-"):
            assert "Caddy runtime phase: pre-start-inspect" in caught.value.__notes__
        elif fault.startswith("typed-runtime-"):
            assert "Caddy runtime phase: runtime-inspect" in caught.value.__notes__
            assert any(args[0] == "start" for args in calls)
            assert not any(args[0] == "logs" for args in calls)
        else:
            assert any(args[0] == "start" for args in calls)
            assert any(args[0] == "logs" for args in calls)
        if fault.endswith("and-cleanup") or fault.startswith("typed-cleanup-"):
            assert (
                "Caddy diagnostic write failed (cleanup-inspect): ValueError"
                in caught.value.__notes__
            )
    if fault == "native-create":
        assert inspect_outputs == []
    else:
        if fault != "native-preinspect":
            assert inspect_outputs[0][0] == "prepared"
        if fault != "native-cleanup-inspect":
            assert inspect_outputs[-1][0] == "cleanup"
    for phase, output in inspect_outputs:
        if phase == "prepared":
            continue
        prefix = "container-inspect" if phase == "main" else "cleanup-inspect"
        values = json.loads(output)[0]["Config"]["Env"]
        safe = (
            type(values) is list
            and len(values) == 6
            and all(type(value) is str for value in values)
            and sorted(values) == sorted(synthetic_environment)
        )
        for channel, expected in (("stdout", output), ("stderr", "inspection-diagnostic\n")):
            filename = prefix + "." + channel
            path = current_directory / filename
            if filename in capture_obstructions:
                assert path.is_dir()
            elif safe:
                assert path.read_text() == expected
            else:
                assert not path.exists()
    for directory in (tmp_path / "valid-baseline", current_directory):
        assert not (directory / "startup.stdout").exists()
        for path in directory.iterdir():
            if path.is_file():
                assert sentinel not in path.read_text()
    if fault is not None and fault.startswith(("env-", "pre-", "typed-pre-")):
        assert not any(args[0] in ("start", "logs") for args in calls)
    if fault == "native-create":
        assert calls[-1][0] == "create"
        assert not any(args[0] == "rm" for args in calls)
    elif fault == "native-cleanup-inspect" or (fault is not None and "cleanup-owner" in fault):
        assert calls[-1] == ["inspect", selected["name"]]
        assert ["rm", "--force", selected["name"]] not in calls
    else:
        assert calls[-1] == ["rm", "--force", selected["name"]]
    assert "--network" in calls[0] and "none" in calls[0]
    assert "/run/pulseplate-caddy-tmp:size=8m,uid=65532,gid=65532,mode=0700" in calls[0]
    assert "HOME=/run/pulseplate-caddy-tmp" in calls[0]
    assert "TMPDIR=/run/pulseplate-caddy-tmp" in calls[0]


@pytest.mark.parametrize(
    "fault",
    [None, "missing-owner", "missing-recipe", "extra-owner", "duplicate", "symlink", "directory"],
)
def test_caddy_reuse_input_inventory_binds_all_caller_enumerated_files(
    tmp_path: Path, fault: str | None
) -> None:
    frontend = [
        "frontend/Dockerfile.caddy-spa",
        "frontend/package-lock.json",
        "frontend/.dockerignore",
        "frontend/src/main.tsx",
    ]
    compiler = "scripts/ci/caddy_compiler/retained.py"
    fixed = sorted(runtime_surface.CADDY_CI_FIXED_SOURCES)
    assert compiler in fixed

    # The fixed owners and caller-enumerated frontend inventory are both required.
    paths = [*frontend, *fixed]

    for name in paths:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("material\n")
    first = runtime_surface.caddy_ci_source_inventory(tmp_path, paths)
    assert set(first) == set(paths)
    if fault == "missing-owner":
        paths.remove(compiler)
        with pytest.raises(ValueError, match="Caddy relevant source inventory is incomplete"):
            runtime_surface.caddy_ci_source_inventory(tmp_path, paths)
        return
    elif fault == "missing-recipe":
        paths.remove("frontend/Dockerfile.caddy-spa")
    elif fault == "extra-owner":
        paths.append("other/foreign.py")
    elif fault == "duplicate":
        paths.append(paths[0])
    elif fault in ("symlink", "directory"):
        target = tmp_path / paths[0]
        target.unlink()
        if fault == "symlink":
            target.symlink_to(tmp_path / paths[1])
        else:
            target.mkdir()
    if fault is None:
        (tmp_path / "frontend/src/main.tsx").write_text("changed\n")
        assert first != runtime_surface.caddy_ci_source_inventory(tmp_path, paths)
    else:
        with pytest.raises(ValueError):
            runtime_surface.caddy_ci_source_inventory(tmp_path, paths)


@pytest.mark.parametrize(
    ("fault", "result", "diagnostic"),
    [
        (None, True, None),
        ("nonmember", False, None),
        ("nonancestor", False, None),
        ("unavailable", None, "synthetic API unavailable"),
        ("short", None, "GitHub_complete_distinct_pages"),
        ("missing-final", None, "Caddy authenticated PR commit inventory differs"),
        ("duplicate-sha", None, "Caddy authenticated PR commit inventory differs"),
        ("invalid-parent", None, "Caddy authenticated PR parent inventory differs"),
        ("wrong-base", None, "candidate_same_repository_PR"),
    ],
)
def test_caddy_skip_only_confirmed_nonmatching_producer(
    fault: str | None, result: bool | None, diagnostic: str | None
) -> None:
    from typing import Any

    from scripts.ci.prometheus_source_image import QualificationError

    final, source, other = "1" * 40, "2" * 40, "3" * 40
    branch = "codex/alertmanager-controller-transition"

    def read(endpoint: str) -> Any:
        if endpoint == "/pulls/2501":
            return {
                "number": 2501,
                "head": {"sha": final, "ref": branch, "repo": {"id": 1043311030}},
                "base": {
                    "ref": "retargeted" if fault == "wrong-base" else "main",
                    "repo": {"id": 1043311030},
                },
                "commits": 2,
            }
        assert endpoint == "/pulls/2501/commits?per_page=100&page=1"
        if fault == "unavailable":
            raise ValueError("synthetic API unavailable")
        prior = other if fault == "nonmember" else source
        if fault == "short":
            return [{"sha": final, "parents": []}]
        linked_parent = {"sha": prior}
        if fault == "invalid-parent":
            linked_parent["sha"] = "wrong"
        return [
            {"sha": prior, "parents": [], "id": 7},
            {
                "sha": (
                    {"missing-final": other, "duplicate-sha": prior}.get(fault, final)
                    if fault
                    else final
                ),
                "parents": [] if fault == "nonancestor" else [linked_parent],
                "id": 8,
            },
        ]

    if fault == "nonmember":
        assert not runtime_surface.caddy_producer_in_pr(read, 2501, source, final, branch)
        assert runtime_surface.caddy_producer_in_pr(read, 2501, other, final, branch)
    elif diagnostic is not None:
        with pytest.raises((ValueError, QualificationError), match="^" + diagnostic + "$"):
            runtime_surface.caddy_producer_in_pr(read, 2501, source, final, branch)
    else:
        assert runtime_surface.caddy_producer_in_pr(read, 2501, source, final, branch) is result


@pytest.mark.parametrize("fault", [None, "matching-retarget", "ambiguous", "invalid-merge"])
def test_caddy_push_selects_only_one_exact_merged_main_pr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    from typing import Any

    selected, other, final = "1" * 40, "2" * 40, "3" * 40
    event = tmp_path / "event.json"
    ref = "refs/heads/main"
    event.write_text(json.dumps({"ref": ref, "after": selected}))
    for name, value in {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REF": ref,
        "GITHUB_SHA": selected,
    }.items():
        monkeypatch.setenv(name, value)

    repo = {"id": 1043311030, "full_name": "Katsiarynakavaleuskaya/PulsePlate"}
    branches = {
        2484: "codex/cab07c-eslint-pages-features",
        2494: "codex/dependency-alertmanager-remediation",
        2495: "codex/npm-braces-build-prerequisite",
        2501: "codex/alertmanager-controller-transition",
    }

    def read(endpoint: str) -> Any:
        if endpoint.startswith("/pulls?"):
            return []
        number = int(endpoint.removeprefix("/pulls/"))
        participating = number == 2501 or (
            (fault == "matching-retarget" and number == 2484)
            or (fault == "ambiguous" and number == 2495)
        )
        return {
            "number": number,
            "state": "closed",
            "merged": True,
            "merge_commit_sha": (
                selected if participating else "bad" if fault == "invalid-merge" else other
            ),
            "base": {"ref": "retargeted" if number == 2484 else "main", "repo": repo},
            "head": {"ref": branches[number], "sha": final, "repo": repo},
        }

    if fault is None:
        result = runtime_surface.caddy_bound_pr(read, selected)
        assert result["number"] == 2501 and result["head"]["sha"] == final
    else:
        diagnostic = {
            "matching-retarget": "^Caddy original PR identity differs$",
            "ambiguous": "^Caddy observation requires one exact accepted PR or main merge$",
            "invalid-merge": "^Caddy main merge evidence is invalid$",
        }
        with pytest.raises(ValueError, match=diagnostic[fault]):
            runtime_surface.caddy_bound_pr(read, selected)


def _caddy_control_fixture(directory: Path, *, local_layer: bool = False) -> tuple[dict, dict]:
    from copy import deepcopy

    directory.mkdir()
    candidate = _caddy_source_report()
    images = {
        name: "sha256:" + digit * 64
        for name, digit in (("candidate", "a"), ("official", "b"), ("secret", "c"))
    }
    lower = {
        "VulnerabilityID": "CVE-test-low",
        "PkgID": "busybox@1",
        "PkgName": "busybox",
        "InstalledVersion": "1",
        "Severity": "LOW",
        "Status": "affected",
    }
    candidate["Results"][0]["Vulnerabilities"] = [lower]
    official = deepcopy(candidate)
    official["ArtifactName"] = images["official"]
    official["Metadata"]["ImageID"] = images["official"]
    official["Results"][0]["Target"] = images["official"] + " (alpine 3.23.5)"
    official["Results"][1]["Packages"][0] = {
        "Name": "github.com/go-jose/go-jose/v3",
        "Version": "v3.0.5",
        "ID": "github.com/go-jose/go-jose/v3@v3.0.5",
    }
    module = runtime_surface.CADDY_MODULE
    package = next(pkg for pkg in official["Results"][1]["Packages"] if pkg["Name"] == module)
    package.update(Version="v2.11.4", ID=module + "@v2.11.4")
    official["Results"][1]["Vulnerabilities"] = [
        {
            "VulnerabilityID": "CVE-2026-116587",
            "PkgName": "github.com/go-jose/go-jose/v3",
            "PkgID": "github.com/go-jose/go-jose/v3@v3.0.5",
            "InstalledVersion": "v3.0.5",
            "Severity": "HIGH",
            "Status": "affected",
            "PkgIdentifier": {"PURL": "pkg:golang/github.com/go-jose/go-jose/v3@v3.0.5"},
        }
    ]
    child = deepcopy(candidate)
    child["ArtifactName"] = images["secret"]
    child["Metadata"]["ImageID"] = images["secret"]
    child["Results"][0]["Target"] = images["secret"] + " (alpine 3.23.5)"
    masked = "GITHUB_PAT=" + "*" * 40
    child["Results"].append(
        {
            "Target": "/credentials.txt",
            "Class": "secret",
            "Secrets": [
                {
                    "RuleID": "github-pat",
                    "Category": "GitHub",
                    "Severity": "CRITICAL",
                    "Title": "GitHub Personal Access Token",
                    "StartLine": 1,
                    "EndLine": 1,
                    "Code": {
                        "Lines": [
                            {
                                "Number": 1,
                                "Content": masked,
                                "IsCause": True,
                                "Annotation": "",
                                "Truncated": False,
                                "Highlighted": masked,
                                "FirstCause": True,
                                "LastCause": True,
                            },
                            {
                                "Number": 2,
                                "Content": "",
                                "IsCause": False,
                                "Annotation": "",
                                "Truncated": False,
                                "FirstCause": False,
                                "LastCause": False,
                            },
                        ]
                    },
                    "Match": masked,
                    "Offset": 11,
                    "Layer": {
                        "Digest": "sha256:" + "e" * 64,
                        "DiffID": "sha256:" + "d" * 64,
                        "CreatedBy": "caddy run --config /etc/caddy/Caddyfile --adapter caddyfile",
                    },
                }
            ],
        }
    )
    for subject, report, repository in (
        ("candidate", candidate, "pulseplate-caddy"),
        ("secret", child, "pulseplate-caddy-control"),
    ):
        report["ArtifactID"] = (
            "sha256:"
            + hashlib.sha256(
                (images[subject] + ":index.docker.io/library/" + repository).encode()
            ).hexdigest()
        )
        for row in report["Results"]:
            for finding in row.get("Vulnerabilities", []):
                finding["Fingerprint"] = (
                    "sha256:"
                    + hashlib.sha256(
                        ":".join(
                            (
                                report["ArtifactID"],
                                row["Target"],
                                finding["PkgID"],
                                finding["VulnerabilityID"],
                            )
                        ).encode()
                    ).hexdigest()
                )
    controls = {
        "subjects": images,
        "scans": {},
        "parent_layers": ["sha256:" + "f" * 64],
        "child_layers": ["sha256:" + "f" * 64, "sha256:" + "d" * 64],
        "filesystem_delta": ["A /credentials.txt"],
        "child_was_started": False,
        "fixture_sha256": hashlib.sha256(
            ("GITHUB_PAT=" + "ghp_" + "012345678901234567890123456789abcdef" + "\n").encode()
        ).hexdigest(),
    }
    official_binary = b"static test binary"
    metadata = (
        "go version go1.26.12 linux/amd64\n"
        "/tmp/caddy-static: go1.26.10\n"
        "mod github.com/caddyserver/caddy/v2 v2.11.4\n"
        "dep github.com/go-jose/go-jose/v3 v3.0.5 h1:BLLJWbC4nMZOfuPVxoZIxeYsn6Nl2r1fITaJ78UQlVQ=\n"
    ).encode()
    (directory / "official-caddy.binary").write_bytes(official_binary)
    (directory / "official-go-version-m.txt").write_bytes(metadata)
    controls["official_static"] = {
        "image": images["official"],
        "binary_sha256": hashlib.sha256(official_binary).hexdigest(),
        "metadata_sha256": hashlib.sha256(metadata).hexdigest(),
    }
    if local_layer:
        controls.update(owner="synthetic", child_tag="pulseplate-caddy-control:synthetic")
        for report, tag, layers in (
            (candidate, "pulseplate-caddy:contract", controls["parent_layers"]),
            (child, controls["child_tag"], controls["child_layers"]),
        ):
            descriptors = [{"Size": 512, "DiffID": diff_id} for diff_id in layers]
            report["Metadata"].update(
                Reference=tag, RepoTags=[tag], DiffIDs=layers, Layers=descriptors
            )
            report["Metadata"]["ImageConfig"]["rootfs"] = {"type": "layers", "diff_ids": layers}
        del child["Results"][-1]["Secrets"][0]["Layer"]["Digest"]
    for subject, full in (("candidate", candidate), ("official", official), ("secret", child)):
        high = deepcopy(full)
        for row in high["Results"]:
            if "Vulnerabilities" in row:
                values = [
                    v for v in row["Vulnerabilities"] if v["Severity"] in ("HIGH", "CRITICAL")
                ]
                if values:
                    row["Vulnerabilities"] = values
                else:
                    row.pop("Vulnerabilities")
        for stage, report in (("full", full), ("HC", high)):
            name = subject + "-" + stage
            path = directory / (name + ".raw.json")
            path.write_text(json.dumps(report))
            controls["scans"][name] = {
                "exit": int(stage == "HC" and subject != "candidate"),
                "timeout": False,
                "file": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
    return candidate, controls


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "scanner-error",
        "timeout",
        "boolean-exit",
        "missing-scan",
        "missing-report",
        "report-alias",
        "image",
        "official-witness",
        "fingerprint",
        "unknown-field",
        "local",
        "same-subject",
        "local-registry",
        "local-tag",
        "local-reference",
        "local-chain",
        "local-rootfs",
        "local-layer-order",
        "local-layer-size",
        "local-descriptor-null",
        "local-descriptor-extra",
        "local-metadata-HC",
        "local-HC-size-float",
        "local-HC-size-bool",
        "local-hides-digest",
        "descriptor-digest-mismatch",
        "descriptor-digest-match",
        "legacy-registry",
        "local-digest-null",
        "local-created-by",
        "local-layer-extra",
        "local-masked-match",
        "secret-layer",
        "secret-extra-field",
        "secret-missing",
        "fixture",
        "parent-layer",
        "child-ran",
        "filesystem-delta",
        "HC-disagrees",
    ],
)
def test_caddy_native_controls_require_decoded_findings_and_complete_subject_relation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    directory = tmp_path / "controls"
    candidate, controls = _caddy_control_fixture(
        directory, local_layer=(fault == "local" or bool(fault and fault.startswith("local-")))
    )
    if fault in ("scanner-error", "timeout", "boolean-exit"):
        target = controls["scans"]["secret-HC"]
        if fault == "timeout":
            target["timeout"] = True
        else:
            target["exit"] = 2 if fault == "scanner-error" else True
    elif fault == "missing-scan":
        controls["scans"].pop("official-HC")
    elif fault == "missing-report":
        (directory / "secret-HC.raw.json").unlink()
    elif fault == "report-alias":
        controls["scans"]["secret-HC"]["file"] = "./secret-HC.raw.json"
    elif fault == "fixture":
        controls["fixture_sha256"] = "0" * 64
    elif fault == "parent-layer":
        controls["parent_layers"] = []
    elif fault == "child-ran":
        controls["child_was_started"] = True
    elif fault == "filesystem-delta":
        controls["filesystem_delta"].append("C /etc/hosts")
    elif fault == "same-subject":
        controls["subjects"]["official"] = controls["subjects"]["secret"]
    elif fault not in (None, "local"):
        names = (
            ["official-full", "official-HC"]
            if fault == "official-witness"
            else ["secret-full", "secret-HC"]
        )
        for name in names:
            path = directory / (name + ".raw.json")
            report = json.loads(path.read_text())
            if fault == "image":
                report["Metadata"]["ImageID"] = "sha256:" + "9" * 64
            elif fault == "official-witness":
                report["Results"][1]["Vulnerabilities"][0]["VulnerabilityID"] = "CVE-other"
            elif fault == "fingerprint" and name.endswith("full"):
                report["Results"][0]["Vulnerabilities"][0]["Fingerprint"] = "sha256:" + "0" * 64
            elif fault == "unknown-field":
                report["Results"][0]["unexplained"] = "must not be dropped"
            elif fault == "secret-layer":
                report["Results"][-1]["Secrets"][0]["Layer"]["DiffID"] = "sha256:" + "9" * 64
            elif fault == "local-registry":
                report["Metadata"]["RepoDigests"] = [
                    "registry.invalid/caddy@" + "sha256:" + "8" * 64
                ]
            elif fault == "local-tag":
                report["Metadata"]["RepoTags"] = ["foreign:tag"]
            elif fault == "local-reference":
                report["Metadata"].pop("Reference")
            elif fault == "local-chain":
                report["Metadata"]["DiffIDs"][0] = "sha256:" + "8" * 64
            elif fault == "local-rootfs":
                report["Metadata"]["ImageConfig"]["rootfs"]["diff_ids"].reverse()
            elif fault == "local-layer-order":
                report["Metadata"]["Layers"].reverse()
            elif fault == "local-layer-size":
                report["Metadata"]["Layers"][-1]["Size"] = True
            elif fault == "local-descriptor-null":
                report["Metadata"]["Layers"][-1]["Digest"] = None
            elif fault == "local-descriptor-extra":
                report["Metadata"]["Layers"][-1]["unknown"] = True
            elif fault == "local-HC-size-float" and name.endswith("HC"):
                report["Metadata"]["Layers"][-1]["Size"] = 512.0
            elif fault == "local-HC-size-bool":
                report["Metadata"]["Layers"][-1]["Size"] = True if name.endswith("HC") else 1
            elif fault == "local-metadata-HC" and name.endswith("HC"):
                report["Metadata"]["Layers"][-1]["Size"] += 1
            elif fault == "local-hides-digest":
                report["Metadata"]["Layers"][-1]["Digest"] = "sha256:" + "8" * 64
            elif fault in ("descriptor-digest-match", "descriptor-digest-mismatch"):
                final_layer = report["Results"][-1]["Secrets"][0]["Layer"]
                digest = (
                    final_layer["Digest"]
                    if fault == "descriptor-digest-match"
                    else "sha256:" + "8" * 64
                )
                report["Metadata"]["Layers"] = [
                    {"Size": 512, "DiffID": controls["parent_layers"][0]},
                    {"Size": 512, "DiffID": final_layer["DiffID"], "Digest": digest},
                ]
            elif fault == "legacy-registry":
                report["Metadata"]["RepoDigests"] = [
                    "registry.invalid/caddy@" + "sha256:" + "7" * 64
                ]
            elif fault == "local-digest-null":
                report["Results"][-1]["Secrets"][0]["Layer"]["Digest"] = None
            elif fault == "local-created-by":
                report["Results"][-1]["Secrets"][0]["Layer"]["CreatedBy"] = "other"
            elif fault == "local-layer-extra":
                report["Results"][-1]["Secrets"][0]["Layer"]["unknown"] = True
            elif fault == "local-masked-match":
                report["Results"][-1]["Secrets"][0]["Match"] = "wrong"
            elif fault == "secret-extra-field":
                report["Results"][-1]["Secrets"][0]["unknown"] = "must not be dropped"
            elif fault == "secret-missing":
                report["Results"].pop()
            elif fault == "HC-disagrees" and name.endswith("HC"):
                report["Results"][0]["Packages"][0]["Version"] = "2"
            path.write_text(json.dumps(report))
            controls["scans"][name]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(
        runtime_surface,
        "_run_docker",
        lambda args: subprocess.CompletedProcess(args, 0, args[-1] + "\n", ""),
    )
    original = {path.name: path.read_bytes() for path in directory.iterdir()}
    if fault in (None, "local", "descriptor-digest-match", "legacy-registry"):
        result = runtime_surface.validate_caddy_control_reports(
            candidate, controls, directory, candidate_binary_sha256="c" * 64
        )
        assert result["native_controls"] == "observed_exact_current_epoch"
        assert result["v3_scanner_comparability"] == "UNKNOWN"
        assert len(result["reports"]) == 6
    else:
        with pytest.raises(ValueError):
            runtime_surface.validate_caddy_control_reports(
                candidate, controls, directory, candidate_binary_sha256="c" * 64
            )
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == original


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "official-observed",
        "wrong-owner",
        "binary-tampered",
        "metadata-symlink",
        "reader-version",
        "module-version",
        "replacement",
        "wrong-package",
        "candidate-observed",
        "candidate-version",
    ],
)
def test_caddy_static_subjects_bind_original_metadata_and_both_native_inventories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    directory = tmp_path / "controls"
    candidate, controls = _caddy_control_fixture(directory)
    static = controls["official_static"]
    metadata = directory / "official-go-version-m.txt"
    if fault == "wrong-owner":
        static["image"] = controls["subjects"]["candidate"]
    elif fault == "binary-tampered":
        (directory / "official-caddy.binary").write_bytes(b"changed")
    elif fault == "metadata-symlink":
        backup = metadata.rename(directory / "fixture.txt")
        metadata.symlink_to(backup)
    elif fault in ("reader-version", "module-version", "replacement"):
        text = metadata.read_text()
        if fault == "reader-version":
            text = text.replace("go1.26.12", "go1.26.11", 1)
        elif fault == "module-version":
            text = text.replace("v2.11.4", "v2.11.9")
        else:
            text = text.replace("dep github.com/go-jose", "=> other v0.0.0\ndep github.com/go-jose")
        metadata.write_text(text)
        static["metadata_sha256"] = hashlib.sha256(metadata.read_bytes()).hexdigest()
    elif fault in ("official-observed", "wrong-package", "candidate-observed", "candidate-version"):
        subject = "candidate" if fault.startswith("candidate-") else "official"
        scan = controls["scans"][subject + "-full"]
        path = directory / scan["file"]
        report = json.loads(path.read_bytes())
        row = report["Results"][1]
        pkg = next(p for p in row["Packages"] if p["Name"] == runtime_surface.CADDY_MODULE)
        if fault == "candidate-version":
            pkg["Version"] = "v2.11.4"
            hc = controls["scans"]["candidate-HC"]
            hc_path = directory / hc["file"]
            high = json.loads(hc_path.read_bytes())
            next(p for p in high["Results"][1]["Packages"] if p["Name"] == pkg["Name"]).update(pkg)
            hc_path.write_text(json.dumps(high))
            hc["sha256"] = hashlib.sha256(hc_path.read_bytes()).hexdigest()
        else:
            row.setdefault("Vulnerabilities", []).append(
                {
                    "VulnerabilityID": runtime_surface.CADDY_UPGRADE_CVE,
                    "PkgID": pkg["ID"],
                    "PkgName": "other" if fault == "wrong-package" else pkg["Name"],
                    "InstalledVersion": pkg["Version"],
                    "Severity": "LOW",
                    "Status": "affected",
                }
            )
        path.write_text(json.dumps(report))
        scan["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        if subject == "candidate":
            candidate = report
    monkeypatch.setattr(
        runtime_surface,
        "_run_docker",
        lambda args: subprocess.CompletedProcess(args, 0, args[-1] + "\n", ""),
    )
    if fault in (None, "official-observed"):
        result = runtime_surface.validate_caddy_control_reports(
            candidate, controls, directory, candidate_binary_sha256="c" * 64
        )
        assert result["subjects"]["candidate"]["scanner_visibility"] == "not_reported"
        observed = result["subjects"]["official"]
        assert observed["scanner_visibility"] == ("observed" if fault else "not_reported")
        assert observed["reported_severities"] == (["LOW"] if fault else [])
    else:
        with pytest.raises(ValueError):
            runtime_surface.validate_caddy_control_reports(
                candidate, controls, directory, candidate_binary_sha256="c" * 64
            )


def test_caddy_synthetic_environment_accepts_exactly_all_720_orders() -> None:
    from itertools import permutations

    expected = [
        "HOME=/run/pulseplate-caddy-tmp",
        "TMPDIR=/run/pulseplate-caddy-tmp",
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "CADDY_VERSION=v2.11.9",
        "XDG_CONFIG_HOME=/config",
        "XDG_DATA_HOME=/data",
    ]
    assert len({entry.split("=", 1)[0] for entry in expected}) == 6
    count = 0
    for order in permutations(expected):
        actual = list(order)
        assert runtime_surface._is_caddy_synthetic_environment(actual)
        assert actual == list(order)
        count += 1
    assert count == 720
    invalid: list[object] = [None, tuple(expected), {}, "invalid", 1, True]
    for position in range(6):
        invalid.extend(
            [expected[:position] + expected[position + 1 :], expected + [expected[position]]]
        )
        for replacement in (
            False,
            1,
            None,
            [],
            {},
            "invalid",
            "HOME=/changed",
            expected[(position + 1) % 6],
        ):
            invalid.append([*expected[:position], replacement, *expected[position + 1 :]])
        for suffix in (" ", "\nprivate", "\rprivate", "\0private", "\u2028private"):
            invalid.append(
                [*expected[:position], expected[position] + suffix, *expected[position + 1 :]]
            )
    invalid.extend(
        expected + [key + "=synthetic"]
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "UNKNOWN")
    )
    for value in invalid:
        assert runtime_surface._is_caddy_synthetic_environment(value) is False


def _upgrade_native_fixture(case: str = "upgrade", *, response: bytes | None = None) -> bytes:
    """Independent native-shape fixture; not evidence of a real Caddy process."""
    duplex = case == "upgrade"
    client_frame = bytes.fromhex("818d13579bdf4307a9eb2a63b6bc7f3efeb167")
    server_frame = bytes.fromhex("810d5050323439342d736572766572")
    request = b"GET /ws HTTP/1.1\r\nHost: localhost\r\n"
    if duplex:
        request += b"Connection: Upgrade\r\nUpgrade: websocket\r\n"
    request += b"\r\n" + (client_frame if duplex else b"")
    if response is None:
        if duplex:
            response = (
                b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\n"
                b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n"
                b"X-End-To-End: first\r\nx-end-to-end: second\r\n"
            )
            response += b"\r\n" + server_frame
        elif case == "ordinary-200":
            response = (
                b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n"
                b"X-End-To-End: first\r\nx-end-to-end: second\r\n\r\nordinary-body\r\n"
            )
        else:
            response = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"
    if duplex:
        upstream = (
            b"HTTP/1.1 101 Switching Protocols\r\nConnection: upgrade\r\nUpgrade: websocket\r\n"
            b"X-End-To-End: first\r\nx-end-to-end: second\r\n"
            b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n"
        ) + server_frame
    else:
        upstream = (
            b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n"
            b"Connection: keep-alive\r\nKeep-Alive: timeout=5\r\n"
            b"X-End-To-End: first\r\nx-end-to-end: second\r\n\r\nordinary-body\r\n"
        )
    files = {
        "server-received": request,
        "client-received": response,
        "server-stderr": b"",
        "client-stderr": b"",
        "stop-server.stderr": b"",
        "stop-client.stderr": b"",
        "kill-server.stderr": b"",
        "kill-client.stderr": b"",
        "wait-server.stderr": b"Killed\n",
        "wait-client.stderr": b"Killed\n",
        "server-sent": upstream,
    }
    rows = [
        "TERMINAL role=server stop=0 kill=0 wait=137",
        "TERMINAL role=client stop=0 kill=0 wait=137",
    ]
    rows += [f"FILE name={name} bytes={len(raw)} hex={raw.hex()}" for name, raw in files.items()]
    return ("\n".join(rows) + "\nRESULT primary=0 capture=0\n").encode()


@pytest.mark.parametrize("case", ["upgrade", "ordinary-200"])
def test_caddy_upgrade_native_channels_keep_http_and_duplex_contract(case: str) -> None:
    result = runtime_surface._validate_caddy_upgrade_exchange(case, _upgrade_native_fixture(case))
    assert result["case"] == case
    assert result["duplex"] is (case == "upgrade")


@pytest.mark.parametrize("case", ["ordinary-200", "upgrade"])
@pytest.mark.parametrize("defect", ["missing", "empty", "truncated", "substituted", "forwarded"])
def test_caddy_observer_requires_emitted_input_and_normalized_output(
    case: str, defect: str
) -> None:
    rows = _upgrade_native_fixture(case).decode().splitlines()
    index = next(i for i, row in enumerate(rows) if row.startswith("FILE name=server-sent "))
    emitted = bytes.fromhex(rows[index].split(" hex=")[1])
    if defect == "forwarded":
        # Replacing the observed client response with the unchanged input must reject both cases.
        index = next(
            i for i, row in enumerate(rows) if row.startswith("FILE name=client-received ")
        )
        rows[index] = f"FILE name=client-received bytes={len(emitted)} hex={emitted.hex()}"
        error = "canonical upgrade Connection" if case == "upgrade" else "ordinary response"
    elif defect == "missing":
        del rows[index]
        error = "incomplete native terminal result"
    else:
        changed = {"empty": b"", "truncated": emitted[:-1], "substituted": emitted.swapcase()}[
            defect
        ]
        rows[index] = f"FILE name=server-sent bytes={len(changed)} hex={changed.hex()}"
        error = "captured upstream response"
    with pytest.raises(ValueError, match=error):
        runtime_surface._validate_caddy_upgrade_exchange(case, ("\n".join(rows) + "\n").encode())


@pytest.mark.parametrize(
    "defect",
    [
        "status",
        "missing-upgrade",
        "extra-connection",
        "lost-duplicate",
        "wrong-frame",
        "unmasked-client",
        "timeout",
        "native-failure",
        "missing-role",
        "duplicate-role",
        "missing-channel",
        "truncated-channel",
        "socket-diagnostic",
        "cleanup",
        "extra-output",
    ],
)
def test_caddy_upgrade_rejects_protocol_capture_and_cleanup_failures(defect: str) -> None:
    raw = _upgrade_native_fixture()
    rows = raw.decode().splitlines()
    if defect in {
        "status",
        "missing-upgrade",
        "extra-connection",
        "lost-duplicate",
        "wrong-frame",
        "unmasked-client",
    }:
        index = next(
            i
            for i, row in enumerate(rows)
            if row.startswith(
                "FILE name="
                + ("server-received" if defect == "unmasked-client" else "client-received")
            )
        )
        prefix, wire_hex = rows[index].split(" hex=")
        wire = bytes.fromhex(wire_hex)
        if defect == "status":
            wire = wire.replace(b"101 Switching Protocols", b"200 OK")
        elif defect == "missing-upgrade":
            wire = wire.replace(b"Upgrade: websocket\r\n", b"")
        elif defect == "extra-connection":
            wire = wire.replace(
                b"Connection: Upgrade\r\n", b"Connection: Upgrade\r\nConnection: other\r\n"
            )
        elif defect == "lost-duplicate":
            wire = wire.replace(b"x-end-to-end: second\r\n", b"")
        elif defect == "unmasked-client":
            wire = wire[: wire.index(b"\r\n\r\n") + 4] + bytes.fromhex(
                "810d5050323439342d636c69656e74"
            )
        else:
            wire = wire[:-1] + b"x"
        rows[index] = prefix.split(" bytes=")[0] + f" bytes={len(wire)} hex={wire.hex()}"
    elif defect == "timeout":
        rows[-1] = "RESULT primary=143 capture=0"
    elif defect == "native-failure":
        rows[-1] = "RESULT primary=1 capture=0"
    elif defect == "missing-role":
        rows.pop(0)
    elif defect == "duplicate-role":
        rows[1] = rows[0]
    elif defect == "missing-channel":
        rows.pop(4)
    elif defect == "truncated-channel":
        rows[2] = rows[2].replace("bytes=", "bytes=9")
    elif defect == "socket-diagnostic":
        rows[4] = "FILE name=server-stderr bytes=1 hex=78"
    elif defect == "cleanup":
        rows[0] = "TERMINAL role=server stop=0 kill=1 wait=0"
    else:
        rows.insert(-1, "UNRECOGNIZED")
    with pytest.raises(ValueError):
        runtime_surface._validate_caddy_upgrade_exchange(
            "upgrade", ("\n".join(rows) + "\n").encode()
        )


def test_caddy_normal_entry_configuration_keeps_static_d_separate() -> None:
    static = json.loads(runtime_surface.CADDY_D_CONFIG)
    upgraded = json.loads(runtime_surface.CADDY_UPGRADE_CONFIG)
    assert upgraded["admin"] == static["admin"]
    server = upgraded["apps"]["http"]["servers"]["ci"]
    assert server["listen"] == ["127.0.0.1:18080"]
    assert server["routes"][1:] == static["apps"]["http"]["servers"]["ci"]["routes"]
    assert server["routes"][0]["match"] == [{"path": ["/ws"]}]
    handler = server["routes"][0]["handle"][0]
    assert handler["handler"] == "reverse_proxy"
    assert handler["upstreams"] == [{"dial": "127.0.0.1:18081"}]
    cases = runtime_surface._caddy_upgrade_cases()
    assert set(cases) == {"upgrade", "ordinary-200"}
    assert runtime_surface._caddy_websocket_frame(b"PP2494-client", masked=True) == bytes.fromhex(
        "818d13579bdf4307a9eb2a63b6bc7f3efeb167"
    )
    assert runtime_surface._caddy_websocket_frame(b"PP2494-server", masked=False) == bytes.fromhex(
        "810d5050323439342d736572766572"
    )


@pytest.mark.parametrize(
    "fault",
    [None, "native", "stderr", "capture", "cleanup", "native-and-capture", "native-and-cleanup"],
)
def test_caddy_upgrade_execution_reuses_native_owner_and_retains_failure_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    from scripts.ci import prometheus_source_image as source

    seen: list[str] = []
    monkeypatch.setattr(runtime_surface, "DOCKER_BINARY", "/usr/bin/docker")
    monkeypatch.setattr(runtime_surface, "_CADDY_REMAINING", lambda cap: min(cap, 120.0))

    class Native:
        def __init__(self, evidence: Path, deadline: float, cleanup: int) -> None:
            self.evidence = evidence
            self.records: list[dict[str, object]] = []
            assert cleanup == 0

        def run(
            self,
            argv: list[str],
            name: str,
            env: dict[str, str],
            *,
            cwd: Path,
            maximum_seconds: int,
            output_bound: int,
        ) -> bytes:
            seen.append(name)
            assert argv[:2] == ["/usr/bin/docker", "--config"]
            assert argv[3:8] == ["exec", "owned-caddy", "/bin/busybox", "sh", "-c"]
            assert maximum_seconds == 35 and output_bound == 65536
            assert set(env) == {"PATH", "HOME", "DOCKER_CONFIG", "LANG"}
            assert cwd == tmp_path
            assert Path(env["DOCKER_CONFIG"]).is_dir()
            self.records.append({"name": name, "exit": 1 if fault == "native" else 0})
            (self.evidence / (name + ".stderr")).write_bytes(
                b"diagnostic" if fault == "stderr" else b""
            )
            if fault in ("capture", "native-and-capture"):
                (self.evidence / "native-records.json").write_text("existing retained evidence")
            if fault in ("cleanup", "native-and-cleanup"):
                (Path(env["DOCKER_CONFIG"]) / "unexpected").write_text("retain")
            if fault in ("native", "native-and-capture", "native-and-cleanup"):
                raise RuntimeError("native failure retained")
            return _upgrade_native_fixture(name)

    monkeypatch.setattr(source, "Native", Native)
    if fault is None:
        result = runtime_surface._observe_caddy_upgrade_exchanges("owned-caddy", tmp_path)
        assert len(result) == 2 and len(seen) == 2
    else:
        with pytest.raises((RuntimeError, ValueError, OSError)) as failure:
            runtime_surface._observe_caddy_upgrade_exchanges("owned-caddy", tmp_path)
        assert seen == (
            ["upgrade"]
            if fault in ("native", "stderr", "native-and-capture", "native-and-cleanup")
            else list(runtime_surface._caddy_upgrade_cases())
        )
        if fault.startswith("native-and-"):
            assert str(failure.value) == "native failure retained"
            assert len(failure.value.__notes__) == 1
    record = (tmp_path / "upgrade-native/native-records.json").read_text()
    if fault in ("capture", "native-and-capture"):
        assert record == "existing retained evidence"
    else:
        assert len(json.loads(record)) == len(seen)
    assert (tmp_path / "upgrade-native/docker-config").exists() is (
        fault in ("cleanup", "native-and-cleanup")
    )


@pytest.mark.parametrize("stop,kill", [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_caddy_nonupgrade_natural_exit_retains_actual_signal_race(stop: int, kill: int) -> None:
    raw = (
        _upgrade_native_fixture("ordinary-200")
        .replace(
            b"TERMINAL role=client stop=0 kill=0 wait=137",
            f"TERMINAL role=client stop={stop} kill={kill} wait=0".encode(),
        )
        .replace(
            b"FILE name=wait-client.stderr bytes=7 hex=4b696c6c65640a",
            b"FILE name=wait-client.stderr bytes=0 hex=",
        )
    )
    assert runtime_surface._validate_caddy_upgrade_exchange("ordinary-200", raw)["roles"][
        "client"
    ] == (stop, kill, 0)


@pytest.mark.parametrize(
    "response",
    [
        b"HTTP/1.1 200 OK\r\nContent-Length: 14\r\nX-End-To-End: first\r\nX-End-To-End: second\r\n\r\nordinary-body\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\nX-End-To-End: first\r\nX-End-To-End: second\r\n\r\n",
        b'HTTP/1.1 200 OK\r\nContent-Length: 15\r\nAlt-Svc: h3=":443"\r\nX-End-To-End: first\r\nX-End-To-End: second\r\n\r\nordinary-body\r\n',
    ],
)
def test_caddy_ordinary_response_requires_complete_body_length_and_no_alt_svc(
    response: bytes,
) -> None:
    with pytest.raises(ValueError):
        runtime_surface._validate_caddy_upgrade_exchange(
            "ordinary-200",
            _upgrade_native_fixture("ordinary-200", response=response),
        )


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "missing-stdlib",
        "extra-member",
        "original-goroot",
        "goroot-alias",
        "stdlib-location",
        "changed-postbuild",
        "input-drift",
        "command-root",
        "shared-cache",
        "red-setup",
        "missing-custom",
        "substituted-custom",
        "duplicate-terminal",
        "terminal-before-run",
        "skip",
        "malformed-parity",
        "v3-aggregate",
        "stdlib-aggregate",
        "union-aggregate",
    ],
)
def test_caddy_stdlib_proof_and_private_import_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    directory = tmp_path / "source"
    binary, digest, recipe = _caddy_source_fixture(directory, monkeypatch)
    if fault in {"v3-aggregate", "stdlib-aggregate", "union-aggregate"}:
        names, constant = {
            "v3-aggregate": (runtime_surface.CADDY_V3_BUILD_MEMBERS, "CADDY_V3_TOTAL_BYTES"),
            "stdlib-aggregate": (runtime_surface.CADDY_STDLIB_MEMBERS, "CADDY_STDLIB_TOTAL_BYTES"),
            "union-aggregate": (runtime_surface.CADDY_BUILD_MEMBERS, "CADDY_SOURCE_TOTAL_BYTES"),
        }[fault]
        monkeypatch.setattr(
            runtime_surface, constant, sum((directory / name).stat().st_size for name in names) - 1
        )
    elif fault == "missing-stdlib":
        (directory / "stdlib-post-build-tree.sha256").unlink()
    elif fault == "extra-member":
        (directory / "stdlib-unknown.txt").write_text("not admitted")
    elif fault in {"original-goroot", "goroot-alias", "stdlib-location"}:
        path = directory / "import-graph.txt"
        original = runtime_surface.CADDY_STDLIB_ROOT + "/src/fmt"
        changed = {
            "original-goroot": "/usr/local/go/src/fmt",
            "goroot-alias": runtime_surface.CADDY_STDLIB_ROOT + "/src/./fmt",
            "stdlib-location": runtime_surface.CADDY_STDLIB_ROOT + "/src/other",
        }[fault]
        path.write_text(path.read_text().replace(original, changed))
    elif fault == "changed-postbuild":
        path = directory / "stdlib-post-build-tree.sha256"
        path.write_bytes(path.read_bytes().replace(b"a", b"b", 1))
    elif fault == "input-drift":
        path = directory / "stdlib-inputs.sha256"
        path.write_bytes(path.read_bytes().replace(b"2dc6", b"3dc6", 1))
    elif fault in {"command-root", "shared-cache"}:
        path = directory / "stdlib-test-commands.txt"
        old, new = (
            (runtime_surface.CADDY_STDLIB_ROOT, "/usr/local/go")
            if fault == "command-root"
            else ("/opt/caddy-stdlib-patched-cache", "/opt/caddy-stdlib-baseline-cache")
        )
        command_text = path.read_text()
        assert old in command_text
        path.write_text(command_text.replace(old, new))
    elif fault == "red-setup":
        path = directory / "stdlib-baseline-red.jsonl"
        path.write_bytes(
            path.read_bytes().replace(
                b"PP_BASELINE_SETUP_BODY_CLOSE_OK", b"PP_BASELINE_SETUP_OR_BODY_CLOSE_FAILURE"
            )
        )
    elif fault in {
        "missing-custom",
        "substituted-custom",
        "duplicate-terminal",
        "terminal-before-run",
        "skip",
        "malformed-parity",
    }:
        path = directory / "stdlib-patched-tests.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        selected = "TestPPHTTPPersistenceOptions/duplicate_nominees"
        if fault == "missing-custom":
            rows = [row for row in rows if row.get("Test") != selected]
        elif fault == "substituted-custom":
            for row in rows:
                if row.get("Test") == selected:
                    row["Test"] = "TestPPHTTPPersistenceOptions/unreviewed_substitute"
        elif fault == "duplicate-terminal":
            rows.append(
                next(
                    dict(row)
                    for row in rows
                    if row.get("Test") == selected and row["Action"] == "pass"
                )
            )
        elif fault == "terminal-before-run":
            run = next(
                i
                for i, row in enumerate(rows)
                if row.get("Test") == selected and row["Action"] == "run"
            )
            end = next(
                i
                for i, row in enumerate(rows)
                if row.get("Test") == selected and row["Action"] == "pass"
            )
            rows[run], rows[end] = rows[end], rows[run]
        elif fault == "skip":
            next(row for row in rows if row.get("Test") == selected and row["Action"] == "pass")[
                "Action"
            ] = "skip"
        else:
            row = next(row for row in rows if "PP_ACCEPTED_PARITY" in row.get("Output", ""))
            row["Output"] = row["Output"].replace("error=<nil>", "error=changed")
        path.write_bytes(b"".join(json.dumps(row).encode() + b"\n" for row in rows))
    if fault is not None:
        with pytest.raises(ValueError):
            runtime_surface.validate_caddy_source_evidence(
                directory, binary_metadata=binary, binary_sha256=digest, recipe=recipe
            )
    else:
        result = runtime_surface.validate_caddy_source_evidence(
            directory, binary_metadata=binary, binary_sha256=digest, recipe=recipe
        )
        assert result["stdlib_source"]["patched_goroot"] == runtime_surface.CADDY_STDLIB_ROOT
        assert len(result["stdlib_source"]["patched_tests"]["runs"]) >= 61
        assert result["v3_scanner_comparability"] == "UNKNOWN"


def test_caddy_stdlib_exact_identity_inventory() -> None:
    patched = runtime_surface._caddy_stdlib_custom_identities(
        set(runtime_surface.CADDY_STDLIB_CUSTOM_TOPS)
    )
    baseline = runtime_surface._caddy_stdlib_custom_identities(
        runtime_surface.CADDY_STDLIB_BASELINE_CUSTOM
    )
    assert len(patched) == 61
    assert len(baseline) == 26
    assert "TestPPHTTPPersistenceBoundaryControls/eof_close_without_close_token" in baseline
    assert "TestPPHTTPMalformedAcceptedParity/legacy_space_field_name" in baseline
    assert len(runtime_surface.CADDY_V3_BUILD_MEMBERS) == 16
    assert len(runtime_surface.CADDY_STDLIB_MEMBERS) == 12
    assert len(runtime_surface.CADDY_BUILD_MEMBERS) == 28


@pytest.fixture
def caddy062_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Small synthetic metadata only; real retained source hashes are native evidence."""
    output = tmp_path / "metadata"
    output.mkdir()
    for phase in ("baseline", "incumbent", "final"):
        modules = [
            {"Path": "pulseplate.local/caddy-build", "Main": True},
            {
                "Path": "github.com/caddyserver/caddy/v2",
                "Version": "v2.11.4" if phase == "baseline" else "v2.11.9",
                "Sum": "h1:synthetic",
            },
            {"Path": "golang.org/x/net", "Version": "v0.62.0" if phase == "final" else "v0.60.0"},
            {
                "Path": "example.test/added" if phase == "final" else "example.test/removed",
                "Version": "v1.0.0",
            },
        ]
        packages = [
            {
                "ImportPath": "github.com/caddyserver/caddy/v2/cmd/caddy",
                "Name": "main",
                "Imports": ["golang.org/x/net/html"],
            },
            {"ImportPath": "golang.org/x/net/html", "Name": "html", "Imports": []},
        ]
        files = {
            "go.mod": (phase + " mod\n").encode(),
            "go.sum": (phase + " sums\n").encode(),
            "modules.json": ("\n".join(json.dumps(row) for row in modules) + "\n").encode(),
            "packages.json": ("\n".join(json.dumps(row) for row in packages) + "\n").encode(),
            "module-graph.txt": b"pulseplate.local/caddy-build golang.org/x/net@v0.60.0\n",
            "verify.txt": b"all modules verified\n",
        }
        for suffix, raw in files.items():
            (output / (phase + "-" + suffix)).write_bytes(raw)
            if phase != "baseline":
                (output / (phase + "-offline-" + suffix)).write_bytes(raw)
    monkeypatch.setattr(
        runtime_surface,
        "CADDY_XNET062_INCUMBENT_FILES",
        {
            name: hashlib.sha256((output / name).read_bytes()).hexdigest()
            for name in runtime_surface.CADDY_XNET062_INCUMBENT_FILES
        },
    )
    return output


def test_caddy062_metadata_separates_historical_root_and_new_module_intent(
    caddy062_metadata: Path,
) -> None:
    result = runtime_surface.validate_caddy_xnet062_metadata(caddy062_metadata)
    assert result["epoch"] == "caddy2.11.9-xnet062-metadata"
    assert result["build_profile_admission"].startswith("HOLD")
    delta = {row["path"]: row for row in result["complete_delta"]}
    assert set(delta) == {"golang.org/x/net", "example.test/added", "example.test/removed"}
    assert delta["golang.org/x/net"]["class"] == "I_R"
    assert delta["golang.org/x/net"]["before"]["Version"] == "v0.60.0"
    assert delta["golang.org/x/net"]["after"]["Version"] == "v0.62.0"
    assert delta["example.test/added"]["before"] is None
    assert delta["example.test/removed"]["after"] is None
    assert [row["path"] for row in result["historical_caddy_delta"]] == [
        "github.com/caddyserver/caddy/v2"
    ]


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        (None, None),
        ("previous-version", "terminal compress selection or closure"),
        ("extra-module-change", "terminal compress selection or closure"),
        ("offline-drift", "online/offline metadata differs"),
        ("post-get-drift", "terminal compress lock transition differs"),
    ],
)
def test_caddy_terminal_compress_binds_single_module_and_offline_replay(
    caddy062_metadata: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str | None,
    diagnostic: str | None,
) -> None:
    base = caddy062_metadata
    module = "github.com/klauspost/compress"
    before = {"Path": module, "Version": "v1.20.1", "Sum": "h1:synthetic-original"}
    after = {
        **before,
        "Version": "v1.20.1" if fault == "previous-version" else "v1.20.2",
        "Sum": "h1:synthetic-corrected",
    }
    for phase in ("final", "final-offline"):
        selected = base / f"{phase}-modules.json"
        selected.write_text(selected.read_text() + json.dumps(before) + "\n")
    for suffix in (
        "go.mod",
        "go.sum",
        "module-graph.txt",
        "modules.json",
        "packages.json",
        "verify.txt",
    ):
        data = (base / f"final-{suffix}").read_bytes()
        if suffix == "modules.json":
            data = data.replace(json.dumps(before).encode(), json.dumps(after).encode())
            if fault == "extra-module-change":
                data = data.replace(b"v0.62.0", b"v0.62.1")
        if suffix in ("go.mod", "go.sum"):
            data += b"terminal selected lock\n"
            postget = data + b"unexpected drift\n" if fault == "post-get-drift" else data
            (base / f"terminal-postget-{suffix}").write_bytes(postget)
        (base / f"terminal-{suffix}").write_bytes(data)
        offline = data + b"unexpected drift\n" if fault == "offline-drift" else data
        (base / f"terminal-offline-{suffix}").write_bytes(offline)
    monkeypatch.setattr(
        runtime_surface,
        "CADDY_COMPRESS_LOCKS",
        {
            name: hashlib.sha256((base / name).read_bytes()).hexdigest()
            for name in runtime_surface.CADDY_COMPRESS_LOCKS
        },
    )
    if diagnostic is not None:
        with pytest.raises(ValueError, match=diagnostic):
            runtime_surface.validate_caddy_xnet062_metadata(base, compress=True)
    else:
        result = runtime_surface.validate_caddy_xnet062_metadata(base, compress=True)
        assert result["epoch"] == runtime_surface.CADDY_COMPRESS_METADATA_EPOCH
        assert result["terminal_delta"] == [
            {"path": module, "before": before, "after": after, "class": "I_R"}
        ]


@pytest.mark.parametrize("fault", ["incumbent", "missing", "symlink", "offline", "empty"])
def test_caddy062_metadata_rejects_unbound_or_incomplete_bytes(
    caddy062_metadata: Path, fault: str
) -> None:
    target = caddy062_metadata / "final-go.sum"
    if fault == "incumbent":
        (caddy062_metadata / "incumbent-go.sum").write_bytes(b"different incumbent")
    elif fault == "missing":
        target.unlink()
    elif fault == "symlink":
        target.unlink()
        target.symlink_to(caddy062_metadata / "final-offline-go.sum")
    elif fault == "empty":
        target.write_bytes(b"")
    else:
        (caddy062_metadata / "final-offline-go.sum").write_bytes(b"different offline")
    with pytest.raises((ValueError, OSError)):
        runtime_surface.validate_caddy_xnet062_metadata(caddy062_metadata)


@pytest.mark.parametrize(
    "fault",
    [
        "wrong-net",
        "wrong-root",
        "replacement",
        "duplicate",
        "package-error",
        "missing-import",
        "malformed-graph",
        "missing-command",
    ],
)
def test_caddy062_metadata_rejects_semantically_invalid_final_observations(
    caddy062_metadata: Path, fault: str
) -> None:
    suffix = "modules.json"
    if fault in ("package-error", "missing-import", "missing-command"):
        suffix = "packages.json"
    if fault == "malformed-graph":
        suffix = "module-graph.txt"
        data = b"malformed-edge\n"
    else:
        rows = [
            json.loads(line)
            for line in (caddy062_metadata / ("final-" + suffix)).read_text().splitlines()
        ]
        if fault == "wrong-net":
            rows[2]["Version"] = "v0.60.0"
        elif fault == "wrong-root":
            rows[1]["Version"] = "v2.11.4"
        elif fault == "replacement":
            rows[2]["Replace"] = {"Path": "/unqualified"}
        elif fault == "duplicate":
            rows.append(dict(rows[2]))
        elif fault == "package-error":
            rows[0]["Error"] = {"Err": "synthetic error"}
        elif fault == "missing-command":
            rows.pop(0)
        else:
            rows.pop(1)
        data = ("\n".join(json.dumps(row) for row in rows) + "\n").encode()
    for phase in ("final", "final-offline"):
        (caddy062_metadata / (phase + "-" + suffix)).write_bytes(data)
    with pytest.raises((ValueError, RuntimeError)):
        runtime_surface.validate_caddy_xnet062_metadata(caddy062_metadata)


@pytest.fixture
def caddy064_metadata(
    caddy062_metadata: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, dict[str, tuple[str, str]]]:
    base = caddy062_metadata
    # Independent expectations for both the input fixture and the observed solver delta.
    transitions = {
        "golang.org/x/crypto": ("v0.58.0", "v0.60.0"),
        "golang.org/x/mod": ("v0.41.0", "v0.42.0"),
        "golang.org/x/net": ("v0.62.0", "v0.64.0"),
        "golang.org/x/sync": ("v0.24.0", "v0.25.0"),
        "golang.org/x/sys": ("v0.49.0", "v0.50.0"),
        "golang.org/x/telemetry": (
            "v0.0.0-20260924152758-ed294f943157",
            "v0.0.0-20261009151841-97e8ea77aa2a",
        ),
        "golang.org/x/term": ("v0.47.0", "v0.48.0"),
        "golang.org/x/text": ("v0.43.0", "v0.44.0"),
        "golang.org/x/tools": ("v0.51.0", "v0.52.0"),
    }
    monkeypatch.setattr(
        runtime_surface,
        "CADDY_XNET064_INCUMBENT_FILES",
        runtime_surface.CADDY_XNET062_INCUMBENT_FILES,
    )
    for phase in ("final", "terminal", "xnet064"):
        for suffix in (
            "go.mod",
            "go.sum",
            "module-graph.txt",
            "modules.json",
            "packages.json",
            "verify.txt",
        ):
            data = (base / ("final-" + suffix)).read_bytes()
            if suffix == "modules.json":
                modules = {
                    row["Path"]: row for row in (json.loads(line) for line in data.splitlines())
                }
                compress = "github.com/klauspost/compress"
                modules[compress] = {
                    "Path": compress,
                    "Version": "v1.20.1" if phase == "final" else "v1.20.2",
                }
                for name, versions in transitions.items():
                    version = versions[1] if phase == "xnet064" else versions[0]
                    modules[name] = {"Path": name, "Version": version}
                data = b"".join(json.dumps(row).encode() + b"\n" for row in modules.values())
            if suffix in ("go.mod", "go.sum") and phase != "final":
                data += phase.encode() + b"\n"
                (base / f"{phase}-postget-{suffix}").write_bytes(data)
                if phase == "xnet064" and suffix == "go.sum":
                    data += b"telemetry/go.mod checksum\n"
            (base / f"{phase}-{suffix}").write_bytes(data)
            (base / f"{phase}-offline-{suffix}").write_bytes(data)
    monkeypatch.setattr(
        runtime_surface,
        "CADDY_XNET064_LOCKS",
        {
            name: hashlib.sha256((base / name).read_bytes()).hexdigest()
            for name in runtime_surface.CADDY_XNET064_LOCKS
        },
    )
    return base, transitions


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("skip-compress", "requires the compress predecessor"),
        ("unreviewed-version", "selection or closure differs"),
        ("extra-change", "selection or closure differs"),
        ("missing-closure", "selection or closure differs"),
        ("postget-mod", "post-get go.mod differs"),
        ("postget-sum", "xnet064 lock transition differs"),
        ("offline", "online/offline metadata differs"),
    ],
)
def test_caddy064_requires_exact_ordered_solver_transition(
    caddy064_metadata: tuple[Path, dict[str, tuple[str, str]]], fault: str, diagnostic: str
) -> None:
    base, transitions = caddy064_metadata
    result = runtime_surface.validate_caddy_xnet062_metadata(base, compress=True, xnet064=True)
    assert result["epoch"] == runtime_surface.CADDY_XNET064_METADATA_EPOCH
    delta = {row["path"]: row for row in result["xnet064_delta"]}
    assert {
        path: (row["before"]["Version"], row["after"]["Version"]) for path, row in delta.items()
    } == transitions
    authored = delta.pop("golang.org/x/net")
    assert authored["class"] == "I_R"
    assert authored["before"]["Version"] == "v0.62.0"
    assert authored["after"]["Version"] == "v0.64.0"
    assert {row["class"] for row in delta.values()} == {"C_R_candidate"}
    if fault in ("unreviewed-version", "extra-change", "missing-closure"):
        for phase in ("xnet064", "xnet064-offline"):
            path = base / (phase + "-modules.json")
            raw = path.read_bytes()
            if fault == "unreviewed-version":
                raw = raw.replace(b"v0.64.0", b"v0.63.0")
            elif fault == "extra-change":
                raw = raw.replace(b"v1.20.2", b"v1.20.3")
            else:
                raw = raw.replace(b"v0.42.0", b"v0.41.0")
            path.write_bytes(raw)
    elif fault == "offline":
        (base / "xnet064-offline-module-graph.txt").write_bytes(b"missing edge\n")
    elif fault.startswith("postget-"):
        suffix = fault.removeprefix("postget-")
        (base / ("xnet064-postget-go." + suffix)).write_bytes(b"unexpected change\n")
    with pytest.raises(ValueError, match=diagnostic):
        runtime_surface.validate_caddy_xnet062_metadata(
            base, compress=fault != "skip-compress", xnet064=True
        )


_OTEL_FIXTURE_TRANSITIONS = {
    "go.opentelemetry.io/otel": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/log": ("v0.22.0", "v1.47.0"),
    "go.opentelemetry.io/otel/metric": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/metric/x": ("v0.68.0", "v0.69.0"),
    "go.opentelemetry.io/otel/sdk": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/sdk/log": ("v0.22.0", "v1.47.0"),
    "go.opentelemetry.io/otel/sdk/metric": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/trace": ("v1.46.0", "v1.47.0"),
}


def _synthetic_caddy_inventories(
    monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], linked: set[str]
) -> None:
    """Independent miniature graph pins. Mutations below never change these expectations."""
    ordinary = {
        row["Path"]: [row["Path"], row["Version"], row.get("Sum")]
        for row in rows
        if row["Path"] not in {"pulseplate.local/caddy-build", "github.com/go-jose/go-jose/v3"}
    }
    for name, paths in (
        ("CADDY_OTEL_MODULES_SHA256", set(ordinary)),
        ("CADDY_OTEL_LINKED_SHA256", set(ordinary) & linked),
    ):
        raw = json.dumps([ordinary[path] for path in sorted(paths)], separators=(",", ":"))
        monkeypatch.setattr(runtime_surface, name, hashlib.sha256(raw.encode()).hexdigest())


@pytest.fixture
def caddy_otel_metadata(
    caddy064_metadata: tuple[Path, dict[str, tuple[str, str]]], monkeypatch: pytest.MonkeyPatch
) -> Path:
    output, _ = caddy064_metadata
    jose = "github.com/go-jose/go-jose/v3"
    for phase in ("final", "terminal", "xnet064", "otel"):
        parent = "xnet064" if phase == "otel" else phase
        source = output / (parent + "-modules.json")
        modules = {row["Path"]: row for row in map(json.loads, source.read_text().splitlines())}
        modules[jose] = {"Path": jose, "Version": "v3.0.5", "Sum": "h1:jose"}
        for path, (before, after) in _OTEL_FIXTURE_TRANSITIONS.items():
            modules[path] = {
                "Path": path,
                "Version": after if phase == "otel" else before,
                "Sum": "h1:synthetic",
            }
        raw = "".join(json.dumps(row) + "\n" for row in modules.values())
        for suffix in ("", "-offline"):
            (output / f"{phase}{suffix}-modules.json").write_text(raw)
    linked = {jose, *_OTEL_FIXTURE_TRANSITIONS} - {"go.opentelemetry.io/otel/metric/x"}
    _synthetic_caddy_inventories(monkeypatch, list(modules.values()), linked)
    packages = [
        {
            "ImportPath": "github.com/caddyserver/caddy/v2/cmd/caddy",
            "Name": "main",
            "Imports": sorted(linked),
        },
        *({"ImportPath": path, "Name": "test", "Module": modules[path]} for path in sorted(linked)),
    ]
    for suffix, data in {
        "go.mod": "otel mod\n",
        "go.sum": "otel sums\n",
        "verify.txt": "all modules verified\n",
        "module-graph.txt": "pulseplate.local/caddy-build go.opentelemetry.io/otel/sdk@v1.47.0\n",
        "packages.json": "".join(json.dumps(row) + "\n" for row in packages),
    }.items():
        (output / ("otel-" + suffix)).write_text(data)
        (output / ("otel-offline-" + suffix)).write_text(data)
    (output / "otel-postget-go.mod").write_text("otel mod\n")
    (output / "otel-postget-go.sum").write_text("otel prior sums\n")
    monkeypatch.setattr(
        runtime_surface,
        "CADDY_OTEL_LOCKS",
        {
            name: hashlib.sha256((output / name).read_bytes()).hexdigest()
            for name in ("otel-go.mod", "otel-go.sum", "otel-postget-go.sum")
        },
    )
    return output


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("skip-xnet064", "requires the xnet064 predecessor"),
        ("postget-go.mod", "OTel lock transition"),
        ("postget-go.sum", "OTel lock transition"),
        ("go.mod", "OTel lock transition"),
        ("go.sum", "OTel lock transition"),
        ("offline", "online/offline"),
        ("authored", "OTel selection or closure"),
        ("missing", "OTel selection or closure"),
        ("extra", "OTel selection or closure"),
        ("stale-closure", "OTel selection or closure"),
        ("stale-owner", "OTel command package module"),
        ("unlinked", "OTel selected or linked module inventory"),
        ("changed-sum", "OTel selected or linked module inventory"),
        ("missing-jose", "OTel command module ownership"),
    ],
)
def test_caddy_otel_requires_exact_action_and_command(
    caddy_otel_metadata: Path, fault: str, diagnostic: str
) -> None:
    output = caddy_otel_metadata
    result = runtime_surface.validate_caddy_xnet062_metadata(
        output, compress=True, xnet064=True, otel=True
    )
    assert result["epoch"] == "caddy2.11.9-otel147-metadata"
    delta = result["otel_delta"]
    assert {
        row["path"]: (row["before"]["Version"], row["after"]["Version"]) for row in delta
    } == _OTEL_FIXTURE_TRANSITIONS
    assert {row["path"] for row in delta if row["class"] == "I_R"} == {
        "go.opentelemetry.io/otel/sdk",
        "go.opentelemetry.io/otel/trace",
        "go.opentelemetry.io/otel/sdk/log",
    }
    assert [row["class"] for row in delta].count("C_R_candidate") == 5
    if fault.startswith("postget-"):
        (output / ("otel-" + fault)).write_bytes(b"stale\n")
    elif fault == "offline":
        (output / "otel-offline-module-graph.txt").write_bytes(b"stale\n")
    elif fault != "skip-xnet064":
        for prefix in ("otel-", "otel-offline-"):
            if fault in {"go.mod", "go.sum"}:
                (output / (prefix + fault)).write_bytes(b"stale\n")
                continue
            package_case = fault in {"stale-owner", "unlinked", "missing-jose"}
            path = output / (prefix + ("packages.json" if package_case else "modules.json"))
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            if package_case:
                module = (
                    "github.com/go-jose/go-jose/v3"
                    if fault == "missing-jose"
                    else "go.opentelemetry.io/otel/sdk"
                )
                row = next(row for row in rows if row["ImportPath"] == module)
                if fault == "stale-owner":
                    row["Module"]["Version"] = "v1.46.0"
                else:
                    del row["Module"]
            elif fault == "extra":
                rows.append({"Path": "extra.invalid/module", "Version": "v1.0.0"})
            else:
                target = "go.opentelemetry.io/otel/metric/x"
                if fault in {"authored", "missing"}:
                    target = "go.opentelemetry.io/otel/sdk/log"
                row = next(row for row in rows if row["Path"] == target)
                if fault == "missing":
                    rows.remove(row)
                elif fault == "changed-sum":
                    row["Sum"] = "h1:other"
                else:
                    row["Version"] = _OTEL_FIXTURE_TRANSITIONS[target][0]
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(ValueError, match=diagnostic):
        runtime_surface.validate_caddy_xnet062_metadata(
            output, compress=True, xnet064=fault != "skip-xnet064", otel=True
        )


@pytest.mark.parametrize("fault", ["prior", "extra", "alias", "extension", "missing"])
def test_caddy_otel_replay_budget_is_exclusive(fault: str) -> None:
    names = [
        prefix + suffix
        for prefix in ("otel-", "otel-offline-")
        for suffix in (
            "go.mod",
            "go.sum",
            "modules.json",
            "module-graph.txt",
            "packages.json",
            "verify.txt",
        )
    ] + ["otel-postget-go.mod", "otel-postget-go.sum", "otel-delta.json"]
    inventory: list[dict[str, Any]] = [{"path": name, "size": 1} for name in names]
    inventory[0]["size"] = 16 * 1024**2 - 14
    inventory.append({"path": "xnet064-packages.json", "size": 64 * 1024**2})
    runtime_surface._caddy_otel_replay_bounds(inventory)
    if fault == "prior":
        inventory[-1]["size"] += 1
        inventory[0]["size"] -= 1
    elif fault == "extension":
        inventory[-1]["size"] -= 1
        inventory[0]["size"] += 1
    elif fault == "extra":
        inventory[0]["size"] -= 1
        inventory.append({"path": "otel-extra", "size": 1})
    elif fault == "alias":
        inventory[1]["path"] = "otel-alias"
    else:
        inventory.pop(1)
    with pytest.raises(ValueError, match="OTel replay members or byte limits"):
        runtime_surface._caddy_otel_replay_bounds(inventory)


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        (None, None),
        ("historical", None),
        ("old-status", "declared_data_value"),
        ("old-action", "declared_data_value"),
        ("missing-offline", "native replay"),
        ("wrong-prior", "historical selected-source profile"),
        ("wrong-extension", "reviewed selected-source profile"),
        ("delta", "retained transition"),
    ],
)
def test_caddy_otel_prebuild_preserves_exact_predecessor_and_dual_replay(
    caddy_otel_metadata: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str | None,
    diagnostic: str | None,
) -> None:
    import shutil
    import time

    from scripts.ci.prometheus_source_image import (
        QualificationError,
        canonical_data,
        tree_inventory,
    )

    historical = fault == "historical"
    recipe = (
        runtime_surface.CADDY_XNET064_RECIPE_SHA256
        if historical
        else runtime_surface.CADDY_OTEL_RECIPE_SHA256
    )
    head = "a" * 40
    inputs: dict[str, dict[str, object]] = {"frontend/Dockerfile.caddy-spa": {"sha256": recipe}}
    repository = "Katsiarynakavaleuskaya/PulsePlate"
    state = {
        "mode": "build",
        "repository": repository,
        "repository_id": 1043311030,
        "current_head": head,
        "current_run_id": 73,
        "current_run_attempt": 1,
        "inputs": inputs,
    }
    (tmp_path / "caddy-admission").mkdir()
    (tmp_path / "caddy-admission/admission.json").write_bytes(canonical_data(state))
    for key, value in {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "CADDY_ACTION": "candidate-D",
        "GITHUB_REPOSITORY": repository,
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_REF": "refs/heads/codex/dependency-alertmanager-remediation",
        "GITHUB_SHA": head,
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_RUN_ID": "73",
    }.items():
        monkeypatch.setenv(key, value)
    # Independent projections of this small fixture at each successive transition.
    for key, value in {
        "CADDY_XNET064_BEFORE_COMPRESS_SHA256": "f8bca1a074a7c9b5f9b28496c9866c63128364427f2a60323c07134b2ac8f5b7",  # pragma: allowlist secret - synthetic profile
        "CADDY_XNET064_BEFORE_GET_SHA256": "7d04384511ae04d8c3497283b9bb0ab9d395731d92d54b6e7887cb59840567d8",  # pragma: allowlist secret - synthetic profile
        "CADDY_XNET064_PROFILE_SHA256": "bbac5eb0e2fc134387531b82b6a52fd84202a3847a4dc1f62994e1eec02a3c19",  # pragma: allowlist secret - synthetic profile
        "CADDY_OTEL_PROFILE_SHA256": "5189becb173715f72961d339360e03e29fcc807d9db32e23a6537d2f0ebbc545",  # pragma: allowlist secret - synthetic profile
    }.items():
        monkeypatch.setattr(runtime_surface, key, value)
    base = caddy_otel_metadata
    for name in (
        "alpine-release.txt",
        "compiler-version.txt",
        "incumbent-postget-go.mod",
        "incumbent-postget-go.sum",
        "module-derivation.patch",
        "post-get-go.mod",
        "post-get-go.sum",
    ):
        (base / name).write_text(name + "\n")
    if fault in {"wrong-prior", "wrong-extension"}:
        phase = "xnet064" if fault == "wrong-prior" else "otel"
        for suffix in ("", "-offline"):
            (base / f"{phase}{suffix}-module-graph.txt").write_text("a b\n")
    result = runtime_surface.validate_caddy_xnet062_metadata(
        base, compress=True, xnet064=True, otel=not historical
    )
    for name, rows in result.items():
        if name.endswith("_delta"):
            (base / (name.replace("_", "-") + ".json")).write_bytes(canonical_data(rows))
    if fault == "delta":
        (base / "otel-delta.json").write_bytes(b"[]")
    work = tmp_path / "caddy-xnet062-metadata"
    for lane in ("a", "b"):
        shutil.copytree(
            base,
            work / lane / "output",
            ignore=shutil.ignore_patterns("otel-*") if historical else None,
        )
    inventory = tree_inventory(work / "a/output")
    assert len(inventory) == (69 if historical else 84)
    phases = ["incumbent", "final", "terminal", "xnet064"]
    if not historical:
        phases.append("otel")
    channels = ["compiler-native-version.stdout"] + [
        f"{lane}-{phase}-{network}-native.stdout"
        for lane in ("a", "b")
        for phase in phases
        for network in ("online", "offline")
    ]
    if fault == "missing-offline":
        channels.remove("b-otel-offline-native.stdout")
    native = [
        {
            "stdout": channel,
            "argv": ["docker", "--config", "config", "start", "--attach", f"{i:064x}"],
            "exit": 0,
            "failure": None,
        }
        for i, channel in enumerate(channels, 1)
    ]
    native.append(
        {
            "stdout": "cleanup-absence.stdout",
            "argv": ["docker", "ps"],
            "exit": 0,
            "failure": None,
        }
    )
    report = {
        "status": (
            "observed_xnet064_metadata_only"
            if historical or fault == "old-status"
            else "observed_otel147_metadata_only"
        ),
        "failure": None,
        "go_build_invocations": 0,
        "authored_action": (
            "golang.org/x/net@v0.64.0"
            if historical or fault == "old-action"
            else "go.opentelemetry.io/otel/sdk@v1.47.0 go.opentelemetry.io/otel/trace@v1.47.0 "
            "go.opentelemetry.io/otel/sdk/log@v1.47.0"
        ),
        "source_head": head,
        "run_id": 73,
        "run_attempt": 1,
        "recipe_sha256": recipe,
        "compiler_platform": {
            "digest": "sha256:0a48824ab1969e2aa9fe82800d3961847b8795220ed8ca0bf1c25fcbc3c9fa89",
        },
        "compiler_go_version_sha256": "16786534b3f9b86388a2a8cec9bd30656ede36985087ac7cacede25b2456272c",  # pragma: allowlist secret - public Go version digest
        "compiler_scan": {"Secrets_fields_absent": 1},
        "native_commands": native,
        "derivations": {"a": result, "b": result},
    }
    raw = canonical_data(report)
    (work / "evidence").mkdir()
    (work / "evidence/qualification.json").write_bytes(raw)
    binding = canonical_data([hashlib.sha256(raw).hexdigest(), inventory])
    monkeypatch.setenv("CADDY_METADATA_BINDING", hashlib.sha256(binding).hexdigest())
    deadline = time.monotonic() + 30
    if diagnostic is None:
        assert runtime_surface.validate_caddy_prebuild(tmp_path, inputs, head, deadline) == state
    else:
        with pytest.raises((ValueError, QualificationError), match=diagnostic):
            runtime_surface.validate_caddy_prebuild(tmp_path, inputs, head, deadline)


def test_caddy064_recipe_and_workflow_preserve_ordered_predecessors() -> None:
    import re

    root = Path(__file__).resolve().parents[1]
    recipe = (root / "frontend/Dockerfile.caddy-spa").read_text()
    gets = re.findall(r"^    go get ([^;]+);", recipe, re.MULTILINE)
    assert gets == [
        "github.com/caddyserver/caddy/v2/cmd/caddy@v2.11.4",
        "google.golang.org/grpc@v1.83.2",
        "golang.org/x/crypto@v0.55.0",
        "golang.org/x/net@v0.60.0",
        "github.com/klauspost/compress@v1.18.7",
        "github.com/go-jose/go-jose/v4@v4.1.6",
        "github.com/caddyserver/caddy/v2/cmd/caddy@v2.11.9",
        "golang.org/x/net@v0.62.0",
        "github.com/klauspost/compress@v1.20.2",
        "golang.org/x/net@v0.64.0",
        "go.opentelemetry.io/otel/sdk@v1.47.0 go.opentelemetry.io/otel/trace@v1.47.0 "
        "go.opentelemetry.io/otel/sdk/log@v1.47.0",
    ]
    assert gets[-1] == runtime_surface.CADDY_OTEL_ACTION
    workflow = (root / ".github/workflows/frontend-ci.yml").read_text()
    assert "options: [contract, xnet062-metadata, candidate-D]" in workflow
    assert 'phases = [("incumbent", seed), ("final", advance)]' in workflow
    assert (
        workflow.index('phases.append(("terminal", compress_advance))')
        < workflow.index("if go get golang.org/x/net@v0.64.0; then")
        < workflow.index("cmp go.mod /output/xnet064-postget-go.mod")
        < workflow.index('phases.append(("xnet064", xnet064_advance))')
        < workflow.index("if go get " + gets[-1] + "; then")
        < workflow.index("cmp go.mod /output/otel-postget-go.mod")
        < workflow.index('phases.append(("otel", otel_advance))')
    )
    assert 'locks["xnet064-postget-go.sum"]' in workflow
    assert 'locks["xnet064-go.sum"]' in workflow
    assert 'selected_phase = "xnet064"' in workflow
    assert 'selected_phase = "otel"' in workflow
    assert "for phase, online_script in phases:" in workflow
    assert "for offline in (False, True)" in workflow
    assert '"caddy_retained_incumbent_before_new_get"' in workflow
    assert '"caddy_metadata_offline_input_changed"' in workflow
    assert '"caddy_independent_raw_output_equality"' in workflow
    assert 'caddy_ci_charge_action("BUILD")' in workflow
    assert '"historical-caddy-delta.json"' in workflow
    seed = workflow.split("seed = '''", 1)[1].split("'''", 1)[0]
    advance = workflow.split("advance = '''", 1)[1].split("'''", 1)[0]
    assert "cp go.sum /output/incumbent-postget-go.sum" in seed
    assert "cmp go.sum /output/incumbent-postget-go.sum" not in seed
    assert seed.index("go mod download all", seed.index("@v2.11.9")) < seed.index(
        "capture incumbent"
    )
    assert "cmp go.mod /output/post-get-go.mod" in advance
    assert "cmp go.sum /output/post-get-go.sum" not in advance
    assert (
        "f5d9289fa0e27604a936ed5e35368db876398dac62154b9a6af9d0d2a891f7d9  /output/post-get-go.sum"
        in advance
    )
    assert "be8f44f7e591bcaa54412fe5f3061235596be2faf9bd3f5fdece0106fea45338  go.sum" in advance


def test_caddy062_current_generated_metadata_bindings_match_exact_observed_DATA() -> None:
    assert runtime_surface.CADDY_XNET062_INCUMBENT_FILES == {
        "baseline-go.mod": "e85dc5d385d444fc90eb5a35ba42eb3fe404515c9a66fcdcea5aa3e61472a603",
        "baseline-go.sum": "912171681209ea4fcc6c3f2571307a16dfccb77ac88eb4ec6e1246329a1e23df",
        "baseline-modules.json": "940262f6c6411705a735cdd2a4fe07910a90d7963807152164a316a77c77fe32",
        "baseline-module-graph.txt": "3cbdbceb9b1e4b9d81b22583172692ff9090d386f6f67836e01324a3a6675cc8",
        "baseline-packages.json": "1a973a0b318f58e0a30c7c9aea831a7cd6794ee61fae489734cf5f42b6e69bab",
        "baseline-verify.txt": "b4537ed75f533f993f371954de47e42a793b8e5b0587577de7e27fb3e50696bd",
        "incumbent-go.mod": "4a11def21d6670163e30e911b160c48f1ad5af8eb946a4388b86d60c473f7bda",
        "incumbent-go.sum": "bc1def232f1f0a8d205b39c38fa9b0159d481c05f90933bc975659ec0c0317c8",
        "incumbent-modules.json": "350ebc67daf202a4f184a940a1459e7c02ef07a677048498d1d8905bb95f090d",
        "incumbent-module-graph.txt": "a1631c64f483398286ca2eda8d9d36dc1889163e63df4572a8f153d1b68b0cd2",
        "incumbent-packages.json": "cc45b9153ba630ef3cb65da4419358bc0bcba666779714e57b6b49f4306a77db",
        "incumbent-verify.txt": "b4537ed75f533f993f371954de47e42a793b8e5b0587577de7e27fb3e50696bd",
    }
    assert runtime_surface.CADDY_XNET062_PROFILE_SHA256 == (
        "3c20d7520c469a5f5d02fee4c12205a434e9e22088320791c45e95a4f5f50b74"
    )
    assert runtime_surface.CADDY_COMPRESS_RECIPE_SHA256 == (
        "6818105cae7a4f0bc883ecd6f41a7d2952e384e5060181d38ba19ddeaf28f1f2"  # pragma: allowlist secret - historical Dockerfile checksum
    )
    recipe = Path(__file__).resolve().parents[1] / "frontend/Dockerfile.caddy-spa"
    assert (
        hashlib.sha256(recipe.read_bytes()).hexdigest()
        == (
            "54abb4fcbf07a9068099555969f5afc1fb0b6f2dcade7237b204e10a079e4ddc"  # pragma: allowlist secret - public Dockerfile checksum
        )
        == runtime_surface.CADDY_OTEL_RECIPE_SHA256
    )
    assert runtime_surface.CADDY_XNET064_RECIPE_SHA256 == (
        "d6d4403f1a74d06e46fb8f2e8f5001f9cd1cdfc391f6c88c2a6b54aa9e4fc4a8"  # pragma: allowlist secret - historical Dockerfile checksum
    )
    assert runtime_surface.caddy_metadata_requires_compress(
        runtime_surface.CADDY_OTEL_RECIPE_SHA256
    )
    assert runtime_surface.caddy_metadata_requires_compress(
        runtime_surface.CADDY_XNET064_RECIPE_SHA256
    )
    assert runtime_surface.caddy_metadata_requires_compress(
        runtime_surface.CADDY_COMPRESS_RECIPE_SHA256
    )


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "metadata",
        "dirty",
        "omitted-input",
        "head",
        "attempt",
        "recipe",
        "old-recipe",
        "legacy-recipe",
        "old-platform",
        "old-Go-version",
        "status-only",
        "cleanup",
        "same-start",
        "stale-binding",
        "missing-lane",
        "aliased-lane",
        "partial-lock",
        "extra-member",
        "legacy-limit",
        "one-wrong",
        "equal-wrong",
        "equal-package-replacement",
        "finish",
        "recovery-build",
        "train-build",
        "transition-build",
        "recovery-stale",
        "transition-substitute",
        "transition-replacement",
        "recovery-input",
        "allow-ignored-outputs",
        "stage-drift",
        "charge",
    ],
)
def test_caddy062_charge_step_requires_independently_reviewed_same_run_outputs(
    caddy062_metadata: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    from contextlib import contextmanager
    import os
    import shutil
    from collections.abc import Callable, Iterator
    from typing import Any

    import yaml

    from scripts.ci.prometheus_source_image import (
        canonical_data,
        tree_inventory,
        QualificationError,
    )
    from scripts.orchestration.creative_code_patch_workspace import (
        git_env_without_parent_state,
        safe_git_config_args,
    )

    root = Path(__file__).resolve().parents[1]
    steps = yaml.safe_load((root / ".github/workflows/frontend-ci.yml").read_text())["jobs"][
        "caddy-contract"
    ]["steps"]
    charge_step = next(
        s for s in steps if s["name"] == "Charge Build source-patched Caddy candidate budget"
    )
    build = next(s for s in steps if s["name"] == "Build source-patched Caddy candidate")
    assert steps.index(charge_step) + 1 == steps.index(build)
    assert (
        build["if"]
        == charge_step["if"]
        == "${{ steps.caddy-admission.outputs.mode == 'build' && steps.caddy-metadata.outcome == 'success' }}"
    )
    admission = next(step for step in steps if step.get("id") == "caddy-admission")
    assert charge_step["env"]["GH_TOKEN"] == (
        "${{ steps.caddy-admission.outputs.owner_prebuild == 'true' && github.token || '' }}"
    )
    emission = 'output.write("owner_prebuild=true\\n")'
    assert admission["run"].count(emission) == 1
    assert 'if state["mode"] == "build" and owner_build:\n        ' + emission in admission["run"]
    assert not charge_step.get("continue-on-error")
    workflow = yaml.safe_load((root / ".github/workflows/frontend-ci.yml").read_text())
    concurrency = workflow["concurrency"]
    assert "inputs.caddy_action == 'candidate-D' && '-caddy-D-producer'" in concurrency["group"]
    assert concurrency["cancel-in-progress"] == "${{ inputs.caddy_action != 'candidate-D' }}"
    assert build["with"]["context"] == "${{ steps.caddy-build-budget.outputs.context }}"
    assert (
        build["with"]["file"]
        == "${{ steps.caddy-build-budget.outputs.context }}/Dockerfile.caddy-spa"
    )
    cleanup = next(s for s in steps if s["name"] == "Clean staged Caddy build context")
    assert cleanup["if"] == "${{ always() && steps.caddy-build-budget.outputs.context != '' }}"
    assert (
        charge_step["env"]["CADDY_METADATA_BINDING"]
        == "${{ steps.caddy-metadata.outputs.prebuild_binding }}"
    )

    checkout = tmp_path / "checkout"
    checkout.mkdir()
    selected = [
        *sorted(runtime_surface.CADDY_CI_FIXED_SOURCES),
        "frontend/Dockerfile.caddy-spa",
        "frontend/.dockerignore",
        "frontend/package-lock.json",
        "frontend/another",
        "frontend/space and\r\nnewline",
    ]
    recipe_name = "frontend/Dockerfile.caddy-spa"
    git = shutil.which("git")
    assert git
    env = git_env_without_parent_state()
    # Historical source profiles use the actual protected base recipe. The
    # maintained recipe differs from that original by the compiler pin.
    recipe_bytes = subprocess.check_output(
        [
            git,
            *safe_git_config_args(),
            "show",
            f"{runtime_surface._STABILIZATION_BASE}:{recipe_name}",
        ],
        cwd=root,
        env=env,
    )
    compiler_digest = "sha256:6fa4e6dc2fc42920e53eb6b6a7e928155dc68282060f0901ec3cdd134c3a0eb5"  # pragma: allowlist secret - public compiler digest
    if fault != "legacy-recipe":
        legacy_compiler = (
            b"golang:1.26.11-alpine3.23@sha256:"
            b"db99415e2625ce0ee03eed09edf7f32ae8c58dc399f28cc602a87fe7238119e4"  # pragma: allowlist secret - public compiler digest
        )
        compiler_digest = "sha256:b07c4ffeb19edb75ab2d5e367aaa288abae4d7735cfe6f171d2f06166bee6bb3"  # pragma: allowlist secret - public compiler digest
        maintained_compiler = (
            f"ghcr.io/katsiarynakavaleuskaya/pulseplate@{compiler_digest}".encode()
        )
        assert recipe_bytes.count(legacy_compiler) == 1
        recipe_bytes = recipe_bytes.replace(legacy_compiler, maintained_compiler)
    assert hashlib.sha256(recipe_bytes).hexdigest() == (
        runtime_surface._CADDY_STOCK_RECIPE
        if fault == "legacy-recipe"
        else runtime_surface._CADDY_MAINTAINED_RECIPE
    )
    for name in selected:
        target = checkout / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(recipe_bytes if name == recipe_name else b"fixture")
    (checkout / "frontend/another").chmod(0o755)
    (checkout / ".gitignore").write_text(
        "/frontend/dist/\n/frontend/node_modules/\n/frontend/fixtures/\n"
        "/frontend/Dockerfile.caddy-spa.dockerignore\n"
    )
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for args in (
        ["init", "-q"],
        ["add", "."],
        [
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "baseline",
        ],
    ):
        subprocess.run([git, *safe_git_config_args(), *args], cwd=checkout, env=env, check=True)
    head = subprocess.check_output(
        [git, "rev-parse", "HEAD"], cwd=checkout, env=env, text=True
    ).strip()
    inputs = runtime_surface.caddy_ci_source_inventory(checkout, selected)
    if fault == "allow-ignored-outputs":
        for path in ("dist/output.js", "node_modules/module.js", "fixtures/untracked.js"):
            ignored = checkout / "frontend" / path
            ignored.parent.mkdir()
            ignored.write_bytes(b"ignored")
        (checkout / "frontend/Dockerfile.caddy-spa.dockerignore").write_bytes(b"!fixtures\n")
    state = {
        "mode": "build",
        "repository": "Katsiarynakavaleuskaya/PulsePlate",
        "repository_id": 1043311030,
        "current_head": head,
        "current_run_id": 73,
        "current_run_attempt": 1,
        "inputs": inputs,
    }
    branch_by_lane = {
        "train": "codex/cab07c-eslint-pages-features",
        "recovery": "codex/npm-braces-build-prerequisite",
        "transition": "codex/alertmanager-oras-copy-fix",
    }
    pr_lane = str(fault).partition("-")[0]
    owner_build = pr_lane in branch_by_lane
    branch = branch_by_lane.get(pr_lane, "codex/dependency-alertmanager-remediation")
    number_by_lane = {"transition": 9999, "recovery": 2495, "train": 2484}
    if owner_build:
        state.update(source_branch=branch, source_pr=number_by_lane[pr_lane], pr_head=head)
        sender = {"type": "User", "login": "Katsiarynakavaleuskaya", "id": 73}
        event = tmp_path / "dispatch.json"
        event.write_text(
            json.dumps(
                {
                    "sender": sender,
                    "ref": branch,
                    "inputs": {
                        "caddy_action": "candidate-D",
                        "caddy_source_sha": "0" * 40 if fault == "recovery-input" else head,
                    },
                }
            )
        )
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
        monkeypatch.setenv("GITHUB_ACTOR", sender["login"])
        monkeypatch.setenv("GITHUB_ACTOR_ID", str(sender["id"]))
        monkeypatch.setenv("GH_TOKEN", "synthetic-prebuild-reader")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    if fault == "omitted-input":
        del inputs["frontend/another"]
    if fault == "dirty":
        (checkout / "frontend/another").write_text("different")
    if fault == "metadata":
        state["mode"] = "metadata"
    (tmp_path / "caddy-admission").mkdir()
    (tmp_path / "caddy-admission/admission.json").write_bytes(canonical_data(state))
    metadata = tmp_path / "caddy-xnet062-metadata"
    for extra in (
        "alpine-release.txt",
        "compiler-version.txt",
        "complete-delta.json",
        "historical-caddy-delta.json",
        "incumbent-postget-go.mod",
        "incumbent-postget-go.sum",
        "module-derivation.patch",
        "post-get-go.mod",
        "post-get-go.sum",
    ):
        (caddy062_metadata / extra).write_text(extra + "\n")
    # Independently projected miniature policy for this synthetic scheduling fixture.
    monkeypatch.setattr(
        runtime_surface,
        "CADDY_XNET062_PROFILE_SHA256",
        "29a6fa2670dc8157f7cad1bd65c3de4465468387316f3e146ca454e49285b4c8",
    )
    for lane in ("a", "b"):
        output = metadata / lane / "output"
        shutil.copytree(caddy062_metadata, output)
        if fault == "equal-wrong" or (fault == "one-wrong" and lane == "b"):
            for phase in ("final", "final-offline"):
                path = output / (phase + "-modules.json")
                path.write_bytes(path.read_bytes().replace(b"v1.0.0", b"v1.0.1"))
        if fault == "equal-package-replacement":
            for phase in ("final", "final-offline"):
                path = output / (phase + "-packages.json")
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                rows[0]["Module"] = {"Replace": {"Path": "example.test/unchecked"}}
                path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    report = {
        "status": runtime_surface.CADDY_XNET062_METADATA_SUCCESS,
        "failure": None,
        "go_build_invocations": 0,
        "authored_action": "golang.org/x/net@v0.62.0",
        "source_head": head,
        "run_id": 73,
        "run_attempt": 1,
        "recipe_sha256": inputs["frontend/Dockerfile.caddy-spa"]["sha256"],
        "compiler_platform": {"digest": compiler_digest},
        "compiler_go_version_sha256": "3008ffc50874cac169bf0446997798346d244c5c1ff94af771a02191f465a4b1",
        "compiler_scan": {"Secrets_fields_absent": 1},
        "derivations": {
            lane: runtime_surface.validate_caddy_xnet062_metadata(metadata / lane / "output")
            for lane in ("a", "b")
        },
    }
    records = [
        {
            "stdout": f"{lane}-{phase}-{network}-native.stdout",
            "argv": ["docker", "--config", "config", "start", "--attach", f"{idx:064x}"],
            "exit": 0,
            "failure": None,
        }
        for idx, (lane, phase, network) in enumerate(
            (
                (lane, phase, network)
                for lane in ("a", "b")
                for phase in ("incumbent", "final")
                for network in ("online", "offline")
            ),
            1,
        )
    ]
    if fault == "same-start":
        records[4]["argv"] = records[0]["argv"]
    report["native_commands"] = [
        {
            "stdout": "compiler-native-version.stdout",
            "argv": ["docker", "--config", "config", "start", "--attach", "f" * 64],
            "exit": 0,
            "failure": None,
        },
        *records,
        {
            "stdout": "cleanup-absence.stdout",
            "argv": ["docker", "--config", "config", "ps"],
            "exit": 0,
            "failure": None,
        },
    ]
    if fault == "status-only":
        report = {"status": runtime_surface.CADDY_XNET062_METADATA_SUCCESS}
    if fault == "head":
        report["source_head"] = "1" * 40
    if fault == "attempt":
        report["run_attempt"] = True
    if fault == "recipe":
        report["recipe_sha256"] = "0" * 64
    if fault == "old-recipe":
        report["recipe_sha256"] = "0c78748dba55fceea2afbb62f4bd6693f3d784f613089c7a8fbc54b518344f92"
    if fault == "old-platform":
        report["compiler_platform"][
            "digest"
        ] = "sha256:9d1e2c4fda593efb2c405e1c855c75ec17fe42dc02f6b7142a5ea7af7f386bf4"
    if fault == "old-Go-version":
        report["compiler_go_version_sha256"] = (
            "4e0b213cba780f63b02f3ab9001ee61e4101d254e0af1a8205574c19dad0f93b"
        )
    if fault == "cleanup":
        report["cleanup_failure"] = "fixture failure"
    (metadata / "evidence").mkdir()
    (metadata / "evidence/qualification.json").write_bytes(canonical_data(report))
    producer = next(s for s in steps if s.get("id") == "caddy-metadata")
    marker = "# Only a completed producer"
    emit = producer["run"][producer["run"].index(marker) :].rsplit("\nPY", 1)[0]
    out = tmp_path / "step-output"
    assert producer["env"]["CADDY_CAPTURE_MODE"] == "${{ steps.caddy-admission.outputs.mode }}"
    monkeypatch.setenv("CADDY_CAPTURE_MODE", "build")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    exec(
        compile(emit, "<caddy-metadata-output>", "exec"),
        {
            "hashlib": hashlib,
            "canonical_data": canonical_data,
            "report": report,
            "output_inventory": tree_inventory(metadata / "a/output"),
            "os": os,
        },
    )
    key, binding = out.read_text().strip().split("=", 1)
    assert key == "prebuild_binding"
    for key, value in {
        "GITHUB_SHA": head,
        "GITHUB_REF": "refs/heads/" + branch,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY": "Katsiarynakavaleuskaya/PulsePlate",
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_RUN_ID": "73",
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_TEMP": str(tmp_path),
        "CADDY_ACTION": "candidate-D",
        "CADDY_METADATA_BINDING": binding if fault != "stale-binding" else "0" * 64,
    }.items():
        monkeypatch.setenv(key, value)
    right = metadata / "b/output"
    if fault in ("missing-lane", "aliased-lane"):
        shutil.rmtree(right)
        if fault == "aliased-lane":
            right.symlink_to(metadata / "a/output", target_is_directory=True)
    if fault == "partial-lock":
        (right / "final-go.sum").unlink()
    if fault == "extra-member":
        (right / "extra").touch()
    if fault == "legacy-limit":
        with (right / "alpine-release.txt").open("wb") as member:
            member.truncate(64 * 1024**2 + 1)
    order = []

    @contextmanager
    def processing(phase: str):
        if phase == "ADMISSION":
            assert owner_build
            yield float
            return
        assert phase == "PROCESSING"
        yield float
        if fault == "finish":
            raise ValueError("processing exit")
        order.append("finished")

    def charge(phase: str) -> None:
        order.append(phase)
        if fault == "charge":
            raise ValueError("charge failed")

    @contextmanager
    def reader(
        root: Path, directory: Path, remaining: Callable, expected: str
    ) -> Iterator[Callable]:
        assert owner_build and directory == tmp_path / "caddy-admission/prebuild-api"
        assert expected == inputs["scripts/ci/prometheus_source_image.py"]["sha256"]

        def get(endpoint: str) -> Any:
            number = 9998 if fault == "transition-replacement" else number_by_lane[pr_lane]
            repo = {"id": 1043311030, "full_name": "Katsiarynakavaleuskaya/PulsePlate"}
            pr = {
                "number": number,
                "state": "open",
                "base": {"ref": "main", "repo": repo, "sha": runtime_surface.CADDY_COPY_BASE},
                "head": {
                    "repo": repo,
                    "ref": "wrong" if fault == "transition-substitute" else branch,
                    "sha": "f" * 40 if fault == "recovery-stale" else head,
                },
            }

            if endpoint.startswith("/pulls?"):
                assert pr_lane == "transition"
                return [pr]
            if endpoint == "/git/ref/heads/main":
                return {
                    "ref": "refs/heads/main",
                    "object": {"type": "commit", "sha": runtime_surface.CADDY_COPY_BASE},
                }
            assert endpoint == f"/pulls/{number}"
            return pr

        yield get

    validate_original = runtime_surface.validate_caddy_prebuild

    def validate(
        work: Path, inventory: dict[str, dict[str, object]], checked_head: str, deadline: float
    ) -> dict[str, Any]:
        admission = validate_original(work, inventory, checked_head, deadline)
        if fault == "stage-drift":
            (checkout / "frontend/another").write_bytes(b"changed")
        return admission

    monkeypatch.setattr(runtime_surface, "validate_caddy_prebuild", validate)
    monkeypatch.setattr(runtime_surface, "caddy_ci_reader", reader)
    monkeypatch.setattr(runtime_surface, "caddy_ci_phase", processing)
    monkeypatch.setattr(runtime_surface, "caddy_ci_charge_action", charge)
    monkeypatch.chdir(checkout)
    program = compile(
        charge_step["run"].split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0], "<caddy-prebuild>", "exec"
    )
    other_context = tmp_path / "caddy-build-context-unowned"
    other_context.mkdir()
    if fault in (
        None,
        "recovery-build",
        "transition-build",
        "train-build",
        "allow-ignored-outputs",
        "legacy-recipe",
    ):
        exec(program, {})
        assert order == ["finished", "BUILD"]
        outputs = dict(line.split("=", 1) for line in out.read_text().splitlines())
        context = Path(outputs["context"])
        created = context.stat()
        assert outputs["context_device"] == str(created.st_dev)
        assert outputs["context_inode"] == str(created.st_ino)
        assert context.parent == tmp_path and context.name.startswith("caddy-build-context-")
        assert context != other_context
        expected_paths = sorted(
            name.removeprefix("frontend/") for name in selected if name.startswith("frontend/")
        )
        assert (
            sorted(path.relative_to(context).as_posix() for path in context.rglob("*"))
            == expected_paths
        )
        for name in expected_paths:
            assert (context / name).read_bytes() == (checkout / "frontend" / name).read_bytes()
        assert (context / "another").stat().st_mode & 0o777 == 0o755
        if fault == "allow-ignored-outputs":
            assert (checkout / "frontend/dist/output.js").is_file()
            assert (checkout / "frontend/fixtures/untracked.js").is_file()
        monkeypatch.setenv("CADDY_BUILD_CONTEXT", str(context))
        monkeypatch.setenv("CADDY_CONTEXT_DEVICE", outputs["context_device"])
        monkeypatch.setenv("CADDY_CONTEXT_INODE", outputs["context_inode"])
        program = cleanup["run"].split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
        exec(compile(program, "<caddy-build-cleanup>", "exec"), {})
        assert not context.exists()
    else:
        message = {
            "legacy-limit": "^tree_size_bound$",
            "equal-wrong": "reviewed selected-source profile differs",
            "equal-package-replacement": "reviewed selected-source profile differs",
            "old-recipe": "^declared_data_value$",
            "old-platform": "^Caddy qualification identity or cleanup differs$",
            "old-Go-version": "^Caddy qualification identity or cleanup differs$",
            "recovery-input": "^Caddy requires the owner's exact frozen source dispatch$",
            "recovery-stale": "^Caddy current authenticated PR source changed$",
            "transition-replacement": "^Caddy current authenticated PR source changed$",
            "transition-substitute": "^Caddy original PR identity differs$",
            "stage-drift": "^Caddy build context source changed before staging$",
        }.get(fault)
        with pytest.raises((OSError, KeyError, ValueError, QualificationError), match=message):
            exec(program, {})
        assert order == (
            ["finished", "BUILD"]
            if fault == "charge"
            else (
                ["finished"]
                if fault in ("recovery-stale", "transition-substitute", "transition-replacement")
                else []
            )
        )
    assert other_context.is_dir()
    assert list(tmp_path.glob("caddy-build-context-*")) == [other_context]


@pytest.mark.parametrize("fault", ["wrong-parent", "wrong-prefix", "wrong-device", "replacement"])
def test_caddy_staged_context_cleanup_rejects_unowned_directory(tmp_path: Path, fault: str) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    owned = workspace / "caddy-build-context-owned"
    owned.mkdir()
    original = owned.stat()
    identity = (original.st_dev, original.st_ino)
    if fault == "wrong-parent":
        target = tmp_path / owned.name
        owned.rename(target)
    elif fault == "wrong-prefix":
        target = workspace / "unowned"
        owned.rename(target)
    elif fault == "wrong-device":
        identity = (original.st_dev + 1, original.st_ino)
        target = owned
    else:
        retained = workspace / "retained"
        owned.rename(retained)
        owned.mkdir()
        assert owned.stat().st_ino != original.st_ino
        target = owned

    sentinel = target / "keep"
    sentinel.write_text("leave untouched")
    diagnostic = "ownership" if fault in {"wrong-parent", "wrong-prefix"} else "identity"
    with pytest.raises(ValueError, match=f"^Caddy staged build context {diagnostic} differs$"):
        runtime_surface.clean_staged_caddy_build_context(workspace, target, identity)
    assert sentinel.read_text() == "leave untouched"


def test_caddy_metadata_native_identity_delegates_without_config_ID_alias() -> None:
    workflow = (
        Path(__file__).resolve().parents[1] / ".github/workflows/frontend-ci.yml"
    ).read_text()
    assert (
        'image_relation = native_retained_caddy_compiler_identity(observed, retained / "compiler.oci.tar", '
        "manifest_raw, deadline=native.deadline)" in workflow
    )
    assert 'image_relation["operand"] == observed["Id"]' in workflow
    for operand in ("inspected", "terminal", "actual", "version_after", "stopped"):
        assert (
            f"native_container_image_identity({operand}, image_relation, "
            "expected_source=CADDY_RETAINED_COMPILER_SOURCE)" in workflow
        )
    assert 'inspected["Id"] == container_id' in workflow
    assert (
        "validate_caddy_metadata_custody(version_before, version_after, started_id=version_id)"
        in workflow
    )
    assert (
        "validate_caddy_metadata_custody(inspected, terminal, started_id=container_id)" in workflow
    )
    assert (
        "validate_caddy_metadata_custody(owned_profiles[name], actual, started_id=started_id)"
        in workflow
    )
    assert 'actual["Config"]["Cmd"] == ["version"]' in workflow
    assert 'inspected["Config"]["Cmd"] == ["-c", script]' in workflow
    assert 'json.loads(platform_raw)["config"]["digest"] == observed["Id"]' not in workflow
    assert (
        "CADDY_METADATA_BINDING: ${{ steps.caddy-metadata.outputs.prebuild_binding }}" in workflow
    )


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        (None, None),
        ("missing-start", "actual start"),
        ("zero-start", "actual start"),
        ("invalid-date", "actual start"),
        ("unknown-state", "current state"),
        ("never-started-null", "declared_data_type"),
        ("foreign-id", "declared_data_value"),
        ("wrong-attempt", "another container"),
        ("renamed", "declared_data_value"),
        ("integer", "declared_data_type"),
        ("nested-float", "declared_data_type"),
        ("missing-key", "declared_data_keys"),
        ("reverse-transition", "declared_data_type"),
        ("short-id", "full container ID"),
        ("mount-rotation", None),
        ("mount-carrier", "Mounts must be a list"),
        ("mount-row-before", "mount must be an object"),
        ("mount-missing-key", "canonical absolute path"),
        ("mount-key-type", "canonical absolute path"),
        ("mount-relative", "canonical absolute path"),
        ("mount-root", "canonical absolute path"),
        ("mount-nul", "canonical absolute path"),
        ("mount-double-leading", "canonical absolute path"),
        ("mount-empty-component", "canonical absolute path"),
        ("mount-trailing", "canonical absolute path"),
        ("mount-dot", "canonical absolute path"),
        ("mount-dot-dot", "canonical absolute path"),
        ("mount-duplicate-before-self", "destination is duplicated"),
        ("mount-duplicate-after", "destination is duplicated"),
        ("mount-membership", "declared_data_keys"),
        ("mount-source", "declared_data_value"),
        ("mount-rw-type", "declared_data_type"),
        ("mount-extra-field", "declared_data_keys"),
    ],
)
def test_caddy_metadata_custody_accepts_only_the_observed_typed_transition(
    fault: str | None, message: str | None
) -> None:
    from copy import deepcopy
    from typing import Any

    before: dict[str, Any] = {
        "Id": "a" * 64,
        "Name": "/caddy-fixture",
        "Image": "sha256:" + "b" * 64,
        "Config": {"Cmd": ["version"], "Labels": {"pulseplate.caddy-metadata": "9"}},
        "Mounts": [],
        "State": {"Status": "created", "Running": False, "StartedAt": "0001-01-01T00:00:00Z"},
        "HostConfig": {"OomKillDisable": False, "Resources": {"PidsLimit": 128}},
    }
    actual = deepcopy(before)
    actual["State"] = {
        "Status": "exited",
        "Running": False,
        "StartedAt": "2026-11-07T18:00:00.123456789Z",
    }
    actual["HostConfig"]["OomKillDisable"] = None
    attempted = before["Id"]
    if fault == "missing-start":
        attempted = None
    elif fault == "zero-start":
        actual["State"]["StartedAt"] = before["State"]["StartedAt"]
    elif fault == "invalid-date":
        actual["State"]["StartedAt"] = "2026-02-31T18:00:00Z"
    elif fault == "unknown-state":
        actual["State"]["Status"] = "dead"
    elif fault == "never-started-null":
        actual["State"] = deepcopy(before["State"])
    elif fault == "foreign-id":
        actual["Id"] = "f" * 64
    elif fault == "wrong-attempt":
        attempted = "f" * 64
    elif fault == "renamed":
        actual["Name"] = "/foreign"
    elif fault == "integer":
        actual["HostConfig"]["OomKillDisable"] = 0
    elif fault == "nested-float":
        actual["HostConfig"]["Resources"]["PidsLimit"] = 128.0
    elif fault == "missing-key":
        del actual["HostConfig"]["OomKillDisable"]
    elif fault == "reverse-transition":
        before["HostConfig"]["OomKillDisable"] = None
        actual["HostConfig"]["OomKillDisable"] = False
    elif fault == "short-id":
        before["Id"] = actual["Id"] = attempted = "a" * 12
    elif fault is not None and fault.startswith("mount-"):
        # The hosted resolver's last mount was reported first at terminal inspection.
        mounts = [
            {
                "Type": "bind",
                "Source": "/owned" + destination,
                "Destination": destination,
                "Mode": "",
                "RW": True,
                "Propagation": "rprivate",
            }
            for destination in ("/modules", "/home", "/cache", "/tmp", "/output", "/work")
        ]
        before["Mounts"] = mounts
        actual["Mounts"] = deepcopy(mounts[-1:] + mounts[:-1])
        row = actual["Mounts"][0]
        match fault:
            case "mount-carrier":
                actual["Mounts"] = {}
            case "mount-row-before":
                before["Mounts"][0] = None
            case "mount-missing-key":
                del row["Destination"]
            case "mount-key-type":
                row["Destination"] = 1
            case "mount-relative":
                row["Destination"] = "work"
            case "mount-root":
                row["Destination"] = "/"
            case "mount-nul":
                row["Destination"] = "/work\0"
            case "mount-double-leading":
                row["Destination"] = "//work"
            case "mount-empty-component":
                row["Destination"] = "/work//cache"
            case "mount-trailing":
                row["Destination"] = "/work/"
            case "mount-dot":
                row["Destination"] = "/work/."
            case "mount-dot-dot":
                row["Destination"] = "/work/cache/.."
            case "mount-duplicate-before-self":
                before["Mounts"].append(deepcopy(mounts[0]))
                actual = before
                attempted = None
            case "mount-duplicate-after":
                actual["Mounts"].append(deepcopy(row))
            case "mount-membership":
                row["Destination"] = "/different"
            case "mount-source":
                row["Source"] = "/foreign/work"
            case "mount-rw-type":
                row["RW"] = 1
            case "mount-extra-field":
                row["Extra"] = True
    snapshot = json.dumps([before, actual], sort_keys=True)
    if message is None:
        runtime_surface.validate_caddy_metadata_custody(before, actual, started_id=attempted)
        runtime_surface.validate_caddy_metadata_custody(before, before, started_id=None)
    else:
        with pytest.raises((ValueError, RuntimeError), match=message):
            runtime_surface.validate_caddy_metadata_custody(before, actual, started_id=attempted)
    assert json.dumps([before, actual], sort_keys=True) == snapshot


def _repair_subject_fixture() -> tuple[dict[str, str], dict[str, Any]]:
    """Keep the simulated Git subject and the native history reader in the same epoch."""
    from scripts.ci import fetch_docker_source_artifacts as fetch

    active = fetch._alertmanager_accepted_producer()
    if active == fetch._ALERT_HISTORICAL_C10:
        # Both older consumer suites explicitly select C10. Their same-source
        # API doubles use synthetic coordinates, never real 0.34.2 receipts.
        selected = active
        qualification, support = "901/1901", "902/1902"
    else:
        # Keep the original 0.34.2 receipts in these simulated histories.
        # Check later producers with the reader's existing epoch selector.
        assert (
            active == fetch._ALERT_HISTORICAL_0342
            or fetch._alertmanager_repair_epoch(active) is not None
        )
        selected = fetch._ALERT_HISTORICAL_0342
        qualification, support = "43808505545/14199242996", "43810186398/14200227448"
    return {
        "source": selected["source"],
        "q": qualification,
        "s": support,
        "c": f'{selected["run"]}/{selected["artifact"]}',
        "zip": "sha256:" + selected["zip_sha256"],
        "manifest": selected["graph"]["manifest"]["digest"],
    }, selected


class _DispatchNativeFixture:
    """Native response and ZIP fixtures. No network, actual credentials or registered GitHub runs."""

    def __init__(
        self, pr: dict[str, Any], material: dict[str, str], fault: str | None = None
    ) -> None:
        self.pr, self.material, self.fault = pr, material, fault
        self.repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
        self.actor = {"id": 169792616, "login": "Katsiarynakavaleuskaya", "type": "User"}
        self.records: dict[int, tuple[dict[str, Any], dict[str, Any], dict[str, Any], bytes]] = {}
        self.lists = 0
        self.live_id = 73
        self.subject, self.original = _repair_subject_fixture()

    def projection(
        self,
        run: int = 73,
        action: str = "candidate-D",
        started: str = "2026-01-01T00:00:00Z",
        producer: int = 73,
    ) -> dict[str, str]:
        material = self.material
        return {
            **material,
            "action": action,
            "input": runtime_surface.publisher_repair_input(material, action),
            "run": str(run),
            "job": str(run + 1000),
            "started": started,
            "source_horizon": "2099-01-01T00:00:00Z",
            "expires": runtime_surface._publisher_utc(
                runtime_surface._publisher_time(started) + runtime_surface._REPAIR_WINDOW
            ),
            "producer_run": str(producer),
        }

    def add(self, projection: dict[str, str], *, active: bool = False) -> None:
        import io
        import zipfile
        from datetime import datetime, timedelta

        r = int(projection["run"])
        w = projection["callers"]
        created = projection["started"]
        action = projection["action"]

        def later(minutes: int) -> str:
            return (
                datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ") + timedelta(minutes=minutes)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")

        steps = []

        def step(name: str, muted: bool = False) -> None:
            i = len(steps) + 1
            steps.append(
                {
                    "name": name,
                    "number": i,
                    "status": "completed",
                    "conclusion": "skipped" if muted else "success",
                    "started_at": None if muted else later(i),
                    "completed_at": None if muted else later(i),
                }
            )

        step("Admit existing Caddy producer or exact retained subject")
        step("Verify delegated publisher repair input", self.fault == "skipped-input")
        step("Download original retained Caddy candidate", action != "contract")
        step("Import and bind exact retained Caddy candidate", action != "contract")
        step("Charge Build source-patched Caddy candidate budget", action != "candidate-D")
        step("Build source-patched Caddy candidate", action != "candidate-D")
        step(
            "Decide source-qualified Caddy inventory and current native controls",
            self.fault == "skipped-decision",
        )
        step("Upload Caddy contract evidence", self.fault == "skipped-upload")
        step("Verify published repair evidence transport")
        run = {
            "id": r,
            "run_attempt": 1,
            "head_branch": self.pr["head"]["ref"],
            "head_sha": w,
            "workflow_id": 196310935,
            "path": ".github/workflows/frontend-ci.yml",
            "event": "workflow_dispatch",
            "repository": self.repo,
            "head_repository": self.repo,
            "actor": self.actor,
            "triggering_actor": self.actor,
            "created_at": created,
            "run_started_at": created,
            "status": "in_progress" if active else "completed",
            "conclusion": None if active else "success",
        }
        job = {
            "id": r + 1000,
            "run_id": r,
            "run_attempt": 1,
            "head_sha": w,
            "head_branch": run["head_branch"],
            "name": "caddy-contract",
            "started_at": created,
            "completed_at": None if active else later(9),
            "status": run["status"],
            "conclusion": run["conclusion"],
            "steps": steps,
        }
        bound = dict(projection)
        if action == "candidate-D":
            bound.update(producer_run=str(r), producer_head=w)
        elif not active:
            old = self.records[int(projection["producer_run"])]
            bound.update(
                producer_head=old[0]["head_sha"],
                producer_artifact=str(old[2]["id"]),
                producer_digest=old[2]["digest"],
            )
        runtime_raw = b'{"fixture":"successful checked runtime"}'
        strict = b'{"native":"strict report"}'
        decision = {
            "current_head": w,
            "publisher_dispatch": bound,
            "decision": "source_CVE116587_correction_with_unsuppressed_scan",
            "CD_release_accepted": False,
            "runtime_observation_sha256": hashlib.sha256(runtime_raw).hexdigest(),
            "image": "sha256:" + "1" * 64,
            "strict_conversion": {"native_exit": 0, "sha256": hashlib.sha256(strict).hexdigest()},
        }
        if self.fault == "missing-projection":
            del decision["publisher_dispatch"]
        inputs = {"fixture": "exact"}
        admission = {
            "mode": "build" if action == "candidate-D" else "reuse",
            "current_head": w,
            "current_run_id": r,
            "current_run_attempt": 1,
            "source_pr": self.pr["number"],
            "publisher_repair": {
                key: v
                for key, v in bound.items()
                if key
                not in ("producer_run", "producer_head", "producer_artifact", "producer_digest")
            },
            "inputs": inputs,
        }
        if action == "candidate-D":
            admission["publisher_repair"]["producer_run"] = str(r)
        if self.fault == "changed-admission":
            admission["publisher_repair"]["input"] = "replaced technical operand"
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w", compression=zipfile.ZIP_DEFLATED) as z:
            decision_raw = json.dumps(decision).encode()
            z.writestr("source-decision.json", decision_raw)
            z.writestr("strict-control.raw.json", strict)
            z.writestr("loaded-runtime/observation.json", runtime_raw)
            z.writestr(
                "controls/native-controls.json",
                json.dumps({"cleanup": self.fault != "cleanup-failed"}),
            )
            if action == "candidate-D":
                tar = b"synthetic test image bytes"
                manifest = {
                    "producer_run_id": r,
                    "producer_run_attempt": 1,
                    "producer_head": w,
                    "inputs": inputs,
                    "image_config_id": decision["image"],
                    "archive_bytes": len(tar),
                    "archive_sha256": hashlib.sha256(tar).hexdigest(),
                    "source_decision_sha256": hashlib.sha256(decision_raw).hexdigest(),
                }
                z.writestr("candidate.json", json.dumps(manifest))
                z.writestr(
                    "candidate.docker.tar",
                    tar if self.fault != "wrong-image-bytes" else b"?" * len(tar),
                )
            elif not active:
                prior = {
                    "run_id": int(bound["producer_run"]),
                    "head": bound["producer_head"],
                    "artifact": {
                        "id": int(bound["producer_artifact"]),
                        "digest": bound["producer_digest"],
                    },
                    "git_inputs": inputs,
                }
                admission["producer"] = prior
                z.writestr("original-producer.json", json.dumps(prior))
            z.writestr("admission.json", json.dumps(admission))
        archive = raw.getvalue()
        artifact = {
            "id": r + 10000,
            "name": "caddy-contract-evidence.zip",
            "created_at": later(8),
            "expires_at": "2099-01-02T00:00:00Z",
            "expired": False,
            "size_in_bytes": len(archive),
            "digest": "sha256:" + hashlib.sha256(archive).hexdigest(),
            "workflow_run": {
                "id": r,
                "head_sha": w,
                "repository_id": 1043311030,
                "head_repository_id": 1043311030,
            },
        }
        self.records[r] = (run, job, artifact, archive)

    def read(self, path: str) -> Any:
        from copy import deepcopy
        import re

        if path == f"/pulls/{self.pr['number']}":
            return deepcopy(self.pr)
        if path == "/git/ref/heads/" + self.pr["head"]["ref"]:
            return {
                "ref": "refs/heads/" + self.pr["head"]["ref"],
                "object": {"type": "commit", "sha": self.pr["head"]["sha"]},
            }
        if path == "/actions/workflows/frontend-ci.yml":
            return {"id": 196310935, "path": ".github/workflows/frontend-ci.yml"}
        if path == "/actions/workflows/cd.yml":
            return {"id": 123, "path": ".github/workflows/cd.yml"}
        for label, name, job_name in (
            ("q", "alertmanager-module-qualification", "alertmanager-module-qualification"),
            ("s", "alertmanager-input-inspection", "alertmanager-input-inspection"),
            ("c", "alertmanager-candidate", "alertmanager-candidate-build"),
        ):
            run, artifact = map(int, self.subject[label].split("/"))
            rev = self.subject["source"]
            branch = "codex/dependency-alertmanager-remediation"
            if path == f"/actions/artifacts/{artifact}":
                return {
                    "id": artifact,
                    "name": f"{name}-{run}-1",
                    "expired": False,
                    "expires_at": "2099-01-01T00:00:00Z",
                    "digest": (
                        self.subject["zip"]
                        if label == "c" and self.fault != "wrong-original-C"
                        else "sha256:" + "f" * 64
                    ),
                    "workflow_run": {
                        "id": run,
                        "head_sha": (
                            "f" * 40
                            if (label, self.fault)
                            in (("q", "wrong-original-Q"), ("s", "wrong-original-S"))
                            else rev
                        ),
                        "head_branch": branch,
                        "repository_id": 1043311030,
                        "head_repository_id": 1043311030,
                    },
                }
            attempt = f"/actions/runs/{run}/attempts/1"
            if path == attempt:
                return {
                    "id": run,
                    "event": "workflow_dispatch",
                    "run_attempt": 1,
                    "head_sha": rev,
                    "head_branch": branch,
                    "workflow_id": 123,
                    "path": ".github/workflows/cd.yml",
                    "repository": self.repo,
                    "head_repository": self.repo,
                    "status": "completed",
                    "conclusion": "success",
                }
            if path == attempt + "/jobs?per_page=100&page=1":
                return {
                    "total_count": 1,
                    "jobs": [
                        {
                            "id": self.original["job"] if label == "c" else run,
                            "run_id": run,
                            "run_attempt": 1,
                            "head_sha": rev,
                            "name": job_name,
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ],
                }
        if path.startswith("/actions/workflows/frontend-ci.yml/runs?"):
            self.lists += 1
            head = re.search(r"head_sha=([0-9a-f]{40})", path).group(1)
            runs = [v[0] for v in self.records.values() if v[0]["head_sha"] == head]
            if self.fault == "list-drift" and self.lists % 2 == 0:
                runs = []
            listed = deepcopy(runs)
            if self.fault in (
                "first-wins-rerun",
                "first-wins-in-progress",
                "failed-first",
                "replacement-zip",
            ):
                for row in listed:
                    row.update(
                        run_attempt=2,
                        status=(
                            "in_progress" if self.fault == "first-wins-in-progress" else "completed"
                        ),
                        conclusion=(
                            None
                            if self.fault == "first-wins-in-progress"
                            else "success" if self.fault == "failed-first" else "failure"
                        ),
                        triggering_actor={"id": 19, "login": "subsequent", "type": "User"},
                    )
            return {"total_count": len(listed), "workflow_runs": listed}
        for r, (run, job, artifact, raw) in self.records.items():
            if path == f"/actions/runs/{r}":
                return deepcopy(run)
            if path == f"/actions/runs/{r}/attempts/1":
                if self.fault == "failed-first":
                    return {**run, "status": "completed", "conclusion": "failure"}
                return None if self.fault == "missing-attempt" else deepcopy(run)
            if path == f"/actions/runs/{r}/attempts/1/jobs?per_page=100&page=1":
                native_job = deepcopy(job)
                if self.fault == "missing-job-attempt":
                    del native_job["run_attempt"]
                return {"total_count": 1, "jobs": [native_job]}
            if path == f"/actions/runs/{r}/artifacts?per_page=100&page=1":
                artifacts = [] if self.fault == "missing-artifact" else [deepcopy(artifact)]
                if self.fault == "replacement-zip":
                    artifacts[0].update(id=27, created_at="2026-02-01T00:00:00Z")
                if self.fault == "short-retention":
                    artifacts[0]["expires_at"] = "2098-12-31T23:59:59.999999Z"
                return {"total_count": len(artifacts), "artifacts": artifacts}
            if path == f"/actions/artifacts/{artifact['id']}":
                return deepcopy(artifact)
            if path == f"/actions/artifacts/{artifact['id']}/zip":
                return raw + b"stale" if self.fault == "wrong-archive" else raw
        raise KeyError(path)


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("main-advanced", "publisher_repair_live_base"),
        ("reused-branch", None),
        ("two-open-PRs", "Caddy transition PR lookup is ambiguous"),
        ("closed-only", "Caddy observation requires one exact accepted PR or main merge"),
        ("closed-open-response", "Caddy corrective PR listing changed"),
        ("stale-listed-PR", "Caddy corrective PR listing changed"),
        ("wrong-sender", "publisher_repair_actual_dispatch_input"),
        ("wrong-input", "publisher_repair_actual_dispatch_input"),
        ("wrong-trigger", "publisher_repair_live_native_dispatch"),
        ("wrong-archive", "publisher_repair_native_artifact_bytes"),
        ("missing-artifact", "publisher_repair_missing_native_artifact"),
        ("missing-projection", "publisher_repair_missing_checked_input_record"),
        ("wrong-image-bytes", "publisher_repair_retained_build_bytes"),
        ("cleanup-failed", "publisher_repair_retained_native_decision"),
        ("changed-admission", "publisher_repair_archived_admission_differs"),
        ("skipped-decision", "publisher_repair_positive_native_step"),
        ("skipped-upload", "publisher_repair_positive_native_step"),
        ("skipped-input", None),
        ("missing-attempt", "publisher_repair_missing_native_attempt"),
        ("missing-job-attempt", "publisher_repair_attempt_job_identity"),
        ("list-drift", "declared_data_"),
        ("competing", "publisher_repair_competing_dispatches"),
        ("wrong-subject", "publisher_repair_terminal_subject_or_input"),
        ("stale-only", None),
        ("legitimate-renewal", None),
        ("prior-W-exact-inputs", None),
        ("expired", None),
        ("late-original-import", None),
        ("first-wins-rerun", None),
        ("first-wins-in-progress", None),
        ("failed-first", None),
        ("replacement-zip", "publisher_repair_missing_native_artifact"),
        ("short-retention", "publisher_repair_evidence_lifetime"),
        ("second-build", "publisher_repair_duplicate_spent_build"),
    ],
)
def test_delegated_caddy_dispatch_live_and_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None, diagnostic: str | None
) -> None:
    from datetime import datetime, timezone
    from scripts.ci.prometheus_source_image import QualificationError

    subject, _ = _repair_subject_fixture()
    b, k, w = "1" * 40, "2" * 40, "3" * 40
    material = {"pr": "81", "base": b, "controller": k, "callers": w, **subject}
    repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    pr = {
        "number": 81,
        "created_at": "2025-12-31T00:00:00Z",
        "state": "open",
        "merged": False,
        "head": {"sha": w, "ref": "repair/selected", "repo": repo},
        "base": {"sha": b, "ref": "main", "repo": repo},
    }
    api = _DispatchNativeFixture(pr, material)
    projection = api.projection()
    api.add(projection, active=True)
    for key, val in {
        "GITHUB_RUN_ID": "73",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_SHA": w,
        "GITHUB_SHA": w,
        "GITHUB_JOB": "caddy-contract",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_ACTOR_ID": "169792616",
        "GITHUB_ACTOR": "Katsiarynakavaleuskaya",
        "GITHUB_REF": "refs/heads/repair/selected",
        "GITHUB_WORKFLOW_REF": runtime_surface.CADDY_REPOSITORY
        + "/.github/workflows/frontend-ci.yml@refs/heads/repair/selected",
    }.items():
        monkeypatch.setenv(key, val)
    event_path = tmp_path / "event.json"

    def event(proj: dict[str, str]) -> None:
        event_path.write_text(
            json.dumps(
                {
                    "repository": api.repo,
                    "ref": "repair/selected",
                    "inputs": {
                        "caddy_action": proj["action"],
                        "caddy_source_sha": proj["input"] if fault != "wrong-input" else w,
                    },
                    "sender": {**api.actor, "id": 1} if fault == "wrong-sender" else api.actor,
                }
            )
        )

    event(projection)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    main_reads = 0
    looked_up = False

    def read(path: str) -> Any:
        nonlocal main_reads, looked_up
        if path == f"/commits/{w}?per_page=100&page=1":
            return {
                "sha": w,
                "parents": [{"sha": k}],
                "files": [
                    {"filename": f".github/workflows/{name}.yml", "status": "modified"}
                    for name in ("ci", "cd")
                ],
            }
        if path == "/git/ref/heads/main":
            main_reads += 1
            sha = "f" * 40 if main_reads > 1 and fault == "main-advanced" else b
            return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": sha}}
        query = "&head=Katsiarynakavaleuskaya%3Arepair%2Fselected&base=main&per_page=2"
        if path in ("/pulls?state=open" + query, "/pulls?state=all" + query):
            looked_up = True
            rows = [pr]
            if fault == "stale-listed-PR":
                return [{**pr, "head": {**pr["head"], "sha": "e" * 40}}]
            if fault == "closed-open-response":
                return [{**pr, "state": "closed"}]
            closed = {**pr, "number": 79, "state": "closed"}
            if fault == "reused-branch":
                rows.insert(0, closed)
            elif fault == "two-open-PRs":
                rows.append({**pr, "number": 80})
            elif fault == "closed-only":
                rows = [closed]
            return [
                row for row in rows if row["state"] == "open" or path.startswith("/pulls?state=all")
            ]
        return api.read(path)

    monkeypatch.setattr(runtime_surface, "_publisher_repair_material", lambda *a: None)

    def accepted_source(
        _read: Any, _b: str, _k: str, _w: str, horizons: list[datetime]
    ) -> dict[str, str]:
        horizons.extend([runtime_surface._publisher_time("2099-01-01T00:00:00Z")] * 3)
        return subject

    monkeypatch.setattr(runtime_surface, "_publisher_input_source", accepted_source)
    clock_day = 1

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(
                2026,
                1,
                clock_day,
                3,
                tzinfo=timezone.utc,
            )

    monkeypatch.setattr(runtime_surface, "datetime", Clock)

    def exercise() -> None:
        nonlocal clock_day
        if fault == "wrong-trigger":
            api.records[73][0]["triggering_actor"] = {**api.actor, "id": 3}
        live = runtime_surface.publisher_repair_dispatch(read, pr, current_event=True)
        if fault == "main-advanced":
            return  # Only the first live admission may satisfy this rejection check.
        assert live == projection
        if fault in (
            None,
            "stale-listed-PR",
            "reused-branch",
            "two-open-PRs",
            "closed-only",
            "closed-open-response",
        ):
            actual = runtime_surface.caddy_bound_pr(read, w)
            assert looked_up and actual == {**pr, "publisher_repair": live}
        state = {"source_pr": 81, "current_head": w, "publisher_repair": live, "mode": "build"}
        assert runtime_surface.verify_caddy_dispatch_projection(state) == {
            **projection,
            "producer_head": w,
        }
        if fault in (
            "legitimate-renewal",
            "prior-W-exact-inputs",
            "expired",
            "second-build",
            "late-original-import",
        ):
            clock_day = 3
        api.fault = fault
        if fault == "wrong-subject":
            projection["manifest"] = "sha256:" + "f" * 64
        if fault in ("stale-only", "prior-W-exact-inputs"):
            projection["callers"] = "4" * 40
        api.add(projection)
        if fault == "late-original-import":
            api.records[73][1]["completed_at"] = "2026-01-02T01:00:00Z"
        if fault == "competing":
            other = api.projection(
                74, action="contract", started="2026-01-01T01:00:00Z", producer=73
            )
            other["manifest"] = "sha256:" + "f" * 64
            api.add(other)
        if fault in (
            "legitimate-renewal",
            "prior-W-exact-inputs",
            "second-build",
            "late-original-import",
        ):
            action = "candidate-D" if fault == "second-build" else "contract"
            renewal = api.projection(74, action=action, started="2026-01-03T00:00:00Z")
            api.add(renewal, active=True)
            event(renewal)
            monkeypatch.setenv("GITHUB_RUN_ID", "74")
            result = runtime_surface.publisher_repair_dispatch(read, pr, current_event=True)
            assert result == {key: value for key, value in renewal.items() if key != "producer_run"}
            original_run, _, artifact, _ = api.records[73]
            bound = runtime_surface.verify_caddy_dispatch_projection(
                {
                    **state,
                    "publisher_repair": result,
                    "mode": "reuse",
                    "inputs": {"fixture": "exact"},
                    "producer": {
                        "run_id": 73,
                        "run_attempt": 1,
                        "head": original_run["head_sha"],
                        "artifact": artifact,
                        "git_inputs": {"fixture": "exact"},
                    },
                }
            )
            assert (
                bound["producer_run"] == "73" and bound["producer_head"] == original_run["head_sha"]
            )
            api.add(bound)
        terminal = runtime_surface.publisher_repair_dispatch(read, pr)
        if fault in ("skipped-input", "stale-only", "expired", "failed-first"):
            assert terminal is None
        else:
            assert terminal is not None and terminal["producer_run"] == "73"
            assert terminal["run"] == (
                "74"
                if fault in ("legitimate-renewal", "prior-W-exact-inputs", "late-original-import")
                else "73"
            )

    if diagnostic:
        with pytest.raises((QualificationError, ValueError), match=diagnostic):
            exercise()
        if fault == "main-advanced":
            assert main_reads == 2 and pr["base"]["sha"] == b and api.lists == 2
        if fault in ("stale-listed-PR", "two-open-PRs", "closed-only", "closed-open-response"):
            assert looked_up
    else:
        exercise()


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "unrelated-removal",
        "single-wrapper",
        "changed-verification",
        "extra-wrapper-edit",
        "wrong-old-pin",
    ],
)
def test_native_baseline_prunes_only_two_authenticated_public_pins(fault: str | None) -> None:
    import base64
    from copy import deepcopy
    from typing import Any
    from scripts.ci.prometheus_source_image import QualificationError

    objects: dict[str, bytes] = {}

    def blob(raw: bytes) -> str:
        oid = hashlib.sha1(
            b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
        ).hexdigest()
        objects[oid] = raw
        return oid

    def read(path: str) -> dict[str, Any]:
        oid = path.rsplit("/", 1)[1]
        raw = objects[oid]
        return {
            "sha": oid,
            "size": len(raw),
            "encoding": "base64",
            "content": base64.b64encode(raw).decode(),
        }

    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    old, new = b"original test helper", b"reviewed test helper"
    changed = {helper: (blob(old), blob(new))}
    old_digest, new_digest = hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()
    fingerprint = hashlib.sha1(old_digest.encode(), usedforsecurity=False).hexdigest()
    baseline: dict[str, Any] = {
        "version": "synthetic",
        "generated_at": "2026-01-01T00:00:00Z",
        "results": {},
    }
    target = deepcopy(baseline)
    for path in ("scripts/deploy.sh", "scripts/deploy_production.sh"):
        before = f'ALERTMANAGER_CONTRACT_HELPER_SHA256="{old_digest}"\n'.encode()
        after = f'ALERTMANAGER_CONTRACT_HELPER_SHA256="{new_digest}"  # pragma: allowlist secret - public AM helper SHA-256\n'.encode()
        if fault == "extra-wrapper-edit":
            after += b"echo unrelated\n"
        if fault == "wrong-old-pin":
            before = before.replace(old_digest.encode(), new_digest.encode())
        changed[path] = (blob(before), blob(after))
        retired = {
            "filename": path,
            "type": "Hex High Entropy String",
            "hashed_secret": fingerprint,
            "is_verified": False,
            "line_number": 1,
        }
        unrelated = {
            **retired,
            "hashed_secret": hashlib.sha256(b"unrelated synthetic finding").hexdigest(),
            "line_number": 2,
        }
        baseline["results"][path] = [retired, unrelated]
        target["results"][path] = [deepcopy(unrelated)]
        if fault == "single-wrapper" and path == "scripts/deploy.sh":
            target["results"][path].append(deepcopy(retired))
        if fault == "changed-verification":
            target["results"][path][0]["is_verified"] = True
        if fault == "unrelated-removal":
            target["results"][path].clear()
    changed[".secrets.baseline"] = (
        blob(json.dumps(baseline).encode()),
        blob(json.dumps(target).encode()),
    )
    if fault is None:
        runtime_surface._publisher_baseline_change(read, changed)
    else:
        with pytest.raises(
            QualificationError, match="publisher_repair_baseline_finding_or_policy_changed"
        ):
            runtime_surface._publisher_baseline_change(read, changed)


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("old-event", "publisher_repair_original_event_after_dispatch"),
        ("wrong-source", "publisher_repair_original_event_after_dispatch"),
        ("queued", None),
        ("attempt-queued", None),
        ("original-queued", None),
        ("queued-CD", None),
        ("queued-Caddy-final", None),
        *(
            (case, "publisher_repair_actual_job_after_dispatch")
            for case in (
                "terminal-parent",
                "unknown-parent",
                "concluded-original",
                "missing-conclusion",
                "superseded-attempt",
                "missing-job",
                "queued-job",
                "failed-job",
                "unknown-job",
                "closed-job",
                "job-conclusion",
                "job-no-start",
                "job-other-branch",
                "no-steps",
                "wrong-active-step",
                "two-active",
                "duplicated-step",
                "queued-step",
                "step-before-job",
                "step-at-expiry",
                "skipped-step",
                "step-finished",
                "step-no-start",
                "bool-step-number",
                "untrusted-status",
            )
        ),
        ("expired-job", "publisher_repair_actual_job_after_dispatch"),
        ("missing-job-attempt", "publisher_repair_attempt_job_identity"),
    ],
)
def test_am_pr_read_starts_after_terminal_delegated_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fault: str | None,
    diagnostic: str | None,
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    w = "9" * 40
    repo = {"id": 1043311030}
    receipt = {
        "created": "2026-01-01T00:09:00Z",
        "expires": "2026-01-02T00:00:00Z",
        "base": "1" * 40,
    }
    workflow, job_name = {
        "queued-CD": ("cd.yml", "prometheus-image-security-pr"),
        "queued-Caddy-final": ("frontend-ci.yml", "caddy-contract"),
    }.get(fault or "", ("ci.yml", "lint"))
    step_name = (
        "Decide source-qualified Caddy inventory and current native controls"
        if job_name == "caddy-contract"
        else "Prepare exact AM subject before material execution"
    )
    run = {
        "id": 22,
        "run_attempt": 2,
        "workflow_id": 12,
        "path": ".github/workflows/" + workflow,
        "event": "pull_request",
        "head_sha": w,
        "head_branch": "fixture/authorized-repair",
        "repository": repo,
        "head_repository": repo,
        "status": (
            "in_progress"
            if fault
            in (
                None,
                "original-queued",
                "old-event",
                "wrong-source",
                "expired-job",
                "missing-job-attempt",
            )
            else "queued"
        ),
        "conclusion": None,
        "run_started_at": "2026-01-01T01:00:00Z",
    }
    event = {
        **run,
        "created_at": "2026-01-01T00:08:59Z" if fault == "old-event" else "2026-01-01T00:30:00Z",
    }
    if fault == "wrong-source":
        event["head_sha"] = "0" * 40
    job = {
        "id": 32,
        "name": job_name,
        "head_branch": run["head_branch"],
        "conclusion": None,
        "completed_at": None,
        "steps": [
            {
                "number": 8,
                "name": step_name,
                "status": "in_progress",
                "conclusion": None,
                "started_at": "2026-01-01T01:00:07Z",
                "completed_at": None,
            }
        ],
        "head_sha": w,
        "run_id": 22,
        "run_attempt": 2,
        "status": "in_progress",
        "started_at": "2026-01-02T00:00:00Z" if fault == "expired-job" else "2026-01-01T01:00:05Z",
    }
    if fault == "missing-job-attempt":
        del job["run_attempt"]
    if fault == "original-queued":
        event["status"] = "queued"
    if fault == "attempt-queued":
        event["status"] = "in_progress"
    if fault == "terminal-parent":
        run["status"], run["conclusion"] = "completed", "cancelled"
    if fault == "unknown-parent":
        event["status"] = "requested"
    if fault == "concluded-original":
        event["conclusion"] = "failure"
    if fault == "missing-conclusion":
        del run["conclusion"]
    if fault == "superseded-attempt":
        event["run_attempt"] = 3
    job.update(
        {
            "queued-job": {"status": "queued"},
            "failed-job": {"status": "completed", "conclusion": "failure"},
            "unknown-job": {"status": "requested"},
            "closed-job": {"completed_at": run["run_started_at"]},
            "job-conclusion": {"conclusion": "cancelled"},
            "job-no-start": {"started_at": None},
            "job-other-branch": {"head_branch": "unrelated/topic"},
            "untrusted-status": {"status": "PRIVATE-UNTRUSTED"},
        }.get(fault or "", {})
    )
    step = job["steps"][0]
    step.update(
        {
            "wrong-active-step": {"name": "unrelated step"},
            "queued-step": {"status": "queued"},
            "step-before-job": {"started_at": "2026-01-01T00:59:59Z"},
            "step-at-expiry": {"started_at": receipt["expires"]},
            "skipped-step": {"conclusion": "skipped"},
            "step-finished": {"completed_at": step["started_at"]},
            "step-no-start": {"started_at": None},
            "bool-step-number": {"number": True},
        }.get(fault or "", {})
    )
    if fault == "two-active":
        job["steps"].append({**step, "number": 9, "name": "different active step"})
    if fault == "duplicated-step":
        job["steps"].append({**step, "number": 9, "status": "queued"})
    if fault == "no-steps":
        del job["steps"]
    for key, value in {
        "GITHUB_RUN_ID": "22",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_JOB": job_name,
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_WORKFLOW_SHA": w,
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_REF": "refs/pull/81/merge",
        "GITHUB_WORKFLOW_REF": runtime_surface.CADDY_REPOSITORY
        + "/.github/workflows/"
        + workflow
        + "@refs/pull/81/merge",
    }.items():
        monkeypatch.setenv(key, value)

    def read(path: str) -> Any:
        return {
            "/actions/runs/22/attempts/2": run,
            "/actions/runs/22": event,
            "/actions/workflows/" + workflow: {"id": 12, "path": ".github/workflows/" + workflow},
            "/actions/runs/22/attempts/2/jobs?per_page=100&page=1": {
                "total_count": 0 if fault == "missing-job" else 1,
                "jobs": [] if fault == "missing-job" else [job],
            },
        }[path]

    def verify() -> None:
        if job_name == "caddy-contract":
            runtime_surface.publisher_repair_run(
                read, receipt, w, workflow, job_name, current_step=step_name
            )
        else:
            runtime_surface.publisher_repair_run(read, receipt, w, workflow, job_name)

    if diagnostic:
        with pytest.raises(QualificationError, match="^" + diagnostic + "$"):
            verify()
        if diagnostic == "publisher_repair_actual_job_after_dispatch":
            log = capsys.readouterr().err
            assert "PRIVATE-UNTRUSTED" not in log
            flags = json.loads(log.removeprefix("Publisher repair current job rejected "))
            assert (flags["run"], flags["attempt"], flags["job_id"]) == (
                22,
                2,
                None if fault == "missing-job" else 32,
            )
            assert all(
                type(value) is bool
                for key, value in flags.items()
                if key not in {"run", "attempt", "job_id"}
            )
    else:
        verify()


def test_repair_native_wire_precision_and_fixed_dispatch_vector() -> None:
    from datetime import datetime, timezone
    from scripts.ci.prometheus_source_image import QualificationError

    timestamp = runtime_surface._publisher_time
    assert timestamp("2020-01-20T09:42:40.000-08:00") == datetime(
        2020, 1, 20, 17, 42, 40, tzinfo=timezone.utc
    )
    assert timestamp("2026-01-01T03:00:00.000001+03:00") > timestamp("2026-01-01T00:00:00Z")
    assert timestamp("2026-01-01T00:00:00.999999Z") < timestamp("2026-01-01T01:00:01+01:00")
    for invalid in (
        "2026-01-01T00:00:00",
        "2026-01-01T00:00:00-00:00",
        "2026-02-30T00:00:00Z",
        "2026-01-01T00:00:00.0000009Z",
        "2026-01-01T00:00:00+02:60",
    ):
        with pytest.raises(
            (ValueError, QualificationError), match="publisher_repair_native_timestamp"
        ):
            timestamp(invalid)
    # Independently recorded public coordinates and exact operand of GitHub dispatch 44938910620.
    material = {
        "pr": "2503",
        "base": "b96c7f66767d314e2952ea8180a7a3b499c16fce",  # pragma: allowlist secret - public Git commit
        "controller": "47dcc127c37e825fce3df5d188d684c560062324",  # pragma: allowlist secret - public Git commit
        "callers": "3146f3ef72ba8cd9f2a8a7974665a6cc21ed0f4e",  # pragma: allowlist secret - public Git commit
        "source": "e91033b4528a83782de3e7dc1e73e6def398348a",  # pragma: allowlist secret - public Git commit
        "q": "43808505545/14199242996",
        "s": "43810186398/14200227448",
        "c": "43811981051/14202207192",
        "zip": "sha256:4d0a39d1d1a94d5ef16ee57036366e36f1a5782e5e430222055eb57b2ce56dbf",
        "manifest": "sha256:873bc6cfae14edcf9f2acf2d81f9863f98ee8f78623125a7e02642a66e3bbe27",
    }
    fixed = (
        "repair-v1:3146f3ef72ba8cd9f2a8a7974665a6cc21ed0f4e:"
        "d26b25e741692d042271af53f3300ecd458bfd98282b5931871bf0b46b9bb260"  # pragma: allowlist secret - public dispatch SHA-256
    )
    assert runtime_surface.publisher_repair_input(material, "candidate-D") == fixed
    assert (
        runtime_surface.publisher_repair_input(
            {**material, "zip": "sha256:" + "0" * 64}, "candidate-D"
        )
        != fixed
    )


@pytest.mark.parametrize(
    "fault,queries",
    [
        (None, 4),
        ("forward", 6),
        ("source-forward", 6),
        ("source-repeated", 6),
        ("source-changed-field", 4),
        ("source-reordered", 4),
        ("source-backward", 4),
        ("source-extra-filter", 4),
        ("time-only", 6),
        ("repeated", 6),
        ("backward", 4),
        ("new-terminal", 4),
        ("changed-field", 4),
        ("reordered", 4),
        ("missing-time", 4),
        ("jobs", 4),
    ],
)
def test_caddy_complete_two_page_workflow_lifecycle_evidence(
    fault: str | None, queries: int
) -> None:
    from copy import deepcopy

    path = (
        runtime_surface.CADDY_RUN_HISTORY_PATH
        if fault != "jobs"
        else "/actions/runs/1/jobs?filter=all"
    )
    if fault and fault.startswith("source-"):
        path = "/actions/workflows/frontend-ci.yml/runs?head_sha=" + "1" * 40
        fault = fault.removeprefix("source-")
        if fault == "extra-filter":
            path += "&branch=other"
    key = "jobs" if fault == "jobs" else "workflow_runs"
    initial = [
        {
            "id": i + 1,
            "head_sha": "1" * 40,
            "run_attempt": 1,
            "updated_at": "2026-01-01T00:00:00Z",
            "conclusion": None,
            "status": "queued",
        }
        for i in range(145)
    ]
    second = deepcopy(initial)
    if fault:
        second[115].update(status="in_progress", updated_at="2026-01-01T01:00:00.001+01:00")
    if fault == "time-only":
        second[115]["status"] = "queued"
    elif fault == "backward":
        initial[115]["status"] = "completed"
        initial[115]["conclusion"] = "success"
    elif fault == "new-terminal":
        initial[115].update(status="completed", conclusion="success")
        second[115].update(status="completed", conclusion="failure")
    elif fault == "changed-field":
        second[115]["head_sha"] = "2" * 40
    elif fault == "reordered":
        second[115], second[116] = second[116], second[115]
    elif fault == "missing-time":
        del second[115]["updated_at"]
    third = deepcopy(second)
    if fault == "repeated":
        third[115].update(status="completed", conclusion="success")
    reads = []

    def read(endpoint: str) -> dict[str, Any]:
        observation = len(reads) // 2
        page = len(reads) % 2 + 1
        assert endpoint == f"{path}&per_page=100&page={page}"
        reads.append(endpoint)
        return {
            "total_count": 145,
            key: deepcopy((initial, second, third)[observation][(page - 1) * 100 : page * 100]),
        }

    if fault in (None, "forward", "time-only"):
        assert runtime_surface.caddy_stable_pages(read, path, key, lambda _: 1) == second
    else:
        with pytest.raises(ValueError, match="Caddy API same-count inventory replacement"):
            runtime_surface.caddy_stable_pages(read, path, key, lambda _: 1)
    assert len(reads) == queries


@pytest.mark.parametrize("growth_at", [1, 2, 3])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "new-workflow",
        "new-repo",
        "wrong-order",
        "replaced-old-run",
        "incomplete-page",
        "duplicate",
        "fragment-drift",
        "unstable-recheck",
        "second-growth",
        "source-growth",
        "jobs",
    ],
)
def test_caddy_history_restart_requires_two_complete_unchanged_reads(
    growth_at: int, fault: str | None
) -> None:
    """A competing run can move the page boundary before either traversal finishes."""
    from copy import deepcopy

    def run(number: int) -> dict[str, Any]:
        return {
            "id": number + 7000,
            "run_number": number,
            "workflow_id": 196310935,
            "repository": {"id": 1043311030, "full_name": "Katsiarynakavaleuskaya/PulsePlate"},
            "path": ".github/workflows/frontend-ci.yml",
            "head_sha": "c" * 40,
            "status": "in_progress",
            "conclusion": None,
            "updated_at": "2026-12-19T10:12:00Z",
        }

    original = [run(i) for i in range(145, 0, -1)]
    current = [run(147), run(146), *deepcopy(original)]
    if fault == "new-workflow":
        current[0]["workflow_id"] += 1
    elif fault == "new-repo":
        current[0]["repository"]["id"] += 1
    elif fault == "wrong-order":
        current[0], current[1] = current[1], current[0]
    elif fault == "replaced-old-run":
        current[23]["head_sha"] = "d" * 40
    elif fault == "duplicate":
        current[1]["id"] = current[0]["id"]
    history = runtime_surface.CADDY_RUN_HISTORY_PATH
    path = "/actions/runs/81/jobs?filter=all" if fault == "jobs" else history
    if fault == "source-growth":
        path = "/actions/workflows/frontend-ci.yml/runs?head_sha=" + "c" * 40
    key = "jobs" if fault == "jobs" else "workflow_runs"
    reads: list[str] = []
    budget: list[float] = []
    expected = 8 if growth_at == 3 else 6

    def remaining(value: float) -> float:
        budget.append(value)
        return 5.0

    def read(endpoint: str) -> dict[str, Any]:
        index = len(reads)
        assert index < expected
        page = index % 2 + 1
        assert endpoint == f"{path}&per_page=100&page={page}"
        reads.append(endpoint)
        all_rows = original if index < growth_at else current
        if fault == "second-growth" and index > growth_at:
            all_rows = [run(148), *current]
        rows = deepcopy(all_rows[(page - 1) * 100 : page * 100])
        if fault == "incomplete-page" and index == growth_at:
            rows.pop()
        if fault == "fragment-drift" and index == growth_at:
            rows[10]["head_sha"] = "e" * 40
        if fault == "unstable-recheck" and index == expected - 1:
            rows[5]["status"] = "completed"
            rows[5]["conclusion"] = "success"
        return {"total_count": len(all_rows), key: rows}

    if fault is None:
        assert runtime_surface.caddy_stable_pages(read, path, key, remaining) == current
        assert len(reads) == expected
    else:
        with pytest.raises(ValueError, match="Caddy (API|duplicate)"):
            runtime_surface.caddy_stable_pages(read, path, key, remaining)
    assert budget == [1] * len(reads)


@pytest.mark.parametrize("interrupted_pass", [0, 1])
@pytest.mark.parametrize("regression", ["clock", "status"])
def test_caddy_prepend_rejects_intermediate_regression_in_overlapping_rows(
    interrupted_pass: int, regression: str
) -> None:
    """Two later matching reads cannot repair a backwards observation at a page break."""
    from copy import deepcopy

    old = [
        {
            "id": 7000 + number,
            "run_number": number,
            "workflow_id": 196310935,
            "repository": {"id": 1043311030, "full_name": "Katsiarynakavaleuskaya/PulsePlate"},
            "path": ".github/workflows/frontend-ci.yml",
            "head_sha": "a" * 40,
            "status": "completed",
            "conclusion": "success",
            "updated_at": "2026-12-19T10:12:00Z",
        }
        for number in range(145, 0, -1)
    ]
    new = [dict(old[0], run_number=146, id=7146), *old]
    reads: list[str] = []

    def read(endpoint: str) -> dict[str, Any]:
        attempt, page = divmod(len(reads), 2)
        reads.append(endpoint)
        if (attempt, page) < (interrupted_pass, 1):
            return {"total_count": len(old), "workflow_runs": old[page * 100 : (page + 1) * 100]}
        rows = deepcopy(new[page * 100 : (page + 1) * 100])
        if (attempt, page) == (interrupted_pass, 1):
            assert rows[0] == old[99]
            if regression == "status":
                rows[0].update(status="in_progress", conclusion=None)
            else:
                rows[0]["updated_at"] = "2026-12-19T10:11:59Z"
        return {"total_count": len(new), "workflow_runs": rows}

    with pytest.raises(ValueError, match="Caddy API history overlap changed"):
        runtime_surface.caddy_stable_pages(
            read, runtime_surface.CADDY_RUN_HISTORY_PATH, "workflow_runs", lambda _: 1
        )
    assert len(reads) == 2 * (interrupted_pass + 1)


@pytest.mark.parametrize(
    ("window_slack", "job_slack", "source_slack", "eligible"),
    [
        (1, 0, 60, True),
        (0, 0, 60, False),
        (-1, 0, 60, False),
        (1, -1, 60, False),
        (-479, -479, 60, False),
        (60, 0, 1, True),
        (60, 0, 0, False),
        (60, 0, -1, False),
        (60, 0, -11040, False),
    ],
)
def test_prebuild_covers_usable_output_before_absolute_expiry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    window_slack: int,
    job_slack: int,
    source_slack: int,
    eligible: bool,
) -> None:
    from datetime import datetime, timedelta, timezone

    import yaml
    from tests.test_caddy_deploy_provenance import _caddy_budget_fixture
    from scripts.ci.prometheus_source_image import QualificationError

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 1, 2, tzinfo=timezone.utc)

    workflow_path = Path(__file__).resolve().parents[1] / ".github/workflows/frontend-ci.yml"
    job = yaml.safe_load(workflow_path.read_bytes())["jobs"]["caddy-contract"]
    caps = {
        key.removeprefix("CADDY_PHASE_"): int(value)
        for key, value in job["env"].items()
        if key.startswith("CADDY_PHASE_")
    }
    build_idx = next(
        i
        for i, step in enumerate(job["steps"])
        if step["name"] == "Build source-patched Caddy candidate"
    )
    after_build = "\n".join(step.get("run", "") for step in job["steps"][build_idx + 1 :])
    for phase in ("SOURCE16", "FINAL_SUBJECT"):
        assert f'caddy_ci_phase("{phase}")' in after_build

    finished = {
        "SETUP",
        "COMPILER_BOOTSTRAP",
        "COMPILER_WORK",
        "COMPILER_CLEANUP",
        "METADATA_UPLOAD",
    }
    assert finished <= caps.keys()
    required = sum(value for phase, value in caps.items() if phase not in finished)
    clock_now = 20000.0
    monkeypatch.setattr(runtime_surface, "datetime", Clock)
    monkeypatch.setattr(runtime_surface.time, "monotonic", lambda: clock_now)
    for phase, cap in caps.items():
        monkeypatch.setenv("CADDY_PHASE_" + phase, str(cap))
    monkeypatch.setenv("GITHUB_RETENTION_DAYS", "90")
    expiry = Clock.now() + timedelta(seconds=required + window_slack)
    source_horizon = Clock.now() + timedelta(seconds=required + source_slack)
    state = _caddy_budget_fixture(tmp_path, monkeypatch)
    state["mode"] = "build"
    state["publisher_repair"] = {
        "started": runtime_surface._publisher_utc(expiry - timedelta(days=1)),
        "expires": runtime_surface._publisher_utc(expiry),
        "source_horizon": runtime_surface._publisher_utc(source_horizon),
    }
    state["budget"].update(
        started=clock_now - (sum(caps.values()) - required - job_slack),
        charged={phase: caps[phase] if phase in finished else 0 for phase in caps},
    )
    ledger = tmp_path / "caddy-admission/admission.json"
    ledger.write_text(json.dumps(state))
    if eligible:
        assert runtime_surface.caddy_ci_charge_action("BUILD") == caps["BUILD"]
    else:
        with pytest.raises(QualificationError, match="^publisher_repair_build_usable_window$"):
            runtime_surface.caddy_ci_charge_action("BUILD")
    budget = json.loads(ledger.read_bytes())["budget"]
    assert budget["charged"]["BUILD"] == (caps["BUILD"] if eligible else 0)
    assert ("BUILD" in budget["action_deadlines"]) is eligible


@pytest.mark.parametrize(
    ("requested", "native", "horizon", "diagnostic"),
    [
        ("90", "7", (20, 0), "publisher_repair_retention_horizon"),
        ("7", "90", (20, 0), "publisher_repair_retention_horizon"),
        ("90", "7", (7, 0), None),
        ("90", "7", (7, 1), "publisher_repair_retention_horizon"),
        ("90", "90", (20, 0), None),
        ("90", None, (20, 0), "publisher_repair_retention_days"),
        ("90", "0", (20, 0), "publisher_repair_retention_days"),
    ],
)
def test_caddy_repair_build_checks_run_native_retention_before_debit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    requested: str,
    native: str | None,
    horizon: tuple[int, int],
    diagnostic: str | None,
) -> None:
    from datetime import datetime, timedelta, timezone
    from scripts.ci.prometheus_source_image import QualificationError
    from tests.test_caddy_deploy_provenance import _caddy_budget_fixture

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(runtime_surface, "datetime", Clock)
    monkeypatch.setattr(runtime_surface.time, "monotonic", lambda: 20000.0)
    state = _caddy_budget_fixture(tmp_path, monkeypatch)
    state.update(
        mode="build",
        publisher_repair={
            "started": runtime_surface._publisher_utc(Clock.now()),
            "expires": runtime_surface._publisher_utc(Clock.now() + timedelta(days=1)),
            "source_horizon": runtime_surface._publisher_utc(
                Clock.now() + timedelta(days=horizon[0], microseconds=horizon[1])
            ),
        },
    )
    ledger = tmp_path / "caddy-admission/admission.json"
    ledger.write_text(json.dumps(state))
    monkeypatch.setenv("CADDY_REPAIR_RETENTION_DAYS", requested)
    if native is None:
        monkeypatch.delenv("GITHUB_RETENTION_DAYS", raising=False)
    else:
        monkeypatch.setenv("GITHUB_RETENTION_DAYS", native)
    if diagnostic is None:
        assert runtime_surface.caddy_ci_charge_action("BUILD") == 1800
    else:
        with pytest.raises(QualificationError, match=f"^{diagnostic}$"):
            runtime_surface.caddy_ci_charge_action("BUILD")
    budget = json.loads(ledger.read_bytes())["budget"]
    assert budget["charged"]["BUILD"] == (1800 if diagnostic is None else 0)
    assert ("BUILD" in budget["action_deadlines"]) is (diagnostic is None)


@pytest.mark.parametrize(
    "remaining,eligible", [(555, False), (600, False), (659, False), (660, True), (870, True)]
)
def test_caddy_upload_retains_actual_verification_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remaining: float, eligible: bool
) -> None:
    import os
    from tests.test_caddy_deploy_provenance import _caddy_budget_fixture

    now = 20000.0
    monkeypatch.setattr(runtime_surface.time, "monotonic", lambda: now)
    state = _caddy_budget_fixture(tmp_path, monkeypatch)
    caps = {
        key.removeprefix("CADDY_PHASE_"): int(value)
        for key, value in os.environ.items()
        if key.startswith("CADDY_PHASE_")
    }
    state["budget"].update(
        started=now + remaining - sum(caps.values()),
        charged={k: (0 if k in ("UPLOAD", "SAFETY") else v) for k, v in caps.items()},
    )
    ledger = tmp_path / "caddy-admission/admission.json"
    ledger.write_text(json.dumps(state))
    if eligible:
        assert runtime_surface.caddy_ci_charge_action("UPLOAD", 540, reserve=60) == 540
    else:
        with pytest.raises(
            ValueError, match="^Caddy complete action ceiling is unavailable: UPLOAD$"
        ):
            runtime_surface.caddy_ci_charge_action("UPLOAD", 540, reserve=60)
    budget = json.loads(ledger.read_bytes())["budget"]
    assert budget["charged"]["UPLOAD"] == (540 if eligible else 0)
    assert ("UPLOAD" in budget["action_deadlines"]) is eligible
    if eligible:
        now += 540 + 60  # Full uploader ceiling and the bounded scheduler handoff.
        with runtime_surface.caddy_ci_phase("UPLOAD") as verify:
            assert verify(float("inf")) == 60


@pytest.mark.parametrize(
    "name,mib",
    [
        ("source-decision.json", 2),
        ("admission.json", 2),
        ("controls/native-controls.json", 2),
        ("loaded-runtime/observation.json", 2),
        ("strict-control.raw.json", 32),
        ("candidate.json", 2),
        ("candidate.docker.tar", 512),
        ("original-producer.json", 2),
    ],
)
def test_caddy_repair_member_size_before_any_zip(tmp_path: Path, name: str, mib: int) -> None:
    import time
    from scripts.ci.prometheus_source_image import QualificationError

    source = tmp_path / "evidence"
    member = source / name
    member.parent.mkdir(parents=True)
    limit = mib * 1024**2
    runtime_surface._require_caddy_repair_member_size(name, limit)
    with pytest.raises(QualificationError, match="^publisher_repair_bounded_native_member$"):
        runtime_surface._require_caddy_repair_member_size(name, 0)
    with member.open("wb") as handle:
        handle.truncate(limit + 1)
    target = tmp_path / "caddy-contract-evidence.zip"
    # An exclusive target collision would otherwise fail first, before packaging.
    target.write_bytes(b"original")
    with pytest.raises(QualificationError, match="^publisher_repair_bounded_native_member$"):
        runtime_surface.pack_caddy_repair_evidence(source, target, time.monotonic() + 10)
    assert target.read_bytes() == b"original"


@pytest.mark.parametrize(
    ("action", "fault", "diagnostic"),
    [
        ("candidate-D", None, None),
        ("contract", None, None),
        ("ordinary", None, None),
        ("candidate-D", "directory", "publisher_repair_zip_directory_bound"),
        ("candidate-D", "wrong-image-bytes", "publisher_repair_retained_build_bytes"),
        ("candidate-D", "missing-strict", "publisher_repair_missing_checked_input_record"),
        ("contract", "cleanup-failed", "publisher_repair_retained_native_decision"),
        ("contract", "missing-original", "publisher_repair_missing_checked_input_record"),
    ],
)
def test_caddy_qualifying_upload_step_checks_same_zip_as_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    fault: str | None,
    diagnostic: str | None,
) -> None:
    import io
    import zipfile
    from scripts.ci.prometheus_source_image import QualificationError
    from tests.test_caddy_deploy_provenance import _caddy_budget_fixture, _caddy_inline

    head = "3" * 40
    material = {
        "pr": "81",
        "base": "1" * 40,
        "controller": "2" * 40,
        "callers": head,
        **_repair_subject_fixture()[0],
    }
    pr = {"number": 81, "head": {"ref": "fixture/repair"}}
    api = _DispatchNativeFixture(pr, material)
    api.add(api.projection())
    api.fault = fault
    run_id = 73 if action == "candidate-D" else 75
    projection = api.projection(run_id, "contract" if action == "ordinary" else action)
    api.add(projection)
    run, _, artifact, original_zip = api.records[run_id]
    state = _caddy_budget_fixture(tmp_path, monkeypatch)
    state["publisher_repair"] = projection
    ledger = tmp_path / "caddy-admission/admission.json"
    ledger.write_text(json.dumps(state))
    output = tmp_path / "step-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_RUN_ID", str(run_id))
    monkeypatch.setenv("GITHUB_SHA", head)
    monkeypatch.setenv("CADDY_REPAIR_TRANSPORT", "false" if action == "ordinary" else "true")
    path = tmp_path / "caddy-contract-evidence.zip"
    if fault == "directory":
        monkeypatch.setattr(runtime_surface, "_CADDY_REPAIR_DIRECTORY_MAX", 100)
    missing = {
        "missing-original": "original-producer.json",
        "missing-strict": "strict-control.raw.json",
    }.get(fault or "")
    with zipfile.ZipFile(io.BytesIO(original_zip)) as z:
        for name in z.namelist():
            if name != missing:
                dest = tmp_path / "caddy-contract" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(name))

    code = compile(
        _caddy_inline("Charge Upload Caddy contract evidence budget"),
        "<actual-repair-upload-budget>",
        "exec",
    )
    if diagnostic:
        with pytest.raises(QualificationError, match=f"^{diagnostic}$"):
            exec(code, {})
        assert not path.exists() and not output.exists()
        assert json.loads(ledger.read_bytes())["budget"]["charged"]["UPLOAD"] == 0
        return
    exec(code, {})
    if action == "ordinary":
        assert not path.exists() and not output.exists()
        return
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    assert output.read_text().splitlines() == [
        "repair_zip=true",
        f"bytes={len(raw)}",
        f"digest={digest}",
        "horizon=" + projection["source_horizon"],
    ]
    artifact.update(size_in_bytes=len(raw), digest="sha256:" + digest)
    record = runtime_surface._publisher_artifact_record(lambda _: raw, artifact, run, {})
    assert record["input"] == projection["input"] and record["action"] == action


def test_caddy_repair_exact_zip_cap_and_mutating_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import random
    import time
    import zipfile
    from scripts.ci import prometheus_source_image as native

    root = tmp_path / "source"
    root.mkdir()
    target = tmp_path / "caddy-contract-evidence.zip"
    (root / ".private").mkdir()
    (root / ".private/unpublished.txt").write_text("fixture excluded by the native default")
    compressed = root / "large.txt"
    compressed.write_bytes(b"a" * 330000)
    other = root / "nested"
    other.mkdir()
    binary = other / "data"
    binary.write_bytes(random.Random(71).randbytes(40000))
    binary.chmod(0o750)
    size, digest = runtime_surface.pack_caddy_repair_evidence(root, target, time.monotonic() + 10)
    assert (
        target.stat().st_size == size
        and hashlib.sha256(target.read_bytes()).hexdigest() == digest
        and size < compressed.stat().st_size
    )
    with zipfile.ZipFile(target) as z:
        assert set(z.namelist()) == {"large.txt", "nested/data"}
        assert (
            z.read("nested/data") == binary.read_bytes()
            and z.getinfo("nested/data").external_attr >> 16 == binary.stat().st_mode
        )
    target.unlink()
    monkeypatch.setattr(runtime_surface, "_REPAIR_ARCHIVE_MAX", size)
    assert runtime_surface.pack_caddy_repair_evidence(root, target, time.monotonic() + 10) == (
        size,
        digest,
    )
    target.unlink()
    monkeypatch.setattr(runtime_surface, "_REPAIR_ARCHIVE_MAX", size - 1)
    with pytest.raises(native.QualificationError, match="publisher_repair_zip_transport_bound"):
        runtime_surface.pack_caddy_repair_evidence(root, target, time.monotonic() + 10)
    assert not target.exists()
    monkeypatch.setattr(runtime_surface, "_REPAIR_ARCHIVE_MAX", size * 2)
    original = native.check_deadline

    def mutate(deadline: float) -> None:
        original(deadline)
        if target.exists() and not (root / "late").exists():
            (root / "late").write_bytes(b"changed during packing")

    monkeypatch.setattr(native, "check_deadline", mutate)
    with pytest.raises(native.QualificationError, match="publisher_repair_transport_source_drift"):
        runtime_surface.pack_caddy_repair_evidence(root, target, time.monotonic() + 10)
    assert not target.exists()


@pytest.mark.parametrize(
    "fault", [None, "digest", "size", "missing-size", "expiry", "different-run"]
)
def test_caddy_upload_observation_binds_actual_server_transport(fault: str | None) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    digest = hashlib.sha256(b"native prepacked bytes").hexdigest()
    env = {
        "CADDY_REPAIR_ZIP_BYTES": "184",
        "CADDY_UPLOADED_ID": "61",
        "CADDY_REPAIR_ZIP_SHA256": digest,
        "CADDY_UPLOADED_DIGEST": digest,
        "CADDY_SOURCE_HORIZON": "2027-02-14T05:10:32Z",
        "GITHUB_RUN_ID": "77",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": "a" * 40,
    }
    record = {
        "name": "caddy-contract-evidence.zip",
        "id": 61,
        "size_in_bytes": 185 if fault == "size" else 184,
        "expired": False,
        "expires_at": (
            "2027-02-14T05:10:31.999999Z" if fault == "expiry" else "2027-02-14T06:10:32+01:00"
        ),
        "digest": "sha256:" + ("0" * 64 if fault == "digest" else digest),
        "workflow_run": {
            "id": 72 if fault == "different-run" else 77,
            "head_sha": "a" * 40,
            "repository_id": 1043311030,
            "head_repository_id": 1043311030,
        },
    }
    if fault == "missing-size":
        del record["size_in_bytes"]
    if fault is None:
        runtime_surface.verify_repair_evidence_upload(record, env)
    else:
        with pytest.raises(QualificationError, match="publisher_repair_uploaded_transport"):
            runtime_surface.verify_repair_evidence_upload(record, env)


def _fixture_git(directory: Path, *args: str, data: bytes | None = None) -> bytes:
    import shutil
    from scripts.orchestration.creative_code_patch_workspace import (
        git_env_without_parent_state,
        safe_git_config_args,
    )

    git = shutil.which("git")
    assert git
    return subprocess.run(
        [git, *safe_git_config_args(), "-C", str(directory), *args],
        input=data,
        env=git_env_without_parent_state(),
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


@lru_cache(maxsize=1024)
def _fixture_git_object_id(kind: str, contents: bytes) -> str:
    """Use Git's object framing outside any checkout, sharing immutable IDs across test cases."""
    root = Path(Path.cwd().anchor)
    return _fixture_git(root, "hash-object", "-t", kind, "--stdin", data=contents).decode().strip()


def _publisher_git_fixture_objects(
    repository: Path | None,
) -> tuple[dict[str, Any], Callable[[bytes], str], Callable[..., str]]:
    """Build authenticated Git objects, optionally writing them to a native fixture repository."""
    import base64

    if repository is not None:
        repository.mkdir()
        _fixture_git(repository, "init", "-q", "--object-format=sha1")
    stored = set()

    def git_object(kind: str, contents: bytes) -> str:
        oid = _fixture_git_object_id(kind, contents)
        if repository is not None and oid not in stored:
            written = _fixture_git(
                repository, "hash-object", "-t", kind, "-w", "--stdin", data=contents
            )
            assert written.decode().strip() == oid
            stored.add(oid)
        return oid

    endpoints: dict[str, Any] = {}

    def blob(raw: bytes) -> str:
        oid = git_object("blob", raw)
        endpoints["/git/blobs/" + oid] = {
            "sha": oid,
            "size": len(raw),
            "encoding": "base64",
            "content": base64.b64encode(raw).decode(),
        }
        return oid

    def tree(files: dict[str, tuple[str, bytes]]) -> str:
        children: dict[str, dict[str, tuple[str, bytes]]] = {}
        rows = []
        for path, (mode, content) in files.items():
            first, slash, rest = path.partition("/")
            if slash:
                children.setdefault(first, {})[rest] = (mode, content)
            else:
                rows.append({"path": first, "mode": mode, "type": "blob", "sha": blob(content)})
        for name, members in children.items():
            rows.append({"path": name, "mode": "040000", "type": "tree", "sha": tree(members)})
        rows.sort(key=lambda row: (row["path"] + ("/" if row["type"] == "tree" else "")).encode())
        oid = git_object(
            "tree",
            b"".join(
                row["mode"].lstrip("0").encode()
                + b" "
                + row["path"].encode()
                + b"\0"
                + bytes.fromhex(row["sha"])
                for row in rows
            ),
        )
        endpoints["/git/trees/" + oid] = {"sha": oid, "tree": rows, "truncated": False}
        return oid

    def node(
        parent: str | None,
        files: dict[str, tuple[str, bytes]],
        label: str,
        second_parent: str | None = None,
    ) -> str:
        tree_oid = tree(files)

        def recursive(oid: str, parent_path: str = "") -> list[dict[str, str]]:
            result = []
            for row in endpoints["/git/trees/" + oid]["tree"]:
                path = parent_path + row["path"]
                result.append({**row, "path": path})
                if row["type"] == "tree":
                    result.extend(recursive(row["sha"], path + "/"))
            return result

        endpoints["/git/trees/" + tree_oid + "?recursive=1"] = {
            "sha": tree_oid,
            "truncated": False,
            "tree": recursive(tree_oid),
        }

        parents = [revision for revision in (parent, second_parent) if revision is not None]
        parent_header = "".join("parent " + revision + "\n" for revision in parents)
        identity = "Native Fixture <fixture@example.invalid> 1770000000 +0000"
        oid = git_object(
            "commit",
            (
                f"tree {tree_oid}\n{parent_header}author {identity}\ncommitter {identity}\n\n{label}\n"
            ).encode(),
        )
        endpoints["/git/commits/" + oid] = {
            "sha": oid,
            "parents": [{"sha": revision} for revision in parents],
            "tree": {"sha": tree_oid},
        }
        return oid

    return endpoints, blob, node


@pytest.mark.parametrize(
    "event_kind,variant,diagnostic",
    [
        ("workflow_dispatch", "source", None),
        ("workflow_dispatch", "rename", None),
        ("pull_request", "rename", None),
        ("push", "rename", None),
        ("workflow_dispatch", "rename-same", "caddy_frontend_rename"),
        ("workflow_dispatch", "rename-missing", "caddy_frontend_rename"),
        ("workflow_dispatch", "rename-collision", "caddy_frontend_rename"),
        ("workflow_dispatch", "rename-duplicate", "caddy_frontend_rename"),
        ("workflow_dispatch", "rename-generated", "caddy_frontend_rename"),
        ("workflow_dispatch", "rename-target", "caddy_frontend_rename"),
        ("workflow_dispatch", "rename-count", "caddy_frontend_files"),
        ("workflow_dispatch", "rename-kept", "caddy_frontend_files"),
        ("workflow_dispatch", "rename-executable", "caddy_frontend_regular_delta"),
        ("workflow_dispatch", "rename-symlink", "publisher_repair_complete_maintenance_delta"),
        ("workflow_dispatch", "lint", None),
        ("workflow_dispatch", "lint-followup", None),
        ("pull_request", "lint-followup", None),
        ("push", "lint-followup", None),
        ("workflow_dispatch", "lint-followup-other", "caddy_frontend_workflow_delta"),
        ("workflow_dispatch", "new-base", None),
        ("workflow_dispatch", "sync", None),
        ("pull_request", "sync", None),
        ("workflow_dispatch", "sync-unmapped", None),
        ("pull_request", "sync-add", None),
        ("pull_request", "sync-reseal", None),
        ("push", "sync-reseal", None),
        ("workflow_dispatch", "sync-twice", None),
        ("pull_request", "sync-twice-reseal", None),
        ("push", "sync-twice-reseal", None),
        ("workflow_dispatch", "sync-twice-tamper", "caddy_frontend_mapping"),
        ("workflow_dispatch", "sync-twice-base", "caddy_frontend_mapping"),
        ("workflow_dispatch", "sync-twice-duplicate", "caddy_frontend_base_advance"),
        ("workflow_dispatch", "sync-twice-missing", "caddy_frontend_base_advance"),
        ("workflow_dispatch", "sync-reseal", "caddy_frontend_dispatch"),
        ("workflow_dispatch", "sync-tamper", "caddy_frontend_mapping"),
        ("workflow_dispatch", "sync-drop", "caddy_frontend_mapping"),
        ("workflow_dispatch", "sync-other-parent", "caddy_frontend_mapping"),
        ("workflow_dispatch", "sync-redundant", "caddy_frontend_base_advance"),
        ("workflow_dispatch", "sync-old-mixed", "publisher_repair_complete_maintenance_delta"),
        ("pull_request", "sync-mixed", "publisher_repair_complete_maintenance_delta"),
        ("pull_request", "sync-extra", "caddy_frontend_mapping"),
        ("pull_request", "source", None),
        ("pull_request", "mapping", None),
        ("push", "mapping", None),
        ("push", "source", None),
        ("push", "different-tree", "declared_data"),
        ("push", "different-parent", "caddy_frontend_squash"),
        ("push", "association", "declared_data"),
        ("push", "fork", "caddy_frontend_repository"),
        ("pull_request", "workflow-sha", "declared_data"),
        ("pull_request", "raw-head", "caddy_frontend_merge"),
        ("pull_request", "wrong-merge-parent", "declared_data"),
        ("pull_request", "head-drift", "declared_data"),
        ("pull_request", "stale-event", "declared_data"),
        ("pull_request", "stale-main", "publisher_repair_live_base"),
        ("workflow_dispatch", "stale-main", "publisher_repair_live_base"),
        ("workflow_dispatch", "wrong-sender", "owner's exact frozen source"),
        ("workflow_dispatch", "mapping", "caddy_frontend_dispatch"),
        ("workflow_dispatch", "bad-mapping", "publisher_repair_complete_maintenance_delta"),
        ("workflow_dispatch", "symlink", "publisher_repair_complete_maintenance_delta"),
        ("workflow_dispatch", "generated", "caddy_frontend_files"),
        ("workflow_dispatch", "protected", "caddy_frontend_files"),
        ("workflow_dispatch", "missing", "caddy_frontend_files"),
        ("workflow_dispatch", "unlisted", "publisher_repair_complete_maintenance_delta"),
        ("workflow_dispatch", "extra-job", "caddy_frontend_workflow_delta"),
        ("workflow_dispatch", "expression", "caddy_frontend_workflow_delta"),
        ("workflow_dispatch", "tab", "caddy_frontend_workflow_delta"),
        ("workflow_dispatch", "caddy-job", "caddy_frontend_workflow_delta"),
        ("workflow_dispatch", "other-script", "caddy_frontend_lint_script"),
        ("workflow_dispatch", "missing-step", "caddy_frontend_workflow_delta"),
    ],
)
def test_caddy_frontend_source_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    event_kind: str,
    variant: str,
    diagnostic: str | None,
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, _, node = _publisher_git_fixture_objects(None)
    workflow, package = ".github/workflows/frontend-ci.yml", "frontend/package.json"
    number, branch = 8021, "fixture/frontend"
    mapping = f"docs/review/PR_{number}_FIXED_MAPPING.md"
    # An independently frozen control excerpt keeps both sides testable after lint lands.
    vitest = b"      - name: Run vitest suite\n"
    lint_step = b"      - name: Lint complete frontend source\n        run: npm run lint\n\n"
    anchor = b'    "lint:foundation": '
    lint_command = b'    "lint": "eslint --config eslint.config.js \\"src/**/*.{ts,tsx}\\" --max-warnings=0",\n'
    first = b'          mkfifo_binary="$(command -v mkfifo)"\n'
    template = (
        b"jobs:\n  build-and-test:\n    steps:\n"
        b"      - name: Verify foundation ESLint native controls\n"
        b'        env:\n          ESLINT_CONTROL_TIMEOUT_MS: "15000"\n        run: |\n'
        b"          set -euo pipefail\n" + first + b"          node - <<'NODE'\n          NODE\n\n"
        b"      - name: Setup environment variables\n        run: echo setup\n"
        + vitest
        + b"        run: npm run test\n  caddy-contract:\n    name: caddy-contract\n"
    )
    manifest = b'{\n  "scripts": {\n    "lint:foundation": "eslint"\n  }\n}\n'
    if variant.startswith("lint-followup"):
        template = template.replace(vitest, lint_step + vitest)
        manifest = manifest.replace(anchor, lint_command + anchor)
    existing = {
        workflow: ("100644", template),
        package: ("100644", manifest),
        "frontend/src/App.tsx": ("100644", b"export const x = 0"),
        "scripts/verify_premium_alias_telemetry.py": ("100644", b"checkpoint"),
    }
    base = node(None, existing, "advanced main" if variant == "new-base" else "main")
    changed = {
        "frontend/src/App.tsx": ("100644", b"export const x = 1"),
        "frontend/src/api/fixture.test.ts": ("100644", b"export const y = 2"),
    }
    if variant in {
        "lint",
        "tab",
        "expression",
        "caddy-job",
        "other-script",
        "extra-job",
        "missing-step",
    }:
        script = {
            "extra-job": b"      - run: echo wrong\n",
            "expression": b"          echo ${{ github.token }}\n",
            "tab": b"         \tbad indentation\n",
        }.get(variant, b'          git_binary="$(command -v git)"\n')
        raw = template.replace(first, first + script)
        if variant != "missing-step":
            raw = raw.replace(vitest, lint_step + vitest)
        if variant == "caddy-job":
            raw = raw.replace(b"  caddy-contract:\n", b"  caddy-contract:\n    name: altered\n")
        if variant == "other-script":
            lint_command += b'    "postlint": "exit 0",\n'
        changed[workflow] = ("100644", raw)
        changed[package] = ("100644", existing[package][1].replace(anchor, lint_command + anchor))
    if variant.startswith("lint-followup"):
        updated = template.replace(first, first + b"          echo control\n")
        if variant.endswith("-other"):
            updated = updated.replace(b"echo setup", b"echo changed")
        changed = {workflow: ("100644", updated)}
    if variant in {"generated", "protected", "symlink"}:
        path = {
            "generated": "frontend/src/api/schema.ts",
            "protected": "frontend/Dockerfile.caddy-spa",
            "symlink": "frontend/src/link.ts",
        }[variant]
        changed[path] = ("120000" if variant == "symlink" else "100644", b"other")
    tree = {**existing, **changed}
    previous = "frontend/src/App.tsx"
    if variant.startswith("rename"):
        target = "frontend/src/View.tsx" if variant != "rename-target" else ".secrets.baseline"
        del changed[previous]
        mode = {"rename-executable": "100755", "rename-symlink": "120000"}.get(variant, "100644")
        changed[target] = tree[target] = (mode, existing[previous][1])
        if variant == "rename-kept":
            tree[previous] = existing[previous]
        else:
            del tree[previous]
    if variant == "unlisted":
        tree[".github/workflows/cd.yml"] = ("100644", b"unlisted")
    material = head = node(base, tree, "authored source")
    commits = [{"sha": material, "parents": [{"sha": base}]}]
    if variant.startswith("sync"):
        predecessor = base
        original = material
        if variant != "sync-redundant":
            existing["main-only.txt"] = ("100644", b"advance")
            base = node(predecessor, existing, "advanced main")
        if variant == "sync-old-mixed":
            changed["frontend/src/App.tsx"] = tree["frontend/src/App.tsx"] = ("100644", b"mixed")
        previous = original
        if variant not in {"sync-unmapped", "sync-add"}:
            changed[mapping] = tree[mapping] = ("100644", b"original mapping")
            previous = node(original, tree, "original closeout")
            commits.append({"sha": previous, "parents": [{"sha": original}]})
        api[f"/compare/{base}...{previous}"] = {
            "status": "ahead" if variant == "sync-redundant" else "diverged",
            "merge_base_commit": {"sha": predecessor},
            "base_commit": {"sha": base},
            "behind_by": int(predecessor != base),
            "ahead_by": len(commits),
            "commits": list(commits),
            "total_commits": len(commits),
        }
        tree = {**existing, **changed}
        if variant in {"sync-tamper", "sync-twice-tamper"}:
            changed[mapping] = tree[mapping] = ("100644", b"altered during sync")
        if variant == "sync-drop":
            del tree[mapping], changed[mapping]
        second = predecessor if variant == "sync-other-parent" else base
        material = head = node(previous, tree, "sync main", second)
        commits.append({"sha": material, "parents": [{"sha": previous}, {"sha": second}]})
        if variant.startswith("sync-twice"):
            changed[mapping] = tree[mapping] = ("100644", b"first refreshed mapping")
            previous = node(material, tree, "closeout after first advance")
            commits.append({"sha": previous, "parents": [{"sha": material}]})
            first_base = base
            existing["main-only.txt"] = ("100644", b"another advance")
            base = node(first_base, existing, "second main advance")
            inventory = list(commits)
            if variant == "sync-twice-duplicate":
                inventory[0] = inventory[1]
            if variant == "sync-twice-missing":
                inventory.pop(0)
            api[f"/compare/{base}...{previous}"] = {
                "status": "diverged",
                "merge_base_commit": {
                    "sha": predecessor if variant == "sync-twice-base" else first_base
                },
                "base_commit": {"sha": base},
                "behind_by": 1,
                "ahead_by": len(commits),
                "commits": inventory,
                "total_commits": len(commits),
            }
            tree = {**existing, **changed}
            material = head = node(previous, tree, "second sync", base)
            commits.append({"sha": material, "parents": [{"sha": previous}, {"sha": base}]})
        if variant in {"sync-reseal", "sync-add", "sync-mixed", "sync-extra", "sync-twice-reseal"}:
            changed[mapping] = tree[mapping] = ("100644", b"new mapping")
            if variant == "sync-mixed":
                tree["frontend/src/App.tsx"] = ("100644", b"mixed into new closeout")
            head = node(material, tree, "new closeout")
            if variant == "sync-extra":
                tree[mapping] = ("100644", b"third mapping")
                head = node(head, tree, "extra closeout")
    if variant in {"mapping", "bad-mapping"}:
        changed[mapping] = tree[mapping] = ("100644", b"mapping")
        if variant == "bad-mapping":
            tree["frontend/src/App.tsx"] = ("100644", b"new source")
        head = node(material, tree, "mapping")
    rows = [
        {"filename": path, "status": "modified" if path in existing else "added"}
        for path in changed
    ]
    if variant.startswith("rename"):
        renamed = next(row for row in rows if row["filename"] == target)
        renamed.update(status="renamed", previous_filename=previous)
        if variant == "rename-missing":
            del renamed["previous_filename"]
        elif variant == "rename-duplicate":
            rows.append({**renamed, "filename": "frontend/src/Other.ts"})
        elif variant in {"rename-generated", "rename-same", "rename-collision"}:
            renamed["previous_filename"] = {
                "rename-generated": "frontend/src/api/schema.ts",
                "rename-same": target,
                "rename-collision": "frontend/src/api/fixture.test.ts",
            }[variant]
    api[f"/pulls/{number}/files?per_page=100&page=1"] = rows
    pushed = event_kind == "push"
    squash = node(
        material if variant == "different-parent" else base,
        existing if variant == "different-tree" else tree,
        "squash",
    )
    selected = squash if pushed else head
    repo: dict[str, Any] = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    pr: dict[str, Any] = {
        "number": number,
        "state": "closed" if pushed else "open",
        "merged": pushed,
        "merge_commit_sha": squash,
        "head": {
            "sha": head,
            "ref": branch,
            "repo": {**repo, "id": 42} if variant == "fork" else repo,
        },
        "base": {"sha": base, "ref": "main", "repo": repo},
        "changed_files": len(rows) + int(variant in {"missing", "rename-count"}),
    }
    api[f"/pulls/{number}"] = pr
    api[f"/compare/{base}...{material}"] = {
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "status": "ahead",
        "behind_by": 0,
        "ahead_by": len(commits),
        "total_commits": len(commits),
        "commits": commits,
    }
    for name, sha in [
        ("main", head if variant == "stale-main" else base),
        (branch, base if variant == "head-drift" else head),
    ]:
        api["/git/ref/heads/" + name] = {
            "ref": "refs/heads/" + name,
            "object": {"type": "commit", "sha": sha},
        }
    event: dict[str, Any]
    workflow_sha = selected
    if pushed:
        ref = "refs/heads/main"
        event = {"before": base, "after": selected, "ref": ref}
        for n in runtime_surface.CADDY_PR_NUMBERS.values():
            if n:
                api[f"/pulls/{n}"] = {"merged": True, "state": "closed", "merge_commit_sha": base}
        api[f"/commits/{selected}/pulls?per_page=2"] = [pr]
        if variant == "association":
            api[f"/pulls/{number}"] = {**pr, "number": number + 1}
    elif event_kind == "pull_request":
        ref = f"refs/pull/{number}/merge"
        workflow_sha = node(base, existing if variant == "workflow-sha" else tree, "merge", head)
        if variant == "raw-head":
            workflow_sha = head
        elif variant == "wrong-merge-parent":
            workflow_sha = node(head, tree, "wrong order", base)
        event = {"pull_request": pr, "number": number}
        if variant == "stale-event":
            event["pull_request"] = {**pr, "base": {**pr["base"], "sha": material}}
    else:
        ref = "refs/heads/" + branch
        event = {
            "ref": branch,
            "sender": {
                "type": "User",
                "login": repo["full_name"].split("/")[0],
                "id": 42 if variant == "wrong-sender" else 169792616,
            },
            "inputs": {"caddy_action": "candidate-D", "caddy_source_sha": selected},
        }
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    for key, value in {
        "GITHUB_EVENT_PATH": str(path),
        "GITHUB_JOB": "caddy-contract",
        "GITHUB_REF": ref,
        "GITHUB_WORKFLOW_SHA": workflow_sha,
        "GITHUB_EVENT_NAME": event_kind,
        "GITHUB_WORKFLOW_REF": f"{runtime_surface.CADDY_REPOSITORY}/{workflow}@{ref}",
        "GITHUB_SHA": workflow_sha,
        "GITHUB_ACTOR": "Katsiarynakavaleuskaya",
        "GITHUB_ACTOR_ID": "169792616",
        "GITHUB_RUN_ATTEMPT": "1",
    }.items():
        monkeypatch.setenv(key, value)

    def read(endpoint: str) -> Any:
        if endpoint.startswith("/pulls?"):
            return [] if pushed else [pr]
        return api[endpoint]

    if diagnostic:
        with pytest.raises((ValueError, QualificationError), match=diagnostic):
            runtime_surface.caddy_bound_pr(read, selected)
    else:
        assert runtime_surface.caddy_bound_pr(read, selected) == {
            **pr,
            "frontend_source": {"base": base, "material": material, "branch": branch},
        }


def _repair_fixture_clock(monkeypatch: pytest.MonkeyPatch, *, historical: bool = False) -> None:
    from datetime import datetime, timezone

    class FixtureClock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return cls(2026, 1, 7 if historical else 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(runtime_surface, "datetime", FixtureClock)


def _add_historical_reader_jobs(
    endpoints: dict[str, Any],
    pr: dict[str, Any],
    w: str,
    close: str,
    fault: str | None,
    *,
    review_date: str = "2026-01-01",
) -> None:
    repo = pr["base"]["repo"]
    for run_number, ((workflow, jobname), steps) in enumerate(
        runtime_surface._REPAIR_NATIVE_STEPS.items(), 22
    ):
        flow_id = 123 if workflow == "cd.yml" else 124
        workflow_path = ".github/workflows/" + workflow
        endpoints["/actions/workflows/" + workflow] = {"id": flow_id, "path": workflow_path}
        row = {
            "id": run_number,
            "run_attempt": 1,
            "event": "pull_request",
            "head_sha": w,
            "workflow_id": flow_id,
            "repository": repo,
            "head_repository": repo,
            "path": workflow_path,
            "head_branch": pr["head"]["ref"],
            "pull_requests": [{**pr, "head": {**pr["head"], "sha": w}}],
            "created_at": f"{review_date}T01:00:00Z",
            "run_started_at": f"{review_date}T01:00:05Z",
            "status": "completed",
            "conclusion": "success",
        }
        for at, rows in ((w, [row]), (close, [])):
            endpoints[
                f"/actions/workflows/{workflow}/runs?event=pull_request&head_sha={at}&per_page=100&page=1"
            ] = {"total_count": len(rows), "workflow_runs": rows}
        endpoints[f"/actions/runs/{run_number}/attempts/1"] = row
        endpoints[f"/actions/runs/{run_number}/attempts/1/jobs?per_page=100&page=1"] = {
            "total_count": 1,
            "jobs": [
                {
                    "id": run_number + 100,
                    "name": jobname,
                    "run_id": run_number,
                    "run_attempt": 1,
                    "head_sha": w,
                    "started_at": f"{review_date}T01:01:00Z",
                    "completed_at": f"{review_date}T01:30:00Z",
                    "status": "completed",
                    "conclusion": "success",
                    "steps": [
                        {
                            "name": step,
                            "started_at": f"{review_date}T01:02:00Z",
                            "completed_at": f"{review_date}T01:15:00Z",
                            "status": "completed",
                            "conclusion": (
                                "skipped"
                                if fault == "missing-CI" and workflow == "ci.yml"
                                else "success"
                            ),
                        }
                        for step in steps
                    ],
                }
            ],
        }


def _prometheus_repair_git_fixture(
    monkeypatch: pytest.MonkeyPatch,
    fault: str | None,
    *,
    historical: bool = False,
    repository: Path | None = None,
    dispatched: bool = False,
    renewal: bool = False,
    later_build: bool = False,
) -> tuple[Any, dict[str, Any], dict[str, str]]:
    """Closed immutable Git-response fixture, using real blob content addressing and original Q/S/C."""
    from scripts.ci import prometheus_source_image as prom

    endpoints, blob, node = _publisher_git_fixture_objects(repository)
    incumbent = "a" * 40
    subject, accepted = _repair_subject_fixture()
    repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    ci = ".github/workflows/ci.yml"
    old_prom = "b" * 40
    old_finding = {
        "type": "Hex High Entropy String",
        "filename": ci,
        "hashed_secret": hashlib.sha1(old_prom.encode(), usedforsecurity=False).hexdigest(),
        "is_verified": fault == "baseline-verified-old",
        "line_number": 1264,
    }
    other_finding = {**old_finding, "hashed_secret": "f" * 40, "line_number": 99}
    alias = b"          CONTROLLER_SHA: *prometheus_test_revision"
    public_marker = b"# pragma: allowlist secret - public trusted control commit"
    anchor = b"          ref: &prometheus_test_revision "

    def baseline(day: str, *, retired: bool = False) -> bytes:
        rows = [dict(other_finding)] if retired else [dict(other_finding), dict(old_finding)]
        return prom.canonical_data(
            {"generated_at": "2026-01-" + day + "T00:00:00Z", "results": {ci: rows}}
        )

    original = {path: ("100644", path.encode()) for path in runtime_surface._PROM_REPAIR_PATHS}
    am = "scripts/ci/fetch_docker_source_artifacts.py"
    original[am] = (
        "100644",
        ("_ALERT_ACCEPTED_CANDIDATE: dict = " + repr(accepted) + "\n").encode(),
    )
    ps = runtime_surface._PROM_SOURCE
    pt = runtime_surface._PROM_TEST
    nightly = runtime_surface._PROM_NIGHTLY
    original[nightly] = (
        "100644",
        b"header\n          CONTROLLER_SHA: "
        + old_prom.encode()
        + b" "
        + public_marker
        + b"\nread-only command\n",
    )
    original[".secrets.baseline"] = ("100644", baseline("01"))

    def digest(raw: bytes) -> bytes:
        return hashlib.sha256(raw).hexdigest().encode()

    for wrapper in runtime_surface._PROM_REPAIR_WRAPPERS:
        raw = b'PROMETHEUS_CONTRACT_HELPER_SHA256="' + digest(original[ps][1]) + b'"\n'
        if "QUICK_FIX" not in wrapper:
            raw += b'ALERTMANAGER_CONTRACT_HELPER_SHA256="' + digest(original[am][1]) + b'"\n'
        original[wrapper] = ("100755", raw)
    caller_names = (".github/workflows/ci.yml", ".github/workflows/cd.yml")
    for name in caller_names:
        raw = f"  ALERTMANAGER_CONTROLLER_SOURCE: '{incumbent}'\n"
        for key, label in (("qualification", "q"), ("support", "s"), ("candidate", "c")):
            run, artifact = subject[label].split("/")
            raw += (
                f"--alertmanager-{key}-run {run} --alertmanager-{key}-artifact {artifact} "
                + chr(92)
                + f"\n  --alertmanager-{key}-source {subject['source']}\n"
            )
        caller = raw.encode()
        if name == ci:
            caller += anchor + old_prom.encode() + b" " + public_marker + b"\n" + alias + b"\n"
        original[name] = ("100644", caller)
    for name in ("staging", "production", "production.selfhosted"):
        original["deploy/docker-compose." + name + ".yaml"] = (
            "100644",
            (
                "  alertmanager:\n    image: ghcr.io/katsiarynakavaleuskaya/pulseplate@"
                + subject["manifest"]
                + "\n"
            ).encode(),
        )
    for stable in ("scripts/ops/notify_premium_alias_checkpoint_failure.py", "tests/__init__.py"):
        original[stable] = ("100644", b"stable fixture input")
    b = node(None, original, "B")
    hook = {**original, ".secrets.baseline": ("100644", baseline("02"))}
    if fault == "hook-extra":
        hook["transient.py"] = ("100644", b"extra")
    h = node("0" * 40 if fault == "wrong-base" else b, hook, "H")
    pair = {**hook, ps: ("100644", b"designated P"), pt: ("100644", b"P tests")}
    monkeypatch.setattr(
        runtime_surface, "_PROM_REPAIR_SOURCE_BLOBS", {ps: blob(pair[ps][1]), pt: blob(pair[pt][1])}
    )
    if fault == "wrong-P":
        pair[pt] = ("100644", b"foreign tests")
    p = node(b if fault == "wrong-H" else h, pair, "P")
    for constant, value in (
        ("_PROM_REPAIR_BASE", b),
        ("_PROM_REPAIR_HOOK", h),
        ("_PROM_REPAIR_SOURCE", p),
    ):
        monkeypatch.setattr(runtime_surface, constant, value)
    final = pair.copy()
    for name in runtime_surface._PROM_REPAIR_PATHS - {
        ps,
        pt,
        ".secrets.baseline",
        *runtime_surface._PROM_REPAIR_WRAPPERS,
    }:
        final[name] = ("100644", final[name][1] + b"\n# reviewed repair\n")
    for name in runtime_surface._PROM_REPAIR_WRAPPERS:
        before = original[name][1]
        after = before.replace(digest(original[ps][1]), digest(final[ps][1])).replace(
            digest(original[am][1]), digest(final[am][1])
        )
        final[name] = ("100755", after)
    final[nightly] = ("100644", original[nightly][1].replace(old_prom.encode(), p.encode()))
    if fault == "nightly-extra-byte":
        final[nightly] = ("100644", final[nightly][1] + b"# extra\n")
    if fault == "nightly-mode":
        final[nightly] = ("100755", final[nightly][1])
    if fault == "nightly-wrong-target":
        final[nightly] = ("100644", original[nightly][1].replace(old_prom.encode(), b"e" * 40))
    new_alias = alias if fault == "baseline-unannotated" else alias + b"  " + public_marker
    final[ci] = (
        "100644",
        final[ci][1]
        .replace(anchor + old_prom.encode(), anchor + p.encode())
        .replace(alias + b"\n", new_alias + b"\n"),
    )
    final[".secrets.baseline"] = ("100644", baseline("03", retired=True))
    if fault in (
        "baseline-extra-remove",
        "baseline-extra-add",
        "baseline-other-change",
        "baseline-p-ref",
    ):
        damaged = json.loads(final[".secrets.baseline"][1])
        rows = damaged["results"][ci]
        if fault == "baseline-extra-remove":
            rows.clear()
        elif fault == "baseline-extra-add":
            rows.append({**other_finding, "hashed_secret": "e" * 40})
        elif fault == "baseline-p-ref":
            rows.append(
                {
                    **old_finding,
                    "hashed_secret": hashlib.sha1(p.encode(), usedforsecurity=False).hexdigest(),
                }
            )
        else:
            rows[0]["is_verified"] = True
        final[".secrets.baseline"] = ("100644", prom.canonical_data(damaged))
    harness = runtime_surface._PROM_HARNESS
    first_harness = final[harness]
    corrected_harness = ("100644", first_harness[1] + b"# exact capture diagnostic tests\n")
    monkeypatch.setattr(runtime_surface, "_PROM_FIRST_HARNESS", blob(first_harness[1]))
    caller_blobs = {
        name: blob(final[name][1]) for name in runtime_surface._PROM_REPAIR_CALLER_BLOBS
    }
    caller_blobs[harness] = blob(corrected_harness[1])
    monkeypatch.setattr(runtime_surface, "_PROM_REPAIR_CALLER_BLOBS", caller_blobs)
    if fault == "stale-prom-caller":
        final[caller_names[0]] = ("100644", original[caller_names[0]][1] + b"# stale P\n")
    if fault == "substituted-P":
        final[ps] = ("100644", b"different helper")
    if fault == "substituted-harness":
        final["tests/test_notify_premium_alias_checkpoint_failure.py"] = (
            "100644",
            b"other harness",
        )
    if fault in ("wrong-wrapper", "extra-wrapper-byte", "wrapper-mode"):
        name = runtime_surface._PROM_REPAIR_WRAPPERS[-1]
        final[name] = (
            "100644" if fault == "wrapper-mode" else "100755",
            original[name][1] + b"# stale\n" if fault == "wrong-wrapper" else final[name][1] + b" ",
        )
    if fault == "unapproved-path":
        final[".github/workflows/frontend-ci.yml"] = ("100644", b"previously allowed generic path")
    if fault == "baseline-policy":
        final[".secrets.baseline"] = (
            "100644",
            prom.canonical_data(
                {"generated_at": "2026-01-03T00:00:00Z", "results": {}, "new_policy": True}
            ),
        )
    parent = p
    if fault == "nightly-transient":
        parent = node(
            p,
            {**pair, nightly: ("100644", final[nightly][1] + b"# temporary mutation")},
            "unapproved nightly change",
        )
    if fault in ("hook-before-U", "restored-retired-alias"):
        intermediate = {**pair, ".secrets.baseline": ("100644", baseline("03", retired=True))}
        parent = node(p, intermediate, "native baseline-only hook")
        if fault == "restored-retired-alias":
            parent = node(
                parent,
                {**intermediate, ".secrets.baseline": ("100644", baseline("04"))},
                "restore retired finding",
            )
    correction_path = "tests/test_docker_runtime_dependency_surface.py"
    if fault == "edit-revert":
        temporary = {**pair, "scripts/AGENTS.md": ("100644", b"transient text")}
        parent = node(p, temporary, "temporary edit")
        parent = node(parent, pair, "revert to base bytes")
    if fault == "corrected-pre-W":
        interim = {**pair, correction_path: ("100644", b"first regression coverage")}
        parent = node(p, interim, "first scoped test implementation")
    first_publication = None
    if fault in (
        "corrected-post-W",
        "prior-W-only",
        "partial-restore",
        "prior-no-fix",
        "docs-before-restore",
        "docs-with-restore",
        "premature-harness",
        "regressed-harness",
        "stale-final-harness",
        "wrong-first-publication",
        "corrected-AM-helper",
        "wrong-prior-W",
        "prior-outside",
        "prior-P",
        "prior-harness",
        "prior-wrapper",
    ):
        first = {**final, correction_path: ("100644", b"first regression coverage")}
        if fault in ("prior-no-fix", "corrected-AM-helper"):
            first = final.copy()
        if fault in ("docs-before-restore", "docs-with-restore"):
            first = {**final, "scripts/AGENTS.md": ("100644", b"earlier instructions")}
        if fault == "corrected-AM-helper":
            first[am] = ("100644", final[am][1] + b"# earlier checked implementation\n")
            for wrapper in runtime_surface._PROM_REPAIR_WRAPPERS[:2]:
                first[wrapper] = (
                    "100755",
                    final[wrapper][1].replace(digest(final[am][1]), digest(first[am][1])),
                )
        if fault == "prior-outside":
            first["outside.txt"] = ("100644", b"foreign path")
        if fault == "prior-P":
            first[ps] = ("100644", b"substituted protected source")
        final[harness] = corrected_harness
        if fault == "premature-harness":
            first[harness] = corrected_harness
        if fault == "stale-final-harness":
            final[harness] = first_harness
        if fault == "prior-harness":
            first[harness] = (
                "100644",
                b"unreviewed protected harness",
            )
        if fault == "prior-wrapper":
            first["scripts/deploy.sh"] = ("100755", b"other wrapper")
        k1 = node(p, first, "K1")
        pinned = {
            **first,
            **{
                name: ("100644", first[name][1].replace(incumbent.encode(), k1.encode()))
                for name in caller_names
            },
        }
        if fault == "wrong-prior-W":
            pinned[caller_names[1]] = (
                "100644",
                pinned[caller_names[1]][1] + b"other caller change",
            )
        w1 = node(k1, pinned, "W1")
        parent = w1
        first_publication = (k1, w1 if fault != "wrong-first-publication" else "f" * 40)
        if fault == "regressed-harness":
            advanced = {**pinned, harness: corrected_harness}
            parent = node(w1, advanced, "advance to corrected harness")
            parent = node(parent, pinned, "restore old harness")
        if fault == "docs-before-restore":
            docs_only = {**pinned, "scripts/AGENTS.md": final["scripts/AGENTS.md"]}
            parent = node(w1, docs_only, "update instructions before restoring callers")
        if fault == "partial-restore":
            partial = {**pinned, caller_names[0]: final[caller_names[0]]}
            parent = node(w1, partial, "restore only one pin")
    if fault == "rewound-controller":
        parent = h
    k = node(parent, final, "K", b if fault == "ambiguous-controller" else None)
    successor = {
        **final,
        **{
            name: ("100644", final[name][1].replace(incumbent.encode(), k.encode()))
            for name in caller_names
        },
    }
    if fault == "second-W-edit":
        successor["scripts/AGENTS.md"] = ("100644", b"extra W byte")
    if fault == "stale-W-slot":
        name = caller_names[1]
        successor[name] = ("100644", successor[name][1] + b"# extra W caller byte\n")
    w = node(k, successor, "W")
    original_k, original_w = first_publication or (k, w)
    monkeypatch.setattr(runtime_surface, "_PROM_FIRST_CONTROLLER", original_k)
    monkeypatch.setattr(runtime_surface, "_PROM_FIRST_CALLERS", original_w)
    endpoints[f"/commits/{w}?per_page=100&page=1"] = {
        "sha": w,
        "parents": [{"sha": k}],
        "files": [{"filename": name, "status": "modified"} for name in caller_names],
    }
    mapping = "docs/review/PR_81_FIXED_MAPPING.md"
    mapped = {**successor, mapping: ("100644", b"mapping")}
    close = node(w, mapped, "Mapping")
    endpoints[f"/commits/{close}?per_page=100&page=1"] = {
        **endpoints["/git/commits/" + close],
        "files": [{"filename": mapping, "status": "added", "sha": blob(b"mapping")}],
        "commit": {"tree": endpoints["/git/commits/" + close]["tree"]},
    }
    landed = (
        mapped if fault != "altered-squash" else {**mapped, "unrelated": ("100644", b"changed")}
    )
    squash = node(b, landed, "squash")
    pr = {
        "number": 81,
        "base": {"ref": "main", "sha": b, "repo": repo},
        "head": {
            "ref": runtime_surface._PROM_REPAIR_BRANCH,
            "sha": close if historical else w,
            "repo": repo,
        },
        "state": "closed" if historical else "open",
        "merged": historical,
        "merge_commit_sha": squash,
        "created_at": "2025-12-01T00:00:00Z",
        "merged_at": (
            "2026-01-04T00:00:00Z"
            if later_build
            else "2026-01-03T00:00:00Z" if renewal else "2026-01-02T00:00:00Z"
        ),
    }

    endpoints["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": b},
    }
    material = {"pr": "81", "base": b, "controller": k, "callers": w, **subject}
    chain = []
    at = k
    while at != b and "/git/commits/" + at in endpoints:
        n = endpoints["/git/commits/" + at]
        chain.append(n)
        at = n["parents"][0]["sha"]
    endpoints[f"/compare/{b}...{k}"] = {
        "status": "ahead" if at == b else "diverged",
        "base_commit": {"sha": b},
        "merge_base_commit": {"sha": at},
        "behind_by": 0,
        "ahead_by": len(chain),
        "total_commits": len(chain),
        "commits": list(reversed(chain)),
    }
    native = _DispatchNativeFixture(pr, material, fault)

    for path in caller_names:
        oid = blob(final[path][1])
        endpoints[f"/contents/{path}?ref={k}"] = {
            **endpoints["/git/blobs/" + oid],
            "type": "file",
            "path": path,
        }
    root_tree = endpoints["/git/commits/" + k]["tree"]["sha"]
    endpoints["/git/trees/" + root_tree + "?recursive=1"] = {
        "sha": root_tree,
        "truncated": False,
        "tree": [
            {"path": path, "mode": mode, "type": "blob", "sha": blob(raw)}
            for path, (mode, raw) in final.items()
        ],
    }
    endpoints[f"/commits/{squash}/pulls?per_page=2"] = [{"number": 81}]
    if repository is not None:
        _fixture_git(repository, "checkout", "--detach", "-q", squash if historical else w)
    if fault == "prior-W-only":
        old = _DispatchNativeFixture(pr, {**material, "controller": k1, "callers": w1})
        old.add(old.projection(run=74, producer=74))
        native.records.update(old.records)
        assert (
            native.read(
                f"/actions/workflows/frontend-ci.yml/runs?event=workflow_dispatch&head_sha={w1}&per_page=100&page=1"
            )["total_count"]
            == 1
        )
    if dispatched:
        _repair_fixture_clock(monkeypatch, historical=historical)
    if dispatched and fault != "prior-W-only":
        if renewal and fault == "corrected-post-W":
            original = _DispatchNativeFixture(
                pr, {**material, "controller": original_k, "callers": original_w}
            )
            original.add(original.projection())
            native.records.update(original.records)
        else:
            native.add(native.projection(started="2026-01-01T00:00:00Z"))
        if renewal:
            native.add(native.projection(run=74, action="contract", started="2026-01-02T00:00:00Z"))
        if later_build:
            native.add(native.projection(run=76, producer=76, started="2026-01-03T00:00:00Z"))
        if historical:
            review_date = "2026-01-03" if later_build else "2026-01-02" if renewal else "2026-01-01"
            _add_historical_reader_jobs(endpoints, pr, w, close, fault, review_date=review_date)

    def read(path: str) -> Any:
        if fault == "prior-W-only" and "/runs?" in path and f"head_sha={w1}&" in path:
            raise AssertionError("An earlier W cannot supply this dispatch")
        return endpoints[path] if path in endpoints else native.read(path)

    return read, pr, material


@pytest.mark.parametrize("historical", [False, True])
def test_prometheus_designated_tree_and_original_artifacts_still_need_dispatch(
    monkeypatch: pytest.MonkeyPatch, historical: bool
) -> None:
    read, pr, material = _prometheus_repair_git_fixture(monkeypatch, None, historical=historical)
    b, k, w = runtime_surface.publisher_repair_head(read, pr, historical=historical)
    runtime_surface._publisher_repair_material(read, b, k, w, pr)
    assert runtime_surface._publisher_input_source(read, b, k, w) == _repair_subject_fixture()[0]
    assert runtime_surface.publisher_repair_dispatch(read, pr, historical=historical) is None


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("wrong-base", "native_ancestor_relation"),
        ("wrong-H", "publisher_prometheus_designated_topology"),
        ("wrong-P", "publisher_prometheus_designated_source"),
        ("hook-extra", "publisher_repair_complete_maintenance_delta"),
        ("substituted-P", "publisher_prometheus_exact_source_or_caller"),
        ("substituted-harness", "publisher_prometheus_exact_source_or_caller"),
        ("stale-prom-caller", "publisher_prometheus_exact_source_or_caller"),
        ("wrong-wrapper", "publisher_prometheus_wrapper_pin"),
        ("extra-wrapper-byte", "publisher_prometheus_wrapper_pin"),
        ("wrapper-mode", "publisher_repair_complete_maintenance_delta"),
        ("unapproved-path", "publisher_repair_complete_maintenance_delta"),
        ("edit-revert", "publisher_prometheus_transient_material"),
        ("baseline-extra-remove", "publisher_prometheus_baseline_findings"),
        ("baseline-extra-add", "publisher_prometheus_baseline_findings"),
        ("baseline-p-ref", "publisher_prometheus_baseline_findings"),
        ("baseline-other-change", "publisher_prometheus_baseline_findings"),
        ("restored-retired-alias", "publisher_prometheus_baseline_findings"),
        ("baseline-unannotated", "publisher_prometheus_baseline_alias"),
        ("baseline-verified-old", "publisher_prometheus_baseline_alias"),
        ("nightly-extra-byte", "publisher_prometheus_nightly_operand"),
        ("nightly-wrong-target", "publisher_prometheus_nightly_operand"),
        ("nightly-transient", "publisher_prometheus_nightly_operand"),
        ("nightly-mode", "publisher_repair_complete_maintenance_delta"),
        ("baseline-policy", "publisher_prometheus_baseline_findings"),
        ("second-W-edit", "publisher_repair_complete_maintenance_delta"),
        ("stale-W-slot", "publisher_repair_exact_caller_pin_bytes"),
        ("wrong-prior-W", "publisher_repair_exact_caller_pin_bytes"),
        ("partial-restore", "publisher_prometheus_coordinated_restore"),
        ("prior-no-fix", "publisher_prometheus_distinct_correction"),
        ("prior-outside", "publisher_repair_complete_maintenance_delta"),
        ("prior-P", "publisher_repair_complete_maintenance_delta"),
        ("prior-harness", "publisher_prometheus_exact_source_or_caller"),
        ("premature-harness", "publisher_prometheus_exact_source_or_caller"),
        ("regressed-harness", "publisher_prometheus_transient_material"),
        ("stale-final-harness", "publisher_prometheus_exact_source_or_caller"),
        ("wrong-first-publication", "publisher_prometheus_exact_source_or_caller"),
        ("prior-wrapper", "publisher_prometheus_wrapper_pin"),
        ("rewound-controller", "publisher_prometheus_source_ancestry"),
        ("ambiguous-controller", "publisher_prometheus_direct_parent"),
        ("altered-squash", "publisher_repair_exact_squash"),
        ("wrong-original-Q", "publisher_repair_original_artifact"),
        ("wrong-original-S", "publisher_repair_original_artifact"),
        ("wrong-original-C", "publisher_repair_original_candidate_zip"),
    ],
)
def test_prometheus_repair_rejects_substituted_graph_or_original_subject(
    monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    historical = fault == "altered-squash"
    read, pr, _ = _prometheus_repair_git_fixture(monkeypatch, fault, historical=historical)
    with pytest.raises((QualificationError, ValueError), match="^" + diagnostic + "$"):
        runtime_surface.publisher_repair_dispatch(read, pr, historical=historical)


@pytest.mark.parametrize(
    "fault", ["wrong-controller", "wrong-callers", "wrong-number", "incomplete", "extra"]
)
def test_dispatched_prometheus_paths_crossbind_same_authenticated_coordinates(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    read, pr, _ = _prometheus_repair_git_fixture(monkeypatch, None, dispatched=True)
    grant = runtime_surface.publisher_repair_dispatch(read, pr)
    assert grant
    paths = set(runtime_surface._PROM_REPAIR_PATHS)
    runtime_surface.require_dispatched_publisher_repair_paths(
        read, pr["number"], grant, paths, historical=False
    )
    if fault == "wrong-controller":
        grant["controller"] = "d" * 40
    elif fault == "wrong-callers":
        grant["callers"] = "c" * 40
    elif fault == "wrong-number":
        grant["pr"] = "82"
    elif fault == "incomplete":
        paths.remove("scripts/QUICK_FIX_PRODUCTION.sh")
    else:
        paths.add(".github/workflows/frontend-ci.yml")
    with pytest.raises(QualificationError, match="^publisher_prometheus_exact_material$"):
        runtime_surface.require_dispatched_publisher_repair_paths(
            read, pr["number"], grant, paths, historical=False
        )


def test_prometheus_repair_paths_remain_outside_generic_maintenance_class() -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    additions = runtime_surface._PROM_REPAIR_PATHS - runtime_surface._PUBLISHER_REPAIR_FILES
    assert len(runtime_surface._PROM_REPAIR_PATHS) == 18
    assert additions == {
        "scripts/ci/prometheus_source_image.py",
        "tests/test_prometheus_source_image.py",
        "tests/test_notify_premium_alias_checkpoint_failure.py",
        ".github/workflows/nightly-tests.yml",
        "scripts/QUICK_FIX_PRODUCTION.sh",
    }
    for path in additions:
        with pytest.raises(
            QualificationError, match="^publisher_repair_complete_maintenance_delta$"
        ):
            runtime_surface.require_publisher_repair_paths({".github/workflows/ci.yml", path})


def test_special_baseline_can_record_native_hook_as_separate_commit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    read, pr, material = _prometheus_repair_git_fixture(
        monkeypatch, "hook-before-U", repository=tmp_path / "git", dispatched=True
    )
    grant = runtime_surface.publisher_repair_dispatch(read, pr)
    assert grant is not None and grant["controller"] == material["controller"]


@pytest.mark.parametrize(
    "history",
    ["docs-before-restore", "docs-with-restore", "corrected-post-W", "corrected-AM-helper"],
)
def test_corrected_controller_requires_implementation_or_regression_delta(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, history: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    read, pr, material = _prometheus_repair_git_fixture(
        monkeypatch, history, repository=tmp_path / "git", dispatched=True
    )
    if history in ("docs-before-restore", "docs-with-restore"):
        with pytest.raises(QualificationError, match="^publisher_prometheus_distinct_correction$"):
            runtime_surface.publisher_repair_dispatch(read, pr)
        return
    grant = runtime_surface.publisher_repair_dispatch(read, pr)
    assert grant is not None
    assert (grant["controller"], grant["callers"]) == (material["controller"], material["callers"])


def _stabilization_successor_fixture(
    monkeypatch: pytest.MonkeyPatch,
    blob: Callable[[bytes], str],
    node: Callable[..., str],
    controller: str,
    historical_w: str,
    old_templates: dict[str, tuple[str, bytes]],
    published: dict[str, tuple[str, bytes]],
    fault: str,
) -> tuple[str, str, dict[str, tuple[str, bytes]], list[str]]:
    """Form the intended edge inventory before introducing a single candidate mutation."""
    callers = runtime_surface._STABILIZATION_CALLERS
    checker = runtime_surface._STABILIZATION_CHECKER
    helper = "scripts/ci/build_bookworm_libzstd.sh"
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_FIRST_K", controller)
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_FIRST_W", historical_w)
    previous = dict(published)
    parent = historical_w
    chain = [controller, historical_w]
    expected_edges = []
    for stage, (_, _, paths) in enumerate(runtime_surface._STABILIZATION_SUCCESSOR_EDGES):
        updated = dict(previous)
        expected: dict[str, tuple[tuple[str, str], tuple[str, str] | None]] = {}
        for path in paths:
            mode, before = previous[path]
            after = before + str(stage).encode()
            if path == helper:
                del updated[path]
                expected[path] = ((mode, blob(before)), None)
            else:
                updated[path] = (mode, after)
                expected[path] = ((mode, blob(before)), (mode, blob(after)))
        if stage == 2 and fault == "successor-package-baseline-drift":
            updated[".secrets.baseline"] = ("100644", b"unreviewed package baseline")
        digest = hashlib.sha256(
            json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if stage == 1 and fault == "successor-missing":
            path = "tests/test_pr_review_material_seal.py"
            updated[path] = previous[path]
        if stage == 3 and fault == "successor-mode":
            updated["Dockerfile"] = ("100755", updated["Dockerfile"][1])
        if stage == 3 and fault == "successor-undeleted":
            updated[helper] = previous[helper]
        if stage == 3 and fault == "successor-unrelated":
            updated["unreviewed.md"] = ("100644", b"extra")
        if stage == 3 and fault == "successor-reverted":
            parent = node(parent, {**previous, "unreviewed.md": ("100644", b"transient")}, "extra")
        if stage == 4 and fault == "successor-wrong-digest":
            digest = "0" * 64
        parent = node(parent, updated, f"reviewed stage {stage}")
        chain.append(parent)
        expected_edges.append((parent, digest, paths))
        previous = updated
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_SUCCESSOR_EDGES", tuple(expected_edges))
    restored = {**previous, **{p: old_templates[p] for p in callers}}
    if fault == "successor-restore-one":
        restored[".github/workflows/cd.yml"] = previous[".github/workflows/cd.yml"]
    if fault == "successor-wrong-incumbent":
        restored[".github/workflows/cd.yml"] = ("100644", b"other incumbent")
    reset = node(parent, restored, "restore both old controller templates")
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_SUCCESSOR_RESET", reset)
    baseline_path = ".secrets.baseline"
    prior_baseline = restored[baseline_path][1]
    updated_baseline = prior_baseline + b" reviewed verifier baseline"
    expected_delta = {
        baseline_path: (("100644", blob(prior_baseline)), ("100644", blob(updated_baseline)))
    }
    baseline_digest = hashlib.sha256(
        json.dumps(expected_delta, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if fault == "successor-verifier-baseline-drift":
        updated_baseline += b" foreign row"
    staged = {**restored, baseline_path: ("100644", updated_baseline)}
    baseline = node(reset, staged, "stock verifier baseline")
    monkeypatch.setattr(
        runtime_surface, "_STABILIZATION_VERIFIER_BASELINE", (baseline, baseline_digest)
    )
    draft = dict(staged)
    for path in runtime_surface._STABILIZATION_SUCCESSOR_VERIFIER_PATHS:
        draft[path] = ("100644", draft[path][1] + b" successor")
    slot = b'\n_STABILIZATION_TECH_V2 = ""  # pragma: allowlist secret\n'
    draft[checker] = ("100644", draft[checker][1] + slot)
    if fault == "successor-unreviewed-test":
        del draft["tests/test_docker_runtime_dependency_surface.py"]
    technical = node(
        reset if fault == "successor-skipped-baseline" else baseline,
        draft,
        "successor verifier",
        parent if fault == "successor-merge" else None,
    )
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_TECH_V2", technical)
    selected = draft[checker][1].replace(
        slot, slot.replace(b'""', b'"' + technical.encode() + b'"')
    )
    if fault == "successor-self-designation":
        selected += b"# foreign material"
    designated = {**draft, checker: ("100644", selected)}
    k = node(technical, designated, "one owner designation")
    candidate = dict(designated)
    for path in callers:
        mode, raw = designated[path]
        candidate[path] = (mode, raw.replace(b"a" * 40, k.encode()))
    if fault == "successor-caller-byte":
        path = ".github/workflows/cd.yml"
        candidate[path] = ("100644", candidate[path][1] + b"extra")
    w = node(k, candidate, "designated callers")
    chain.extend((reset, baseline, technical))
    if fault.startswith("excon-"):
        return _excon_publisher_fixture(
            monkeypatch, blob, node, k, w, designated, candidate, chain, fault
        )
    return k, w, candidate, chain


def _excon_publisher_fixture(
    monkeypatch: pytest.MonkeyPatch,
    blob: Callable[[bytes], str],
    node: Callable[..., str],
    k1: str,
    w1: str,
    controller_tree: dict[str, tuple[str, bytes]],
    caller_tree: dict[str, tuple[str, bytes]],
    chain: list[str],
    fault: str,
) -> tuple[str, str, dict[str, tuple[str, bytes]], list[str]]:
    checker = runtime_surface._STABILIZATION_CHECKER
    callers = runtime_surface._STABILIZATION_CALLERS
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_PRIOR_K", k1)
    monkeypatch.setattr(
        runtime_surface, "_STABILIZATION_PRIOR_W", k1 if fault == "excon-wrong-W1" else w1
    )
    parent, previous = w1, caller_tree
    chain.extend((k1, w1))
    edges = []
    for index, (_, _, paths) in enumerate(runtime_surface._STABILIZATION_EXCON_EDGES):
        updated = dict(previous)
        expected = {}
        for path in paths:
            old = previous.get(path)
            if path in callers:
                new = controller_tree[path]
                if fault == "excon-wrong-template" and path.endswith("cd.yml"):
                    new = (new[0], new[1] + b"# foreign caller")
            else:
                new = ("100644", (old[1] if old else b"") + b" reviewed update")
            updated[path] = new
            expected[path] = (
                None if old is None else (old[0], blob(old[1])),
                (new[0], blob(new[1])),
            )
        digest = hashlib.sha256(
            json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if index == 0:
            if fault == "excon-extra":
                updated["extra.md"] = ("100644", b"extra")
            elif fault == "excon-omitted":
                del updated["docs/security/PR_2513_EXCON_REMEDIATION.md"]
            elif fault == "excon-profile-substitution":
                updated[".github/workflows/frontend-ci.yml"] = ("100644", b"other workflow")
        if index == 2 and fault == "excon-stale-baseline":
            updated[".secrets.baseline"] = previous[".secrets.baseline"]
        parent = node(parent, updated, f"reviewed Excon transition {index}")
        chain.append(parent)
        edges.append((parent, digest, paths))
        previous = updated
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_EXCON_EDGES", tuple(edges))
    slot = b'\n_STABILIZATION_TECH_V3 = ""  # pragma: allowlist secret\n'
    prototype = previous[checker][1] + slot
    draft = {**previous, checker: ("100644", prototype)}
    test = "tests/test_docker_runtime_dependency_surface.py"
    draft[test] = ("100644", previous[test][1] + b" new cases")
    doc = "docs/security/CVE-2026-124851-libzstd.md"
    before = previous[doc][1]
    after = before + b" reviewed rollback wording"
    monkeypatch.setattr(
        runtime_surface,
        "_STABILIZATION_LIBZSTD_DOC_EDIT",
        (("100644", blob(before)), ("100644", blob(after))),
    )
    draft[doc] = (
        "100644",
        after + b" extra edit" if fault == "excon-wrong-rollback-doc" else after,
    )
    technical = node(
        parent, draft, "second reviewed verifier", w1 if fault == "excon-nonlinear" else None
    )
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_TECH_V3", technical)
    selected = prototype.replace(slot, slot.replace(b'""', b'"' + technical.encode() + b'"'))
    if fault == "excon-foreign-designation":
        selected += b"foreign edits"
    designated = {**draft, checker: ("100644", selected)}
    k = node(technical, designated, "second owner designation")
    candidate = dict(designated)
    for path in callers:
        candidate[path] = ("100644", designated[path][1].replace(b"a" * 40, k.encode()))
    if fault == "excon-single-caller":
        candidate[".github/workflows/cd.yml"] = designated[".github/workflows/cd.yml"]
    w = node(k, candidate, "second reviewed callers")
    return k, w, candidate, [*chain, technical]


def _exercise_stabilization_native_readers(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    pr: dict[str, Any],
    grant: dict[str, str],
    incumbent: str,
    read: Callable[[str], Any],
    endpoints: dict[str, Any],
    blob: Callable[[bytes], str],
) -> None:
    """The actual AM readers enumerate local Git paths independently of the API fixture."""
    import time
    from types import SimpleNamespace
    from typing import cast
    from scripts.ci import fetch_docker_source_artifacts as fetch
    from scripts.ci.prometheus_source_image import GHCR_REPOSITORY, GitHubRead

    # The historical package and Excon trees both retain the original 0.34.2 subject.
    subject, producer = _repair_subject_fixture()
    assert all(grant[key] == value for key, value in subject.items())
    monkeypatch.setattr(fetch, "_ALERT_ACCEPTED_CANDIDATE", producer)
    prefix = "/repos/" + GHCR_REPOSITORY

    def api_read(path: str, **kwargs: Any) -> Any:
        assert path.startswith(prefix)
        return read(path.removeprefix(prefix))

    def raw_read(path: str, *, maximum: int = 16 * 1024**2) -> bytes:
        value = api_read(path)
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        assert len(raw) <= maximum
        return raw

    def capture(command: list[str], limit: int, *, environment: dict[str, str]) -> bytes:
        boundary = command.index("-C")
        assert command[boundary + 1] == str(root)
        result = _fixture_git(root, *command[boundary + 2 :])
        assert len(result) <= limit
        return result

    api = cast(
        GitHubRead,
        SimpleNamespace(
            json=api_read,
            raw=raw_read,
            _capture=capture,
            private=root.parent,
            deadline=time.monotonic() + 120,
        ),
    )
    head = pr["head"]["sha"]
    controller = grant["controller"]
    if pr["merged"]:
        squash = pr["merge_commit_sha"]
        endpoints[f"/commits/{squash}/pulls?per_page=2"] = [{"number": pr["number"]}]
        for path in runtime_surface._STABILIZATION_CALLERS:
            raw = _fixture_git(root, "cat-file", "blob", controller + ":" + path)
            oid = blob(raw)
            endpoints[f"/contents/{path}?ref={controller}"] = {
                **endpoints["/git/blobs/" + oid],
                "type": "file",
                "path": path,
            }
        assert (
            fetch._alertmanager_publisher_history(api, root, grant["base"], squash, incumbent)
            == controller
        )
    else:
        _fixture_git(root, "checkout", "--detach", "-q", head)
        monkeypatch.setenv(
            "GITHUB_WORKFLOW_REF",
            f"{runtime_surface.CADDY_REPOSITORY}/.github/workflows/ci.yml@refs/pull/2513/merge",
        )
        monkeypatch.setenv("GITHUB_WORKFLOW_SHA", head)
        fetch._alertmanager_transition_successor(
            api, root, head, controller, pr["number"], grant=grant
        )


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        (None, None),
        ("historical", None),
        ("excon-live", None),
        ("excon-landed", None),
        ("excon-wrong-W1", "publisher_stabilization_successor_order"),
        ("excon-extra", "publisher_repair_complete_maintenance_delta"),
        ("excon-omitted", "publisher_stabilization_successor_delta"),
        ("excon-wrong-rollback-doc", "publisher_stabilization_libzstd_doc_edit"),
        ("excon-profile-substitution", "publisher_stabilization_successor_delta"),
        ("excon-wrong-template", "publisher_stabilization_restore_callers"),
        ("excon-stale-baseline", "publisher_stabilization_successor_delta"),
        ("excon-nonlinear", "publisher_prometheus_direct_parent"),
        ("excon-foreign-designation", "publisher_stabilization_designation_bytes"),
        ("excon-single-caller", "publisher_stabilization_callers"),
        ("successor-live", None),
        ("successor-package-baseline-drift", "publisher_stabilization_successor_delta"),
        ("successor-verifier-baseline-drift", "publisher_stabilization_successor_delta"),
        ("successor-skipped-baseline", "publisher_stabilization_successor_order"),
        ("successor-landed", None),
        ("successor-caller-byte", "publisher_repair_exact_caller_pin_bytes"),
        ("successor-missing", "publisher_stabilization_successor_delta"),
        ("successor-mode", "publisher_repair_complete_maintenance_delta"),
        ("successor-unreviewed-test", "publisher_stabilization_successor_verifier"),
        ("successor-unrelated", "publisher_repair_complete_maintenance_delta"),
        ("successor-undeleted", "publisher_stabilization_successor_delta"),
        ("successor-wrong-digest", "publisher_stabilization_successor_delta"),
        ("successor-reverted", "publisher_stabilization_successor_edge"),
        ("successor-restore-one", "publisher_stabilization_restore_callers"),
        ("successor-wrong-incumbent", "publisher_stabilization_restore_callers"),
        ("successor-self-designation", "publisher_stabilization_designation_bytes"),
        ("successor-merge", "publisher_prometheus_direct_parent"),
        ("corrected", None),
        ("corrected-checkpoint", None),
        ("corrected-checkpoint-omitted", "publisher_stabilization_exact_producer_edge"),
        ("corrected-checkpoint-extra", "publisher_repair_complete_maintenance_delta"),
        ("corrected-checkpoint-doc", "publisher_stabilization_checkpoint_blob"),
        ("corrected-checkpoint-commands", "publisher_stabilization_checkpoint_blob"),
        ("corrected-checkpoint-test", "publisher_stabilization_checkpoint_blob"),
        ("corrected-checkpoint-p2", "publisher_stabilization_checkpoint_P2"),
        ("corrected-checkpoint-inventory", "publisher_stabilization_reviewed_sources"),
        ("corrected-direct-missing-p1", "rdev_selection_baseline"),
        ("corrected-direct-stale-p2", "rdev_selection_baseline"),
        ("corrected-direct-wrong-p2-row", "rdev_selection_baseline"),
        ("corrected-direct-baseline-drift", "rdev_selection_baseline"),
        ("corrected-noop-companion", "rdev_selection_baseline"),
        ("corrected-designation-only", "owner_producer_corrected_substantive_helper"),
        ("corrected-technical-extra", "publisher_repair_complete_maintenance_delta"),
        ("corrected-manifest", "owner_producer_corrected_source_bytes"),
        ("corrected-wrapper-extra", "owner_producer_corrected_deploy_wrapper_bytes"),
        ("corrected-wrapper-mode", "publisher_repair_source_regular_blob"),
        ("nosec-expiry", "publisher_stabilization_nosec_coordinates"),
        ("unfrozen", "publisher_stabilization_designation"),
        ("wrong-predecessor", "publisher_stabilization_producer_lineage"),
        ("wrong-parent", "publisher_stabilization_designation"),
        ("omitted", "publisher_stabilization_complete_material"),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("wrong-mode", "publisher_repair_complete_maintenance_delta"),
        ("wrapper", "publisher_stabilization_reviewed_sources"),
        ("caller-template", "publisher_stabilization_reviewed_sources"),
        ("owner-at-base", "publisher_stabilization_regular_material"),
        ("owner-omitted", "publisher_stabilization_complete_material"),
        ("owner-renamed", "publisher_repair_complete_maintenance_delta"),
        ("owner-executable", "publisher_stabilization_regular_material"),
        ("owner-symlink", "publisher_repair_complete_maintenance_delta"),
        ("owner-body", "publisher_stabilization_reviewed_sources"),
        ("python-owner-at-base", "publisher_stabilization_regular_material"),
        ("python-owner-omitted", "publisher_stabilization_complete_material"),
        ("python-owner-mode", "publisher_stabilization_regular_material"),
        ("filelock-lock-not-updated", "publisher_stabilization_complete_material"),
        ("filelock-lock-wrong-blob", "publisher_stabilization_reviewed_sources"),
        ("prior-leaf-absent", "publisher_stabilization_regular_material"),
        ("test", "publisher_stabilization_reviewed_sources"),
        ("baseline", "publisher_stabilization_reviewed_baseline"),
        ("controller", "publisher_stabilization_designation_bytes"),
        ("caller", "publisher_repair_exact_caller_pin_bytes"),
        ("mapping-mode", "publisher_repair_regular_mapping_path"),
        ("mapping-sibling", "publisher_repair_complete_maintenance_delta"),
    ],
)
def test_stabilization_publisher_checks_complete_sources_without_dispatch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str | None, diagnostic: str | None
) -> None:
    from scripts.ci import prometheus_source_image as prom
    from scripts.ci.prometheus_source_image import QualificationError, canonical_data
    from tests.test_deploy_contract_scripts import _synthetic_prometheus_manifest
    from tests.test_prometheus_source_image import (
        _bootstrap_fixture_baseline,
        _bootstrap_fixture_manifest,
    )

    excon = bool(fault and fault.startswith("excon-"))
    successor = excon or bool(fault and fault.startswith("successor-"))
    repository = tmp_path / "git" if successor and diagnostic is None else None
    endpoints, blob, node = _publisher_git_fixture_objects(repository)
    checker = runtime_surface._STABILIZATION_CHECKER
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    dot = ".secrets.baseline"
    source_paths = runtime_surface._stabilization_sources()
    paths = source_paths | runtime_surface._STABILIZATION_COMPANIONS
    callers = runtime_surface._STABILIZATION_CALLERS
    wrappers = {
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "scripts/QUICK_FIX_PRODUCTION.sh",
    }
    stock = {p: ("100755" if p in wrappers else "100644", p.encode()) for p in paths}
    if excon:
        for path in runtime_surface._STABILIZATION_EXCON_PATHS - {
            "docs/security/PR_2513_EXCON_REMEDIATION.md"
        }:
            stock[path] = ("100644", path.encode())
    if successor:
        for path in runtime_surface._STABILIZATION_PACKAGE_PATHS - paths:
            stock[path] = ("100644", path.encode())
        for path in (
            "tests/__init__.py",
            "tests/test_notify_premium_alias_checkpoint_failure.py",
            "scripts/ops/notify_premium_alias_checkpoint_failure.py",
        ):
            stock[path] = ("100644", path.encode())
    reviewed = {p: (mode, raw + b" reviewed") for p, (mode, raw) in stock.items() if p in paths}
    fixture = runtime_surface._STABILIZATION_NOSEC
    old_positions = (30, 1153, 2973, 3202, 5290)
    new_positions = (31, 1154, 2983, 3212, 5373)

    def coordinates(positions: tuple[int, ...]) -> bytes:
        return b"unchanged row\n" + b"".join(
            f"scripts/ci/prometheus_source_image.py:{n} remove-by=2026-12-13 ref=PR-2494\n".encode()
            for n in positions
        )

    stock[fixture] = ("100644", coordinates(old_positions))
    reviewed[fixture] = ("100644", coordinates(new_positions))
    owner = runtime_surface._STABILIZATION_NPM_OWNER
    if fault != "owner-at-base":
        del stock[owner]
    python_owner = prom.OWNER_FILELOCK_EVIDENCE
    if fault != "python-owner-at-base":
        del stock[python_owner]
    if fault == "prior-leaf-absent":
        del stock["Dockerfile"]
    source, accepted = _repair_subject_fixture()
    stock[helper] = ("100644", f"_ALERT_ACCEPTED_CANDIDATE: dict = {accepted!r}\n".encode())
    reviewed[helper] = ("100644", stock[helper][1] + b"# reviewed sources\n")
    baseline = {"generated_at": "2026-01-01T00:00:00Z", "results": {}}
    stock[dot] = ("100644", canonical_data(baseline))
    reviewed[dot] = ("100644", canonical_data({**baseline, "generated_at": "2026-02-01T00:00:00Z"}))
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_BASELINE", blob(reviewed[dot][1]))
    incumbent = "a" * 40
    prototype = f"  ALERTMANAGER_CONTROLLER_SOURCE: '{incumbent}'\n"
    for label, key in (("qualification", "q"), ("support", "s"), ("candidate", "c")):
        run, artifact = source[key].split("/")
        prototype += (
            f"--alertmanager-{label}-run {run} --alertmanager-{label}-artifact {artifact} "
            + chr(92)
            + f"\n  --alertmanager-{label}-source {source['source']}\n"
        )
    prior_bytes = b"old trusted Prometheus control"
    old_ctrl = node(None, {prom.PRODUCER_FILES[0]: ("100644", prior_bytes)}, "prior control")
    monkeypatch.setattr(runtime_surface, "_PROM_REPAIR_SOURCE", old_ctrl)

    def pin_assertion(raw: bytes) -> bytes:
        return f'len(raw) != {len(raw)} or hashlib.sha256(raw).hexdigest() != "{hashlib.sha256(raw).hexdigest()}"'.encode()

    prototype += (old_ctrl + "\n") * 4 + (pin_assertion(prior_bytes).decode() + "\n") * 3

    def row(data: bytes) -> bytes:
        return (
            rb"100644 blob " + blob(data).encode() + rb"\tscripts/ci/prometheus_source_image.py\0"
        )

    prototype += (row(prior_bytes).decode() + "\n") * 3
    nightly = ".github/workflows/nightly-tests.yml"
    stock[nightly] = (
        "100644",
        f"          CONTROLLER_SHA: {old_ctrl} # pragma: allowlist secret - public trusted control commit\n".encode(),
    )
    reviewed[nightly] = stock[nightly]
    for path in callers:
        stock[path] = ("100644", prototype.encode())
        reviewed[path] = ("100644", prototype.encode() + b"# reviewed shell correction\n")
    for kind in ("staging", "production", "production.selfhosted"):
        stock[f"deploy/docker-compose.{kind}.yaml"] = (
            "100644",
            f"  alertmanager:\n    image: ghcr.io/katsiarynakavaleuskaya/pulseplate@{source['manifest']}\n".encode(),
        )
    stock["deploy/prometheus/Containerfile"] = ("100644", prom.finite_recipe())
    technical_tree = {**stock, **reviewed}
    slot = b'\n_STABILIZATION_TECHNICAL = ""  # pragma: allowlist secret\n'
    technical_tree[checker] = ("100644", b"prototype" + slot)
    healthy_tree = dict(technical_tree)
    if fault == "owner-omitted":
        del technical_tree[owner]
    elif fault == "owner-renamed":
        technical_tree[owner + ".other"] = technical_tree.pop(owner)
    elif fault in {"owner-executable", "owner-symlink"}:
        technical_tree[owner] = (
            "100755" if fault == "owner-executable" else "120000",
            reviewed[owner][1],
        )
    elif fault == "owner-body":
        technical_tree[owner] = ("100644", b"unreviewed owner document")
    elif fault == "python-owner-omitted":
        del technical_tree[python_owner]
    elif fault == "python-owner-mode":
        technical_tree[python_owner] = ("100755", reviewed[python_owner][1])
    elif fault == "filelock-lock-not-updated":
        technical_tree["requirements-rag-vector-cpu.txt"] = stock["requirements-rag-vector-cpu.txt"]
    elif fault == "filelock-lock-wrong-blob":
        technical_tree["requirements-rag-vector-cpu.txt"] = ("100644", b"unreviewed lock bytes")
    elif fault == "omitted":
        technical_tree["RUNBOOK_AGENT.md"] = stock["RUNBOOK_AGENT.md"]
    elif fault == "extra":
        technical_tree["unreviewed.py"] = ("100644", b"foreign")
    elif fault == "wrong-mode":
        technical_tree["scripts/deploy.sh"] = ("100644", reviewed["scripts/deploy.sh"][1])
    elif fault in {"wrapper", "test", "caller-template"}:
        path = {
            "wrapper": "scripts/deploy.sh",
            "test": "tests/test_pr_review_material_seal.py",
            "caller-template": ".github/workflows/cd.yml",
        }[fault]
        mode, raw = technical_tree[path]
        technical_tree[path] = (mode, raw + b"\nforeign")
    elif fault == "nosec-expiry":
        technical_tree[fixture] = (
            "100644",
            reviewed[fixture][1].replace(b"2026-12-13", b"2026-12-14", 1),
        )
    elif fault == "baseline":
        technical_tree[dot] = ("100644", canonical_data({**baseline, "changed_policy": True}))
    base = node(None, stock, "B")
    published_tree = dict(stock)
    for path in callers:
        published_tree[path] = ("100644", prototype.replace(incumbent, "f" * 40).encode())
    predecessor = node(base, published_tree, "previously reviewed callers")
    monkeypatch.setattr(prom, "OWNER_BOOTSTRAP_BASE", base)

    p2_material: dict[str, dict[str, tuple[str, bytes]]] = {}
    corrected = bool(fault and fault.startswith("corrected"))
    encode = _bootstrap_fixture_manifest if corrected else canonical_data

    def producer_chain(
        before: dict[str, tuple[str, bytes]],
    ) -> tuple[list[str], dict[str, tuple[str, bytes]]]:
        stage_zero = {
            "schema": prom.IMAGE_SCHEMA,
            "phase": "source_prepared",
            # The original stabilization chain used the Go 1.27.4 archive.
            "inputs": prom.declared_inputs(compiler_artifact=prom.PREVIOUS_GO),
            "candidate": None,
            "selection": None,
        }
        first_material = dict(before)
        if corrected:
            for path in prom.OWNER_FILELOCK_PATHS - {python_owner}:
                first_material[path] = stock[path]
            del first_material[python_owner]
            initial_baseline = _bootstrap_fixture_baseline(encode(stage_zero), retained=False)
            first_material[dot] = ("100644", initial_baseline)
            monkeypatch.setattr(runtime_surface, "_STABILIZATION_BASELINE", blob(initial_baseline))
            for path in prom.OWNER_BOOTSTRAP_DEPLOY_WRAPPERS:
                mode, raw = first_material[path]
                old_digest = prom.sha(first_material[prom.PRODUCER_FILES[0]][1])
                assignment = (
                    f'\nPROMETHEUS_CONTRACT_HELPER_SHA256="{old_digest}"'
                    " # pragma: allowlist secret - public source digest\n"
                )
                first_material[path] = (mode, raw + assignment.encode())
        c = node(predecessor, first_material, "C")
        prepared_tree = dict(first_material)
        for path in callers:
            prepared_tree[path] = (
                "100644",
                before[path][1]
                .replace(old_ctrl.encode(), c.encode())
                .replace(
                    pin_assertion(prior_bytes), pin_assertion(before[prom.PRODUCER_FILES[0]][1])
                )
                .replace(row(prior_bytes), row(before[prom.PRODUCER_FILES[0]][1])),
            )
        prepared_tree[nightly] = (
            "100644",
            before[nightly][1].replace(old_ctrl.encode(), c.encode()),
        )

        def set_manifest(tree: dict[str, tuple[str, bytes]], value: dict[str, Any]) -> None:
            tree[prom.MANIFEST_PATH] = ("100644", encode(value))

        set_manifest(prepared_tree, stage_zero)
        p0 = node(c, prepared_tree, "P0")
        first_c, first_p0 = c, p0
        monkeypatch.setattr(prom, "OWNER_FIRST_P0", p0)
        monkeypatch.setattr(prom, "OWNER_FIRST_CONTROL", c)
        if corrected:
            initial_inventory = {
                n: {"bytes": len(prepared_tree[n][1]), "sha256": prom.sha(prepared_tree[n][1])}
                for n in (*prom.PRODUCER_FILES, prom.MANIFEST_PATH)
            }
            monkeypatch.setattr(
                prom, "OWNER_FIRST_DIGEST", prom.sha(prom.canonical_data(initial_inventory))
            )
            helper_path, workflow, _ = prom.PRODUCER_FILES
            slot = b'\nOWNER_CORRECTED_MATERIAL = ""  # pragma: allowlist secret\n'
            k_tree = dict(prepared_tree)
            initial_helper = k_tree[helper_path][1]
            correction = (
                b"" if fault == "corrected-designation-only" else b"\n# reviewed helper correction"
            )
            k_tree[helper_path] = ("100644", initial_helper + correction + slot)
            k_tree[workflow] = ("100644", k_tree[workflow][1] + b"\n# corrected workflow")
            for path in prom.OWNER_FILELOCK_PATHS:
                k_tree[path] = before[path]
            previous_tree = dict(prepared_tree)
            previous_helper = initial_helper + slot.replace(b'""', b'"' + b"7" * 40 + b'"')
            previous_tree[helper_path] = ("100644", previous_helper)
            previous_p0 = node(p0, previous_tree, "second spent P0")
            previous_inventory = {
                name: {
                    "bytes": len(previous_tree[name][1]),
                    "sha256": prom.sha(previous_tree[name][1]),
                }
                for name in (*prom.PRODUCER_FILES, prom.MANIFEST_PATH)
            }
            monkeypatch.setattr(prom, "OWNER_SECOND_P0", previous_p0)
            monkeypatch.setattr(
                prom, "OWNER_SECOND_DIGEST", prom.sha(canonical_data(previous_inventory))
            )
            k = node(previous_p0, k_tree, "reviewed private K")
            monkeypatch.setattr(prom, "OWNER_CORRECTED_MATERIAL", k)
            c_tree = dict(k_tree)
            new_helper = k_tree[helper_path][1].replace(b'""', b'"' + k.encode() + b'"')
            c_tree[helper_path] = ("100644", new_helper)
            c = node(k, c_tree, "designated corrected C")
            prepared_tree = dict(c_tree)
            for path in callers:
                data = prepared_tree[path][1].replace(first_c.encode(), c.encode())
                data = data.replace(pin_assertion(initial_helper), pin_assertion(new_helper))
                prepared_tree[path] = ("100644", data.replace(row(initial_helper), row(new_helper)))
            prepared_tree[nightly] = (
                "100644",
                prepared_tree[nightly][1].replace(first_c.encode(), c.encode()),
            )
            for path in prom.OWNER_BOOTSTRAP_DEPLOY_WRAPPERS:
                mode, raw = prepared_tree[path]
                prepared_tree[path] = (
                    mode,
                    raw.replace(
                        prom.sha(initial_helper).encode(), prom.sha(new_helper).encode(), 1
                    ),
                )
            quick_fix = "scripts/QUICK_FIX_PRODUCTION.sh"
            mode, raw = prepared_tree[quick_fix]
            if fault == "corrected-wrapper-extra":
                prepared_tree[quick_fix] = (mode, raw + b"# unreviewed change\n")
            elif fault == "corrected-wrapper-mode":
                prepared_tree[quick_fix] = ("100644", raw)
            if fault == "corrected-manifest":
                prepared_tree[prom.MANIFEST_PATH] = (
                    "100644",
                    prepared_tree[prom.MANIFEST_PATH][1] + b" ",
                )
            p0 = node(c, prepared_tree, "corrected P0")
            for revision, parent, changed in (
                (c, k, [helper_path]),
                (p0, c, sorted(prom.OWNER_CORRECTED_PREPARATION_PATHS)),
            ):
                endpoints[f"/commits/{revision}?per_page=100&page=1"] = {
                    "sha": revision,
                    "parents": [{"sha": parent}],
                    "files": [{"filename": path, "status": "modified"} for path in changed],
                }

        def grant(tree: dict[str, tuple[str, bytes]], source_head: str) -> dict[str, Any]:
            inv = {
                n: {"bytes": len(tree[n][1]), "sha256": prom.sha(tree[n][1])}
                for n in (*prom.PRODUCER_FILES, prom.MANIFEST_PATH)
            }
            return {
                "executor_head": source_head,
                "executor_ref": prom.OWNER_BOOTSTRAP_REF,
                "nomination": {
                    "pr": "2513",
                    "base": base,
                    "control": c,
                    "p0": p0,
                    "source": source_head,
                    "source_digest": prom.sha(canonical_data(inv)),
                },
            }

        selected = _synthetic_prometheus_manifest()
        values = selected["inputs"]["oras"]["retained"]
        values.update(source_head=p0, owner_execution=grant(prepared_tree, p0))
        stage_one = prom.one_object(encode(stage_zero))
        stage_one["inputs"]["oras"]["retained"] = values
        p1tree = dict(prepared_tree)
        set_manifest(p1tree, stage_one)
        p1_parent = p0
        if corrected and fault != "corrected-direct-missing-p1":
            retained_baseline = _bootstrap_fixture_baseline(
                p1tree[prom.MANIFEST_PATH][1], retained=True
            )
            p1tree[dot] = ("100644", retained_baseline)
            p1_parent = node(
                p0, {**prepared_tree, dot: p1tree[dot]}, "valid stock baseline companion"
            )
            endpoints[f"/commits/{p1_parent}?per_page=100&page=1"] = {
                "sha": p1_parent,
                "parents": [{"sha": p0}],
                "files": [{"filename": dot, "status": "modified"}],
            }
        p1 = node(p1_parent, p1tree, "P1")
        selected["inputs"] = stage_one["inputs"]
        selected["candidate"]["producer"].update(
            source_head=p1,
            source_ref=prom.OWNER_BOOTSTRAP_REF,
            pr_number=2513,
            owner_execution=grant(p1tree, p1),
        )
        p2tree = dict(p1tree)
        set_manifest(p2tree, selected)
        p2_parent = p1
        if fault == "corrected-direct-stale-p2":
            p2tree[prom.MANIFEST_PATH] = ("100644", b"\n" + p2tree[prom.MANIFEST_PATH][1])
        elif fault == "corrected-direct-wrong-p2-row":
            raw = p2tree[prom.MANIFEST_PATH][1]
            old = b'"executor_ref": "refs/heads/'
            new = rb'"executor_ref": "refs\/heads/'
            assert raw.count(old) == 2
            p2tree[prom.MANIFEST_PATH] = ("100644", raw.replace(old, new, 1))
        elif fault == "corrected-direct-baseline-drift":
            p2tree[dot] = ("100644", p1tree[dot][1] + b"\n")
        elif fault == "corrected-noop-companion":
            unchanged = prom.one_object(p1tree[dot][1])
            unchanged["generated_at"] = "2026-12-06T01:00:00Z"
            p2tree[dot] = ("100644", canonical_data(unchanged))
            p2_parent = node(p1, {**p1tree, dot: p2tree[dot]}, "timestamp-only baseline companion")
            endpoints[f"/commits/{p2_parent}?per_page=100&page=1"] = {
                "sha": p2_parent,
                "parents": [{"sha": p1}],
                "files": [{"filename": dot, "status": "modified"}],
            }
        p2 = node(p2_parent, p2tree, "P2")
        frozen = dict(p2tree)
        for name in (checker, "tests/test_docker_runtime_dependency_surface.py"):
            frozen[name] = ("100644", frozen[name][1] + b"\nfinal inventory")
        p2_material[p2] = p2tree
        if fault == "corrected-technical-extra":
            frozen["scripts/AGENTS.md"] = ("100644", b"unreviewed late correction")
        if fault and fault.startswith("corrected-checkpoint"):
            targets = {
                "doc": "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
                "commands": "scripts/AGENTS.md",
                "test": "tests/test_prometheus_source_image.py",
            }
            pins = {}
            for label, path in targets.items():
                value = frozen[path][1] + b"\nreviewed correction"
                pins[path] = blob(value)
                if fault != "corrected-checkpoint-omitted" or label != "commands":
                    frozen[path] = (
                        "100644",
                        value + (b" extra" if fault == "corrected-checkpoint-" + label else b""),
                    )
            if fault == "corrected-checkpoint-extra":
                frozen[".dockerignore"] = ("100644", b"unreviewed")
            monkeypatch.setattr(runtime_surface, "_STABILIZATION_CHECKPOINT_P0", p0)
            monkeypatch.setattr(
                runtime_surface,
                "_STABILIZATION_CHECKPOINT_P2",
                "0" * 40 if fault == "corrected-checkpoint-p2" else p2,
            )
            monkeypatch.setattr(runtime_surface, "_STABILIZATION_CHECKPOINT_BLOBS", pins)
        technical = node(p2, frozen, "T")
        for sha, parent, names in (
            (first_p0, first_c, sorted(callers | {nightly, prom.MANIFEST_PATH})),
            (p1, p1_parent, [prom.MANIFEST_PATH]),
            (p2, p2_parent, [prom.MANIFEST_PATH]),
        ):
            endpoints[f"/commits/{sha}?per_page=100&page=1"] = {
                "sha": sha,
                "parents": [{"sha": parent}],
                "files": [{"filename": path, "status": "modified"} for path in names],
            }
        return [c, p0, p1, p2, technical], frozen

    healthy_phases, _ = producer_chain(healthy_tree)
    expected_source = p2_material[healthy_phases[-2]]
    digest = {p: blob(expected_source[p][1]) for p in source_paths}
    if fault == "corrected-checkpoint-inventory":
        digest["tests/test_prometheus_source_image.py"] = "0" * 40
    monkeypatch.setattr(
        runtime_surface,
        "_STABILIZATION_SOURCE_DIGEST",
        hashlib.sha256(canonical_data(digest)).hexdigest(),
    )
    phases, technical_tree = producer_chain(technical_tree)
    technical = phases[-1]
    designated = technical_tree[checker][1].replace(b'""', b'"' + technical.encode() + b'"')
    if fault == "controller":
        designated += b"\nforeign"
    controller_tree = {**technical_tree, checker: ("100644", designated)}
    controller = node(base if fault == "wrong-parent" else technical, controller_tree, "K")
    caller_tree = dict(controller_tree)
    for p in callers:
        raw = controller_tree[p][1].replace(incumbent.encode(), controller.encode())
        if fault == "caller" and p.endswith("cd.yml"):
            raw += b"\nforeign caller bytes"
        caller_tree[p] = ("100644", raw)
    w = node(controller, caller_tree, "W")
    successor_lineage: list[str] = []
    if successor:
        assert fault is not None
        controller, w, caller_tree, successor_lineage = _stabilization_successor_fixture(
            monkeypatch, blob, node, controller, w, controller_tree, caller_tree, fault
        )
    endpoints[f"/commits/{w}?per_page=100&page=1"] = {
        "sha": w,
        "parents": [{"sha": controller}],
        "files": [{"filename": p, "status": "modified"} for p in sorted(callers)],
    }
    mapping = "docs/review/PR_2513_FIXED_MAPPING.md"
    closed = {
        **caller_tree,
        mapping: ("100755" if fault == "mapping-mode" else "100644", b"mapping"),
    }
    if fault == "mapping-sibling":
        closed["unreviewed.py"] = ("100644", b"extra sibling")
    final = node(w, closed, "mapping")
    final_node = endpoints["/git/commits/" + final]
    endpoints[f"/commits/{final}?per_page=100&page=1"] = {
        **final_node,
        "commit": {"tree": final_node["tree"]},
        "files": [{"filename": mapping, "status": "added", "sha": blob(b"mapping")}],
    }
    historical = fault in ("historical", "successor-landed", "excon-landed")
    repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    pr = {
        "number": 2513,
        "base": {"ref": "main", "sha": base, "repo": repo},
        "head": {
            "ref": runtime_surface._STABILIZATION_BRANCH,
            "sha": w if fault in ("successor-live", "excon-live") else final,
            "repo": repo,
        },
        "created_at": "2025-12-01T00:00:00Z",
        "merged_at": "2026-01-02T00:00:00Z",
        "state": "closed" if historical else "open",
        "merged": historical,
        "merge_commit_sha": node(base, closed, "squash"),
    }
    endpoints["/pulls/2513"] = pr
    endpoints["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": base},
    }
    commits = [
        endpoints["/git/commits/" + sha]
        for sha in (predecessor, *phases, *successor_lineage, controller)
    ]
    endpoints[f"/compare/{base}...{controller}"] = {
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "status": "ahead",
        "ahead_by": len(commits),
        "behind_by": 0,
        "total_commits": len(commits),
        "commits": commits,
    }
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_BASE", base)
    monkeypatch.setattr(
        runtime_surface,
        "_STABILIZATION_PREDECESSOR",
        base if fault == "wrong-predecessor" else predecessor,
    )
    monkeypatch.setattr(
        runtime_surface, "_STABILIZATION_TECHNICAL", "" if fault == "unfrozen" else technical
    )
    grant = {"pr": "2513", "base": base, "controller": controller, "callers": w}
    actual_paths = set(paths)
    if excon:
        actual_paths.update(
            {
                ".github/workflows/frontend-ci.yml",
                "docs/security/PR_2513_EXCON_REMEDIATION.md",
                "ios/Gemfile.lock",
                "scripts/ci/check_rubyzip_fastlane.rb",
                "tests/test_caddy_deploy_provenance.py",
                "tests/test_rubyzip_fastlane.rb",
            }
        )
    if successor:
        actual_paths.update(
            {
                "scripts/ci/build_bookworm_libzstd.sh",
                "trivy/ignore-policy.rego",
                "docs/security/CVE-2026-124851-libzstd.md",
            }
        )

    def verify() -> None:
        runtime_surface.require_dispatched_publisher_repair_paths(
            endpoints.__getitem__, 2513, grant, actual_paths, historical=historical
        )

    if diagnostic is not None:
        with pytest.raises((ValueError, QualificationError), match=diagnostic):
            verify()
    else:
        verify()
        if repository is not None:
            native = _DispatchNativeFixture(pr, {**grant, **source})
            native.add(native.projection())
            _repair_fixture_clock(monkeypatch)
            if historical:
                _add_historical_reader_jobs(endpoints, pr, w, final, None)

            def read(path: str) -> Any:
                return endpoints[path] if path in endpoints else native.read(path)

            observed = runtime_surface.publisher_repair_dispatch(read, pr, historical=historical)
            assert observed is not None and observed["controller"] == controller
            _exercise_stabilization_native_readers(
                monkeypatch, repository, pr, observed, incumbent, read, endpoints, blob
            )
        with pytest.raises(QualificationError, match="publisher_stabilization_complete_material"):
            actual_paths.remove("Dockerfile")
            verify()
        with pytest.raises(QualificationError, match="publisher_repair_complete_maintenance_delta"):
            runtime_surface.require_publisher_repair_paths(set(paths))


@pytest.mark.parametrize("historical", [False, True])
def test_stabilization_publisher_keeps_ordinary_path_check_offline(historical: bool) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    calls: list[str] = []

    def unavailable(endpoint: str) -> Any:
        calls.append(endpoint)
        raise RuntimeError("recorded service unavailable")

    grant = {"pr": "2514", "base": runtime_surface._STABILIZATION_BASE}
    for base in (runtime_surface._STABILIZATION_BASE, "b" * 40):
        grant["base"] = base
        runtime_surface.require_dispatched_publisher_repair_paths(
            unavailable,
            2514,
            grant,
            {runtime_surface._STABILIZATION_CHECKER},
            historical=historical,
        )
        with pytest.raises(
            QualificationError, match="^publisher_repair_complete_maintenance_delta$"
        ):
            runtime_surface.require_dispatched_publisher_repair_paths(
                unavailable, 2514, grant, {"extra"}, historical=historical
            )
    assert calls == []


@pytest.mark.parametrize(
    ("number", "grant_pr", "wrong_base", "observed_number", "wrong_branch", "expected_calls"),
    [
        (2514, "2513", False, 2513, False, []),
        (2513, "2514", False, 2513, False, []),
        (2513, "2513", True, 2513, False, []),
        (2513, "2513", False, 2514, False, ["/pulls/2513"]),
        (2513, "2513", False, 2513, True, ["/pulls/2513"]),
    ],
)
def test_stabilization_publisher_rejects_partial_path_identity(
    number: int,
    grant_pr: str,
    wrong_base: bool,
    observed_number: int,
    wrong_branch: bool,
    expected_calls: list[str],
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    calls: list[str] = []

    def recorded_pr(endpoint: str) -> dict[str, Any]:
        calls.append(endpoint)
        branch = "unrelated" if wrong_branch else runtime_surface._STABILIZATION_BRANCH
        return {"number": observed_number, "head": {"ref": branch}}

    base = "b" * 40 if wrong_base else runtime_surface._STABILIZATION_BASE
    with pytest.raises(QualificationError, match="^publisher_stabilization_identity$"):
        runtime_surface.require_dispatched_publisher_repair_paths(
            recorded_pr,
            number,
            {"base": base, "pr": grant_pr},
            {runtime_surface._STABILIZATION_CHECKER},
            historical=False,
        )
    assert calls == expected_calls


@pytest.mark.parametrize(
    ("number", "branch", "base"),
    [
        (2513, "unrelated", runtime_surface._STABILIZATION_BASE),
        (2514, runtime_surface._STABILIZATION_BRANCH, runtime_surface._STABILIZATION_BASE),
        (2513, runtime_surface._STABILIZATION_BRANCH, "b" * 40),
    ],
)
def test_stabilization_publisher_rejects_partial_material_identity_without_reads(
    number: int, branch: str, base: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    with pytest.raises(QualificationError, match="^publisher_stabilization_identity$"):
        runtime_surface._publisher_repair_material(
            {}.__getitem__, base, "c" * 40, "d" * 40, {"number": number, "head": {"ref": branch}}
        )


@pytest.mark.parametrize("compress_fixed", [False, True])
def test_stabilization_publisher_maintained_source_requires_selected_manifest(
    monkeypatch: pytest.MonkeyPatch, compress_fixed: bool
) -> None:
    from scripts.ci import prometheus_source_image as prom

    prior: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        runtime_surface,
        "_stabilization_reader_material" if compress_fixed else "_stabilization_excon_material",
        lambda _read, base, controller, callers: prior.append((base, controller, callers)),
    )
    selected = "e" * 40
    monkeypatch.setattr(
        runtime_surface,
        "_STABILIZATION_TECH_V9" if compress_fixed else "_STABILIZATION_TECH_V4",
        selected,
    )

    def read_source(_read: object, revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert revision == selected and paths == (prom.MANIFEST_PATH,)
        return {prom.MANIFEST_PATH: prom.canonical_data({"phase": "source_prepared"})}

    monkeypatch.setattr(runtime_surface, "_publisher_source_files", read_source)
    base = runtime_surface._STABILIZATION_BASE
    with pytest.raises(prom.QualificationError, match="^publisher_maintained_selected_phase$"):
        runtime_surface._stabilization_maintained_material(
            lambda _path: None, base, "c" * 40, "f" * 40, compress_fixed=compress_fixed
        )
    k = prom._OWNER_K8 if compress_fixed else runtime_surface._STABILIZATION_EXCON_K
    w = prom._OWNER_W8 if compress_fixed else runtime_surface._STABILIZATION_EXCON_W
    assert prior == [(base, k, w)]


@pytest.mark.parametrize("kind", ["scanner", "budget"])
@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        (None, None),
        ("prefix-parent", "publisher_stabilization_successor_edge"),
        ("prefix-delta", "publisher_stabilization_successor_delta"),
        ("caller-template", "publisher_stabilization_{kind}_restore_callers"),
    ],
)
def test_stabilization_scanner_repair_keeps_the_reviewed_w3_and_reset(
    monkeypatch: pytest.MonkeyPatch, kind: str, fault: str | None, diagnostic: str | None
) -> None:
    from scripts.ci import prometheus_source_image as prom

    base = runtime_surface._STABILIZATION_BASE
    prefix = f"_STABILIZATION_{kind.upper()}_"
    slot = "_STABILIZATION_TECH_V5" if kind == "scanner" else "_STABILIZATION_TECH_V6"
    prior_k = getattr(runtime_surface, prefix + "PRIOR_K")
    prior_w = getattr(runtime_surface, prefix + "PRIOR_W")
    verify = getattr(runtime_surface, f"_stabilization_{kind}_material")
    docs, baseline, scanner, technical, controller, callers = (char * 40 for char in "123456")
    revisions = (docs, baseline, scanner)
    parents = dict(zip(revisions, (prior_w, docs, baseline), strict=True))
    paths = tuple(row[2] for row in getattr(runtime_surface, prefix + "EDGES"))
    deltas = {
        rev: {path: (("100644", "a" * 40), ("100644", "b" * 40)) for path in group}
        for rev, group in zip(revisions, paths, strict=True)
    }
    edges = tuple(
        (rev, prom.sha(prom.canonical_data(deltas[rev])), group)
        for rev, group in zip(revisions, paths, strict=True)
    )
    if fault == "prefix-parent":
        parents[baseline] = prior_w
    elif fault == "prefix-delta":
        deltas[scanner][".github/workflows/frontend-ci.yml"] = (
            ("100644", "a" * 40),
            ("100755", "b" * 40),
        )
    monkeypatch.setattr(runtime_surface, prefix + "EDGES", edges)
    monkeypatch.setattr(runtime_surface, slot, technical)
    monkeypatch.setattr(
        runtime_surface, "_prometheus_repair_parent", lambda _read, child: parents[child]
    )
    monkeypatch.setattr(
        runtime_surface,
        "_publisher_tree_delta",
        lambda _read, _parent, child, _paths: deltas[child],
    )
    observed: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        runtime_surface,
        (
            "_stabilization_maintained_material"
            if kind == "scanner"
            else "_stabilization_scanner_material"
        ),
        lambda _read, b, k, w: observed.append((b, k, w)),
    )
    monkeypatch.setattr(
        runtime_surface,
        "_stabilization_verifier_successor",
        lambda _read, b, parent, t, k, w, slot: observed.append(
            (b, parent, t, k, w, slot.decode())
        ),
    )

    def read_templates(_read: object, head: str, names: tuple[str, ...]) -> dict[str, bytes]:
        assert (
            head in {prior_k, scanner}
            and frozenset(names) == runtime_surface._STABILIZATION_CALLERS
        )
        return {
            name: (
                b"drift"
                if fault == "caller-template" and head == scanner and name.endswith("cd.yml")
                else b"incumbent"
            )
            for name in names
        }

    monkeypatch.setattr(runtime_surface, "_publisher_source_files", read_templates)
    read = {}.__getitem__
    if diagnostic:
        with pytest.raises(prom.QualificationError, match=f"^{diagnostic.format(kind=kind)}$"):
            verify(read, base, controller, callers)
        assert observed == [(base, prior_k, prior_w)]
    else:
        verify(read, base, controller, callers)
        assert observed == [
            (base, prior_k, prior_w),
            (
                base,
                scanner,
                technical,
                controller,
                callers,
                f'\n{slot} = ""  # pragma: allowlist secret\n',
            ),
        ]


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        (None, None),
        ("caller-template", "publisher_stabilization_recovery_restore_callers"),
        ("recover-content", "publisher_stabilization_successor_delta"),
    ],
)
def test_stabilization_caddy_recovery_preserves_w9_and_binds_exact_material(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, diagnostic: str | None
) -> None:
    from scripts.ci import prometheus_source_image as prom

    base = runtime_surface._STABILIZATION_BASE
    k9, w9, reset, repair, tech, k10, w10 = (char * 40 for char in "1234567")
    callers = runtime_surface._STABILIZATION_CALLERS
    repair_paths = frozenset({".github/workflows/cd.yml", "scripts/ci/caddy_compiler/promote.py"})
    deltas = {
        reset: dict.fromkeys(callers, (("100644", "a" * 40), ("100644", "b" * 40))),
        repair: dict.fromkeys(repair_paths, (("100644", "c" * 40), ("100644", "d" * 40))),
    }
    edges = tuple(
        (rev, prom.sha(prom.canonical_data(deltas[rev])), paths)
        for rev, paths in ((reset, callers), (repair, repair_paths))
    )
    if fault == "recover-content":
        deltas[repair]["scripts/ci/caddy_compiler/promote.py"] = (
            ("100644", "c" * 40),
            ("100644", "e" * 40),
        )
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_RECOVERY_K9", k9)
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_RECOVERY_W9", w9)
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_RECOVERY_EDGES", edges)
    monkeypatch.setattr(runtime_surface, "_STABILIZATION_TECH_V10", tech)
    monkeypatch.setattr(
        runtime_surface,
        "_prometheus_repair_parent",
        lambda _read, child: {reset: w9, repair: reset}[child],
    )
    monkeypatch.setattr(
        runtime_surface,
        "_publisher_tree_delta",
        lambda _read, _parent, child, _paths: deltas[child],
    )
    monkeypatch.setattr(
        runtime_surface,
        "_publisher_source_files",
        lambda _read, head, paths: dict.fromkeys(
            paths, b"wrong" if fault == "caller-template" and head == reset else b"incumbent"
        ),
    )
    observed: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        runtime_surface,
        "_stabilization_maintained_material",
        lambda _read, b, k, w, *, compress_fixed: observed.append((b, k, w, compress_fixed)),
    )
    monkeypatch.setattr(
        runtime_surface,
        "_stabilization_verifier_successor",
        lambda _read, b, parent, t, k, w, slot: observed.append((b, parent, t, k, w, slot)),
    )
    read = {}.__getitem__
    if diagnostic:
        with pytest.raises(prom.QualificationError, match=f"^{diagnostic}$"):
            runtime_surface._stabilization_caddy_recovery_material(read, base, k10, w10)
        assert observed == [(base, k9, w9, True)]
    else:
        runtime_surface._stabilization_caddy_recovery_material(read, base, k10, w10)
        assert observed == [
            (base, k9, w9, True),
            (
                base,
                repair,
                tech,
                k10,
                w10,
                b'\n_STABILIZATION_TECH_V10 = ""  # pragma: allowlist secret\n',
            ),
        ]


@pytest.mark.parametrize(
    "kind", ["scanner", "budget", "caddy_recovery", "workflow_guard", "alertmanager"]
)
@pytest.mark.parametrize("historical", [False, True])
def test_stabilization_scanner_dispatch_verifies_the_correct_endpoint(
    monkeypatch: pytest.MonkeyPatch, kind: str, historical: bool
) -> None:
    from scripts.ci import prometheus_source_image as prom

    base = runtime_surface._STABILIZATION_BASE
    branch = runtime_surface._STABILIZATION_BRANCH
    technical, controller, callers = (char * 40 for char in "123")
    pr = {"number": 2513, "head": {"ref": branch, "sha": callers}}
    read = {"/pulls/2513": pr}.__getitem__
    grant = {"pr": "2513", "base": base, "controller": controller, "callers": callers}
    seen: list[tuple[str, str, str]] = []
    slot = {
        "scanner": "_STABILIZATION_TECH_V5",
        "budget": "_STABILIZATION_TECH_V6",
        "caddy_recovery": "_STABILIZATION_TECH_V10",
        "workflow_guard": "_STABILIZATION_TECH_V11",
        "alertmanager": "_STABILIZATION_TECH_V12",
    }[kind]
    if kind in {"caddy_recovery", "workflow_guard", "alertmanager"}:
        monkeypatch.setattr(runtime_surface, "_STABILIZATION_TECH_V9", "e" * 40)
    monkeypatch.setattr(runtime_surface, slot, technical)
    monkeypatch.setattr(
        runtime_surface,
        "publisher_repair_head",
        lambda *_args, **_kwargs: (base, controller, callers),
    )
    monkeypatch.setattr(
        runtime_surface, "_prometheus_repair_parent", lambda _read, _child: technical
    )
    monkeypatch.setattr(prom, "require_native_ancestor", lambda *_args: None)
    monkeypatch.setattr(
        runtime_surface,
        f"_stabilization_{kind}_material",
        lambda _read, b, k, w: seen.append((b, k, w)),
    )
    expected = "scripts/ci/caddy_compiler/produce.sh"

    def delta(
        _read: object, left: str, endpoint: str, allowed: frozenset[str]
    ) -> dict[str, tuple[None, None]]:
        assert left == base and endpoint == (callers if historical else controller)
        assert expected in allowed and runtime_surface._STABILIZATION_EXCON_PATHS <= allowed
        staging = {
            "scripts/ops/staging_runtime_diagnostics.py",
            "tests/test_staging_runtime_diagnostics.py",
            "docs/deploy/STAGING.md",
        }
        assert allowed & staging == (staging if kind == "alertmanager" else set())
        if kind == "alertmanager":
            assert {
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/test_alertmanager_compress_controls.py",
                "tests/test_docker_workflow_build_path_contract.py",
            } <= allowed
        return {expected: (None, None)}

    monkeypatch.setattr(runtime_surface, "_publisher_tree_delta", delta)
    runtime_surface.require_dispatched_publisher_repair_paths(
        read, 2513, grant, {expected}, historical=historical
    )
    assert seen == [(base, controller, callers)]


def test_stabilization_publisher_pins_match_reviewed_inventory() -> None:
    """Independently reviewed Git blobs for the corrected stabilization material."""
    from scripts.ci.prometheus_source_image import canonical_data

    reviewed = {
        ".dockerignore": "6f785cd3c3f74980af3e993b0e455939dc7fd8aa",  # pragma: allowlist secret - public Git blob
        ".github/workflows/build.yml": "c0362082fe77d2e649a849be117e3c02882d0b0b",  # pragma: allowlist secret - public Git blob
        ".github/workflows/cd.yml": "92509829d3f8bfff68f0727fb1bfa6caebe9097d",  # pragma: allowlist secret - public Git blob
        ".github/workflows/ci.yml": "4af31608494066fed0f04ddfd61339cdd8b06156",  # pragma: allowlist secret - public Git blob
        ".github/workflows/nightly-tests.yml": "48292fdfc0100fec29c892d0fc217f7b63b90ff2",  # pragma: allowlist secret - public Git blob
        "AGENTS.md": "68c03842ad3030f31b3f052227bad58bd5f3f8fe",  # pragma: allowlist secret - public Git blob
        "Dockerfile": "8ab439c5658ce47211f0a83e4fabcac2267ca7c6",  # pragma: allowlist secret - public Git blob
        "RUNBOOK_AGENT.md": "db942dfda97503917bc2fd7881e33a5658286aa2",  # pragma: allowlist secret - public Git blob
        "constraints.txt": "0896f3c9fbd3f8b8d08f8e4c3f66cfc1b94988d6",  # pragma: allowlist secret - public Git blob
        "deploy/prometheus/image-manifest.json": "236d6e2a8830ee75a3ac221a009c11dc50c3fd19",  # pragma: allowlist secret - public Git blob
        "docs/orchestration/PR_ORCHESTRATION_CONTRACT_MATRIX.md": "e223cb8c6e1cb25a7d0e11e5fd5ac08076581f36",  # pragma: allowlist secret - public Git blob
        "docs/roadmap/BACKLOG_LEDGER.md": "da69991f380e1e7280e5bf1d8dfda3f20556fc4a",  # pragma: allowlist secret - public Git blob
        "docs/security/CVE-2026-sqlite-runtime-removal.md": "2d78687e1bd7760df6ece120ad18ee89d3608f3d",  # pragma: allowlist secret - public Git blob
        "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md": "43214b29c60d92b4985dc70d05c26b7dc171cdde",  # pragma: allowlist secret - public Git blob
        "docs/security/PR_2513_FILELOCK_REMEDIATION.md": "f086a7fab058e55e383f7442caa6fe8cf1f064bb",  # pragma: allowlist secret - public Git blob
        "docs/security/PR_2513_NPM_TRIVY_REMEDIATION.md": "704acffc8fc548a45170a113451369ffbe5dec28",  # pragma: allowlist secret - public Git blob
        "frontend/package-lock.json": "f12fa2f8fd3da8ae2eee41126d1e951cafb59622",  # pragma: allowlist secret - public Git blob
        "frontend/package.json": "35ffc9a4b981eda09b7417c74acac7cb88b5c5cf",  # pragma: allowlist secret - public Git blob
        "requirements-ci-lite.in": "0a15ff3e6c27e41e2e0a20f7897f6847a4ee886f",  # pragma: allowlist secret - public Git blob
        "requirements-ci-lite.txt": "57886f749ed962e5ea70c2c19c897bd5aaa777a7",  # pragma: allowlist secret - public Git blob
        "requirements-dev.in": "ec51450dd948788c8fda9f1b80197893f1b2d725",  # pragma: allowlist secret - public Git blob
        "requirements-dev.txt": "b6984ab10d15c61b20110c811c5293a9b1239b5e",  # pragma: allowlist secret - public Git blob
        "requirements-lock.txt": "3e301a88e0ec9a7a0dbf4daf0b39d5dcff6db60f",  # pragma: allowlist secret - public Git blob
        "requirements-rag-vector-cpu.in": "a4ab2ab78d51304edfafb79ca0951023f0cde639",  # pragma: allowlist secret - public Git blob
        "requirements-rag-vector-cpu.txt": "c80d90eb90f9d121664bfb0698920dc128a5fe17",  # pragma: allowlist secret - public Git blob
        "requirements-rag-vector.in": "6b13eac5f3df355a4f8063f2b4796767f1c85972",  # pragma: allowlist secret - public Git blob
        "requirements-rag-vector.txt": "81cda3bbe47b002ce9e081922af4c87afd855951",  # pragma: allowlist secret - public Git blob
        "scripts/QUICK_FIX_PRODUCTION.sh": "8fd2b974df2f4e44f497a876bdf281ccef11def3",  # pragma: allowlist secret - public Git blob
        "scripts/ci/check_jwt_fastlane_unblock.py": "ed38326e1b85972e0f8cf91e0403adaea0e2ca2b",  # pragma: allowlist secret - public Git blob
        "scripts/ci/check_pr_merge_readiness.py": "d9a0b5c299091d48eb38cb55acd73b9a34bee4d9",  # pragma: allowlist secret - public Git blob
        "scripts/ci/check_private_python_proxy_health.py": "878c01036524eb09d92861d096d8fad8d4d0c6d8",  # pragma: allowlist secret - public Git blob
        "scripts/ci/docker_source_artifacts.json": "a7432a7e17a5c56a0101f025285bed156e7a4d0b",  # pragma: allowlist secret - public Git blob
        "scripts/ci/fetch_docker_source_artifacts.py": "f2820f46d15981f768efaa5d4402c863dc59bf6b",  # pragma: allowlist secret - public Git blob
        "scripts/ci/prometheus_source_image.py": "746705326283916abd4bfaada45fc5315b1d317f",  # pragma: allowlist secret - public Git blob
        "scripts/deploy.sh": "bd4c917aea12886e1d02bd5e6932c2e9bcf8b6d5",  # pragma: allowlist secret - public Git blob
        "scripts/deploy_production.sh": "141d682a0afef58de60a014444ec3096ac4635e4",  # pragma: allowlist secret - public Git blob
        "scripts/orchestration/pr_review_evidence.py": "481835bd58fdc1bd38e08e65574b64c53a1bc37e",  # pragma: allowlist secret - public Git blob
        "scripts/orchestration/review_mapping_artifact.py": "d003660c62f17a59471fe01fdb89aabd68e61c30",  # pragma: allowlist secret - public Git blob
        "scripts/playwright_mcp.py": "83071d623ddf12db1407a60379832c55d0b3b7c2",  # pragma: allowlist secret - public Git blob
        "tests/fixtures/dependency_security_schema.json": "91abc1b7d5874402993b0a231d01c688c7972423",  # pragma: allowlist secret - public Git blob
        "tests/helpers/prometheus_control.py": "d6f6e75294441e59088d4f9f9fe5c3b5287f2ee9",  # pragma: allowlist secret - public Git blob
        "tests/test_cd_workflow_production_deploy_gate.py": "482f781bb8a59283cbc88e52edb315eb624edb68",  # pragma: allowlist secret - public Git blob
        "tests/test_ci_workflow_pr_size_governance_contract.py": "ce7e54f5aa315786732a32b1011196b0af2185c8",  # pragma: allowlist secret - public Git blob
        "tests/test_dependency_security_guard.py": "d9d2c97a4a8850e5ba29fa013961a2f1e483d8cf",  # pragma: allowlist secret - public Git blob
        "tests/test_docker_workflow_build_path_contract.py": "8b09a03d254dcc53cba9de80b79566bed3ebfeb1",  # pragma: allowlist secret - public Git blob
        "tests/test_frontend_dependency_guards.py": "332a3357e9f4890aa1aad961d2e8086652268021",  # pragma: allowlist secret - public Git blob
        "tests/test_jwt_fastlane_unblock_guard.py": "289efa396efbdc38bd902d2000acaccd0c44914a",  # pragma: allowlist secret - public Git blob
        "tests/test_pr_merge_readiness_gate.py": "d1d5f9b8de4c082906be42ae00a2b372c5bf297b",  # pragma: allowlist secret - public Git blob
        "tests/test_pr_review_material_seal.py": "47591a8e6ef722ac69e89f98cda00dd74fe5d58c",  # pragma: allowlist secret - public Git blob
        "tests/test_private_python_proxy_health.py": "aeb09ca9e8534ef59671054ff238555b8de3823b",  # pragma: allowlist secret - public Git blob
        "tests/test_prometheus_source_image.py": "1f629f30956f36670eadd371e4994d5864d381d3",  # pragma: allowlist secret - public Git blob
        "tests/test_review_mapping_artifact.py": "4f668ff2259e0036b7fe8599d83db0b7018ed0d9",  # pragma: allowlist secret - public Git blob
        "tests/test_root_npm_dependency_guards.py": "c58a109839953493b15e0d0dd85624553676d944",  # pragma: allowlist secret - public Git blob
        "tests/test_trivy_ignore_policy_expiry.py": "29ee224b231c23bd37dcd06dbd50888daacdcc65",  # pragma: allowlist secret - public Git blob
    }
    assert len(reviewed) == 54
    assert set(reviewed) == runtime_surface._stabilization_sources()
    assert (
        hashlib.sha256(canonical_data(reviewed)).hexdigest()
        == runtime_surface._STABILIZATION_SOURCE_DIGEST
    )
    oid = "23b766192d96ea4402f5852fd4689c4251d13f0e"  # pragma: allowlist secret - public Git blob
    assert runtime_surface._STABILIZATION_BASELINE == oid


@pytest.mark.parametrize(
    ("purpose", "fault"),
    [
        ("qualification", ""),
        ("pair", ""),
        ("qualification", "otel"),
        ("pair", "otel"),
        ("qualification", "otel-floor"),
        ("pair", "otel-history-drift"),
        ("pair", "running-Q"),
        ("pair", "already-dispatched"),
        ("pair", "second-job-drift"),
        ("pair", "clock-inversion"),
        ("pair", "second-clock-drift"),
        ("pair", "early-listed"),
        ("pair", "early-attempt"),
        ("pair", "early-start"),
        ("pair", "late-qualification-listed"),
        ("pair", "late-qualification-attempt"),
        ("pair", "late-qualification-start"),
        ("pair", "late-companion-listed"),
        ("pair", "late-companion-attempt"),
        ("pair", "late-companion-start"),
        ("pair", "protected-main-moved"),
    ],
)
def test_owner_pre_send_uses_authenticated_terminal_runs_before_emitting_inputs(
    purpose: str,
    fault: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts.ci import prometheus_source_image as prom
    from tests.test_prometheus_source_image import _OwnerStage

    early_clock = fault.startswith("early-")
    late_clock = fault.startswith("late-")
    repair = early_clock or late_clock or fault in {"clock-inversion", "second-clock-drift"}
    number = 2678 if fault == "protected-main-moved" else 2513
    if fault.startswith("otel"):
        number = 2507
    if repair or number == 2507:
        from datetime import datetime, timezone

        class CompletedClock(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:
                return cls(2026, 12, 21 if number == 2507 else 19, tzinfo=timezone.utc)

        monkeypatch.setattr(runtime_surface, "datetime", CompletedClock)
        if repair:
            number = 2508
    api = _OwnerStage(purpose, number, tmp_path, monkeypatch, corrected=number == 2513)
    prefix = "/repos/" + prom.GHCR_REPOSITORY
    api.records["/user"] = api.records[prefix]["owner"]
    if fault != "already-dispatched":
        api.listed.pop()  # only the real predecessor originals are visible prior to dispatch
    if fault == "otel-floor":
        assert api.listed[1]["id"] == 81
        api.listed[1]["created_at"] = "2026-12-20T00:04:56Z"
    if repair:
        q = api.listed[-1]
        assert q["id"] == 82
        q["created_at"] = q["run_started_at"]
        attempt = {
            **q,
            "created_at": "2026-12-18T01:59:01Z",
        }
        api.records[prefix + "/actions/runs/82/attempts/1"] = attempt
        q_job, companion = api.records[
            prefix + "/actions/runs/82/attempts/1/jobs?per_page=100&page=1"
        ]["jobs"]
        assert q_job["name"] == prom.OWNER_PRODUCER_STAGES["qualification"][1]
        assert companion["name"] == prom.P062_COMPANION
        q_job["started_at"] = "2026-12-18T02:00:05Z"
        companion["started_at"] = "2026-12-18T02:00:08Z"
        tool_job = api.records[prefix + "/actions/runs/81/attempts/1/jobs?per_page=100&page=1"][
            "jobs"
        ][0]
        tool_end = tool_job["completed_at"]
        if early_clock or late_clock:
            clock = fault.rsplit("-", 1)[1]
            if early_clock:
                changed = tool_end
            else:
                if fault.startswith("late-companion-"):
                    # The qualification itself must pass before checking the companion.
                    q_job["started_at"], companion["started_at"] = (
                        companion["started_at"],
                        q_job["started_at"],
                    )
                changed = "2026-12-18T02:00:06Z"
            if clock == "listed":
                q["created_at"] = changed
            elif clock == "attempt":
                attempt["created_at"] = changed
            else:
                assert clock == "start"
                q["run_started_at"] = attempt["run_started_at"] = changed
            release_clocks = (q["created_at"], attempt["created_at"], q["run_started_at"])
            if early_clock:
                assert min(release_clocks) == tool_end
                assert sum(clock <= tool_end for clock in release_clocks) == 1
                assert max(release_clocks) <= min(q_job["started_at"], companion["started_at"])
            else:
                assert tool_end < min(release_clocks)
                rejected_job = companion if fault.startswith("late-companion-") else q_job
                accepted_job = q_job if rejected_job is companion else companion
                assert sum(clock > rejected_job["started_at"] for clock in release_clocks) == 1
                assert (
                    rejected_job["started_at"] < max(release_clocks) <= accepted_job["started_at"]
                )
    if fault == "running-Q":
        q = api.listed[-1]
        assert q["id"] == 82
        q.update(status="in_progress", conclusion=None)
        jobs = api.records[prefix + "/actions/runs/82/attempts/1/jobs?per_page=100&page=1"]["jobs"]
        assert len(jobs) == 2 and all(j["conclusion"] == "success" for j in jobs)
    calls = []

    def fetch(self: Any, argv: list[str], maximum: int) -> bytes:
        assert argv[:6] == [api.gh, "api", "--hostname", "github.com", "--method", "GET"]
        calls.append(argv[-1])
        artifact = prefix + "/actions/artifacts/11"
        if argv[-1] == artifact and calls.count(artifact) == 1 and fault == "otel-history-drift":
            endpoint = prefix + "/actions/runs/50556994465/attempts/1/jobs?per_page=100&page=1"
            api.records[endpoint]["jobs"][-1]["started_at"] = "2026-12-20T00:02:41Z"
        if argv[-1] == artifact and calls.count(artifact) == 1 and fault == "second-clock-drift":
            # The first census is decoded. Only the second listing will change.
            api.listed[-1]["created_at"] = "2026-12-18T01:58:59Z"
        if argv[-1] == artifact and calls.count(artifact) == 2:
            if fault == "second-job-drift":
                jobs = api.records[prefix + "/actions/runs/82/attempts/1/jobs?per_page=100&page=1"][
                    "jobs"
                ]
                jobs[1]["id"] += 100
            elif fault == "protected-main-moved":
                api.records[prefix + "/branches/main"]["commit"]["sha"] = "1" * 40
        return api._capture(argv, maximum)

    def initialize(self: Any, *_args: Any) -> None:
        self.gh = api.gh
        self.deadline = api.deadline

    monkeypatch.setattr(prom.GitHubRead, "__init__", initialize)
    monkeypatch.setattr(prom.GitHubRead, "_capture", fetch)
    monkeypatch.setattr(prom.GitHubRead, "close", lambda _s: None)
    monkeypatch.setattr(runtime_surface, "_pre_send_control_imports", lambda *_args: None)
    rc = runtime_surface.main(
        [
            "owner-pre-send",
            "--control-root",
            str(Path(runtime_surface.__file__).resolve().parents[2]),
            "--control-python",
            runtime_surface.sys.executable,
            "--stage",
            purpose,
            "--pr",
            str(number),
            "--binding",
            prom._owner_binding(api.grant),
            "--source-ref",
            "refs/heads/" + api.records[prefix + f"/pulls/{number}"]["head"]["ref"],
            "--work-dir",
            str(tmp_path / "readback"),
        ]
    )
    captured = capsys.readouterr()
    assert calls[0] == "/user"
    if fault and fault not in {"clock-inversion", "otel"}:
        assert rc == 1 and not captured.out
        if early_clock:
            diagnostic = "pre_send_terminal_original"
        elif late_clock:
            diagnostic = "pre_send_required_job"
        else:
            diagnostic = {
                "running-Q": "pre_send_terminal_original",
                "already-dispatched": "owner_producer_stage_prefix",
                "second-job-drift": "declared_data_value",
                "second-clock-drift": "declared_data_value",
                "otel-floor": "pre_send_terminal_original",
                "otel-history-drift": "owner_2507_spent_generation",
                "protected-main-moved": "owner_producer_live_PR",
            }[fault]
        assert captured.err.strip() == "Owner pre-send stopped: " + diagnostic
        if early_clock or late_clock:
            q_jobs = prefix + "/actions/runs/82/attempts/1/jobs?per_page=100&page=1"
            assert (q_jobs in calls) is late_clock
        if fault in {"second-job-drift", "protected-main-moved"}:
            assert calls.count(prefix + "/actions/artifacts/11") == 2
        if fault == "protected-main-moved":
            assert calls[-1] == prefix + f"/pulls/{number}"
    else:
        assert rc == 0, captured.err
        result = json.loads(captured.out)
        assert calls.count("/user") == 2
        assert result["inputs"]["prometheus_binding"] == prom._owner_binding(api.grant)
        assert result["inputs"]["mode"] == prom.OWNER_PRODUCER_STAGES[purpose][0]
        assert [j["run_id"] for j in result["observed"]["jobs"]] == (
            [81] if purpose == "qualification" else [81, 82, 82]
        )
        if fault == "otel":
            assert result["ref"] == prom.OWNER_2507_REF
            assert result["inputs"]["prometheus_pr"] == "2507"
            assert result["inputs"]["prometheus_module_action"] == (
                "otel147-replay" if purpose == "qualification" else "unchanged"
            )
            history = result["observed"]["historical_jobs"]
            assert set(history) == {"spent_50556994465"}
            assert result["observed"]["originals"]["spent_50556994465"] == 50556994465
            assert [
                (job["job_id"], job["completed_at"]) for job in history["spent_50556994465"]
            ] == [
                (155998543438, "2026-12-20T00:02:41Z"),
                (155998700114, "2026-12-20T00:04:56Z"),
            ]
            assert result["observed"]["retained_tool"]["id"] == 11
            assert prefix + "/actions/artifacts/17337850894" not in calls
            return
        if repair:
            assert result["observed"]["release_clocks"]["qualification"] == [
                "2026-12-18T01:59:00Z",
                "2026-12-18T01:59:01Z",
                "2026-12-18T01:59:00Z",
            ]
            assert [job["started_at"] for job in result["observed"]["jobs"][1:]] == [
                "2026-12-18T02:00:05Z",
                "2026-12-18T02:00:08Z",
            ]
            assert result["observed"]["originals"]["spent_50073879673"] == 50073879673
            return
        assert set(result["observed"]["historical_jobs"]) == {
            "historical_tool",
            "historical_corrected_tool",
        }
        assert (
            result["observed"]["originals"]["historical_corrected_tool"]
            == prom.OWNER_SECOND_TOOL_RUN
        )


@pytest.mark.parametrize(
    ("isolated", "safe_cwd", "right_python", "diagnostic"),
    [
        (True, True, True, "owner_producer_nomination"),
        (False, True, True, "pre_send_verified_control_required"),
        (True, False, True, "pre_send_verified_control_required"),
        (True, True, False, "pre_send_verified_control_required"),
    ],
)
def test_owner_pre_send_control_process_launch(
    isolated: bool, safe_cwd: bool, right_python: bool, diagnostic: str, tmp_path: Path
) -> None:
    checker = Path(runtime_surface.__file__).resolve()
    root = checker.parents[2]
    python = runtime_surface.sys.executable
    work = tmp_path / "pre-send"
    result = subprocess.run(
        [
            python,
            *(["-I", "-S"] if isolated else ["-E", "-s"]),
            str(checker),
            "owner-pre-send",
            "--control-root",
            str(root),
            "--control-python",
            python if right_python else str(tmp_path / "other-python"),
            "--pr",
            "invalid",
            "--stage",
            "pair",
            "--binding",
            "invalid",
            "--source-ref",
            "refs/heads/example",
            "--work-dir",
            str(work),
        ],
        cwd=root if safe_cwd else tmp_path,
        env={},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 1 and not result.stdout
    assert result.stderr.strip() == "Owner pre-send stopped: " + diagnostic
    assert work.exists() == (diagnostic == "owner_producer_nomination")


@pytest.mark.parametrize("dirty", [False, True])
def test_owner_pre_send_documented_launch_checks_trusted_checkout_before_read(
    tmp_path: Path, dirty: bool
) -> None:
    # Execute the checked-in operator command from a distinct cwd with no credentials.
    repo = Path(runtime_surface.__file__).resolve().parents[2]
    doc = (repo / "scripts/AGENTS.md").read_text()
    block = (
        doc.split("Before Q or B, run the independently reviewed checkpoint", 1)[1]
        .split("```bash\n", 1)[1]
        .split("\n```", 1)[0]
    )
    control = tmp_path / "control"
    scripts = control / "scripts" / "ci"
    scripts.mkdir(parents=True)
    for filename in ("check_docker_runtime_dependency_surface.py", "prometheus_source_image.py"):
        (scripts / filename).write_bytes((repo / "scripts" / "ci" / filename).read_bytes())
    # A standalone owner command may add this verified root only after the stdlib.
    (scripts.parent / "__init__.py").write_text(
        "import sys, pathlib, os\n"
        "root = str(pathlib.Path(__file__).resolve().parents[1])\n"
        "stdlib = str(pathlib.Path(os.__file__).resolve().parent)\n"
        "assert sys.path.count(root) == 1 and sys.path.index(root) > sys.path.index(stdlib)\n",
        encoding="utf-8",
    )
    _fixture_git(control, "init", "-q")
    _fixture_git(control, "add", "scripts")
    _fixture_git(
        control,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "trusted fixture",
    )
    selected_sha = _fixture_git(control, "rev-parse", "HEAD").decode().strip()
    if dirty:
        (control / "unexpected.py").write_text("# unreviewed checkout content\n")
    nominated = tmp_path / "nominated"
    nominated.mkdir()
    work = tmp_path / "preflight"
    result = subprocess.run(
        ["/bin/bash", "-c", block],
        cwd=nominated,
        capture_output=True,
        text=True,
        timeout=30,
        env={
            "verified_control_root": str(control.resolve()),
            "verified_control_python": runtime_surface.sys.executable,
            "verified_control_commit": selected_sha,
            "stage": "pair",
            "pr_number": "invalid",
            "reviewed_binding": "invalid",
            "reviewed_full_source_ref": "refs/heads/topic",
            "new_check_directory": str(work),
            "GIT_DIR": str(nominated / "wrong-git-dir"),
            "PYTHONPATH": str(nominated),
        },
        check=False,
    )
    assert result.returncode == 1 and not result.stdout
    assert work.exists() == (not dirty)
    if dirty:
        assert not result.stderr
    else:
        assert result.stderr.strip() == "Owner pre-send stopped: owner_producer_nomination"


@pytest.mark.parametrize(
    "stage,previous,version",
    [("compress", "budget", 7), ("reader", "compress", 8)],
)
def test_stabilization_successor_preserves_predecessor_and_exact_designation(
    monkeypatch: pytest.MonkeyPatch, stage: str, previous: str, version: int
) -> None:
    surface = runtime_surface
    read = {}.__getitem__
    base, parent, technical, controller, callers = (char * 40 for char in "12345")
    observed: list[tuple[object, ...]] = []
    slot = f"_STABILIZATION_TECH_V{version}"
    stem = f"_STABILIZATION_{stage.upper()}"
    prior_k = getattr(surface, f"{stem}_PRIOR_K")
    prior_w = getattr(surface, f"{stem}_PRIOR_W")
    monkeypatch.setattr(surface, slot, technical)
    monkeypatch.setattr(
        surface, f"_stabilization_{previous}_material", lambda *args: observed.append(args)
    )

    def restore(*args: object) -> str:
        observed.append(args)
        return parent

    monkeypatch.setattr(surface, "_stabilization_reviewed_caller_reset", restore)
    monkeypatch.setattr(
        surface, "_stabilization_verifier_successor", lambda *args: observed.append(args)
    )
    getattr(surface, f"_stabilization_{stage}_material")(read, base, controller, callers)
    assert observed == [
        (
            read,
            base,
            prior_k,
            prior_w,
        ),
        (
            read,
            prior_k,
            prior_w,
            getattr(surface, f"{stem}_EDGES"),
            f"publisher_stabilization_{stage}_restore_callers",
        ),
        (
            read,
            base,
            parent,
            technical,
            controller,
            callers,
            f'\n{slot} = ""  # pragma: allowlist secret\n'.encode(),
        ),
    ]


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("qualification", "publisher_repair_AM_candidate_coordinates"),
        ("support", "publisher_repair_AM_candidate_coordinates"),
        ("candidate", "publisher_repair_AM_candidate_coordinates"),
        ("altered-record", "publisher_repair_AM_new_selection"),
        ("same-manifest", "publisher_repair_AM_exact_compose_change"),
        ("other-service", "publisher_repair_AM_exact_compose_change"),
        ("incomplete", "publisher_repair_AM_exact_compose_change"),
        ("wrong-parent", "publisher_repair_original_caller_coordinates"),
    ],
)
@pytest.mark.parametrize("go_repair", [False, True])
def test_alertmanager_replacement_binds_both_callers_and_only_three_images(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, diagnostic: str | None, go_repair: bool
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError, canonical_data

    endpoints, _, node = _publisher_git_fixture_objects(None)
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    callers = (".github/workflows/ci.yml", ".github/workflows/cd.yml")
    compose = tuple(
        f"deploy/docker-compose.{name}.yaml"
        for name in ("staging", "production", "production.selfhosted")
    )
    old_image = "sha256:" + "1" * 64
    new_image = old_image if fault == "same-manifest" else "sha256:" + "2" * 64
    pin, source = "a" * 40, "b" * 40
    kinds = ("qualification", "support", "candidate")
    inputs = {key: (str(i), str(i + 10), source) for i, key in enumerate(kinds, 1)}

    def workflow(controller: str, current: bool, change: bool = False) -> bytes:
        text = f"  ALERTMANAGER_CONTROLLER_SOURCE: '{controller}'\n"
        for kind in kinds:
            run, artifact, sha = inputs[kind] if current else ("80", "81", "c" * 40)
            if change and kind == fault:
                artifact = "91"
            text += (
                f"--alertmanager-{kind}-run {run} --alertmanager-{kind}-artifact {artifact} "
                + chr(92)
                + f"\n  --alertmanager-{kind}-source {sha}\n"
            )
        return text.encode()

    def manifest(digest: str) -> bytes:
        return (
            "  alertmanager:\n    image: ghcr.io/katsiarynakavaleuskaya/pulseplate@" + digest + "\n"
        ).encode()

    def declaration(record: dict[str, Any]) -> bytes:
        return f"_ALERT_ACCEPTED_CANDIDATE: dict = {record!r}\n".encode()

    previous = {"source": "c" * 40, "graph": {"manifest": {"digest": old_image}}}
    accepted = {"source": source, "graph": {"manifest": {"digest": new_image}}}
    original = {path: ("100644", manifest(old_image)) for path in compose}
    original[helper] = ("100644", declaration(previous))
    original.update({path: ("100644", workflow(pin, False)) for path in callers})
    base = node(None, original, "base")
    current = {path: ("100644", manifest(new_image)) for path in compose}
    if fault == "incomplete":
        current[compose[-1]] = original[compose[-1]]
    if fault == "other-service":
        current[compose[0]] = ("100644", manifest(new_image) + b"  other: {}\n")
    record = {**accepted, "unreviewed": True} if fault == "altered-record" else accepted
    current[helper] = ("100644", declaration(record))
    for path in callers:
        current[path] = ("100644", workflow(pin, True, path == callers[-1]))
    checker = runtime_surface._STABILIZATION_CHECKER
    slot = b'\n_GO_REPAIR_TECHNICAL = ""  # pragma: allowlist secret\n'
    if go_repair:
        current[checker] = ("100644", slot)
    technical = node(base, current, "technical")
    if go_repair:
        current[checker] = ("100644", slot.replace(b'""', b'"' + technical.encode() + b'"'))
    controller = node(technical, current, "controller")
    for path in callers:
        current[path] = ("100644", workflow(controller, True, path == callers[-1]))
    wired = node(controller, current, "callers")
    prefix = "_GO_REPAIR" if go_repair else "_STABILIZATION"
    monkeypatch.setattr(runtime_surface, prefix + "_BASE", base)
    monkeypatch.setattr(
        runtime_surface,
        "_GO_REPAIR_TECHNICAL" if go_repair else "_STABILIZATION_TECH_V12",
        base if fault == "wrong-parent" else technical,
    )
    monkeypatch.setattr(runtime_surface, prefix + "_AM_SOURCE", source)
    monkeypatch.setattr(runtime_surface, prefix + "_AM_INPUTS", inputs)
    if go_repair:
        monkeypatch.setattr(
            runtime_surface,
            "_STABILIZATION_AM_ACCEPTED_SHA256",
            hashlib.sha256(canonical_data(previous)).hexdigest(),
        )
    monkeypatch.setattr(
        runtime_surface,
        prefix + "_AM_ACCEPTED_SHA256",
        hashlib.sha256(canonical_data(accepted)).hexdigest(),
    )
    if diagnostic:
        with pytest.raises(QualificationError, match=f"^{diagnostic}$"):
            runtime_surface._publisher_git_inputs(endpoints.__getitem__, base, controller, wired)
    else:
        result, observed = runtime_surface._publisher_git_inputs(
            endpoints.__getitem__, base, controller, wired
        )
        assert result == accepted and observed == {k: {value} for k, value in inputs.items()}
        if go_repair:
            paths = frozenset(current)
            monkeypatch.setattr(runtime_surface, "_GO_REPAIR_PATHS", paths)
            delta = runtime_surface._publisher_tree_delta(
                endpoints.__getitem__, base, technical, paths
            )
            del delta[checker]
            material_hash = hashlib.sha256(canonical_data(delta)).hexdigest()
            monkeypatch.setattr(runtime_surface, "_GO_REPAIR_DELTA_SHA256", material_hash)
            pr = {"number": 2508, "head": {"ref": runtime_surface._AM_READER_BRANCH}}

            def verify(subject: dict[str, Any]) -> None:
                runtime_surface._go_repair_material(
                    endpoints.__getitem__, base, controller, wired, subject
                )

            verify(pr)
            with pytest.raises(QualificationError, match="publisher_2508_designated_chain"):
                verify({**pr, "number": 2513})
            with monkeypatch.context() as altered:
                altered.setattr(runtime_surface, "_GO_REPAIR_TECHNICAL", "")
                with pytest.raises(QualificationError, match="publisher_2508_designated_chain"):
                    verify(pr)
            with monkeypatch.context() as altered:
                altered.setattr(runtime_surface, "_GO_REPAIR_PATHS", paths | {"extra.md"})
                with pytest.raises(QualificationError, match="publisher_2508_designated_tree"):
                    verify(pr)
            with monkeypatch.context() as altered:
                altered.setattr(runtime_surface, "_GO_REPAIR_DELTA_SHA256", "0" * 64)
                with pytest.raises(QualificationError, match="publisher_2508_designated_tree"):
                    verify(pr)


_2507_OLD_PG = (
    b"    image: ghcr.io/katsiarynakavaleuskaya/pulseplate:"
    b"postgres-15.20-pgvector0.8.6-alpine3.23@sha256:"
    b"5b81202040bbcfbf4fc29ee32c6e6a8c824c27c50aa41c80e62418c5c2ec3adc\n"
)
_2507_NEW_PG = (
    b"    image: ghcr.io/katsiarynakavaleuskaya/pulseplate:"
    b"postgres-15.20-pgvector0.8.6-alpine3.23@sha256:"
    b"d173b5a67ef2cbdfec2233b8ae14aea552a6e040d38bf451de2fddca63fd6f78\n"
)


@pytest.mark.parametrize("reverse", [False, True])
def test_publisher_2507_exact_postgres_substitution(reverse: bool) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    render = runtime_surface.render_2507_postgres_compose
    original = b"services:\n  postgres:\n" + _2507_OLD_PG + b"  other: {}\n"
    updated = b"services:\n  postgres:\n" + _2507_NEW_PG + b"  other: {}\n"
    before, after = (updated, original) if reverse else (original, updated)
    external = "deploy/docker-compose.production.yaml"
    assert render(external, b"services: {}\n", reverse=reverse) == b"services: {}\n"
    for name in ("staging", "production.selfhosted"):
        path = f"deploy/docker-compose.{name}.yaml"
        assert render(path, before, reverse=reverse) == after
        for invalid in (
            after,
            before + after,
            before + b"  postgres:\n",
            before.replace(b"  postgres:", b"  other:"),
            before.replace(b"sha256:", b"sha256:0"),
            before.replace(b"\n", b"\r\n"),
        ):
            with pytest.raises(QualificationError, match="publisher_2507_exact_postgres_compose"):
                render(path, invalid, reverse=reverse)
    for invalid_path in (external, "docker-compose.staging.yaml"):
        with pytest.raises(QualificationError, match="publisher_2507_exact_postgres_compose"):
            render(invalid_path, before, reverse=reverse)


def _publisher_2507_fixture(
    monkeypatch: pytest.MonkeyPatch,
    *,
    historical: bool,
    fault: str | None = None,
    complete_inventory: bool = False,
    ops: bool = False,
    repository: Path | None = None,
    material_fault: tuple[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], set[str]]:
    """Synthetic B, technical, K, W and optional mapping/squash. No live selections."""
    from scripts.ci.prometheus_source_image import canonical_data

    api, blob, node = _publisher_git_fixture_objects(repository)
    ci, cd = ".github/workflows/ci.yml", ".github/workflows/cd.yml"
    checker = "scripts/ci/check_docker_runtime_dependency_surface.py"
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    test = "tests/test_alertmanager_compress_publication.py"
    branch = runtime_surface._OPS_REPAIR_BRANCH if ops else "codex/obs2a-rolling-staging-30d"
    number = 2701 if ops else 2507
    prefix = b"  alertmanager:\n    image: ghcr.io/katsiarynakavaleuskaya/pulseplate@"
    baseline = ".secrets.baseline"
    old, new = ("sha256:" + c * 64 for c in ("1", "2"))
    pin = "a" * 40
    stages = ("qualification", "support", "candidate")
    previous = {"source": "c" * 40, "graph": {"manifest": {"digest": old}}}

    def caller(control: str, coordinates: dict[str, tuple[str, str, str]]) -> bytes:
        text = f"  ALERTMANAGER_CONTROLLER_SOURCE: '{control}'\n"
        for stage in stages:
            run, artifact, revision = coordinates[stage]
            text += (
                f"--alertmanager-{stage}-run {run} --alertmanager-{stage}-artifact {artifact} "
                + chr(92)
                + f"\n  --alertmanager-{stage}-source {revision}\n"
            )
        return text.encode()

    original = {
        ci: caller(pin, runtime_surface._GO_REPAIR_AM_INPUTS),
        cd: caller(pin, runtime_surface._GO_REPAIR_AM_INPUTS),
        checker: b"prior checker",
        helper: f"_ALERT_ACCEPTED_CANDIDATE: dict = {previous!r}\n".encode(),
        test: b"prior reader",
        baseline: b"first baseline",
    }
    compose = (
        "deploy/docker-compose.staging.yaml",
        "deploy/docker-compose.production.yaml",
        "deploy/docker-compose.production.selfhosted.yaml",
    )
    for path in compose:
        pg = b"" if path == compose[1] else b"  postgres:\n" + _2507_OLD_PG
        original[path] = b"services:\n" + pg + prefix + old.encode() + b"\n"

    def files(data: dict[str, bytes]) -> dict[str, tuple[str, bytes]]:
        return {name: ("100644", raw) for name, raw in data.items()}

    additional_paths = (
        sorted(runtime_surface._OTEL_REPAIR_PATHS - original.keys()) if complete_inventory else []
    )
    original.update({path: f"base material for {path}\n".encode() for path in additional_paths})
    base = node(None, files(original), "B")
    source = node(base, files({**original, helper: b"frozen AM input"}), "AM source")
    inputs = {kind: (str(i), str(i + 10), source) for i, kind in enumerate(stages, 1)}
    archives = {
        key: (str(i + 20), "sha256:" + hashlib.sha256(key.encode()).hexdigest())
        for i, key in enumerate("qsc", 1)
    }
    qs = {
        kind: (i, i + 10, i + 20, archives[key][1][7:])
        for i, (kind, key) in enumerate((("qualification", "q"), ("support", "s")), 1)
    }
    selected = {
        "source": source,
        "attempt": 1,
        "run": 3,
        "job": 23,
        "artifact": 13,
        "graph": {"manifest": {"digest": new}},
        "zip_sha256": archives["c"][1][7:],
    }
    slot = b'\n_OTEL_REPAIR_TECHNICAL = ""  # pragma: allowlist secret\n'
    prior = {**previous, "changed": True} if fault == "previous" else previous
    if fault == "qs":
        qs["support"] = qs["qualification"]
    candidate = {**selected, "attempt": 2} if fault == "attempt" else selected
    current = {
        ci: caller(pin, inputs),
        cd: caller(pin, inputs),
        checker: slot,
        helper: (
            f"_ALERT_ACCEPTED_CANDIDATE: dict = {candidate!r}\n"
            f"_ALERT_HISTORICAL_2508: dict = {prior!r}\n"
            f"_ALERT_OTEL_INPUTS: dict = {qs!r}\n"
        ).encode(),
        test: b"new reader",
        baseline: b"second baseline",
    }
    for path in compose:
        raw = original[path].replace(old.encode(), new.encode())
        current[path] = raw.replace(_2507_OLD_PG, _2507_NEW_PG)
    current.update({path: f"technical material for {path}\n".encode() for path in additional_paths})
    if fault == "pg-missing":
        current[compose[2]] = current[compose[2]].replace(_2507_NEW_PG, _2507_OLD_PG)
    elif fault == "extra-pg":
        current[compose[1]] += b"  postgres:\n" + _2507_NEW_PG
    elif fault == "am-missing":
        current[compose[0]] = current[compose[0]].replace(new.encode(), old.encode())
    elif fault == "compose-drift":
        current[compose[0]] += b"# unrelated\n"
    elif fault == "coordinates":
        current[cd] = caller(pin, {**inputs, "support": inputs["qualification"]})
    if ops:
        slot = b'\n_OPS_REPAIR_TECHNICAL = ""  # pragma: allowlist secret\n'
        original = dict(current)
        current[baseline] = b"generated locations"
        base = node(None, files(original), "retained #2507 squash")
        current[checker] = slot
        current[helper] += b"# bounded history reader\n"
        for path in (ci, cd):
            current[path] += b"# revised budget\n"
        for path in runtime_surface._OPS_REPAIR_PATHS - current.keys():
            current[path] = f"reviewed {path}\n".encode()
        if fault == "retained-source":
            current[helper] = current[helper].replace(source.encode(), b"e" * 40)
        if fault == "retained-coordinate":
            current[ci] = caller(pin, runtime_surface._GO_REPAIR_AM_INPUTS)
    material = {
        name: (
            ("100644", blob(original[name])) if name in original else None,
            ("100644", blob(data)),
        )
        for name, data in current.items()
        if name != checker and original.get(name) != data
    }
    if fault == "extra":
        current["other.md"] = b"unreviewed"
    elif fault == "baseline":
        current[baseline] += b"changed"

    def technical_snapshot() -> dict[str, tuple[str, bytes]]:
        snapshot = files(current)
        if material_fault is not None:
            assert complete_inventory
            path, mutation = material_fault
            mode, raw = snapshot[path]
            if mutation == "missing":
                del snapshot[path]
            elif mutation == "changed-bytes":
                snapshot[path] = (mode, raw + b"changed bytes\n")
            else:
                assert mutation == "wrong-mode" and mode == "100644"
                snapshot[path] = ("100755", raw)
        return snapshot

    technical_files = technical_snapshot()
    if fault == "mode":
        technical_files[baseline] = ("100755", current[baseline])
    technical = node(base if ops else source, technical_files, "T")
    current[checker] = slot.replace(b'""', b'"' + technical.encode() + b'"')
    if fault == "designation":
        current[checker] += b"another change\n"
    controller = node(source if fault == "wrong-parent" else technical, technical_snapshot(), "K")
    for path in (ci, cd):
        current[path] = current[path].replace(pin.encode(), controller.encode())
    if fault == "caller":
        current[cd] += b"# other bytes\n"
    callers = node(controller, technical_snapshot(), "W")
    api[f"/commits/{callers}?per_page=100&page=1"] = {
        "sha": callers,
        "parents": [{"sha": controller}],
        "files": [{"filename": path, "status": "modified"} for path in (ci, cd)],
    }
    head = callers
    if historical:
        mapping = f"docs/review/PR_{number}_FIXED_MAPPING.md"
        current[mapping] = b"mapping"
        head = node(callers, technical_snapshot(), "mapping")
        mapped = api["/git/commits/" + head]
        api[f"/commits/{head}?per_page=100&page=1"] = {
            **mapped,
            "commit": {"tree": mapped["tree"]},
            "files": [{"filename": mapping, "status": "added", "sha": blob(b"mapping")}],
        }
    repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    pr = {
        "number": number,
        "state": "closed" if historical else "open",
        "merged": historical,
        "base": {"ref": "main", "sha": base, "repo": repo},
        "head": {"ref": branch, "sha": head, "repo": repo},
        "merge_commit_sha": node(base, technical_snapshot(), "squash"),
    }
    api[f"/pulls/{number}"] = pr
    api["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": base},
    }
    chain = [source, controller] if fault == "wrong-parent" else [source, technical, controller]
    if ops:
        chain = chain[1:]
    api[f"/compare/{base}...{controller}"] = {
        "status": "ahead",
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "behind_by": 0,
        "ahead_by": len(chain),
        "total_commits": len(chain),
        "commits": [api["/git/commits/" + revision] for revision in chain],
    }
    paths = set(original)
    for name, value in {
        "_GO_REPAIR_AM_ACCEPTED_SHA256": hashlib.sha256(canonical_data(previous)).hexdigest(),
        "_OTEL_REPAIR_BASE": "4" * 40 if ops else base,
        "_OTEL_REPAIR_TECHNICAL": "" if fault == "unbound" else technical,
        "_OTEL_REPAIR_DELTA_SHA256": hashlib.sha256(canonical_data(material)).hexdigest(),
        "_OTEL_REPAIR_AM_SOURCE": "e" * 40 if fault == "foreign-source" else source,
        "_OTEL_REPAIR_AM_ACCEPTED_SHA256": hashlib.sha256(canonical_data(selected)).hexdigest(),
        "_OTEL_REPAIR_AM_INPUTS": inputs,
        "_OTEL_REPAIR_AM_ARCHIVES": archives,
    }.items():
        monkeypatch.setattr(runtime_surface, name, value)
    if not complete_inventory:
        monkeypatch.setattr(runtime_surface, "_OTEL_REPAIR_PATHS", frozenset(paths))
    if ops:
        paths = set(runtime_surface._OPS_REPAIR_PATHS)
        monkeypatch.setattr(runtime_surface, "_OPS_REPAIR_BASE", base)
        monkeypatch.setattr(runtime_surface, "_OPS_REPAIR_TECHNICAL", technical)
        monkeypatch.setattr(
            runtime_surface,
            "_OPS_REPAIR_DELTA_SHA256",
            hashlib.sha256(canonical_data(material)).hexdigest(),
        )
    grant = {"pr": str(number), "base": base, "controller": controller, "callers": callers}
    return api, pr, grant, paths


_2507_AM05_PATHS = {
    "notifier": "scripts/ops/notify_premium_alias_checkpoint_failure.py",
    "ops-context": "scripts/ops/ops_context_report.py",
    "security-record": "docs/security/PYTHON_STABILIZATION_2026_10.md",
}


def test_publisher_2507_exact_am05_path_inventory() -> None:
    paths = runtime_surface._OTEL_REPAIR_PATHS
    assert len(paths) == 66
    assert set(_2507_AM05_PATHS.values()) <= paths
    # SHA-256 of sorted UTF-8 paths, with LF after every path. The inventory was
    # derived from the 8573a3f022db to 6838dd0cb166 Git delta and five reviewed
    # additions for CI, Nightly, quick-fix, production Compose and notifier tests.
    inventory = "".join(f"{path}\n" for path in sorted(paths)).encode("utf-8")
    assert hashlib.sha256(inventory).digest() == bytes.fromhex(
        "c823d613 9bf565ed 2812e489 6397b3e9 81df49af b5da124e f986a5cb a2a10ad2"
    )


@pytest.mark.parametrize(
    "path,fault",
    [
        pytest.param(None, None, id="complete"),
        pytest.param(None, "stale-digest", id="stale-digest"),
        *(
            pytest.param(path, fault, id=f"{name}-{fault}")
            for name, path in _2507_AM05_PATHS.items()
            for fault in ("missing", "changed-bytes", "wrong-mode")
        ),
    ],
)
def test_publisher_2507_designated_tree_binds_complete_am05_inventory(
    monkeypatch: pytest.MonkeyPatch, path: str | None, fault: str | None
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError, canonical_data

    def verify(api: dict[str, Any], pr: dict[str, Any], grant: dict[str, str]) -> None:
        runtime_surface._go_repair_material(
            api.__getitem__, grant["base"], grant["controller"], grant["callers"], pr
        )

    paths = runtime_surface._OTEL_REPAIR_PATHS
    api, pr, grant, fixture_paths = _publisher_2507_fixture(
        monkeypatch, historical=False, complete_inventory=True
    )
    assert fixture_paths == paths and runtime_surface._OTEL_REPAIR_PATHS is paths
    technical = runtime_surface._OTEL_REPAIR_TECHNICAL
    expected_digest = runtime_surface._OTEL_REPAIR_DELTA_SHA256
    delta = runtime_surface._publisher_tree_delta(api.__getitem__, grant["base"], technical, paths)
    assert delta.keys() == paths
    assert len(delta.keys() - {runtime_surface._STABILIZATION_CHECKER}) == 65
    verify(api, pr, grant)

    if fault is None:
        return
    if fault == "stale-digest":
        excluded = {runtime_surface._STABILIZATION_CHECKER, *_2507_AM05_PATHS.values()}
        prior_projection = {name: row for name, row in delta.items() if name not in excluded}
        assert len(prior_projection) == 62
        stale = hashlib.sha256(canonical_data(prior_projection)).hexdigest()
        assert stale != expected_digest
        monkeypatch.setattr(runtime_surface, "_OTEL_REPAIR_DELTA_SHA256", stale)
        with pytest.raises(QualificationError, match="^publisher_2507_designated_tree$"):
            verify(api, pr, grant)
        return

    assert path is not None
    old, new = delta[path]
    assert old is not None and new is not None and old[0] == new[0] == "100644"
    bad_api, bad_pr, bad_grant, _ = _publisher_2507_fixture(
        monkeypatch,
        historical=False,
        complete_inventory=True,
        material_fault=(path, fault),
    )
    bad_technical = runtime_surface._OTEL_REPAIR_TECHNICAL
    assert bad_grant["base"] == grant["base"] and bad_technical != technical
    assert runtime_surface._OTEL_REPAIR_DELTA_SHA256 == expected_digest
    if fault == "wrong-mode":
        diagnostic = "^publisher_repair_complete_maintenance_delta$"
        with pytest.raises(QualificationError, match=diagnostic):
            runtime_surface._publisher_tree_delta(
                bad_api.__getitem__, bad_grant["base"], bad_technical, paths
            )
    else:
        diagnostic = "^publisher_2507_designated_tree$"
        changed = runtime_surface._publisher_tree_delta(
            bad_api.__getitem__, bad_grant["base"], bad_technical, paths
        )
        changed_old, changed_new = changed.pop(path)
        assert changed == {name: row for name, row in delta.items() if name != path}
        assert changed_old == old
        if fault == "missing":
            assert changed_new is None
        else:
            assert fault == "changed-bytes"
            assert changed_new is not None and changed_new[0] == new[0] and changed_new != new
    with pytest.raises(QualificationError, match=diagnostic):
        verify(bad_api, bad_pr, bad_grant)


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("historical", None),
        ("unbound", "publisher_2507_designated_chain"),
        ("foreign-source", "publisher_2507_original_source_ancestry"),
        ("wrong-parent", "publisher_2507_designated_chain"),
        ("designation", "publisher_stabilization_designation_bytes"),
        ("caller", "publisher_repair_exact_caller_pin_bytes"),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("mode", "publisher_repair_complete_maintenance_delta"),
        ("baseline", "publisher_2507_designated_tree"),
        ("previous", "declared_data_keys"),
        ("qs", "declared_data_value"),
        ("attempt", "declared_data_value"),
        ("pg-missing", "publisher_repair_AM_exact_compose_change"),
        ("extra-pg", "publisher_repair_AM_exact_compose_change"),
        ("am-missing", "publisher_repair_AM_exact_compose_change"),
        ("compose-drift", "publisher_repair_AM_exact_compose_change"),
        ("coordinates", "publisher_repair_AM_candidate_coordinates"),
        ("bad-grant", "publisher_2507_reader_identity"),
        ("bad-branch", "publisher_2507_reader_identity"),
        ("missing-local", "publisher_2507_complete_reader_delta"),
    ],
)
def test_publisher_2507_requires_full_technical_designation_and_reader_paths(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, diagnostic: str | None
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    historical = fault == "historical"
    api, pr, grant, paths = _publisher_2507_fixture(monkeypatch, historical=historical, fault=fault)
    assert "tests/test_alertmanager_compress_publication.py" in paths
    if fault == "bad-grant":
        grant["pr"] = "2508"
    elif fault == "bad-branch":
        pr["head"]["ref"] = "codex/caddy-retained-ordinary-consumer"
    elif fault == "missing-local":
        paths.remove(".secrets.baseline")

    def verify() -> None:
        runtime_surface.require_dispatched_publisher_repair_paths(
            api.__getitem__, 2507, grant, paths, historical=historical
        )

    if diagnostic:
        with pytest.raises(QualificationError, match=f"^{diagnostic}$"):
            verify()
    else:
        verify()


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("actor", "publisher_2507_original_job_archive"),
        ("trigger", "publisher_2507_original_job_archive"),
        ("job", "publisher_2507_original_job_archive"),
        ("job-branch", "publisher_2507_original_job_archive"),
        ("zip-q", "publisher_2507_original_job_archive"),
        ("zip-s", "publisher_2507_original_job_archive"),
        ("zip-c", "publisher_2507_original_job_archive"),
        ("source", "publisher_repair_original_artifact"),
        ("expired", "publisher_repair_original_artifact_expired"),
        ("branch", "publisher_repair_original_native_producer"),
        ("attempt", "publisher_repair_actual_run_attempt"),
        ("candidate-failure", "publisher_repair_original_native_producer"),
    ],
)
@pytest.mark.parametrize("generation", ["otel", "ops", "history", "later"])
def test_publisher_2507_binds_otel_original_native_jobs_and_archives(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, diagnostic: str | None, generation: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, _ = _publisher_2507_fixture(
        monkeypatch, historical=False, ops=generation != "otel"
    )
    if generation in {"history", "later"}:
        # Retain Q/S/C even after an unrelated base advance.
        monkeypatch.setattr(runtime_surface, "_OPS_REPAIR_BASE", "9" * 40)
        if generation == "history":
            monkeypatch.setattr(runtime_surface, "_AM_HISTORY_BASE", grant["base"])
    source = runtime_surface._OTEL_REPAIR_AM_SOURCE
    _seed_otel_native_runs(api, fault)

    def observe() -> dict[str, str]:
        return runtime_surface._publisher_input_source(
            api.__getitem__, grant["base"], grant["controller"], grant["callers"]
        )

    if diagnostic:
        with pytest.raises(QualificationError, match=f"^{diagnostic}$"):
            observe()
    else:
        assert observe() == {
            "source": source,
            "manifest": "sha256:" + "2" * 64,
            "zip": "sha256:" + hashlib.sha256(b"c").hexdigest(),
            "q": "1/11",
            "s": "2/12",
            "c": "3/13",
        }


@pytest.mark.parametrize(
    "fault,reason",
    [
        (None, None),
        ("other-branch", "publisher_history_identity"),
        ("other-base", "publisher_history_identity"),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("missing", "publisher_history_controller_delta"),
        ("deleted", "publisher_history_controller_delta"),
        ("missing-selector", "publisher_history_controller_delta"),
        ("subset", "publisher_history_lint_selection"),
        ("adjacent", "publisher_history_lint_selection"),
        ("CD-drift", "publisher_repair_complete_maintenance_delta"),
        ("caller", "publisher_history_caller_delta"),
        ("staging-edit", "publisher_history_staging_pins"),
        ("one-digest", "publisher_history_staging_pins"),
        ("swapped", "publisher_history_staging_pins"),
        ("wrapper", "publisher_history_wrapper_pin"),
        ("production", "publisher_history_wrapper_pin"),
    ],
)
def test_history_2514_controller_binds_both_staging_digests(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, reason: str | None
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, _, node = _publisher_git_fixture_objects(None)
    ci, cd = ".github/workflows/ci.yml", ".github/workflows/cd.yml"
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    wrapper, production = "scripts/deploy.sh", "scripts/deploy_production.sh"
    verifier = "scripts/ops/verify_staging_dispatch.py"
    files = {
        path: ("100644", path.encode())
        for path in (
            ci,
            cd,
            "scripts/ci/check_docker_runtime_dependency_surface.py",
            "scripts/AGENTS.md",
            "docs/roadmap/BACKLOG_LEDGER.md",
            "tests/test_deploy_contract_scripts.py",
            "tests/test_docker_runtime_dependency_surface.py",
            "tests/test_docker_workflow_build_path_contract.py",
        )
    }

    def bindings(raw: bytes) -> dict[str, tuple[str, bytes]]:
        digest = hashlib.sha256(raw).hexdigest()
        pin = f'ALERTMANAGER_CONTRACT_HELPER_SHA256="{digest}"\n'.encode()
        wrapper_digest = hashlib.sha256(pin).hexdigest()
        return {
            helper: ("100644", raw),
            wrapper: ("100755", pin),
            production: ("100755", b"production\n" + pin),
            verifier: ("100644", f"{wrapper_digest}\n{digest}\n".encode()),
        }

    tail = (
        b"            .github/workflows/ci.yml .github/workflows/cd.yml "
        b"scripts/deploy.sh scripts/deploy_production.sh; then\n"
    )
    addition = (
        b"            scripts/ci/check_docker_runtime_dependency_surface.py "
        b"scripts/ci/docker_source_artifacts.json deploy/alertmanager/Containerfile "
        b"tests/__init__.py \\\n"
    )
    files[ci] = ("100644", b"prefix\n" + tail)
    old = bindings(b"incumbent")
    base = node(None, {**files, **old}, "B")
    monkeypatch.setattr(
        runtime_surface, "_AM_HISTORY_BASE", "f" * 40 if fault == "other-base" else base
    )
    target = {
        path: (mode, data if path in (ci, cd) else data + b" change")
        for path, (mode, data) in files.items()
    }
    if fault == "subset":
        addition = addition.replace(b"tests/__init__.py ", b"")
    if fault == "CD-drift":
        target[cd] = ("100644", b"other caller")
    if fault != "missing-selector":
        prefix = b"drift\n" if fault == "adjacent" else b"prefix\n"
        target[ci] = ("100644", prefix + addition + tail)
    target.update(bindings(b"successor"))
    if fault == "extra":
        target["unrelated.py"] = ("100644", b"unexpected")
    elif fault == "missing":
        target[verifier] = old[verifier]
    elif fault == "deleted":
        del target[verifier]
    elif fault == "one-digest":
        target[verifier] = ("100644", old[verifier][1][:65] + target[verifier][1][65:])
    elif fault == "swapped":
        target[verifier] = ("100644", target[verifier][1][65:] + target[verifier][1][:65])
    elif fault in {"wrapper", "production", "staging-edit"}:
        path = {"wrapper": wrapper, "production": production, "staging-edit": verifier}[fault]
        target[path] = (target[path][0], target[path][1] + b"# extra bytes\n")
    controller = node(base, target, "K")
    wired = {**target, ci: ("100644", b"new CI pin"), cd: ("100644", b"new CD pin")}
    if fault == "caller":
        wired[cd] = target[cd]
    callers = node(controller, wired, "W")
    branch = "other" if fault == "other-branch" else "codex/obs2a-am-history-2514"
    repo = {"full_name": runtime_surface.CADDY_REPOSITORY, "id": 1043311030}
    pr = {
        "number": 3001,
        "head": {"sha": callers, "repo": repo, "ref": branch},
        "base": {"sha": base, "repo": repo, "ref": "main"},
        "state": "open",
        "merged": False,
        "merge_commit_sha": node(base, wired, "squash"),
    }
    api["/pulls/3001"] = pr
    api["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": base},
    }
    api[f"/commits/{callers}?per_page=100&page=1"] = {
        "sha": callers,
        "parents": [{"sha": controller}],
        "files": [{"filename": path, "status": "modified"} for path in (ci, cd)],
    }
    api[f"/compare/{base}...{controller}"] = {
        "status": "ahead",
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "behind_by": 0,
        "ahead_by": 1,
        "total_commits": 1,
        "commits": [api["/git/commits/" + controller]],
    }
    if reason:
        with pytest.raises(QualificationError, match=f"^{reason}$"):
            runtime_surface._publisher_repair_material(
                api.__getitem__, base, controller, callers, pr
            )
        return
    runtime_surface._publisher_repair_material(api.__getitem__, base, controller, callers, pr)
    changed = set(files).difference({cd}) | set(old)
    grant = {"pr": "3001", "base": base, "controller": controller, "callers": callers}
    with pytest.raises(QualificationError, match="publisher_repair_complete_maintenance_delta"):
        runtime_surface.require_publisher_repair_paths(changed)
    for historical in (False, True):
        if historical:
            pr.update(state="closed", merged=True)
            changed.update((ci, cd))
        runtime_surface.require_dispatched_publisher_repair_paths(
            api.__getitem__, 3001, grant, changed, historical=historical
        )
        with pytest.raises(QualificationError, match="publisher_history_complete_reader_delta"):
            runtime_surface.require_dispatched_publisher_repair_paths(
                api.__getitem__, 3001, grant, changed - {verifier}, historical=historical
            )


_DEP_SOURCE_TEST_PINS = {
    "scripts/ci/check_trivy_ignore_policy_native.py",
    "trivy/ignore-policy.rego",
    "Dockerfile",
    ".dockerignore",
    "scripts/ci/docker_source_artifacts.json",
    "scripts/ci/fetch_docker_source_artifacts.py",
    "scripts/deploy.sh",
    "scripts/deploy_production.sh",
    "scripts/ops/verify_staging_dispatch.py",
}


def _dep_source_fixture(
    monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], set[str]]:
    """Create independent B/K/W objects without requiring donor history in a shallow checkout."""
    from scripts.ci.prometheus_source_image import canonical_data, native_baseline_projection

    root = Path(__file__).resolve().parents[1]
    api, blob, node = _publisher_git_fixture_objects(None)
    ci, cd = ".github/workflows/ci.yml", ".github/workflows/cd.yml"
    baseline = ".secrets.baseline"
    paths = _DEP_SOURCE_TEST_PINS | {
        "tests/test_alertmanager_compress_admission.py",
        "docs/security/CVE-2026-146838-glibc.md",
        "docs/security/CVE-2026-91094-dpkg.md",
        "tests/test_trivy_ignore_policy_expiry.py",
        baseline,
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/AGENTS.md",
        "RUNBOOK_AGENT.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "tests/test_docker_runtime_dependency_surface.py",
        "tests/test_docker_workflow_build_path_contract.py",
    }
    assert len(_DEP_SOURCE_TEST_PINS) == 9
    assert len(paths) == 20
    assert paths == runtime_surface._DEP_SOURCE_PATHS
    assert _DEP_SOURCE_TEST_PINS == runtime_surface._DEP_SOURCE_BLOBS.keys()
    original: dict[str, tuple[str, bytes]] = {}
    target: dict[str, tuple[str, bytes]] = {}
    for path in paths:
        executable = path in ("scripts/deploy.sh", "scripts/deploy_production.sh")
        mode = "100755" if executable else "100644"
        original[path] = (mode, b"previous " + path.encode())
        target[path] = (mode, b"reviewed " + path.encode())
    pin = b"  ALERTMANAGER_CONTROLLER_SOURCE: '37ddf402e0c76680462f3d698aa97a215dc10668'"  # pragma: allowlist secret - public controller
    for path in (ci, cd):
        raw = pin + b" # immutable controller\n" + path.encode()
        if fault is None:
            # Run the complete current caller bytes with the reviewed incumbent,
            # both before designation and after the two workflow pins have moved.
            raw, count = re.subn(
                rb"^  ALERTMANAGER_CONTROLLER_SOURCE: '[0-9a-f]{40}'",
                pin,
                (root / path).read_bytes(),
                flags=re.M,
            )
            assert count == 1
        caller_mode = "100755" if fault == "caller-mode" else "100644"
        original[path] = target[path] = (caller_mode, raw)
    if fault is None:
        for path in _DEP_SOURCE_TEST_PINS:
            target[path] = (target[path][0], (root / path).read_bytes())
        helper = "scripts/ci/fetch_docker_source_artifacts.py"
        original[helper] = ("100644", b"# prior release\n" + target[helper][1])
        for name in ("staging", "production", "production.selfhosted"):
            path = f"deploy/docker-compose.{name}.yaml"
            original[path] = target[path] = ("100644", (root / path).read_bytes())

    def report(fingerprint: str, *, extra: bool = False) -> bytes:
        row = {
            "type": "Hex High Entropy String",
            "filename": "Dockerfile",
            "hashed_secret": fingerprint * 40,
            "is_verified": False,
            "line_number": 43,
        }
        return canonical_data(
            {
                "generated_at": "2026-12-27T00:00:00Z",
                "results": {"Dockerfile": [row] * (2 if extra else 1)},
            }
        )

    # Rebind only fixture identities before introducing any counterexample.
    monkeypatch.setattr(
        runtime_surface,
        "_DEP_SOURCE_BLOBS",
        {path: (blob(original[path][1]), blob(target[path][1])) for path in _DEP_SOURCE_TEST_PINS},
    )
    monkeypatch.setattr(
        runtime_surface,
        "_DEP_SOURCE_BASELINES",
        tuple(hashlib.sha256(native_baseline_projection(report(c))).hexdigest() for c in "ab"),
    )
    original[baseline] = ("100644", report("c" if fault == "original-baseline" else "a"))
    target[baseline] = ("100644", report("b", extra=fault == "extra-finding"))
    if fault == "original-blob":
        original["Dockerfile"] = ("100644", b"wrong base recipe")
    if fault == "mode":
        for files in (original, target):
            files["scripts/deploy.sh"] = ("100644", files["scripts/deploy.sh"][1])
    base = node(None, original, "B")
    monkeypatch.setattr(runtime_surface, "_DEP_SOURCE_BASE", "f" * 40 if fault == "base" else base)
    if fault in _DEP_SOURCE_TEST_PINS:
        assert fault is not None
        mode, data = target[fault]
        target[fault] = (mode, data + b"\n# unreviewed\n")
    elif fault == "extra":
        target["deploy/prometheus/prometheus.yml"] = ("100644", b"unrelated")
    elif fault == "missing":
        target["RUNBOOK_AGENT.md"] = original["RUNBOOK_AGENT.md"]
    elif fault == "missing-history-test":
        history_test = "tests/test_alertmanager_compress_admission.py"
        target[history_test] = original[history_test]
    elif fault == "delete":
        del target["scripts/AGENTS.md"]
    elif fault == "premature":
        target[ci] = ("100644", b"premature pin")
    elif fault == "symlink":
        target["Dockerfile"] = ("120000", b"other")
    return _pinned_publisher_fixture(
        api,
        node,
        base,
        target,
        pin,
        paths,
        fault,
        number=2535 if fault == "old-pr" else 3001,
        branch="other" if fault == "branch" else "codex/dep-source-01-december-native-review",
    )


def _pinned_publisher_fixture(
    api: dict[str, Any],
    node: Callable[..., str],
    base: str,
    target: dict[str, tuple[str, bytes]],
    pin: bytes,
    paths: set[str],
    fault: str | None,
    *,
    number: int,
    branch: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], set[str]]:
    ci, cd = ".github/workflows/ci.yml", ".github/workflows/cd.yml"
    controller = node(base, target, "K")
    wired = dict(target)
    updated = f"  ALERTMANAGER_CONTROLLER_SOURCE: '{controller}'".encode()
    for path in (ci, cd):
        raw = target[path][1].replace(pin, updated, 1)
        if fault == path:
            raw += b"\n# undocumented caller command\n"
        wired[path] = (target[path][0], raw)
    if fault == "one-pin":
        wired[cd] = target[cd]
    if fault == "caller-extra":
        wired[".dockerignore"] = ("100644", b"too late")
    callers = node(base if fault == "parent" else controller, wired, "W")
    api[f"/commits/{callers}?per_page=100&page=1"] = {
        "sha": callers,
        "parents": [{"sha": controller}],
        "files": [{"filename": path, "status": "modified"} for path in (ci, cd)],
    }
    api[f"/compare/{base}...{controller}"] = {
        "status": "ahead",
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "behind_by": 0,
        "ahead_by": 1,
        "total_commits": 1,
        "commits": [api["/git/commits/" + controller]],
    }
    api["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": base},
    }
    repo = {"full_name": runtime_surface.CADDY_REPOSITORY, "id": 1043311030}
    pr = {
        "number": number,
        "head": {"sha": callers, "repo": repo, "ref": branch},
        "base": {"sha": base, "repo": repo, "ref": "main"},
        "state": "open",
        "merged": False,
        "merge_commit_sha": node(base, wired, "squash"),
    }
    api[f"/pulls/{number}"] = pr
    grant = {"pr": str(number), "base": base, "controller": controller, "callers": callers}
    return api, pr, grant, paths


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("branch", "publisher_repair_complete_maintenance_delta"),
        ("base", "publisher_dep_source_identity"),
        ("old-pr", "publisher_dep_source_identity"),
        ("missing", "publisher_dep_source_inventory"),
        ("missing-history-test", "publisher_dep_source_inventory"),
        ("delete", "publisher_dep_source_regular_file"),
        ("mode", "publisher_dep_source_regular_file"),
        ("symlink", "publisher_repair_complete_maintenance_delta"),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("premature", "publisher_repair_complete_maintenance_delta"),
        ("original-blob", "publisher_dep_source_blob"),
        ("original-baseline", "publisher_dep_source_baseline"),
        ("extra-finding", "publisher_dep_source_baseline"),
        ("one-pin", "publisher_dep_source_caller_delta"),
        ("parent", "publisher_dep_source_caller_delta"),
        ("caller-mode", "publisher_dep_source_regular_caller"),
        ("caller-extra", "publisher_repair_complete_maintenance_delta"),
        (".github/workflows/ci.yml", "publisher_dep_source_caller_pin"),
        (".github/workflows/cd.yml", "publisher_dep_source_caller_pin"),
        *((path, "publisher_dep_source_blob") for path in sorted(_DEP_SOURCE_TEST_PINS)),
    ],
)
def test_dep_source_rejects_scope_and_identity_drift(
    monkeypatch: pytest.MonkeyPatch, fault: str, reason: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, _ = _dep_source_fixture(monkeypatch, fault)
    with pytest.raises((QualificationError, ValueError), match=f"^{reason}$"):
        runtime_surface._publisher_repair_material(
            api.__getitem__, grant["base"], grant["controller"], grant["callers"], pr
        )


def test_dep_source_live_and_squash_retain_original_producer_and_callers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, paths = _dep_source_fixture(monkeypatch, None)
    read = api.__getitem__
    b, k, w = grant["base"], grant["controller"], grant["callers"]
    with pytest.raises(QualificationError, match="publisher_repair_complete_maintenance_delta"):
        runtime_surface.require_publisher_repair_paths(paths)
    runtime_surface._publisher_repair_material(read, b, k, w, pr)
    accepted, slots = runtime_surface._publisher_git_inputs(read, b, k, w)
    assert accepted["source"] == runtime_surface._OTEL_REPAIR_AM_SOURCE
    assert slots == {kind: {row} for kind, row in runtime_surface._OTEL_REPAIR_AM_INPUTS.items()}
    for historical in (False, True):
        if historical:
            pr.update(state="closed", merged=True)
            paths.update((".github/workflows/ci.yml", ".github/workflows/cd.yml"))
            assert len(paths) == 22
        runtime_surface.require_dispatched_publisher_repair_paths(
            read, 3001, grant, paths, historical=historical
        )
        for incomplete in (
            paths - {"Dockerfile"},
            paths - {"tests/test_alertmanager_compress_admission.py"},
            {"scripts/ci/check_docker_runtime_dependency_surface.py"},
            set(),
        ):
            with pytest.raises(QualificationError, match="publisher_dep_source_reader_delta"):
                runtime_surface.require_dispatched_publisher_repair_paths(
                    read, 3001, grant, incomplete, historical=historical
                )
        with pytest.raises(QualificationError, match="publisher_dep_source_reader_identity"):
            runtime_surface.require_dispatched_publisher_repair_paths(
                read, 3001, {**grant, "controller": b}, paths, historical=historical
            )


@pytest.mark.parametrize("historical", [False, True])
def test_dep_source_does_not_capture_ordinary_repair_at_same_base(historical: bool) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    calls: list[str] = []

    def read(endpoint: str) -> dict[str, Any]:
        calls.append(endpoint)
        return {"number": 3002, "head": {"ref": "codex/ordinary-maintenance"}}

    grant = {"pr": "3002", "base": runtime_surface._DEP_SOURCE_BASE}
    paths = {"scripts/ci/check_docker_runtime_dependency_surface.py"}
    runtime_surface.require_dispatched_publisher_repair_paths(
        read, 3002, grant, paths, historical=historical
    )
    assert calls == ["/pulls/3002"]
    for extra in ("Dockerfile", "scripts/ops/verify_staging_dispatch.py"):
        calls.clear()
        with pytest.raises(QualificationError, match="publisher_repair_complete_maintenance_delta"):
            runtime_surface.require_dispatched_publisher_repair_paths(
                read, 3002, grant, paths | {extra}, historical=historical
            )
        assert calls == ["/pulls/3002"]


@pytest.mark.parametrize(
    "number,grant_pr,observed,calls_expected",
    [
        (True, "True", 1, []),
        (0, "0", 0, []),
        (3001, None, 3001, []),
        (3001, "3002", 3001, []),
        (3001, "3001", None, ["/pulls/3001"]),
        (3001, "3001", 3001.0, ["/pulls/3001"]),
        (3001, "3001", 3002, ["/pulls/3001"]),
    ],
)
def test_dep_source_reader_rejects_missing_or_coerced_identity(
    number: int, grant_pr: str | None, observed: object, calls_expected: list[str]
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    calls: list[str] = []

    def read(endpoint: str) -> dict[str, Any]:
        calls.append(endpoint)
        return {"number": observed, "head": {"ref": "codex/ordinary-maintenance"}}

    grant = {"base": runtime_surface._DEP_SOURCE_BASE}
    if grant_pr is not None:
        grant["pr"] = grant_pr
    with pytest.raises(QualificationError, match="publisher_dep_source_reader_identity"):
        runtime_surface.require_dispatched_publisher_repair_paths(
            read,
            number,
            grant,
            {"scripts/ci/check_docker_runtime_dependency_surface.py"},
            historical=False,
        )
    assert calls == calls_expected


_AM_IOS_TEST_PINS = {
    "scripts/ci/fetch_docker_source_artifacts.py",
    "scripts/deploy.sh",
    "scripts/deploy_production.sh",
    "scripts/ops/verify_staging_dispatch.py",
    "tests/test_deploy_contract_scripts.py",
}


def _am_ios_fixture(
    monkeypatch: pytest.MonkeyPatch, fault: str | None = None
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], set[str]]:
    """Use only synthetic B/K/W identities, including the reviewed blob pairs."""
    api, blob, node = _publisher_git_fixture_objects(None)
    paths = _AM_IOS_TEST_PINS | {
        ".secrets.baseline",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "tests/test_docker_runtime_dependency_surface.py",
        "scripts/AGENTS.md",
    }
    assert paths == runtime_surface._AM_IOS_PATHS
    assert _AM_IOS_TEST_PINS == runtime_surface._AM_IOS_BLOBS.keys()
    original = {}
    target = {}
    for path in paths:
        mode = (
            "100755" if path in ("scripts/deploy.sh", "scripts/deploy_production.sh") else "100644"
        )
        original[path] = (mode, b"old " + path.encode())
        target[path] = (mode, b"new " + path.encode())
    monkeypatch.setattr(
        runtime_surface,
        "_AM_IOS_BLOBS",
        {p: (blob(original[p][1]), blob(target[p][1])) for p in _AM_IOS_TEST_PINS},
    )

    def baseline(line: int, *, verified: bool = False) -> tuple[str, bytes]:
        filename = "scripts/ci/fetch_docker_source_artifacts.py"
        row = {"filename": filename, "line_number": line, "is_verified": verified}
        report = {"generated_at": "2026-12-31T01:00:00Z", "results": {filename: [row]}}
        return "100644", json.dumps(report).encode()

    original[".secrets.baseline"] = baseline(20)
    target[".secrets.baseline"] = baseline(40, verified=fault == "baseline")

    pin = b"  ALERTMANAGER_CONTROLLER_SOURCE: 'afec09cf3c6d7e2afc4cddba5faffdda120a6a5d'"  # pragma: allowlist secret - public controller
    ci = ".github/workflows/ci.yml"
    for path in (ci, ".github/workflows/cd.yml"):
        content = pin + b" # immutable controller\n" + path.encode()
        if fault == "duplicate":
            content = pin + b"\n" + content
        original[path] = target[path] = ("100755" if fault == "caller-mode" else "100644", content)
    if fault == "mode":
        for files in (original, target):
            files["scripts/deploy.sh"] = ("100644", files["scripts/deploy.sh"][1])
    if fault == "original":
        original["scripts/deploy.sh"] = ("100755", b"other wrapper")
    base = node(None, original, "B")
    monkeypatch.setattr(runtime_surface, "_AM_IOS_BASE", None if fault == "pending" else base)
    if fault == "base":
        monkeypatch.setattr(runtime_surface, "_AM_IOS_BASE", "f" * 40)
    if fault in _AM_IOS_TEST_PINS:
        assert fault is not None
        target[fault] = (target[fault][0], b"unreviewed")
    elif fault == "missing":
        target["scripts/AGENTS.md"] = original["scripts/AGENTS.md"]
    elif fault == "delete":
        del target["scripts/AGENTS.md"]
    elif fault == "extra":
        target["ios/extra.swift"] = ("100644", b"other source")
    elif fault == "premature":
        target[ci] = ("100644", b"unapproved change")
    return _pinned_publisher_fixture(
        api,
        node,
        base,
        target,
        pin,
        paths,
        fault,
        number=2549 if fault == "old-pr" else 3002,
        branch="other" if fault == "branch" else "codex/ac02-alertmanager-ios-ci-transition",
    )


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("pending", "publisher_am_ios_identity"),
        ("base", "publisher_am_ios_identity"),
        ("old-pr", "publisher_am_ios_identity"),
        ("branch", "publisher_repair_complete_maintenance_delta"),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("premature", "publisher_repair_complete_maintenance_delta"),
        ("original", "publisher_am_ios_blob"),
        ("missing", "publisher_am_ios_inventory"),
        ("baseline", "publisher_am_ios_baseline"),
        ("mode", "publisher_am_ios_regular_file"),
        ("delete", "publisher_am_ios_regular_file"),
        ("caller-mode", "publisher_am_ios_regular_caller"),
        ("one-pin", "publisher_am_ios_caller_delta"),
        ("parent", "publisher_am_ios_caller_delta"),
        ("caller-extra", "publisher_repair_complete_maintenance_delta"),
        ("duplicate", "publisher_am_ios_caller_pin"),
        (".github/workflows/ci.yml", "publisher_am_ios_caller_pin"),
        (".github/workflows/cd.yml", "publisher_am_ios_caller_pin"),
        *((p, "publisher_am_ios_blob") for p in sorted(_AM_IOS_TEST_PINS)),
    ],
)
def test_am_ios_repair_rejects_unreviewed_material(
    monkeypatch: pytest.MonkeyPatch, fault: str, reason: str
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, _ = _am_ios_fixture(monkeypatch, fault)
    with pytest.raises((QualificationError, ValueError), match=f"^{reason}$"):
        runtime_surface._publisher_repair_material(
            api.__getitem__, grant["base"], grant["controller"], grant["callers"], pr
        )


@pytest.mark.parametrize("historical", [False, True])
def test_am_ios_repair_requires_exact_live_and_historical_delta(
    monkeypatch: pytest.MonkeyPatch, historical: bool
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, paths = _am_ios_fixture(monkeypatch)
    read = api.__getitem__
    runtime_surface._publisher_repair_material(
        read, grant["base"], grant["controller"], grant["callers"], pr
    )
    if historical:
        pr.update(state="closed", merged=True)
        paths.update((".github/workflows/ci.yml", ".github/workflows/cd.yml"))
    with pytest.raises(QualificationError, match="^publisher_repair_complete_maintenance_delta$"):
        runtime_surface.require_publisher_repair_paths(paths)

    def verify(changed: set[str], receipt: dict[str, str]) -> None:
        runtime_surface.require_dispatched_publisher_repair_paths(
            read, 3002, receipt, changed, historical=historical
        )

    verify(paths, grant)
    for invalid in (set(), paths - {"scripts/ops/verify_staging_dispatch.py"}, paths | {"extra"}):
        with pytest.raises(QualificationError, match="^publisher_am_ios_reader_delta$"):
            verify(invalid, grant)
    with pytest.raises(QualificationError, match="^publisher_am_ios_reader_identity$"):
        verify(paths, {**grant, "controller": grant["base"]})
    pr["number"] = True
    with pytest.raises(QualificationError, match="^publisher_am_ios_reader_identity$"):
        verify(paths, grant)


def test_am_ios_pending_base_does_not_capture_missing_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    monkeypatch.setattr(runtime_surface, "_AM_IOS_BASE", None)
    # Without a base, the verifier remains on its original fail-closed reader.
    with pytest.raises(QualificationError, match="^publisher_history_reader_identity$"):
        runtime_surface.require_dispatched_publisher_repair_paths(
            {}.__getitem__, 3003, {}, {"scripts/ops/verify_staging_dispatch.py"}, historical=False
        )


def test_am_ios_neighbor_retains_ordinary_maintenance_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, _ = _am_ios_fixture(monkeypatch)
    pr["head"]["ref"] = "codex/ordinary-maintenance"
    changed = {"scripts/ci/check_docker_runtime_dependency_surface.py"}
    runtime_surface.require_dispatched_publisher_repair_paths(
        api.__getitem__, 3002, grant, changed, historical=False
    )
    changed.add("scripts/ops/verify_staging_dispatch.py")
    with pytest.raises(QualificationError, match="^publisher_repair_complete_maintenance_delta$"):
        runtime_surface.require_dispatched_publisher_repair_paths(
            api.__getitem__, 3002, grant, changed, historical=False
        )


@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_caddy_2507_routes_checkpoint_and_am_changes_to_existing_repair(
    monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    from unittest.mock import Mock
    from scripts.ci.prometheus_source_image import QualificationError

    branch = "codex/obs2a-rolling-staging-30d"
    assert branch not in runtime_surface.CADDY_PR_NUMBERS
    assert {
        "scripts/verify_premium_alias_telemetry.py",
        "tests/test_notify_premium_alias_checkpoint_failure.py",
        "tests/test_alertmanager_compress_publication.py",
        ".secrets.baseline",
    } <= runtime_surface._OTEL_REPAIR_PATHS
    historical = event == "push"
    base, head, squash = "b" * 40, "a" * 40, "c" * 40
    pr = {"number": 2507, "head": {"ref": branch, "sha": head}, "merge_commit_sha": squash}
    grant = {"base": base, "producer_head": head, "producer_run": "42"}
    ordinary = Mock(side_effect=AssertionError("selected repair used ordinary receiver"))
    dispatch, run = Mock(return_value=grant), Mock()
    monkeypatch.setattr(runtime_surface, "_caddy_ordinary_pr", ordinary)
    monkeypatch.setattr(runtime_surface, "publisher_repair_dispatch", dispatch)
    monkeypatch.setattr(runtime_surface, "publisher_repair_run", run)
    selected = squash if historical else head
    endpoints: dict[str, Any] = {}
    read = endpoints.__getitem__
    result = runtime_surface._caddy_repair_pr(
        read, pr, selected, event, {"before": base}, "caddy-contract"
    )
    assert result["publisher_repair"] == grant
    dispatch.assert_called_once_with(read, pr, historical=historical, current_event=False)
    run.assert_called_once_with(
        read, grant, selected, "frontend-ci.yml", "caddy-contract", current_step="caddy-contract"
    )
    for number, name in ((2507, "other"), (2508, branch), (2507.0, branch)):
        with pytest.raises(QualificationError, match="publisher_2507_reader_identity"):
            runtime_surface._caddy_repair_pr(
                read,
                {**pr, "number": number, "head": {"ref": name}},
                selected,
                event,
                {"before": base},
                "caddy-contract",
            )
    ordinary.assert_not_called()
    assert dispatch.call_count == run.call_count == 1


@pytest.mark.parametrize(
    ("kind", "fault", "diagnostic"),
    [
        ("pull_request", None, None),
        ("push", None, None),
        ("push", "mapping", None),
        ("pull_request", "mapping", None),
        ("pull_request", "unchanged", None),
        ("pull_request", "extra-path", "complete_maintenance_delta"),
        ("pull_request", "mapping-mixed", "complete_maintenance_delta"),
        ("pull_request", "one-wrapper", "verifier_and_both_wrappers"),
        ("pull_request", "wrong-pin", "exact_verifier_pin"),
        ("pull_request", "extra-byte", "exact_verifier_pin"),
        ("pull_request", "stale-base", "live_base"),
        ("pull_request", "changed-during-proof", "declared_data_value"),
        ("pull_request", "expires-final", "ordinary_evidence_expired"),
        ("push", "expires-final", "ordinary_evidence_expired"),
        ("pull_request", "mode", "complete_maintenance_delta"),
        ("pull_request", "deleted-doc", "regular_delta"),
        ("pull_request", "fork", "receiver_repository"),
        ("pull_request", "different-event", "receiver_pr_event"),
        ("pull_request", "different-controller", "issuer_controller"),
        ("pull_request", "ambiguous-issuer", "issuer_merged_pr"),
        ("pull_request", "self-issuer", "issuer_merged_pr"),
        ("pull_request", "open-issuer", "issuer_merged_pr"),
        ("pull_request", "no-grant", "issuer_historical_grant"),
        ("pull_request", "foreign-grant", "issuer_historical_grant"),
        ("pull_request", "issuer-off-main", "native_ancestor_relation"),
        ("push", "wrong-parent", "receiver_squash"),
        ("push", "different-tree", "declared_data_value"),
    ],
)
def test_caddy_ordinary_receiver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    fault: str | None,
    diagnostic: str | None,
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    endpoints, _, node = _publisher_git_fixture_objects(None)
    k = "1" * 40
    upstream = "2" * 40
    number = 83
    verifier = runtime_surface._CHECKPOINT_VERIFIER
    wrappers = runtime_surface._CHECKPOINT_WRAPPERS
    callers = (".github/workflows/ci.yml", ".github/workflows/cd.yml")
    ledger = "docs/roadmap/BACKLOG_LEDGER.md"
    mapping = f"docs/review/PR_{number}_FIXED_MAPPING.md"

    def wrapper(raw: bytes) -> bytes:
        return (
            b"body\n    '"
            + verifier.encode()
            + b"': 'sha256:"
            + hashlib.sha256(raw).hexdigest().encode()
            + b"',\nend\n"
        )

    old, new = b"old verifier", b"new verifier"
    pin = f"  ALERTMANAGER_CONTROLLER_SOURCE: '{k}'\n".encode()
    source = {verifier: ("100644", old), ledger: ("100644", b"pending")}
    source.update({name: ("100755", wrapper(old)) for name in wrappers})
    source.update({name: ("100644", pin) for name in callers})
    if fault == "different-controller":
        source[callers[1]] = ("100644", pin.replace(k.encode(), upstream.encode()))
    base = node(upstream, source, "base")
    updated = {**source, ledger: ("100644", b"target PR"), verifier: ("100644", new)}
    updated.update({name: ("100755", wrapper(new)) for name in wrappers})
    if fault == "extra-path":
        updated["unrelated"] = ("100644", b"x")
    elif fault == "one-wrapper":
        updated[wrappers[1]] = source[wrappers[1]]
    elif fault in ("extra-byte", "wrong-pin", "mode"):
        updated[wrappers[0]] = {
            "extra-byte": ("100755", wrapper(new) + b"extra"),
            "wrong-pin": ("100755", wrapper(b"wrong")),
            "mode": ("100644", wrapper(new)),
        }[fault]
    elif fault == "deleted-doc":
        del updated[ledger]
    elif fault == "unchanged":
        updated = source.copy()
    head = node(base, updated, "material")
    if fault in ("mapping", "mapping-mixed"):
        updated[mapping] = ("100644", b"seal")
        if fault == "mapping-mixed":
            updated[ledger] = ("100644", b"other")
        head = node(head, updated, "mapping")
    squash = node(
        upstream if fault == "wrong-parent" else base,
        source if fault == "different-tree" else updated,
        "squash",
    )
    repository = {"full_name": runtime_surface.CADDY_REPOSITORY, "id": 1043311030}
    pr = {
        "number": number,
        "state": "closed" if kind == "push" else "open",
        "merged": kind == "push",
        "base": {"ref": "main", "sha": base, "repo": repository},
        "head": {
            "ref": "receiver",
            "sha": head,
            "repo": repository if fault != "fork" else {**repository, "id": 42},
        },
        "merge_commit_sha": squash,
    }
    synthetic = node(base, updated, "synthetic", second_parent=head)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", squash if kind == "push" else synthetic)
    monkeypatch.setenv("GITHUB_JOB", "caddy-contract")
    monkeypatch.setenv(
        "GITHUB_REF", "refs/heads/main" if kind == "push" else f"refs/pull/{number}/merge"
    )
    monkeypatch.setenv(
        "GITHUB_WORKFLOW_REF",
        (
            f"{runtime_surface.CADDY_REPOSITORY}/.github/workflows/frontend-ci.yml@refs/pull/{number}/merge"
            if kind == "pull_request"
            else f"{runtime_surface.CADDY_REPOSITORY}/.github/workflows/frontend-ci.yml@refs/heads/main"
        ),
    )
    event = {"before": base, "number": number + int(fault == "different-event"), "pull_request": pr}
    producer = number if fault == "self-issuer" else 18
    issuer = {
        "number": producer,
        "head": {"sha": "4" * 40, "ref": "issuer"},
        "merge_commit_sha": upstream,
        "state": "closed",
        "merged": fault != "open-issuer",
    }
    endpoints[f"/pulls/{number}"] = {
        **pr,
        "head": {**pr["head"], "sha": k if fault == "changed-during-proof" else head},
    }
    endpoints["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": head if fault == "stale-base" else base},
    }
    endpoints[f"/commits/{k}/pulls?per_page=2"] = [issuer] * (
        2 if fault == "ambiguous-issuer" else 1
    )
    endpoints[f"/pulls/{producer}"] = issuer
    for prior, later in ((base, head), (upstream, base)):
        endpoints[f"/compare/{prior}...{later}"] = {
            "base_commit": {"sha": prior},
            "merge_base_commit": {"sha": prior},
            "status": "behind" if prior == upstream and fault == "issuer-off-main" else "ahead",
            "behind_by": 0,
            "ahead_by": 1,
            "total_commits": 1,
            "commits": [{"sha": later, "parents": [{"sha": prior}]}],
        }

    from datetime import datetime, timedelta

    deadline = runtime_surface._publisher_time("2099-01-01T00:00:00Z")
    now = deadline - timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return now.astimezone(tz)

    monkeypatch.setattr(runtime_surface, "datetime", Clock)

    def grant(read: Any, observed: dict, *, historical: bool, ordinary_source: list) -> dict | None:
        ordinary_source.append((deadline, 1073))
        assert observed == issuer and historical is True
        assert read("/git/commits/" + base)["sha"] == base
        assert read(f"/pulls/{producer}") == issuer
        return (
            None
            if fault == "no-grant"
            else {
                "controller": upstream if fault == "foreign-grant" else k,
                "producer_run": "21",
                "producer_head": "a" * 40,
            }
        )

    monkeypatch.setattr(runtime_surface, "publisher_repair_dispatch", grant)
    bound = runtime_surface._publisher_utc(deadline)
    main_validated = False

    def main_import(*args: Any, source_expiry: datetime, source_job: int) -> dict[str, str]:
        nonlocal main_validated
        assert source_expiry == deadline and source_job == 1073
        main_validated = True
        return {"producer_artifact": "31", "evidence_expires_at": bound}

    def native_read(endpoint: str) -> Any:
        nonlocal now
        if (
            fault == "expires-final"
            and main_validated
            and endpoint
            == ("/git/ref/heads/main" if kind == "pull_request" else f"/pulls/{number}")
        ):
            now = deadline
        return endpoints[endpoint]

    monkeypatch.setattr(runtime_surface, "_caddy_main_import", main_import)
    args = (native_read, pr, squash if kind == "push" else head, kind, event)
    if diagnostic:
        with pytest.raises((ValueError, QualificationError), match=diagnostic):
            runtime_surface._caddy_ordinary_pr(*args)
    else:
        if fault == "unchanged":
            assert runtime_surface._caddy_ordinary_pr(*args) is None
        else:
            selected = squash if kind == "push" else head
            path = tmp_path / "native-event.json"
            path.write_text(json.dumps({**event, "ref": "refs/heads/main", "after": selected}))
            monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
            monkeypatch.setenv("GITHUB_EVENT_NAME", kind)
            monkeypatch.setenv("GITHUB_SHA", selected)
            for historical_number in (2484, 2494, 2495, 2501):
                endpoints[f"/pulls/{historical_number}"] = {
                    "state": "closed",
                    "merged": True,
                    "merge_commit_sha": upstream,
                }
            endpoints[f"/commits/{squash}/pulls?per_page=2"] = [pr]

            def read(endpoint: str) -> Any:
                if endpoint.startswith("/pulls?"):
                    return [pr] if kind == "pull_request" else []
                return endpoints[endpoint]

            record = runtime_surface.caddy_bound_pr(read, selected)
            assert record["number"] == number and "publisher_repair" not in record
            assert record["ordinary_reader"] == {
                "base": base,
                "evidence_expires_at": bound,
                "controller": k,
                "issuer_pr": producer,
                "issuer_head": issuer["head"]["sha"],
                "issuer_branch": "issuer",
                "issuer_merge": upstream,
                "producer_head": "a" * 40,
                "producer_run": "21",
                "producer_artifact": "31",
            }


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("renewal", None),
        ("archived-grant-drift", "declared_data_value"),
        ("sibling-failure", None),
        ("sibling-timeout", "main_import_ineligible"),
        ("sibling-neutral", "main_import_ineligible"),
        ("sibling-skipped", "main_import_ineligible"),
        ("sibling-failure-with-failed-upload", None),
        ("cancelled-upload", None),
        ("unknown-upload", "^caddy_issuer_main_import_steps$"),
        ("unfinished-upload", "^caddy_issuer_main_artifact_owner$"),
        ("ambiguous-upload", "^caddy_issuer_main_artifact_owner$"),
        ("inverted-upload", "^caddy_issuer_main_artifact_owner$"),
        ("missing-upload-time", "^publisher_repair_native_timestamp$"),
        ("decision-overlap", "^caddy_issuer_main_import_artifact$"),
        ("decision-equal", None),
        ("decision-missing", "^publisher_repair_native_timestamp$"),
        ("late-cancelled-decision", "^caddy_issuer_main_import_artifact$"),
        ("failed-precursor", "main_import_ineligible"),
        ("unknown-sibling", "main_independent_failure"),
        ("unfinished-sibling", "main_independent_failure"),
        ("foreign-sibling-attempt", "main_independent_failure"),
        ("original-aggregate-incomplete", "main_run"),
        ("original-aggregate-unknown", "main_artifact_conclusion"),
        ("original-job-incomplete", "main_run"),
        ("original-job-unknown", "main_artifact_conclusion"),
        ("failed-first", None),
        ("failed-latest", None),
        ("failed-attempt-witness", None),
        ("failed-latest-witness", None),
        ("unbound-second-witness", "main_artifact_owner"),
        ("upload-time-mismatch", "main_import_artifact"),
        ("zero-main-attempt", "retained_native_decision"),
        ("claims-future-attempt", "main_attempt"),
        ("wrong-native-attempt", "actual_run_attempt"),
        ("two-witnesses", "main_artifact_inventory"),
        ("no-witness", "main_artifact_inventory"),
        ("expired-witness", "main_import_artifact"),
        ("main-expires-during-transfer", "main_import_artifact"),
        ("shortened-Q-expires-during-job", "main_import_artifact"),
        ("prior-D-expires-during-job", "main_import_artifact"),
        ("expired-extra-still-live", None),
        ("unowned-expired-extra", "main_artifact_owner"),
        ("unparseable-extra-expiry", "native_timestamp"),
        ("typed-extra-expiry", "main_import_artifact"),
        ("supplemental-steps", None),
        ("supplemental-step-unknown", "main_import_steps"),
        ("supplemental-step-missing", "main_import_steps"),
        ("supplemental-step-duplicate", "main_import_steps"),
        ("two-negative", "main_artifact_inventory"),
        ("all-succeeded-failed-aggregate", "main_independent_failure"),
        ("artifact-id", "retained_import"),
        ("copied-witness", "native_artifact_identity"),
        ("bad-digest", "native_artifact_bytes"),
        ("failed-job", "main_import_ineligible"),
        ("ambiguous-run", "main_run"),
        ("no-job", "main_run"),
        ("no-import", "main_import_ineligible"),
        ("did-build", "main_import_ineligible"),
        ("wrong-action", "not_a_dispatch"),
        ("wrong-attempt", "original_job"),
        ("other-original-job", "original_job"),
        ("protected-parser", "missing_checked_input_record"),
    ],
)
def test_caddy_main_import_requires_actual_original_artifact(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, diagnostic: str | None
) -> None:
    _assert_caddy_main_import(monkeypatch, fault, diagnostic)


def _assert_caddy_main_import(
    monkeypatch: pytest.MonkeyPatch,
    fault: str | None,
    diagnostic: str | None,
    supplemental_conclusions: tuple[object, object] = ("failure", "failure"),
    malformed_id: object = None,
) -> None:
    from io import BytesIO
    from zipfile import ZipFile
    from scripts.ci.prometheus_source_image import QualificationError

    from datetime import datetime, timedelta, timezone

    renewal = fault in {"renewal", "prior-D-expires-during-job"}
    history, issuer, material = _prometheus_repair_git_fixture(
        monkeypatch,
        "corrected-post-W" if fault == "prior-D-expires-during-job" else None,
        historical=True,
        dispatched=True,
        renewal=renewal,
    )
    now = datetime(2026, 1, 7, 1, tzinfo=timezone.utc)
    expiry = now + timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return now.astimezone(tz)

    monkeypatch.setattr(runtime_surface, "datetime", Clock)

    def selected_history(endpoint: str) -> Any:
        result = history(endpoint)
        if (
            fault == "shortened-Q-expires-during-job"
            and endpoint == "/actions/artifacts/14199242996"
            or fault == "prior-D-expires-during-job"
            and endpoint == "/actions/artifacts/10073"
        ):
            return {**result, "expires_at": runtime_surface._publisher_utc(expiry)}
        return result

    source: list[tuple[datetime, int]] = []
    grant = runtime_surface.publisher_repair_dispatch(
        selected_history, issuer, historical=True, ordinary_source=source
    )
    assert grant is not None and grant["action"] == ("contract" if renewal else "candidate-D")
    assert len(source) == 1
    expiry_limit, source_job = source[0]
    assert source_job == 1073
    if fault in {"shortened-Q-expires-during-job", "prior-D-expires-during-job"}:
        assert (
            expiry_limit == expiry
            and runtime_surface._publisher_time(grant["source_horizon"]) > expiry
        )
    squash = issuer["merge_commit_sha"]
    # The archived import contains what the issuer actually selected prior to its push.
    # Independently project that observation from the original dispatch ZIP plus native upload.
    source_run = 74 if renewal else 73
    dispatch_job = history(f"/actions/runs/{source_run}/attempts/1/jobs?per_page=100&page=1")[
        "jobs"
    ][0]
    source_artifact = history(f"/actions/artifacts/{10000 + source_run}")
    with ZipFile(BytesIO(history(f"/actions/artifacts/{source_artifact['id']}/zip"))) as archive:
        observed = json.loads(archive.read("source-decision.json"))["publisher_dispatch"]
    archived_grant = {
        **observed,
        "created": dispatch_job["completed_at"],
        "artifact": str(source_artifact["id"]),
        "artifact_digest": source_artifact["digest"],
    }
    assert archived_grant == grant
    assert grant["created"] < issuer["merged_at"]
    original = history("/actions/artifacts/10073")
    original_job = history("/actions/runs/73/attempts/1/jobs?per_page=100&page=1")["jobs"][0]
    api = _DispatchNativeFixture(issuer, material)
    api.records[73] = (
        history("/actions/runs/73/attempts/1"),
        original_job,
        original,
        history("/actions/artifacts/10073/zip"),
    )
    api.add(api.projection(75, "contract", "2026-01-05T00:00:00Z"))
    main_run, main_job, main_artifact, reference = api.records[75]
    upload_faults = {
        "sibling-failure-with-failed-upload": "failure",
        "cancelled-upload": "cancelled",
        "unknown-upload": "unknown",
        "unfinished-upload": "cancelled",
        "ambiguous-upload": "failure",
        "inverted-upload": "failure",
        "missing-upload-time": "failure",
        "late-cancelled-decision": "cancelled",
    }
    archived_attempt = (
        2
        if fault in upload_faults
        or fault
        in {
            "failed-first",
            "bad-extra-id",
            "supplemental-steps",
            "supplemental-step-unknown",
            "supplemental-step-missing",
            "supplemental-step-duplicate",
            "two-negative",
            "failed-attempt-witness",
            "sibling-failure-with-failed-upload",
            "claims-future-attempt",
            "wrong-native-attempt",
        }
        else 1
    )
    main_run.update(
        event="push", head_sha=squash, head_branch="main", created_at="2026-01-03T00:01:00Z"
    )
    main_job.update(head_sha=squash, head_branch="main")
    if fault in ("decision-overlap", "decision-equal", "decision-missing"):
        decision = next(
            step
            for step in main_job["steps"]
            if step["name"] == runtime_surface._REPAIR_DECISION_STEP
        )
        if fault == "decision-missing":
            del decision["completed_at"]
        else:
            decision["completed_at"] = (
                "2026-01-05T00:08:00.000001Z"
                if fault == "decision-overlap"
                else "2026-01-05T00:08:00Z"
            )
    sibling_failure = fault in {
        "sibling-failure",
        "all-succeeded-failed-aggregate",
        "sibling-timeout",
        "sibling-neutral",
        "sibling-skipped",
        "sibling-failure-with-failed-upload",
        "failed-precursor",
        "unknown-sibling",
        "unfinished-sibling",
        "foreign-sibling-attempt",
    }
    if fault == "singleton-terminal":
        main_job["conclusion"], main_run["conclusion"] = supplemental_conclusions
    elif sibling_failure:
        main_run["conclusion"] = "failure"
    elif fault == "original-aggregate-incomplete":
        main_run.update(status="in_progress", conclusion=None)
    elif fault == "original-aggregate-unknown":
        main_run["conclusion"] = "future"
    elif fault == "original-job-incomplete":
        main_job.update(status="in_progress", conclusion=None)
    elif fault == "original-job-unknown":
        main_job["conclusion"] = "future"
    main_artifact.update(name="caddy-contract-evidence")
    main_artifact["workflow_run"].update(head_sha=squash, head_branch="main")
    if fault == "bad-single-id":
        main_artifact["id"] = malformed_id
    if fault == "expired-witness":
        main_artifact["expires_at"] = "2026-01-03T01:00:00Z"
    elif fault == "main-expires-during-transfer":
        main_artifact["expires_at"] = runtime_surface._publisher_utc(expiry)
    elif fault == "upload-time-mismatch":
        main_artifact["created_at"] = "2026-01-05T00:06:00Z"
    elif fault == "copied-witness":
        main_artifact["workflow_run"]["id"] = 999
    elif fault == "failed-job":
        main_job["conclusion"] = "failure"
    elif fault == "no-import":
        next(
            step
            for step in main_job["steps"]
            if step["name"] == runtime_surface._REPAIR_IMPORT_STEP
        )["conclusion"] = "skipped"
    elif fault == "did-build":
        next(
            step for step in main_job["steps"] if step["name"] == runtime_surface._REPAIR_BUILD_STEP
        )["conclusion"] = "success"
    buf = BytesIO()
    with ZipFile(BytesIO(reference)) as source, ZipFile(buf, "w") as target:
        original_ref = json.loads(source.read("original-producer.json"))
        original_ref.update(
            run_attempt=2 if fault == "wrong-attempt" else 1, job_id=original_job["id"]
        )
        if fault == "artifact-id":
            original_ref["artifact"]["id"] += 1
        elif fault == "other-original-job":
            original_ref["job_id"] += 1
        for name in source.namelist():
            raw = source.read(name)
            if name == "source-decision.json":
                decision = json.loads(raw)
                if fault != "wrong-action":
                    del decision["publisher_dispatch"]
                decision["current_head"] = squash
                raw = json.dumps(decision).encode()
            elif name == "original-producer.json":
                raw = json.dumps(original_ref).encode()
            elif name == "admission.json":
                record = json.loads(raw)
                record.update(
                    current_head=squash,
                    current_run_attempt=0 if fault == "zero-main-attempt" else archived_attempt,
                    current_run_id=75,
                    publisher_repair=(
                        dict(archived_grant, created=issuer["merged_at"])
                        if fault == "archived-grant-drift"
                        else archived_grant
                    ),
                    producer=original_ref,
                )
                raw = json.dumps(record).encode()
            target.writestr(name, raw)
    raw = buf.getvalue()
    main_artifact.update(size_in_bytes=len(raw), digest="sha256:" + hashlib.sha256(raw).hexdigest())
    if fault == "bad-digest":
        main_artifact["digest"] = "sha256:" + "f" * 64
    api.records[75] = main_run, main_job, main_artifact, raw

    attempt_reads: list[int] = []
    step_faults = {
        "supplemental-steps",
        "supplemental-step-unknown",
        "supplemental-step-missing",
        "supplemental-step-duplicate",
        "two-negative",
    }
    second_run = (
        fault in upload_faults
        or fault in step_faults
        or fault
        in {
            "failed-first",
            "failed-latest",
            "wrong-native-attempt",
            "failed-attempt-witness",
            "bad-extra-id",
            "sibling-failure-with-failed-upload",
            "failed-latest-witness",
        }
    )
    duplicate = (
        fault in upload_faults
        or fault in step_faults
        or fault
        in {
            "supplemental-steps",
            "two-negative",
            "expired-extra-still-live",
            "unowned-expired-extra",
            "unparseable-extra-expiry",
            "typed-extra-expiry",
            "supplemental-step-unknown",
            "two-witnesses",
            "unbound-second-witness",
            "failed-attempt-witness",
            "bad-extra-id",
            "sibling-failure-with-failed-upload",
            "failed-latest-witness",
        }
    )

    def native_job(attempt: int) -> dict:
        actual = 1 if fault == "wrong-native-attempt" else attempt
        job = {**main_job, "id": 1074 + actual, "run_attempt": actual}
        if attempt != archived_attempt:
            day = "06" if fault == "failed-latest-witness" else "04"
            stamp = f"2026-01-{day}T00:08:00Z"
            job.update(conclusion=supplemental_conclusions[0], started_at=stamp, completed_at=stamp)
            job["steps"] = [
                (
                    dict(step, started_at=stamp, completed_at=stamp)
                    if step["started_at"] is not None
                    else dict(step)
                )
                for step in job["steps"]
            ]
            if fault in upload_faults:
                upload = next(
                    step
                    for step in job["steps"]
                    if step["name"] == runtime_surface._REPAIR_UPLOAD_STEP
                )
                upload["conclusion"] = upload_faults[fault]
                if upload["conclusion"] == "cancelled":
                    job["conclusion"] = "cancelled"
                if fault == "unfinished-upload":
                    upload["status"] = "in_progress"
                elif fault == "ambiguous-upload":
                    upload["completed_at"] = main_artifact["created_at"]
                elif fault == "inverted-upload":
                    upload["completed_at"] = "2026-01-04T00:07:59Z"
                elif fault == "missing-upload-time":
                    del upload["started_at"]
                elif fault == "late-cancelled-decision":
                    decision = next(
                        step
                        for step in job["steps"]
                        if step["name"] == runtime_surface._REPAIR_DECISION_STEP
                    )
                    decision["completed_at"] = "2026-01-04T00:08:00.000001Z"
        if fault in step_faults and (attempt != archived_attempt or fault == "two-negative"):
            job["conclusion"] = "success"
            target = runtime_surface._REPAIR_IMPORT_STEP
            steps = [dict(step) for step in job["steps"]]
            selected = next(step for step in steps if step["name"] == target)
            if fault == "supplemental-step-missing":
                steps.remove(selected)
            elif fault == "supplemental-step-duplicate":
                steps.append(dict(selected))
            else:
                selected["conclusion"] = (
                    "future" if fault == "supplemental-step-unknown" else "skipped"
                )
            job["steps"] = steps
        return job

    def attempt_jobs(job: dict[str, Any], aggregate: object) -> dict[str, Any]:
        if aggregate != "failure" or job["conclusion"] != "success":
            return {"total_count": 1, "jobs": [job]}
        siblings = [
            {
                **job,
                "id": job["id"] + 10,
                "name": "changes",
                "conclusion": "failure" if fault == "failed-precursor" else "success",
            },
            {
                **job,
                "id": job["id"] + 20,
                "name": "unknown" if fault == "unknown-sibling" else "build-and-test",
                "run_attempt": 19 if fault == "foreign-sibling-attempt" else job["run_attempt"],
                "status": "in_progress" if fault == "unfinished-sibling" else "completed",
                "conclusion": {
                    "sibling-timeout": "timed_out",
                    "sibling-neutral": "neutral",
                    "all-succeeded-failed-aggregate": "success",
                    "sibling-skipped": "skipped",
                }.get(fault or "", "failure"),
            },
        ]
        return {"total_count": 3, "jobs": [*siblings, job]}

    reads_at_expiry: list[str] = []

    def read(endpoint: str) -> Any:
        nonlocal now
        if fault == "main-expires-during-transfer" and reads_at_expiry:
            pytest.fail("Expired ZIP must stop the read before native job lookup")
        if (
            fault == "main-expires-during-transfer" and endpoint == "/actions/artifacts/10075/zip"
        ) or (
            fault in {"shortened-Q-expires-during-job", "prior-D-expires-during-job"}
            and endpoint == "/actions/runs/75/attempts/1/jobs?per_page=100&page=1"
        ):
            reads_at_expiry.append(endpoint)
            now = expiry
        if second_run:
            if endpoint.startswith("/actions/workflows/frontend-ci.yml/runs?"):
                latest = {
                    **main_run,
                    "run_attempt": 2,
                    "conclusion": (
                        "failure"
                        if fault in {"failed-latest", "failed-latest-witness"}
                        else "success"
                    ),
                }
                return {"total_count": 1, "workflow_runs": [latest]}
            if endpoint.startswith("/actions/runs/75/attempts/"):
                attempt = int(endpoint.split("/")[5])
                job = native_job(attempt)
                aggregate = (
                    main_run["conclusion"]
                    if attempt == archived_attempt
                    else supplemental_conclusions[1]
                )
                if fault in step_faults:
                    aggregate = "success"
                if fault in upload_faults and attempt != archived_attempt:
                    aggregate = job["conclusion"]
                if "/jobs?" in endpoint:
                    return attempt_jobs(job, aggregate)
                attempt_reads.append(attempt)
                return {
                    **main_run,
                    "run_attempt": job["run_attempt"],
                    "conclusion": aggregate,
                }
        elif (sibling_failure or fault == "singleton-terminal") and "/attempts/1/jobs?" in endpoint:

            return attempt_jobs(main_job, main_run["conclusion"])
        if duplicate:
            if "/artifacts?" in endpoint:
                extra = {**main_artifact, "id": malformed_id if fault == "bad-extra-id" else 19000}
                if fault.startswith(("expired-extra", "unowned-expired")):
                    extra["expires_at"] = runtime_surface._publisher_utc(now)
                elif fault == "unparseable-extra-expiry":
                    extra["expires_at"] = "unknown"
                elif fault == "typed-extra-expiry":
                    extra["expired"] = 0
                if fault not in {"two-witnesses", "expired-extra-still-live"}:
                    extra["created_at"] = (
                        "2026-01-06T00:08:00Z"
                        if fault == "failed-latest-witness"
                        else "2026-01-04T00:08:00Z"
                    )
                return {"total_count": 2, "artifacts": [main_artifact, extra]}
            if "/jobs?filter=all" in endpoint:
                jobs = [native_job(i) for i in ((1, 2) if second_run else (1,))]
                return {"total_count": len(jobs), "jobs": jobs}
        if fault == "ambiguous-run" and endpoint.startswith(
            "/actions/workflows/frontend-ci.yml/runs?"
        ):
            return {"total_count": 2, "workflow_runs": [main_run, main_run]}
        if fault == "no-job" and "/attempts/1/jobs?" in endpoint:
            return {"total_count": 0, "jobs": []}
        if fault == "no-witness" and "/artifacts?" in endpoint:
            return {"total_count": 0, "artifacts": []}
        return api.read(endpoint)

    if fault == "protected-parser":
        with pytest.raises(QualificationError, match=diagnostic):
            runtime_surface._publisher_zip_record(BytesIO(raw), len(raw), 75, squash)
    elif diagnostic is not None:
        with pytest.raises((QualificationError, ValueError), match=diagnostic):
            runtime_surface._caddy_main_import(
                read, issuer, grant, source_expiry=expiry_limit, source_job=source_job
            )
    else:
        assert runtime_surface._caddy_main_import(
            read, issuer, grant, source_expiry=expiry_limit, source_job=source_job
        ) == {
            "main_run": "75",
            "evidence_expires_at": runtime_surface._publisher_utc(
                min(expiry_limit, runtime_surface._publisher_time(main_artifact["expires_at"]))
            ),
            "main_attempt": str(archived_attempt),
            "main_job": str(1074 + archived_attempt),
            "main_artifact": "10075",
            "main_digest": main_artifact["digest"],
            "producer_job": "1073",
            "producer_artifact": "10073",
            "producer_digest": original["digest"],
        }
        if fault in ("failed-first", "failed-latest"):
            assert attempt_reads == [archived_attempt]
        if fault in upload_faults:
            assert attempt_reads == [2, 1, 2]
            upload = next(
                step
                for step in native_job(1)["steps"]
                if step["name"] == runtime_surface._REPAIR_UPLOAD_STEP
            )
            assert upload["conclusion"] == upload_faults[fault]
    if fault in {
        "main-expires-during-transfer",
        "shortened-Q-expires-during-job",
        "prior-D-expires-during-job",
    }:
        assert len(reads_at_expiry) == 1
        assert now == expiry
    if fault == "failed-attempt-witness":
        # At most one read per owner in duplicate attribution; rebind the winner before use.
        assert attempt_reads == ([2, 1] if diagnostic is not None else [2, 1, 2])


_EXPECTED_CADDY_TERMINAL_CONCLUSIONS = (
    "success",
    "failure",
    "cancelled",
    "skipped",
    "timed_out",
    "neutral",
    "action_required",
    "stale",
    "startup_failure",
)


def test_caddy_complete_terminal_conclusion_inventory() -> None:
    assert runtime_surface._CADDY_TERMINAL_CONCLUSIONS == set(_EXPECTED_CADDY_TERMINAL_CONCLUSIONS)


@pytest.mark.parametrize("multiple", [False, True], ids=("single", "supplemental"))
@pytest.mark.parametrize("job", _EXPECTED_CADDY_TERMINAL_CONCLUSIONS)
@pytest.mark.parametrize("aggregate", _EXPECTED_CADDY_TERMINAL_CONCLUSIONS)
def test_caddy_witness_terminal_outcome_matrix(
    monkeypatch: pytest.MonkeyPatch, multiple: bool, job: str, aggregate: str
) -> None:
    # The fixture proves the independent sibling when the aggregate failed and Caddy succeeded.
    eligible = job == "success" and aggregate in {"success", "failure"}
    if multiple:
        diagnostic = "main_artifact_inventory" if eligible else None
        fault = "failed-attempt-witness"
    else:
        diagnostic = None if eligible else "main_import_ineligible"
        fault = "singleton-terminal"
    _assert_caddy_main_import(monkeypatch, fault, diagnostic, (job, aggregate))


@pytest.mark.parametrize(
    ("job_conclusion", "run_conclusion", "diagnostic"),
    [
        ("future_outcome", "failure", "main_artifact_conclusion"),
        ("cancelled", "future_outcome", "main_artifact_conclusion"),
        (None, "failure", "main_artifact_conclusion"),
        ("failure", [], "main_artifact_conclusion"),
    ],
)
def test_caddy_supplemental_witness_requires_known_native_conclusions(
    monkeypatch: pytest.MonkeyPatch,
    job_conclusion: object,
    run_conclusion: object,
    diagnostic: str | None,
) -> None:
    _assert_caddy_main_import(
        monkeypatch, "failed-attempt-witness", diagnostic, (job_conclusion, run_conclusion)
    )


@pytest.mark.parametrize("fault", ["bad-single-id", "bad-extra-id"])
@pytest.mark.parametrize("identity", [None, True, 1.0, "19000", 0, -1])
def test_caddy_named_main_archive_requires_native_positive_id(
    monkeypatch: pytest.MonkeyPatch, fault: str, identity: object
) -> None:
    _assert_caddy_main_import(
        monkeypatch, fault, "caddy_issuer_main_artifact_id", malformed_id=identity
    )


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("raw", None),
        ("older-legacy", None),
        ("legacy", "caddy_ordinary_original_raw_transport"),
        ("missing-verify", "publisher_repair_original_D_native_binding"),
        ("missing-upload", "publisher_repair_original_D_native_binding"),
        ("duplicate-upload", "publisher_repair_original_D_native_binding"),
        ("failed-verify", "publisher_repair_original_D_native_binding"),
        ("duplicate-verify", "publisher_repair_positive_native_step"),
        ("nonterminal-input", "publisher_repair_positive_native_step"),
        ("late-artifact", "publisher_repair_original_uploaded_artifact"),
        ("malformed-verify-time", "publisher_repair_native_timestamp"),
    ],
)
def test_caddy_ordinary_rebind_checks_transport_of_the_selected_original_d(
    monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str | None
) -> None:
    from datetime import datetime
    from scripts.ci.prometheus_source_image import QualificationError

    history, issuer, _ = _prometheus_repair_git_fixture(
        monkeypatch,
        "corrected-post-W",
        historical=True,
        dispatched=True,
        renewal=True,
        later_build=fault == "older-legacy",
    )

    def read(endpoint: str) -> Any:
        value = history(endpoint)
        if endpoint == "/actions/runs/73/attempts/1/jobs?per_page=100&page=1":
            job = value["jobs"][0]
            steps = job["steps"]
            verification = next(
                s for s in steps if s["name"] == runtime_surface._REPAIR_UPLOAD_CHECK
            )
            if fault in {"legacy", "older-legacy", "missing-verify"}:
                steps.remove(verification)
            elif fault in {"missing-upload", "duplicate-upload"}:
                upload = next(
                    step for step in steps if step["name"] == runtime_surface._REPAIR_UPLOAD_STEP
                )
                if fault == "missing-upload":
                    steps.remove(upload)
                else:
                    steps.append(dict(upload))
            elif fault == "failed-verify":
                verification["conclusion"] = "failure"
            elif fault == "duplicate-verify":
                steps.append({**verification, "conclusion": "skipped"})
            elif fault == "nonterminal-input":
                next(s for s in steps if s["name"] == runtime_surface._REPAIR_INPUT_STEP)[
                    "status"
                ] = "in_progress"
            elif fault == "late-artifact":
                job["completed_at"] = "2026-01-01T00:11:00Z"
            elif fault == "malformed-verify-time":
                verification["completed_at"] = "unknown"
        if endpoint == "/actions/artifacts/10073":
            if fault in {"legacy", "older-legacy"}:
                value["name"] = "caddy-contract-evidence"
            elif fault == "late-artifact":
                value["created_at"] = "2026-01-01T00:10:00Z"
        return value

    source: list[tuple[datetime, int]] = []
    if fault == "legacy":
        # The first ordinary read saw a raw D; its final rebind evaluates the changed observation.
        initial: list[tuple[datetime, int]] = []
        assert runtime_surface.publisher_repair_dispatch(
            history, issuer, historical=True, ordinary_source=initial
        )
        assert len(initial) == 1 and initial[0][1] == 1073
    if fault in {
        "legacy",
        "older-legacy",
        "duplicate-verify",
        "nonterminal-input",
        "late-artifact",
        "malformed-verify-time",
    }:
        generic = runtime_surface.publisher_repair_dispatch(read, issuer, historical=True)
        assert generic is not None
    if diagnostic:
        with pytest.raises((QualificationError, ValueError), match=diagnostic):
            runtime_surface.publisher_repair_dispatch(
                read, issuer, historical=True, ordinary_source=source
            )
        assert not source
    else:
        grant = runtime_surface.publisher_repair_dispatch(
            read, issuer, historical=True, ordinary_source=source
        )
        original = 76 if fault == "older-legacy" else 73
        assert grant is not None and grant["producer_run"] == str(original)
        assert len(source) == 1 and source[0][1] == 1000 + original


def _postgres_receiver_fixture(
    monkeypatch: pytest.MonkeyPatch,
    fault: str | None,
    repository: Path | None = None,
    *,
    caddy_path: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build native and remote Git trees with small, independently generated review pins."""
    endpoints, blob, node = _publisher_git_fixture_objects(repository)
    pins = {}
    source: dict[str, tuple[str, bytes]] = {}
    target: dict[str, tuple[str, bytes]] = {}
    assert len(runtime_surface._POSTGRES_RECEIVER_BLOBS) == 15
    for path in runtime_surface._POSTGRES_RECEIVER_BLOBS:
        old, new = b"old " + path.encode(), b"new " + path.encode()
        source[path], target[path] = ("100644", old), ("100644", new)
        pins[path] = (blob(old), blob(new))
    monkeypatch.setattr(runtime_surface, "_POSTGRES_RECEIVER_BLOBS", pins)
    contents = [(b"before" + bytes([i]), b"after" + bytes([i])) for i in range(4)]
    monkeypatch.setattr(
        runtime_surface,
        "_POSTGRES_BLOCK_DIGESTS",
        [(hashlib.sha256(a).hexdigest(), hashlib.sha256(b).hexdigest()) for a, b in contents],
    )
    helper = b"reviewed AM source"
    pin = hashlib.sha256(helper).hexdigest() if fault != "stale-pin" else "0" * 64
    baseline = {"generated_at": "2026-12-15T01:00:00Z", "results": {}, "policy": 1}
    for i, files in enumerate((source, target)):
        files["scripts/ci/fetch_docker_source_artifacts.py"] = ("100644", helper)
        for name in ("staging", "production.selfhosted"):
            files[f"deploy/docker-compose.{name}.yaml"] = (
                "100644",
                b"unchanged\n"
                + (runtime_surface._POSTGRES_NEW if i else runtime_surface._POSTGRES_OLD),
            )
        if fault and fault.startswith("fingerprint-"):
            digest = hashlib.sha256(files["deploy/docker-compose.staging.yaml"][1]).hexdigest()
            observer = "scripts/ops/staging_runtime_diagnostics.py"
            test = "tests/test_staging_runtime_diagnostics.py"
            rows: dict[str, list[dict[str, Any]]] = {observer: [], test: []}
            for path, line, value in (
                (observer, 79, digest),
                (test, 61, digest[32:]),
                (test, 60, digest[:32]),
            ):
                rows[path].append(
                    {
                        "filename": path,
                        "type": "Hex High Entropy String",
                        "line_number": line,
                        "is_verified": False,
                        "hashed_secret": hashlib.sha1(
                            value.encode(), usedforsecurity=False
                        ).hexdigest(),
                    }
                )
            if fault == "fingerprint-wrong-compose" and i:
                digest = "0" * 64
            files[observer] = ("100644", b"\n" * 78 + f'SHA = "{digest}"\n'.encode())
            files[test] = (
                "100644",
                b"\n" * 59 + f'"{digest[:32]}",\n"{digest[32:]}",\n'.encode(),
            )
            if i:
                for path in (observer, test):
                    pins[path] = (blob(source[path][1]), blob(files[path][1]))
                if fault == "fingerprint-extra":
                    rows[test].append(rows[test][0].copy())
                elif fault == "fingerprint-missing":
                    rows[observer].clear()
                elif fault == "fingerprint-malformed":
                    rows[test][0]["is_verified"] = 0
                elif fault == "fingerprint-line":
                    rows[test][0]["line_number"] = 60
                elif fault == "fingerprint-hash":
                    rows[test][0]["hashed_secret"] = rows[test][1]["hashed_secret"]
                elif fault == "fingerprint-unrelated":
                    rows["other"] = [{"filename": "other", "line_number": 1}]
                elif fault == "fingerprint-policy":
                    baseline["policy"] = 2
            files[".secrets.baseline"] = (
                "100644",
                json.dumps({**baseline, "results": rows}).encode(),
            )
        files[".github/workflows/cd.yml"] = (
            "100644",
            b"fixed\n  postgres-pgvector-contract:\n"
            + contents[0][i]
            + b"\n  postgres-pgvector-reuse:\nend",
        )
        for path, start, end in (
            (
                "scripts/deploy.sh",
                "validate_postgres_image_manifest",
                "validate_postgres_compose_identity",
            ),
            (
                "scripts/deploy_production.sh",
                "read_postgres_runtime_ref",
                "validate_prometheus_compose_identity",
            ),
        ):
            files[path] = (
                "100755",
                f'head\nALERTMANAGER_CONTRACT_HELPER_SHA256="{pin}"'.encode()
                + b"  # pragma: allowlist secret - public AM helper SHA-256\n"
                + f"{start}() {{\n".encode()
                + contents[1][i]
                + f"\n{end}() {{\n".encode()
                + b"\nvalidate_postgres_image_metadata() {\n"
                + contents[2][i]
                + b"\nvalidate_pulled_postgres_image() {\n"
                + b"\nvalidate_existing_postgres_image_identity() {\n"
                + contents[3][i]
                + b"\nread_existing_postgres_runtime_state() {\ntail",
            )
        if fault in ("baseline", "policy", "new-baseline", "invalid-stamp"):
            baseline["generated_at"] = f"2026-12-15T01:00:0{i}Z"
            baseline["policy"] = 1 + (i if fault == "policy" else 0)
            if fault == "invalid-stamp" and i:
                baseline["generated_at"] = "not a timestamp"
            if fault != "new-baseline" or i:
                files[".secrets.baseline"] = ("100644", json.dumps(baseline).encode())
    ledger = "docs/roadmap/BACKLOG_LEDGER.md"
    if fault == "missing":
        target[ledger] = source[ledger]
    if fault == "deleted":
        del target[ledger]
    if fault == "wrong-blob":
        target[ledger] = ("100644", b"unreviewed ledger")
    if fault == "extra":
        target["scripts/verify_premium_alias_telemetry.py"] = ("100644", b"mixed")
    if fault == "mode":
        target["scripts/deploy.sh"] = ("100644", target["scripts/deploy.sh"][1])
    if fault in ("cd", "wrapper", "compose", "missing-boundary", "replacement"):
        path = {
            "wrapper": "scripts/deploy_production.sh",
            "compose": "deploy/docker-compose.staging.yaml",
        }.get(fault, ".github/workflows/cd.yml")
        mode, raw = target[path]
        if fault == "missing-boundary":
            raw = raw.replace(b"postgres-pgvector-reuse:", b"other:")
        elif fault == "replacement":
            raw = raw.replace(contents[0][1], b"unreviewed")
        else:
            raw += b"extra"
        target[path] = (mode, raw)
    if caddy_path is not None:
        assert caddy_path not in source and caddy_path not in target
        source[caddy_path] = ("100644", b"original Caddy input")
        target[caddy_path] = ("100644", b"changed Caddy input")
    base = node(None, source, "base")
    head = node(base, target, "pg")
    if fault in ("mapping", "mixed-closeout", "executable-mapping"):
        if fault == "mixed-closeout":
            target[ledger] = ("100644", b"another change")
        mode = "100755" if fault == "executable-mapping" else "100644"
        target["docs/review/PR_999_FIXED_MAPPING.md"] = (mode, b"mapping")
        head = node(head, target, "mapping")
    merged = target.copy()
    if fault == "wrong-squash":
        merged[ledger] = ("100644", b"drift on squash")
    squash = node(base, merged, "squash")
    repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    pr = {
        "number": 999,
        "state": "closed" if repository else "open",
        "merged": repository is not None,
        "merge_commit_sha": squash,
        "base": {"repo": repo, "sha": base, "ref": "main"},
        "head": {"repo": repo, "sha": head, "ref": "codex/pg-main-openssl-20261215"},
    }
    endpoints["/pulls/999"] = pr
    endpoints[f"/commits/{squash}/pulls?per_page=2"] = [{"number": 999}]
    endpoints["/git/ref/heads/main"] = {"object": {"sha": base}}
    endpoints[f"/compare/{base}...{head}"] = {
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "status": "ahead",
        "ahead_by": 1,
        "behind_by": 0,
        "total_commits": 1,
        "commits": [endpoints["/git/commits/" + head]],
    }
    return endpoints, pr


@pytest.mark.parametrize(
    "fault,reason",
    [
        (None, None),
        ("baseline", None),
        ("mapping", None),
        ("policy", "postgres_receiver_baseline"),
        ("fingerprint-reversed-halves", None),
        ("fingerprint-wrong-compose", "postgres_receiver_baseline"),
        ("fingerprint-extra", "postgres_receiver_baseline"),
        ("fingerprint-missing", "postgres_receiver_baseline"),
        ("fingerprint-malformed", "postgres_receiver_baseline"),
        ("fingerprint-line", "postgres_receiver_baseline"),
        ("fingerprint-hash", "postgres_receiver_baseline"),
        ("fingerprint-unrelated", "postgres_receiver_baseline"),
        ("fingerprint-policy", "postgres_receiver_baseline"),
        ("invalid-stamp", "publisher_repair_baseline_schema"),
        ("new-baseline", "publisher_repair_existing_regular_baseline"),
        ("executable-mapping", "postgres_receiver_direct_mapping"),
        ("truncated", "publisher_repair_complete_directory"),
        ("duplicate-name", "publisher_repair_tree_entry"),
        ("wrong-repo", "postgres_receiver_identity"),
        ("legacy-pr", "postgres_receiver_identity"),
        ("missing", "postgres_receiver_complete_inventory"),
        ("stale-pin", "postgres_receiver_incumbent_helper"),
        ("wrong-blob", "postgres_receiver_reviewed_blobs"),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("mixed-closeout", "publisher_repair_complete_maintenance_delta"),
        ("mode", "publisher_repair_complete_maintenance_delta"),
        ("wrapper", "postgres_receiver_exact_bytes"),
        ("compose", "postgres_receiver_exact_bytes"),
        ("cd", "postgres_receiver_exact_bytes"),
        ("missing-boundary", "postgres_receiver_exact_bytes"),
        ("replacement", "postgres_receiver_exact_bytes"),
    ],
)
def test_caddy_postgres_receiver_exact_material(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, reason: str | None
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    rows, pr = _postgres_receiver_fixture(monkeypatch, fault)
    read = rows.__getitem__
    with pytest.raises(QualificationError, match="^postgres_receiver_no_dispatch$"):
        runtime_surface.publisher_repair_dispatch(read, pr)
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    tree = rows["/git/commits/" + head]["tree"]["sha"]
    listing = rows["/git/trees/" + tree]
    if fault == "truncated":
        listing["truncated"] = True
    elif fault == "duplicate-name":
        listing["tree"].append(listing["tree"][0].copy())
    elif fault == "wrong-repo":
        pr["head"]["repo"] = {"id": 42, "full_name": runtime_surface.CADDY_REPOSITORY}
    elif fault == "legacy-pr":
        pr["number"] = 2495
    if reason is None:
        assert runtime_surface._caddy_receiver_material(read, pr, base, head)
    else:
        with pytest.raises(QualificationError, match=f"^{reason}$"):
            runtime_surface._caddy_receiver_material(read, pr, base, head)
    assert not runtime_surface._postgres_receiver_bytes("other", b"a", b"b")


def test_caddy_postgres_receiver_rejects_deleted_regular_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, pr = _postgres_receiver_fixture(monkeypatch, "deleted")
    with pytest.raises(ValueError, match="^postgres_receiver_regular_delta$"):
        runtime_surface._caddy_receiver_material(
            rows.__getitem__, pr, pr["base"]["sha"], pr["head"]["sha"]
        )


@pytest.mark.parametrize(
    "path", [*sorted(runtime_surface.CADDY_CI_FIXED_SOURCES), "frontend/src/main.tsx"]
)
def test_postgres_receiver_rejects_concurrent_caddy_change(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    from unittest.mock import Mock
    from scripts.ci.prometheus_source_image import QualificationError

    rows, pr = _postgres_receiver_fixture(monkeypatch, None, caddy_path=path)
    dispatch = Mock(side_effect=AssertionError("ordinary receiver attempted publisher dispatch"))
    monkeypatch.setattr(runtime_surface, "publisher_repair_dispatch", dispatch)
    event = {"number": pr["number"], "pull_request": pr}
    with pytest.raises(QualificationError, match="^publisher_repair_complete_maintenance_delta$"):
        runtime_surface._caddy_repair_pr(
            rows.__getitem__, pr, pr["head"]["sha"], "pull_request", event, "caddy-contract"
        )
    dispatch.assert_not_called()


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "other-branch",
        "other-number",
        "wrong-base-bytes",
        "extra-byte",
        "wrong-mode",
        "no-helper",
        "wrong-grant",
        "incomplete",
        "extra-path",
    ],
)
def test_publisher_2508_exact_reader_amendment(
    historical: bool, fault: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both the authenticated controller and the AM Git reader enforce the same one-line edit."""
    from scripts.ci.prometheus_source_image import QualificationError

    rows, _, node = _publisher_git_fixture_objects(None)
    test = "tests/test_alertmanager_compress_publication.py"
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    callers = (".github/workflows/ci.yml", ".github/workflows/cd.yml")
    after = (Path(__file__).resolve().parents[1] / test).read_bytes()
    new = b'    listing = endpoint + "/runs?branch=main&event=workflow_dispatch&head_sha=" + _H\n'
    old = b'    listing = endpoint + "/runs?branch=main&event=workflow_dispatch&status=success"\n'
    assert after.count(new) == 1
    before = after.replace(new, old)
    # The live test now covers two generations. Keep the historical blob identities
    # immutable and bind this fixture to the exact one-line edit before any fault.
    assert runtime_surface._AM_READER_TEST_EDIT == (
        (
            "100644",
            "05004ac90766428caf7a290be3a875364970b8db",  # pragma: allowlist secret - public Git blob
        ),
        (
            "100644",
            "debbb34fed8a7ee6344ebc4a6e348196c126b341",  # pragma: allowlist secret - public Git blob
        ),
    )
    monkeypatch.setattr(
        runtime_surface,
        "_AM_READER_TEST_EDIT",
        (
            ("100644", _fixture_git_object_id("blob", before)),
            ("100644", _fixture_git_object_id("blob", after)),
        ),
    )
    if fault == "wrong-base-bytes":
        before += b"extra"
    elif fault == "extra-byte":
        after += b"extra"
    mode = "100755" if fault == "wrong-mode" else "100644"
    source = {test: (mode, before), helper: ("100644", b"old helper")}
    marker = b"  ALERTMANAGER_CONTROLLER_SOURCE: '"
    source.update({path: ("100644", marker + b"a" * 40 + b"'\n") for path in callers})
    base = node(None, source, "B")
    material = {**source, test: (mode, after)}
    if fault != "no-helper":
        material[helper] = ("100644", b"new helper")
    controller = node(base, material, "K")
    successor = {
        **material,
        **{path: ("100644", marker + controller.encode() + b"'\n") for path in callers},
    }
    head = node(controller, successor, "W")
    repo = {"full_name": runtime_surface.CADDY_REPOSITORY, "id": 1043311030}
    branch = "codex/caddy-retained-ordinary-consumer"
    pr = {
        "number": 2509 if fault == "other-number" else 2508,
        "state": "closed" if historical else "open",
        "merged": historical,
        "merge_commit_sha": node(base, successor, "squash"),
        "base": {"repo": repo, "ref": "main", "sha": base},
        "head": {"repo": repo, "ref": "other" if fault == "other-branch" else branch, "sha": head},
    }
    rows["/pulls/2508"] = pr
    rows["/git/ref/heads/main"] = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": base},
    }
    rows[f"/commits/{head}?per_page=100&page=1"] = {
        **rows["/git/commits/" + head],
        "files": [{"filename": name, "status": "modified"} for name in callers],
    }
    rows[f"/compare/{base}...{controller}"] = {
        "base_commit": {"sha": base},
        "merge_base_commit": {"sha": base},
        "status": "ahead",
        "ahead_by": 1,
        "behind_by": 0,
        "total_commits": 1,
        "commits": [rows["/git/commits/" + controller]],
    }
    read = rows.__getitem__
    grant = {"base": base, "controller": controller, "callers": head, "pr": "2508"}
    changed = {test, helper}
    if historical:
        changed.update(callers)
    if fault == "wrong-grant":
        grant["controller"] = "b" * 40
    elif fault == "incomplete":
        changed.remove(test)
    elif fault == "extra-path":
        changed.add("scripts/AGENTS.md")

    def verify() -> None:
        runtime_surface._publisher_repair_material(read, base, controller, head, pr)

    def dispatched() -> None:
        runtime_surface.require_dispatched_publisher_repair_paths(
            read, 2508, grant, changed, historical=historical
        )

    generic = "publisher_repair_complete_maintenance_delta"
    with pytest.raises(QualificationError, match=f"^{generic}$"):
        runtime_surface.require_publisher_repair_paths({test, helper})
    if fault in ("other-branch", "other-number"):
        with pytest.raises(QualificationError, match=f"^{generic}$"):
            verify()
        with pytest.raises(QualificationError, match="^publisher_2508_reader_identity$"):
            dispatched()
    elif fault in ("wrong-base-bytes", "extra-byte", "wrong-mode", "no-helper"):
        for check in (verify, dispatched):
            with pytest.raises(QualificationError, match="^publisher_2508_exact_reader_fixture$"):
                check()
    else:
        verify()
        if fault is None:
            dispatched()
        elif fault == "wrong-grant":
            with pytest.raises(QualificationError, match="^publisher_2508_reader_identity$"):
                dispatched()
        else:
            with pytest.raises(QualificationError, match="^publisher_2508_complete_reader_delta$"):
                dispatched()


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize(
    "fault,reason",
    [
        (None, None),
        ("foreign", "publisher_repair_complete_maintenance_delta"),
        ("wrong-pr", "publisher_repair_complete_maintenance_delta"),
        ("missing-test", "publisher_2508_recovery_inventory"),
        ("missing-history", "publisher_2508_recovery_inventory"),
        ("missing-doc", "publisher_2508_recovery_inventory"),
        ("missing-helper", "publisher_2508_recovery_inventory"),
        ("vip-test-drift", "publisher_2508_recovery_blobs"),
        ("missing-baseline", "publisher_2508_recovery_inventory"),
        ("changed-baseline", "publisher_2508_recovery_baseline"),
        ("ci-tamper", "publisher_2508_recovery_inventory"),
        ("helper", "publisher_2508_recovery_blobs"),
        ("rego", "publisher_2508_recovery_blobs"),
        ("old-rego", "publisher_2508_recovery_blobs"),
        ("dockerfile", "publisher_2508_recovery_blobs"),
        ("doc-bytes", "publisher_2508_recovery_blobs"),
        ("existing-doc", "publisher_2508_recovery_blobs"),
        ("doc-mode", "publisher_2508_recovery_regular"),
        ("quick-mode", "publisher_2508_recovery_regular"),
        ("wrapper", "publisher_2508_recovery_blobs"),
        ("unrelated", "publisher_repair_complete_maintenance_delta"),
        ("history-drift", "publisher_2508_recovery_blobs"),
        ("block-only", "publisher_2508_recovery_inventory"),
        ("cd-only", "publisher_2508_recovery_inventory"),
        ("extra", "publisher_2508_recovery_inventory"),
        ("drift", "publisher_2508_recovery_blobs"),
        ("test-drift", "publisher_2508_recovery_blobs"),
        ("before", "publisher_2508_recovery_CD"),
        ("inside", "publisher_2508_recovery_CD"),
        ("after", "publisher_2508_recovery_CD"),
        ("mode", "publisher_2508_recovery_regular"),
    ],
)
def test_publisher_2508_compiler_recovery_amendment(
    monkeypatch: pytest.MonkeyPatch, historical: bool, fault: str | None, reason: str | None
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    rows, blob, node = _publisher_git_fixture_objects(None)
    compiler = "scripts/ci/caddy_compiler/promote.py"
    test = "tests/test_caddy_compiler_promotion.py"
    history = "tests/test_deploy_contract_scripts.py"
    fixture = "tests/test_alertmanager_compress_publication.py"
    cd = ".github/workflows/cd.yml"
    ci = ".github/workflows/ci.yml"
    helper = "scripts/ci/prometheus_source_image.py"
    rego = "trivy/ignore-policy.rego"
    quick = "scripts/QUICK_FIX_PRODUCTION.sh"
    doc = "docs/security/CVE-2026-91094-dpkg.md"
    additions = {doc, "docs/security/CVE-2026-150246-shadow.md"}
    approved = {
        ".github/workflows/frontend-ci.yml",
        "AGENTS.md",
        "Dockerfile",
        "scripts/AGENTS.md",
        "scripts/ci/check_trivy_ignore_policy_native.py",
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "tests/fixtures/check_trivy_bookworm_backport.py",
        "tests/test_caddy_deploy_provenance.py",
        "tests/test_cd_workflow_production_deploy_gate.py",
        "tests/test_docker_workflow_build_path_contract.py",
        "tests/test_prometheus_source_image.py",
        "tests/test_trivy_ignore_policy_expiry.py",
        "tests/test_vip_coverage_97_final.py",
        compiler,
        test,
        history,
        helper,
        rego,
        quick,
        *additions,
    }
    assert set(runtime_surface._COMPILER_REPAIR_BLOBS) == approved
    assert {
        name
        for name, (old_id, _) in runtime_surface._COMPILER_REPAIR_BLOBS.items()
        if old_id is None
    } == additions
    source, target = {}, {}
    for path in (
        *sorted(approved),
        fixture,
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "tests/test_docker_runtime_dependency_surface.py",
    ):
        mode = "100755" if path.endswith(".sh") else "100644"
        if path not in additions:
            source[path] = (mode, b"before " + path.encode())
        target[path] = (mode, b"after " + path.encode())
    pins = {
        p: (None if p in additions else blob(source[p][1]), blob(target[p][1])) for p in approved
    }
    for index, files in enumerate((source, target)):
        policy = {
            "generated_at": f"2026-12-16T00:00:0{index}Z",
            "results": {},
            "version": "1.5.0",
        }
        if fault == "changed-baseline" and index:
            policy["version"] = "other"
        files[".secrets.baseline"] = ("100644", json.dumps(policy).encode())
    monkeypatch.setattr(runtime_surface, "_COMPILER_REPAIR_BLOBS", pins)
    monkeypatch.setattr(
        runtime_surface,
        "_AM_READER_TEST_EDIT",
        (("100644", blob(source[fixture][1])), ("100644", blob(target[fixture][1]))),
    )
    marker = b"  ALERTMANAGER_CONTROLLER_SOURCE: '"
    # The real CD script also contains the pin prefix inside its sed pattern.
    prior = marker + b"a" * 40 + b"'\n" + b"sed /^" + marker + b"([0-9a-f]{40})'/\n"
    start, end = b"\n  caddy-compiler-recovery:\n", b"\n  build:\n"
    old, new = b"reviewed original", b"reviewed repair"
    monkeypatch.setattr(
        runtime_surface,
        "_COMPILER_RECOVERY_BLOCK",
        (hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()),
    )
    source[ci] = target[ci] = ("100644", prior)
    staging_before, staging_after = b"ordinary", b"verified backend only"
    monkeypatch.setattr(
        runtime_surface,
        "_BACKEND_SCAN_SUFFIX",
        (hashlib.sha256(staging_before).hexdigest(), hashlib.sha256(staging_after).hexdigest()),
    )
    source[cd] = ("100644", prior + start + old + end + staging_before)
    body = prior + start + new + end + staging_after
    if fault == "before":
        body = b"drift\n" + body
    elif fault == "after":
        body += b"drift"
    elif fault == "inside":
        body = body.replace(new, b"additional writer")
    elif fault == "drift":
        target[compiler] = ("100644", b"unknown controller")
    elif fault == "test-drift":
        target[test] = ("100644", b"weaker test")
    elif fault == "mode":
        source[test] = ("100755", source[test][1])
        target[test] = ("100755", target[test][1])
    elif fault == "vip-test-drift":
        target["tests/test_vip_coverage_97_final.py"] = ("100644", b"other test edit")
    elif fault == "missing-test":
        target[test] = source[test]
    elif fault == "missing-history":
        target[history] = source[history]
    elif fault == "history-drift":
        target[history] = ("100644", b"unreviewed history fixture")
    elif fault == "extra":
        target["docs/roadmap/BACKLOG_LEDGER.md"] = ("100644", b"extra file")
    elif fault == "unrelated":
        target["app/main.py"] = ("100644", b"outside the maintenance set")
    elif fault == "missing-doc":
        del target[doc]
    elif fault == "missing-helper":
        target[helper] = source[helper]
    elif fault == "missing-baseline":
        target[".secrets.baseline"] = source[".secrets.baseline"]
    elif fault == "existing-doc":
        source[doc] = ("100644", b"already existed")
    elif fault == "doc-mode":
        target[doc] = ("100755", target[doc][1])
    elif fault == "quick-mode":
        source[quick] = ("100644", source[quick][1])
        target[quick] = ("100644", target[quick][1])
    elif fault == "old-rego":
        source[rego] = ("100644", b"another base")
    elif fault in ("helper", "rego", "dockerfile", "doc-bytes", "wrapper"):
        path = {
            "helper": helper,
            "rego": rego,
            "dockerfile": "Dockerfile",
            "doc-bytes": doc,
            "wrapper": quick,
        }[fault]
        target[path] = (target[path][0], target[path][1] + b"drift")
    if fault in ("block-only", "cd-only"):
        target = source.copy()
        if fault == "cd-only":
            body = source[cd][1].replace(old, b"unreviewed recovery")
    target[cd] = ("100644", body)
    base = node(None, source, "base")
    controller = node(base, target, "controller")
    if historical:
        for name in (ci, cd):
            target[name] = ("100644", target[name][1].replace(b"a" * 40, controller.encode()))
    if fault == "ci-tamper":
        target[ci] = ("100644", target[ci][1] + b"extra CI instruction")
        if not historical:
            controller = node(base, target, "changed controller")
    endpoint = node(controller, target, "callers") if historical else controller
    branch = "other" if fault == "foreign" else "codex/caddy-retained-ordinary-consumer"
    pr = {"head": {"ref": branch}, "number": 2509 if fault == "wrong-pr" else 2508}

    def verify() -> None:
        result = runtime_surface._publisher_maintenance_delta(
            rows.__getitem__, base, endpoint, pr, controller=controller if historical else None
        )
        expected = {
            *approved,
            fixture,
            cd,
            ".secrets.baseline",
            "scripts/ci/check_docker_runtime_dependency_surface.py",
            "tests/test_docker_runtime_dependency_surface.py",
        }
        if historical:
            expected.add(ci)
        assert set(result) == expected
        assert len(result) == (29 if historical else 28)

    if reason is None:
        verify()
        if historical:
            with pytest.raises(QualificationError, match="^publisher_2508_recovery_caller$"):
                runtime_surface._publisher_maintenance_delta(
                    rows.__getitem__, base, endpoint, pr, controller="e" * 40
                )
    else:
        error = ValueError if reason == "publisher_2508_recovery_regular" else QualificationError
        with pytest.raises(error, match=f"^{reason}$"):
            verify()


@pytest.mark.parametrize(
    "number,branch",
    [(2507, "other"), (2508, "other"), (2507, "codex/caddy-retained-ordinary-consumer")],
)
def test_publisher_2508_recovery_does_not_reclassify_other_cd_callers(
    number: int, branch: str
) -> None:
    rows, _, node = _publisher_git_fixture_objects(None)
    cd = ".github/workflows/cd.yml"
    base = node(None, {cd: ("100644", b"historical caller")}, "base")
    head = node(base, {cd: ("100644", b"maintenance caller")}, "controller")
    pr = {"number": number, "head": {"ref": branch}}
    assert set(runtime_surface._publisher_maintenance_delta(rows.__getitem__, base, head, pr)) == {
        cd
    }


class _BackendPolicyFixture:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str) -> None:
        repository = "Katsiarynakavaleuskaya/PulsePlate"
        package = "ghcr.io/katsiarynakavaleuskaya/pulseplate"
        revision = "1" * 40
        ref = "refs/heads/main"
        digest = "sha256:" + "b" * 64
        self.image_id = "sha256:" + "a" * 64
        self.staging = job == "staging"
        workflow = "cd.yml" if self.staging else "build.yml"
        self.image = {
            "build": "pulseplate:test",
            "publish": f"{package}:sha-{revision}",
            "staging": f"{package}@{digest}",
        }[job]
        labels = None if job == "build" else {"org.opencontainers.image.revision": revision}
        self.inspect: dict[str, Any] = {
            "Id": self.image_id,
            "Os": "linux",
            "Architecture": "amd64",
            "Config": {"Labels": labels},
            "RepoDigests": [f"{package}@{digest}"] if self.staging else [],
        }
        self.report = {
            **_native_image_report(),
            "ArtifactName": self.image,
            "Metadata": {"ImageID": self.image_id},
        }
        self.calls: list[list[str]] = []
        self.packages = (
            "dpkg\t1.21.23\tamd64\tinstall ok installed\n"
            "base-files\t12\tamd64\tinstall ok installed\n"
            "libc-bin\t2.36-9+deb12u15\tamd64\tinstall ok installed\n"
            "libc6\t2.36-9+deb12u15\tamd64\tinstall ok installed\n"
        )
        self.locales = "C\nC.utf8\nPOSIX\n"
        self.probe_error: RuntimeError | None = None
        self.inert = (
            Path(__file__).resolve().parents[1] / "trivy" / "ignore-policy.rego"
        ).read_bytes()
        self.tracked = tmp_path / "trivy" / "ignore-policy.rego"
        self.policy = tmp_path / ".trivy-ignore-policy.rego"
        self.tracked.parent.mkdir()
        self.tracked.write_bytes(self.inert)
        self.policy.write_bytes(self.inert)
        self.origin = tmp_path / "backend-native-images-123-1" / "origin.json"
        if job == "build":
            self.origin.parent.mkdir()
            self.origin.write_text(
                json.dumps(
                    {
                        "repository_id": 1043311030,
                        "repository": repository,
                        "source_head": revision,
                        "source_ref": ref,
                        "job": "build",
                        "run_id": 123,
                        "run_attempt": 1,
                        "images": {
                            "production": {
                                "image_config_id": self.image_id,
                                "platform": "linux/amd64",
                            },
                            "staging": {
                                "image_config_id": "sha256:" + "c" * 64,
                                "platform": "linux/amd64",
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
        monkeypatch.chdir(tmp_path)
        for key, value in {
            "GITHUB_ACTIONS": "true",
            "GITHUB_REPOSITORY": repository,
            "GITHUB_REPOSITORY_ID": "1043311030",
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_JOB": "build" if self.staging else job,
            "GITHUB_SHA": revision,
            "GITHUB_REF": ref,
            "GITHUB_WORKFLOW_REF": f"{repository}/.github/workflows/{workflow}@{ref}",
            "GITHUB_RUN_ID": "123",
            "GITHUB_RUN_ATTEMPT": "1",
            "RUNNER_TEMP": str(tmp_path),
        }.items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("BACKEND_REF", raising=False)
        monkeypatch.delenv("BACKEND_DIGEST", raising=False)
        if self.staging:
            monkeypatch.setenv("BACKEND_REF", self.image)
            monkeypatch.setenv("BACKEND_DIGEST", digest)
        monkeypatch.setattr(runtime_surface, "_run_docker", self.docker)

    def docker(
        self, args: list[str], *, preserve_newlines: bool = False
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if args == ["image", "inspect", self.image]:
            stdout = json.dumps([self.inspect])
        elif args == ["image", "inspect", "--format", "{{.Id}}", self.image]:
            stdout = self.inspect["Id"] + "\n"
        else:
            assert args[0] == "run", args
            assert self.image not in args, args
            assert args[-3] == self.image_id, args
            assert {
                "--entrypoint=/bin/sh",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pull=never",
            }.issubset(args[1:-3]), args
            if self.probe_error is not None:
                raise self.probe_error
            assert "${Architecture}" in args[-1] and "${Status}" in args[-1]
            assert "exec /usr/bin/locale -a" in args[-1]
            stdout = self.packages + "--locales--\n" + self.locales
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    def prepare(self) -> None:
        runtime_surface._prepare_backend_policy(self.image, staging=self.staging)

    def assert_activated(self, *, glibc: bool = True) -> None:
        inactive = b'backend_scope := "disabled"  # backend-image: disabled'
        scope = "dpkg-glibc" if glibc else "dpkg"
        active = f'backend_scope := "{scope}"  # backend-image: {self.image_id}'.encode()
        assert self.inert.count(inactive) == 1
        assert self.policy.read_bytes() == self.inert.replace(inactive, active)
        assert self.tracked.read_bytes() == self.inert
        assert sum(call[0] == "run" for call in self.calls) == 1


@pytest.mark.parametrize("job", ("build", "publish", "staging"))
def test_backend_policy_binds_verified_job_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, job)
    if case.staging:
        assert runtime_surface.main(["--prepare-staging-policy", case.image]) == 0
    else:
        monkeypatch.setattr(runtime_surface, "inspect_image_packages", lambda image: ("fastapi",))
        assert runtime_surface.main(["--image", case.image, "--output-json", "surface.json"]) == 0
    case.assert_activated()
    if case.staging:
        return
    report = tmp_path / "trivy-image.json"
    report.write_text(json.dumps(case.report), encoding="utf-8")
    assert runtime_surface.main(["--image", case.image, "--trivy-report", str(report)]) == 0
    assert case.policy.read_bytes() == case.inert
    assert case.tracked.read_bytes() == case.inert


@pytest.mark.parametrize(
    ("job", "fault", "diagnostic"),
    (
        ("build", "missing-run", "Backend native export"),
        ("build", "foreign-repository", "Backend workflow"),
        ("build", "foreign-workflow", "Backend workflow"),
        ("build", "foreign-image", "Backend image reference"),
        ("build", "missing-export", "Backend native export"),
        ("build", "foreign-export", "Backend native export"),
        ("build", "export-symlink", "Backend native export"),
        ("build", "arm64", "Backend image identity"),
        ("publish", "wrong-revision", "Backend image identity"),
        ("staging", "missing-digest", "Backend image reference"),
        ("staging", "wrong-digest", "Backend image reference"),
        ("staging", "wrong-local-digest", "Backend image identity"),
    ),
    ids=lambda value: value,
)
def test_backend_policy_keeps_invalid_image_inert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str, fault: str, diagnostic: str
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, job)
    image = case.image
    if fault == "missing-run":
        monkeypatch.delenv("GITHUB_RUN_ID")
    elif fault == "foreign-repository":
        monkeypatch.setenv("GITHUB_REPOSITORY_ID", "42")
    elif fault == "foreign-workflow":
        monkeypatch.setenv(
            "GITHUB_WORKFLOW_REF",
            "Katsiarynakavaleuskaya/PulsePlate/.github/workflows/other.yml@refs/heads/main",
        )
    elif fault == "foreign-image":
        image = "pulseplate:staging-native"
    elif fault == "missing-export":
        case.origin.unlink()
    elif fault == "foreign-export":
        origin = json.loads(case.origin.read_bytes())
        origin["images"]["production"]["image_config_id"] = "sha256:" + "d" * 64
        case.origin.write_text(json.dumps(origin), encoding="utf-8")
    elif fault == "export-symlink":
        other = case.origin.with_name("other.json")
        case.origin.rename(other)
        case.origin.symlink_to(other)
    elif fault == "arm64":
        case.inspect["Architecture"] = "arm64"
    elif fault == "wrong-revision":
        case.inspect["Config"]["Labels"]["org.opencontainers.image.revision"] = "2" * 40
    elif fault == "missing-digest":
        monkeypatch.delenv("BACKEND_DIGEST")
    elif fault == "wrong-digest":
        monkeypatch.setenv("BACKEND_DIGEST", "sha256:" + "d" * 64)
    elif fault == "wrong-local-digest":
        case.inspect["RepoDigests"] = [
            "ghcr.io/katsiarynakavaleuskaya/pulseplate@sha256:" + "d" * 64
        ]

    with pytest.raises(ValueError, match=diagnostic):
        runtime_surface._prepare_backend_policy(image, staging=case.staging)
    assert case.policy.read_bytes() == case.inert
    assert case.tracked.read_bytes() == case.inert
    assert all(call[0] != "run" for call in case.calls)


@pytest.mark.parametrize("source_signal", ("dpkg-dev", "libdpkg-perl", "path"))
def test_backend_policy_rejects_source_extraction_before_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source_signal: str
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, "build")
    if source_signal == "path":
        case.probe_error = RuntimeError("simulated source path found")
        expected_error: type[Exception] = RuntimeError
        diagnostic = "simulated source path found"
    else:
        case.packages += f"{source_signal}\t1.21.23\tamd64\tinstall ok installed\n"
        expected_error = ValueError
        diagnostic = "Backend source packages"

    with pytest.raises(expected_error, match=diagnostic):
        case.prepare()
    (probe,) = (call for call in case.calls if call[0] == "run")
    assert "/usr/bin/dpkg-source" in probe[-1]
    assert "/usr/share/perl5/Dpkg/Source" in probe[-1]
    assert case.policy.read_bytes() == case.inert
    assert case.tracked.read_bytes() == case.inert


@pytest.mark.parametrize("package", ["libc6", "libc-bin"])
@pytest.mark.parametrize("fault", ["absent", "patched", "architecture", "status", "locale"])
def test_glibc_scope_requires_both_installed_rows_and_exact_locales(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, package: str, fault: str
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, "publish")
    exact = f"{package}\t2.36-9+deb12u15\tamd64\tinstall ok installed\n"
    replacement = {
        "absent": "",
        "patched": exact.replace("deb12u15", "deb12u16"),
        "architecture": exact.replace("amd64", "arm64"),
        "status": exact.replace("install ok installed", "deinstall ok config-files"),
        "locale": exact,
    }[fault]
    assert case.packages.count(exact) == 1
    case.packages = case.packages.replace(exact, replacement)
    if fault == "locale":
        case.locales += "en_US.utf8\n"
    case.prepare()
    case.assert_activated(glibc=False)
    runtime_surface._finish_backend_policy(case.image, case.report)
    assert case.policy.read_bytes() == case.inert


@pytest.mark.parametrize(
    "fault", ["duplicate", "truncated", "version", "status", "empty", "duplicate-locale", "bad"]
)
def test_glibc_malformed_evidence_leaves_backend_policy_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, "build")
    if fault == "duplicate":
        case.packages += case.packages
    elif fault == "truncated":
        case.packages += "libc6\t2.36\n"
    elif fault == "version":
        case.packages = case.packages.replace("2.36-9+deb12u15", "")
    elif fault == "status":
        case.packages = case.packages.replace("install ok installed", "invalid")
    elif fault == "empty":
        case.locales = ""
    elif fault == "duplicate-locale":
        case.locales += "POSIX\n"
    else:
        case.locales += "unexpected detail\n"
    with pytest.raises(ValueError, match="inventory malformed"):
        case.prepare()
    assert case.policy.read_bytes() == case.inert
    assert not runtime_surface._backend_scan_record().exists()


def test_backend_policy_rejects_active_policy_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, "build")
    case.policy.unlink()
    case.policy.symlink_to(case.tracked)

    with pytest.raises(ValueError, match="Trivy policy must be a real single-link file"):
        case.prepare()
    assert case.policy.is_symlink()
    assert case.tracked.read_bytes() == case.inert


@pytest.mark.parametrize("fault", ("retagged", "report-id", "report-image"))
def test_backend_policy_rejects_scan_subject_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    case = _BackendPolicyFixture(tmp_path, monkeypatch, "publish")
    case.prepare()
    case.assert_activated()
    foreign_image_id = "sha256:" + "d" * 64
    case.calls.clear()
    if fault == "retagged":
        case.inspect["Id"] = foreign_image_id
    elif fault == "report-id":
        case.report["Metadata"] = {"ImageID": foreign_image_id}
    else:
        case.report["ArtifactName"] = "another:image"

    with pytest.raises(ValueError, match="Backend scan binding"):
        runtime_surface._finish_backend_policy(case.image, case.report)
    assert case.calls == ([["image", "inspect", case.image]] if fault == "retagged" else [])
    assert case.tracked.read_bytes() == case.inert


@pytest.mark.parametrize("job", ["build", "publish", "staging"])
def test_retired_backend_policy_preserves_strict_image_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    from scripts.ci import check_trivy_ignore_policy_native as policy

    case = _BackendPolicyFixture(tmp_path, monkeypatch, job)
    monkeypatch.setattr(policy, "SOURCE_POLICY", case.tracked)
    strict = b"package trivy\n\nimport rego.v1\n\ndefault ignore := false\n"
    case.tracked.write_bytes(strict)
    case.policy.write_bytes(strict)
    case.prepare()
    assert case.policy.read_bytes() == strict
    assert sum(call[0] == "run" for call in case.calls) == 1
    if not case.staging:
        with pytest.raises(ValueError, match="Backend scan binding"):
            runtime_surface._finish_backend_policy(case.image, {**case.report, "Metadata": {}})
        case.tracked.unlink()
        runtime_surface._finish_backend_policy(case.image, case.report)
        assert case.policy.read_bytes() == strict
        assert not runtime_surface._backend_scan_record().exists()


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("extra", "publisher_repair_complete_maintenance_delta"),
        ("caller", "publisher_repair_exact_caller_pin_bytes"),
        ("designation", "publisher_stabilization_designation_bytes"),
        ("retained-source", "declared_data_value"),
        ("retained-coordinate", "publisher_ops_caller_coordinates"),
        ("missing-path", "publisher_ops_complete_reader_delta"),
        ("foreign-pr", "publisher_ops_reader_identity"),
        ("foreign-branch", "publisher_ops_reader_identity"),
        ("wrong-parent", "publisher_ops_designated_chain"),
    ],
)
def test_staging_reader_requires_complete_designated_repair(
    monkeypatch: pytest.MonkeyPatch, historical: bool, fault: str | None, diagnostic: str | None
) -> None:
    from scripts.ci.prometheus_source_image import QualificationError

    api, pr, grant, paths = _publisher_2507_fixture(
        monkeypatch, historical=historical, fault=fault, ops=True
    )
    if fault == "missing-path":
        paths.remove(".github/workflows/staging-manual.yml")
    elif fault == "foreign-pr":
        grant["pr"] = "2702"
    elif fault == "foreign-branch":
        pr["head"]["ref"] = "codex/unrelated"

    def verify() -> None:
        runtime_surface.require_dispatched_publisher_repair_paths(
            api.__getitem__, pr["number"], grant, paths, historical=historical
        )

    if fault is None:
        verify()
    else:
        assert diagnostic is not None
        with pytest.raises(QualificationError, match=f"^{diagnostic}$"):
            verify()


def _seed_otel_native_runs(api: dict[str, Any], fault: str | None) -> None:
    source = runtime_surface._OTEL_REPAIR_AM_SOURCE
    branch = runtime_surface._OTEL_REPAIR_BRANCH
    actor = {"type": "User", "login": "Katsiarynakavaleuskaya", "id": 169792616}
    repo = {"id": 1043311030, "full_name": runtime_surface.CADDY_REPOSITORY}
    workflow = ".github/workflows/cd.yml"
    api["/actions/workflows/cd.yml"] = {"id": 70, "path": workflow}
    labels = (
        ("q", "alertmanager-module-qualification"),
        ("s", "alertmanager-input-inspection"),
        ("c", "alertmanager-candidate"),
    )
    for run_id, (label, name) in enumerate(labels, 1):
        artifact_id = run_id + 10
        digest = hashlib.sha256(label.encode()).hexdigest()
        api[f"/actions/artifacts/{artifact_id}"] = {
            "id": artifact_id,
            "name": f"{name}-{run_id}-1",
            "expired": False,
            "expires_at": "9999-01-01T00:00:00Z",
            "digest": "sha256:" + ("0" * 64 if fault == f"zip-{label}" else digest),
            "workflow_run": {
                "id": run_id,
                "head_sha": source,
                "head_branch": branch,
                "repository_id": 1043311030,
                "head_repository_id": 1043311030,
            },
        }
        path = f"/actions/runs/{run_id}/attempts/1"
        api[path] = {
            "id": run_id,
            "workflow_id": 70,
            "path": workflow,
            "event": "workflow_dispatch",
            "run_attempt": 1,
            "repository": repo,
            "head_repository": repo,
            "head_sha": source,
            "head_branch": branch,
            "status": "completed",
            "conclusion": "success",
            "actor": dict(actor),
            "triggering_actor": dict(actor),
        }
        job = {
            "id": run_id + 20,
            "name": name + "-build" if label == "c" else name,
            "run_id": run_id,
            "run_attempt": 1,
            "head_sha": source,
            "head_branch": branch,
            "status": "completed",
            "conclusion": "success",
        }
        api[path + "/jobs?per_page=100&page=1"] = {"total_count": 1, "jobs": [job]}
    first = api["/actions/runs/1/attempts/1"]
    support = api["/actions/runs/2/attempts/1/jobs?per_page=100&page=1"]["jobs"][0]
    if fault == "actor":
        first["actor"]["login"] = "unrelated"
    elif fault == "trigger":
        first["triggering_actor"]["id"] = 169792616.0
    elif fault == "job":
        support["id"] = 33
    elif fault == "job-branch":
        support["head_branch"] = "main"
    elif fault == "source":
        api["/actions/artifacts/12"]["workflow_run"]["head_sha"] = "f" * 40
    elif fault == "expired":
        api["/actions/artifacts/13"]["expires_at"] = "2001-01-01T00:00:00Z"
    elif fault == "branch":
        first["head_branch"] = "main"
    elif fault == "attempt":
        first["run_attempt"] = 2
    elif fault == "candidate-failure":
        api["/actions/runs/3/attempts/1"]["conclusion"] = "failure"


@pytest.mark.parametrize("caller", ["ci-lint", "shared-pr"])
@pytest.mark.parametrize("fault", [None, "job-branch"])
def test_staging_reader_requires_native_predecessor_before_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caller: str, fault: str | None
) -> None:
    import shutil
    import time
    from scripts.ci import fetch_docker_source_artifacts as fetcher
    from scripts.ci.prometheus_source_image import QualificationError

    root = tmp_path / "history"
    rows, pr, grant, _ = _publisher_2507_fixture(
        monkeypatch, historical=True, ops=True, repository=root
    )
    _seed_otel_native_runs(rows, fault)
    pr["merged_at"] = "2026-12-21T13:00:00Z"
    squash = pr["merge_commit_sha"]
    rows[f"/commits/{squash}/pulls?per_page=2"] = [{"number": pr["number"]}]
    controller = grant["controller"]
    for path in fetcher._ALERT_CALLERS:
        oid = _fixture_git(root, "rev-parse", f"{controller}:{path}").decode().strip()
        rows[f"/contents/{path}?ref={controller}"] = {
            **rows["/git/blobs/" + oid],
            "path": path,
            "type": "file",
        }
    selected = {
        "source": runtime_surface._OTEL_REPAIR_AM_SOURCE,
        "run": 3,
        "artifact": 13,
        "zip_sha256": hashlib.sha256(b"c").hexdigest(),
        "graph": {"manifest": {"digest": "sha256:" + "2" * 64}},
    }
    monkeypatch.setenv("ALERTMANAGER_CALLER_KIND", caller)
    monkeypatch.setattr(fetcher, "_alertmanager_accepted_producer", lambda: selected)
    # Model the hosted grant inventory only. Keep real dispatch, native producer
    # validation, path validation and the complete historical K/W comparison.
    observed: list[str] = []

    def records(
        read: Callable[[str], Any],
        record: dict[str, Any],
        data: dict[str, str],
        horizon: str,
        *,
        renewal_originals: object,
    ) -> list[dict[str, str]]:
        assert record == pr and renewal_originals is None and horizon
        return [{**data, "created": "2026-12-21T12:00:00Z"}]

    def completed(
        read: Callable[[str], Any], record: dict[str, Any], receipt: dict[str, str]
    ) -> None:
        assert record == pr and receipt["controller"] == controller
        observed.append(receipt["callers"])

    monkeypatch.setattr(runtime_surface, "_publisher_dispatch_inventory", records)
    monkeypatch.setattr(runtime_surface, "publisher_repair_completed_reads", completed)
    prefix = "/repos/" + runtime_surface.CADDY_REPOSITORY

    class Reader:
        deadline = time.monotonic() + 60

        def json(self, path: str) -> Any:
            assert path.startswith(prefix)
            return rows[path.removeprefix(prefix)]

        def raw(self, path: str) -> bytes:
            return json.dumps(self.json(path)).encode()

        def _capture(self, argv: list[str], maximum: int, *, environment: dict[str, str]) -> bytes:
            assert argv[0] == shutil.which("git")
            raw = subprocess.run(
                argv, env=environment, capture_output=True, check=True, timeout=10
            ).stdout
            assert len(raw) <= maximum
            return raw

    def replay() -> str:
        return fetcher._alertmanager_publisher_history(
            Reader(), root, grant["base"], squash, "a" * 40
        )

    if fault:
        with pytest.raises(QualificationError, match="^publisher_2507_original_job_archive$"):
            replay()
        assert not observed
    else:
        assert replay() == controller
        assert observed == [grant["callers"]]
