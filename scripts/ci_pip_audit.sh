#!/usr/bin/env bash
set -euo pipefail

if ! auditor="$(command -v pip-audit)"; then
  echo "[ci_pip_audit] ERROR: pip-audit is required on PATH" >&2
  exit 1
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/hooks/repo_python.sh
source "${script_dir}/hooks/repo_python.sh"
audit_python="$(resolve_repo_python "$PWD")"
comparison_helper="${script_dir}/ci/audit_fastembed_compat.py"
comparison_dir=""
cleanup_comparison() {
  if [[ -n "${comparison_dir}" ]]; then
    rm -rf -- "${comparison_dir}"
  fi
}
trap cleanup_comparison EXIT

overall_status=0

manifests=("requirements.txt")
report_prefix=""
if [[ "$#" -eq 0 ]]; then
  if [[ -f "requirements-docker-runtime.txt" ]]; then
    manifests+=("requirements-docker-runtime.txt")
  fi
  if [[ -f "requirements-data.txt" ]]; then
    manifests+=("requirements-data.txt")
  fi
  if [[ -f "requirements-evals.txt" ]]; then
    manifests+=("requirements-evals.txt")
  fi
  if [[ -f "requirements-rag-vector.txt" ]]; then
    manifests+=("requirements-rag-vector.txt")
  fi
  if [[ -f "requirements-rag-vector-cpu.txt" ]]; then
    manifests+=("requirements-rag-vector-cpu.txt")
  fi
elif [[ "$#" -eq 8 && "$1" == --pre-push && "$2" == --requirement &&
  "$3" == requirements.txt && "$4" == --no-deps && "$5" == --disable-pip &&
  "$6" == --strict && "$7" == --timeout && "$8" == 60 ]]; then
  # Retain raw hook reports outside the checkout without dirtying the outgoing tree.
  report_dir="$(mktemp -d "${TMPDIR:-/tmp}/pulseplate-prepush-audit.XXXXXXXX")"
  report_prefix="$(cd "${report_dir}" && pwd -P)/"
else
  echo "[ci_pip_audit] ERROR: unexpected audit arguments" >&2
  exit 2
fi

for manifest in "${manifests[@]}"; do
  stem="${manifest%.txt}"
  comparison_dir="$(mktemp -d "${TMPDIR:-/tmp}/pulseplate-pip-audit.XXXXXXXX")"
  comparison_dir="$(cd "${comparison_dir}" && pwd -P)"
  output="${report_prefix}pip-audit-${stem}-${comparison_dir##*/}.json"
  echo "[ci_pip_audit] Running pip-audit for ${manifest} -> ${output}" >&2
  if ! "${audit_python}" "${comparison_helper}" prepare \
    --manifest "${manifest}" --output "${output}" --work-dir "${comparison_dir}"; then
    overall_status=1
    cleanup_comparison
    comparison_dir=""
    continue
  fi
  audit_args=(
    -r "${comparison_dir}/comparand.txt"
    --no-deps
    --disable-pip
    --strict
  )
  validation_args=(--manifest "${manifest}" --output "${output}" --work-dir "${comparison_dir}")
  if [[ -n "${report_prefix}" ]]; then
    audit_args+=(--timeout 60)
    validation_args+=(--pre-push)
  fi
  audit_args+=(-f json -o "${output}")
  scanner_env=(env -i "PATH=${PATH}" "HOME=${comparison_dir}/scanner-home"
    "LANG=C.UTF-8" "PIP_CONFIG_FILE=/dev/null" "PYTHONNOUSERSITE=1")
  if scanner_version="$("${scanner_env[@]}" "${auditor}" --version 2> "${output%.json}.stderr.log")"; then
    if "${scanner_env[@]}" "${auditor}" "${audit_args[@]}" 2> "${output%.json}.stderr.log"; then
      audit_status=0
    else
      audit_status=$?
    fi
  else
    audit_status=$?
    scanner_version="unavailable"
  fi
  cat "${output%.json}.stderr.log" >&2
  decision=""
  if decision="$("${audit_python}" "${comparison_helper}" validate "${validation_args[@]}" \
    --scanner-exit "${audit_status}" --scanner-version "${scanner_version}" \
    --auditor "${auditor}")"; then
    if [[ ! -s "${output}" || ! -s "${output%.json}.evidence.json" ]]; then
      decision=""
    fi
  else
    decision=""
  fi
  if [[ "${audit_status}" -eq 1 && "${decision}" == "pillow-backport:${output}" ]]; then
    echo "[ci_pip_audit] Upstream finding retained (exit 1), verified Pillow backport: ${output}" >&2
  elif [[ "${audit_status}" -ne 0 || "${decision}" != "clean:${output}" ]]; then
    echo "[ci_pip_audit] ERROR: pip-audit failed for ${manifest} (exit ${audit_status})" >&2
    if [[ "${audit_status}" -ne 0 ]]; then
      overall_status="${audit_status}"
    elif [[ "${overall_status}" -eq 0 ]]; then
      overall_status=1
    fi
  fi
  cleanup_comparison
  comparison_dir=""
done

if [[ "${overall_status}" -ne 0 ]]; then
  echo "[ci_pip_audit] ERROR: one or more dependency manifests failed audit" >&2
  exit "${overall_status}"
fi

echo "[ci_pip_audit] Done" >&2
