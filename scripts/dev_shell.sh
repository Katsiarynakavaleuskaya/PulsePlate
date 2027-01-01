#!/usr/bin/env bash
# Usage: source scripts/dev_shell.sh
# Инициализирует .venv (если отсутствует), активирует его и настраивает ключевые переменные окружения.

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  echo "Source scripts/dev_shell.sh inside the supported backend container." >&2
  exit 1
fi
if [[ "$(uname -s):$(uname -m)" != "Linux:x86_64" ]]; then
  echo "Backend shell requires Linux amd64. Use make dc-up and make dc-shell; native macOS SDK is not provided." >&2
  return 1
fi
if [[ -z "${PULSEPLATE_PSYCOPG_C_SDK:-}" || -z "${PULSEPLATE_BOOTSTRAP_WHEELHOUSE:-}" ]]; then
  echo "The backend container must supply its genuine SDK and verified wheelhouse." >&2
  return 1
fi

ROOT_DIR="$(CDPATH= cd -P -- "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)" || return 1
VENV_DIR="$ROOT_DIR/.venv"
PYTHON_BIN="${PYTHON_BIN:-python3}"
INSTALLER_SCRIPT="$ROOT_DIR/scripts/ci/install_locked_python_requirements.py"

dev_shell_check_paths() {
  # bin/python itself is normally a symlink to the base interpreter.
  local path
  for path in "$VENV_DIR" "$VENV_DIR/bin" "$VENV_DIR/pyvenv.cfg" "$VENV_DIR/bin/activate"; do
    if [[ -L "$path" ]]; then
      echo "Refusing redirected backend environment path: $path" >&2
      return 1
    fi
  done
}

dev_shell_check_paths || return 1
set -euo pipefail

dev_shell_has_locked_pgvector() {
  "$VENV_DIR/bin/python" -I - "$INSTALLER_SCRIPT" <<'PY'
import runpy
import sys
from importlib.metadata import version

installer = runpy.run_path(sys.argv[1])
pins = installer["_exact_locked_artifacts"]([installer["DEFAULT_TEST_REQUIREMENTS_FILE"]])
try:
    from pgvector.sqlalchemy import VECTOR
    if not callable(VECTOR) or ("pgvector", version("pgvector")) not in pins:
        raise SystemExit(1)
except ImportError:
    raise SystemExit(1)
PY
}

dev_shell_venv_exists() {
  [[ -f "$VENV_DIR/pyvenv.cfg" && -x "$VENV_DIR/bin/python" && -f "$VENV_DIR/bin/activate" ]]
}

create_venv() {
  if ! dev_shell_venv_exists; then
    echo "🆕 Создаём виртуальное окружение в $VENV_DIR"
    "$PYTHON_BIN" -m venv "$VENV_DIR" || return 1
    dev_shell_check_paths || return 1
  fi

  echo "⬆️  Обновление зависимостей через locked installer"
  PIP_REQUIRE_VIRTUALENV=1 \
    "$VENV_DIR/bin/python" "$INSTALLER_SCRIPT" \
    --python-executable "$VENV_DIR/bin/python" \
    --constraints-file "$ROOT_DIR/constraints.txt" \
    --install-test --install-dev --consume-only \
    --wheelhouse-dir "$PULSEPLATE_BOOTSTRAP_WHEELHOUSE" \
    --psycopg-sdk "$PULSEPLATE_PSYCOPG_C_SDK" \
    --require-virtualenv >/dev/null
}

if ! dev_shell_venv_exists || ! dev_shell_has_locked_pgvector; then
  create_venv || return 1
  if ! dev_shell_has_locked_pgvector; then
    echo "The backend requires importable pgvector at the test lock version with callable pgvector.sqlalchemy.VECTOR." >&2
    echo "If you own $VENV_DIR, recreate only that environment from the verified SDK and wheelhouse." >&2
    return 1
  fi
fi

dev_shell_is_active() {
  [[ "${VIRTUAL_ENV:-}" == "$VENV_DIR" && "$(command -v python)" == "$VENV_DIR/bin/python" ]]
}

dev_shell_activate() {
  local previous_path="$PATH"
  unset VIRTUAL_ENV
  # shellcheck disable=SC1091
  if ! source "$VENV_DIR/bin/activate" || ! dev_shell_is_active; then
    export PATH="$previous_path"
    unset VIRTUAL_ENV
    echo "Backend activation did not select $VENV_DIR. Check for a relocated environment." >&2
    return 1
  fi
}

if ! dev_shell_is_active; then
  dev_shell_activate || return 1
  echo "✅ Активировано виртуальное окружение: $VENV_DIR"
fi

export PYTHONPATH="$ROOT_DIR:$ROOT_DIR/core:$ROOT_DIR/app:$ROOT_DIR/tests"
export VIP_MODULE_ENABLED="${VIP_MODULE_ENABLED:-true}"
export APP_ENV="${APP_ENV:-local}"
export PIP_REQUIRE_VIRTUALENV=1

cat <<INFO
📦 Текущие настройки окружения:
  VIRTUAL_ENV       = $VIRTUAL_ENV
  PYTHONPATH        = $PYTHONPATH
  VIP_MODULE_ENABLED= $VIP_MODULE_ENABLED
  APP_ENV           = $APP_ENV
INFO

alias pptest='pytest -q'
alias ppcov='pytest --cov=. --cov-report=term-missing'
alias ppfix='black . --line-length 100 && isort .'
alias pplint='flake8 .'
alias ppmypy='mypy app core tests'

echo "💡 Окружение готово. Используйте pptest / ppcov / ppmypy и другие алиасы по необходимости."
