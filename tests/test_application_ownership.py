from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import scripts.ci.check_application_ownership as guard

REPO_ROOT = Path(__file__).resolve().parents[1]


def _openapi_ownership_sources() -> tuple[str, str, str, str]:
    """Supply canonical metadata ownership and independent OpenAPI source fixtures."""
    return (
        "from settings import get_runtime_env_name\n",
        "from fastapi import FastAPI\n",
        textwrap.dedent("""
            from app.bootstrap.openapi import (
                apply_public_openapi_input_policy,
                install_canonical_openapi_builder,
                validate_openapi_builder_state,
            )
            """),
        "import importlib\n",
    )


@pytest.mark.parametrize(
    ("source_index", "addition", "expected_fragment"),
    [
        (
            0,
            "\nimport os\nvalue = os.getenv('APP_ENV')\n",
            "direct environment parsing is forbidden",
        ),
        (
            1,
            "\nimport legacy_app\n",
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            "\nfrom app import main\n",
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nfrom importlib import import_module as load\nload("".join(["legacy", "_app"]))\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nimport importlib\nload = importlib.import_module\nload("".join(["legacy", "_app"]))\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nfrom importlib import import_module\nimport_module(".main", package="app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nfrom importlib import import_module\nimport_module("..main", package="app.bootstrap")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nmodule = __import__("app", fromlist=["main"]).main\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nimport importlib\nloader = getattr(importlib, "import_module")\nloader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\ndef load():\n    loader = __import__\n    return loader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nfrom builtins import __import__ as loader\nloader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nimport builtins\nloader = getattr(builtins, "__import__")\nloader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nloader = __builtins__["__import__"]\nloader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nimport builtins\nloader = getattr(builtins, "__" + "import__")\nloader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nloader = __builtins__["".join(["__", "import__"])]\nloader("legacy_app")\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            '\nmodule = __import__("app", fromlist=dynamic_fromlist)\n',
            "reverse legacy/main import is forbidden",
        ),
        (
            1,
            "\nfrom .. import main\n",
            "reverse legacy/main import is forbidden",
        ),
        (
            2,
            "\nfrom legacy_app import _install_openapi_builder\n",
            "OpenAPI symbol must not be imported through legacy",
        ),
        (
            2,
            "\nimport legacy_app as legacy\nlegacy._install_openapi_builder(app)\n",
            "OpenAPI symbol must not be accessed through legacy",
        ),
        (
            2,
            "\nimport legacy_app as legacy\ncompat = legacy\ncompat._install_openapi_builder(app)\n",
            "OpenAPI symbol must not be accessed through legacy",
        ),
        (
            2,
            '\nimport legacy_app as legacy\ncompat = legacy\ngetattr(compat, "_install_openapi_builder")(app)\n',
            "OpenAPI symbol must not be accessed through legacy",
        ),
        (
            2,
            '\ndef fetch():\n    if enabled:\n        import importlib as il\n        compat = il.import_module("legacy_app")\n        return compat._install_openapi_builder\n',
            "OpenAPI symbol must not be accessed through legacy",
        ),
        (
            2,
            '\ndef fetch():\n    import importlib as il\n    compat = il.import_module("legacy_app")\n    name = "_install_" + "openapi_builder"\n    return getattr(compat, name)\n',
            "OpenAPI symbol must not be accessed through legacy",
        ),
        (
            3,
            "\ninstaller = getattr(legacy, '_install_openapi_builder')\n",
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            "\ninstaller = legacy._install_openapi_builder\n",
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\nlegacy = _legacy()\ninstaller_name = "_install_" + "openapi_builder"\ninstaller = getattr(legacy, installer_name)\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\ninstaller_name = f"_install_openapi_builder"\ninstaller = getattr(_legacy(), installer_name)\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\ndef fetch():\n    name = "_install_" + "openapi_builder"\n    return getattr(_legacy(), name)\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\nnamespace = vars(_legacy())\ninstaller = namespace["_install_openapi_builder"]\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\nlegacy = _legacy()\ninstaller_name = "_install_openapi_builder"\ninstaller = vars(legacy)[installer_name]\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\nlegacy = _legacy()\ninstaller = vars(legacy).get("_install_openapi_builder")\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            "\nlegacy = _legacy()\ninstaller = vars(legacy).get(dynamic_name)\n",
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            '\nlegacy = _legacy()\ninstaller = legacy.__dict__.__getitem__("_install_openapi_builder")\n',
            "legacy OpenAPI installer lookup is forbidden",
        ),
        (
            3,
            "\nsetattr(app, 'openapi', replacement)\n",
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            '\napp.__dict__["openapi"] = replacement\n',
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            '\nvars(app).update({"openapi": replacement})\n',
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            '\nnamespace = vars(app)\nnamespace["openapi"] = replacement\n',
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            '\nvars(app).pop("openapi")\n',
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            "\nvars(app).clear()\n",
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            '\nobject.__setattr__(app, "openapi", replacement)\n',
            "OpenAPI callable/cache mutation is forbidden",
        ),
        (
            3,
            "\napp.openapi_schema += replacement\n",
            "OpenAPI callable/cache mutation is forbidden",
        ),
    ],
)
def test_metadata_openapi_ownership_guard_rejects_reintroduction(
    source_index: int,
    addition: str,
    expected_fragment: str,
) -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[source_index] += addition

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert any(expected_fragment in error for error in errors)


def test_metadata_openapi_ownership_guard_ignores_facade_comment_and_docstring() -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[3] += textwrap.dedent('''
        """Do not restore the legacy _install_openapi_builder lookup."""
        # _install_openapi_builder is intentionally absent.
        ''')

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == []


def test_metadata_openapi_ownership_guard_allows_unrelated_relative_main_symbol() -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[1] += "\nfrom .helpers import main\n"

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == []


def test_metadata_openapi_ownership_guard_rejects_dynamic_import_in_canonical_owner() -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[1] += textwrap.dedent("""
        from importlib import import_module
        import_module(".helpers", package="app.bootstrap")
        """)

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == ["app/bootstrap/openapi.py: reverse legacy/main import is forbidden"]


def test_metadata_openapi_ownership_guard_allows_unrelated_namespace_mutations() -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[3] += '\nvars(app).setdefault("unrelated", value)\n'

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == []


@pytest.mark.parametrize(
    "main_addition",
    [
        textwrap.dedent("""
            import legacy_app as legacy
            compat = legacy
            compat = object()
            value = compat._install_openapi_builder
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            compat = object()
            value = getattr(compat, "_install_openapi_builder")
            compat = legacy
            """),
    ],
    ids=["safe-reassignment", "lookup-before-legacy-assignment"],
)
def test_metadata_openapi_ownership_guard_allows_ordered_alias_controls(
    main_addition: str,
) -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[2] += main_addition

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == []


def test_metadata_openapi_ownership_guard_rejects_lookup_before_safe_reassignment() -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[2] += textwrap.dedent("""
        import legacy_app as legacy
        compat = legacy
        value = getattr(compat, "_install_openapi_builder")
        compat = object()
        """)

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == ["app/main.py: OpenAPI symbol must not be accessed through legacy"]


def test_metadata_openapi_ownership_guard_fails_closed_on_syntax_error() -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[1] = "def broken(:\n"

    errors = guard.validate_application_metadata_openapi_ownership(*sources)

    assert errors == ["app/bootstrap/openapi.py:1: syntax error: invalid syntax"]


_API_KEY_DECLARATIONS = {
    "api_key_header": "api_key_header = object()\n",
    **{
        name: f"def {name}(): pass\n"
        for name in (
            "get_api_key",
            "_get_api_key_dynamic",
            "validate_app_api_key",
            "require_app_api_key",
        )
    },
}


def _api_key_sources() -> dict[str, str]:
    """Start each synthetic mutation from an independent, complete owner."""
    sources = {"app/routers/api_key.py": "".join(_API_KEY_DECLARATIONS.values())}
    assert guard.validate_api_key_dependency_ownership(sources) == []
    return sources


def _validate_synthetic_api_key_ownership(app_sources: dict[str, str]) -> list[str]:
    """Keep the actual owner check enabled when testing synthetic consumers."""
    return guard.validate_api_key_dependency_ownership(_api_key_sources() | app_sources)


def test_api_key_ownership_guard_requires_canonical_owner_source() -> None:
    sources = _api_key_sources()
    sources["app/routers/other.py"] = sources.pop("app/routers/api_key.py")

    assert guard.validate_api_key_dependency_ownership(sources) == [
        "app/routers/api_key.py: canonical API-key owner source is missing"
    ]


@pytest.mark.parametrize("symbol", tuple(_API_KEY_DECLARATIONS))
def test_api_key_ownership_guard_requires_every_canonical_owner_symbol(symbol: str) -> None:
    sources = _api_key_sources()
    path = "app/routers/api_key.py"
    sources[path] = sources[path].replace(_API_KEY_DECLARATIONS[symbol], "")

    assert guard.validate_api_key_dependency_ownership(sources) == [
        f"{path}: canonical API-key owner symbol is missing: {symbol}"
    ]


@pytest.mark.parametrize(
    ("symbol", "replacement"),
    [
        ("api_key_header", "api_key_header: object"),
        ("api_key_header", "def api_key_header(): pass"),
        ("api_key_header", "holder.api_key_header = object()"),
        ("api_key_header", "if enabled:\n    api_key_header = object()"),
        ("get_api_key", "async def get_api_key(): pass"),
        ("_get_api_key_dynamic", "def local():\n    def _get_api_key_dynamic(): pass"),
        ("validate_app_api_key", "from other import validate_app_api_key"),
        ("require_app_api_key", "require_app_api_key = replacement"),
        ("require_app_api_key", "class require_app_api_key: pass"),
    ],
    ids=[
        "bare-annotation",
        "header-function",
        "attribute",
        "conditional",
        "async",
        "nested",
        "import",
        "assignment",
        "class",
    ],
)
def test_api_key_ownership_guard_rejects_wrong_declaration(symbol: str, replacement: str) -> None:
    sources = _api_key_sources()
    path = "app/routers/api_key.py"
    sources[path] = sources[path].replace(_API_KEY_DECLARATIONS[symbol], replacement + "\n")

    assert guard.validate_api_key_dependency_ownership(sources) == [
        f"{path}: canonical API-key owner symbol is missing: {symbol}"
    ]


def test_api_key_ownership_guard_reports_empty_owner_in_sorted_order() -> None:
    assert _validate_synthetic_api_key_ownership({"app/routers/api_key.py": ""}) == [
        f"app/routers/api_key.py: canonical API-key owner symbol is missing: {symbol}"
        for symbol in sorted(_API_KEY_DECLARATIONS)
    ]


def test_api_key_ownership_guard_preserves_owner_syntax_error() -> None:
    sources = {"app/routers/api_key.py": "def broken(:\n"}
    assert _validate_synthetic_api_key_ownership(sources) == [
        "app/routers/api_key.py:1: syntax error: invalid syntax"
    ]


def test_api_key_ownership_guard_accepts_valued_annotation_and_app_override() -> None:
    sources = _api_key_sources()
    path = "app/routers/api_key.py"
    sources[path] = sources[path].replace("api_key_header =", "api_key_header: object =")
    sources[path] += (
        "import sys\n"
        'app_package = sys.modules.get("app")\n'
        'guard = getattr(app_package, "get_api_key", get_api_key)\n'
    )

    assert guard.validate_api_key_dependency_ownership(sources) == []


@pytest.mark.parametrize(
    "source",
    [
        "[api_key_header for api_key_header in headers]",
        "{get_api_key for get_api_key in guards}",
        "{key: validate_app_api_key for key, validate_app_api_key in pairs}",
        "(require_app_api_key for require_app_api_key in guards)",
    ],
    ids=["list", "set", "dict-unpacking", "generator"],
)
def test_api_key_ownership_guard_allows_comprehension_targets(source: str) -> None:
    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == []


@pytest.mark.parametrize("symbol", tuple(_API_KEY_DECLARATIONS))
def test_api_key_ownership_guard_rejects_reverse_import(symbol: str) -> None:

    errors = _validate_synthetic_api_key_ownership(
        {"app/routers/example.py": f"from legacy_app import {symbol}\n"},
    )

    assert errors == [
        "app/routers/example.py: canonical code must import API-key dependency "
        f"from app/routers/api_key.py, not legacy_app: {symbol}"
    ]


@pytest.mark.parametrize("symbol", tuple(_API_KEY_DECLARATIONS))
@pytest.mark.parametrize("filename", ["app/main.py", "app/routers/api_key.py"])
def test_api_key_ownership_guard_rejects_dynamic_legacy_lookup(symbol: str, filename: str) -> None:
    sources = _api_key_sources()
    sources[filename] = sources.get(filename, "") + (
        f'import legacy_app as legacy\ndependency = getattr(legacy, "{symbol}", None)\n'
    )

    assert guard.validate_api_key_dependency_ownership(sources) == [
        f"{filename}: dynamic legacy API-key dependency lookup is forbidden: {symbol}"
    ]


@pytest.mark.parametrize("symbol", tuple(_API_KEY_DECLARATIONS))
def test_api_key_ownership_guard_rejects_legacy_module_attribute_access(symbol: str) -> None:

    errors = _validate_synthetic_api_key_ownership(
        {"app/main.py": f"import legacy_app as legacy\ndependency = legacy.{symbol}\n"},
    )

    assert errors == [
        f"app/main.py: legacy API-key dependency attribute access is forbidden: {symbol}"
    ]


def test_api_key_ownership_guard_rejects_legacy_star_import() -> None:

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": "from legacy_app import *\ndependency = get_api_key\n"},
    ) == ["app/main.py: canonical code must not use a legacy_app star import"]


@pytest.mark.parametrize("symbol", tuple(_API_KEY_DECLARATIONS))
@pytest.mark.parametrize("lookup", ['["{symbol}"]', '.get("{symbol}")', '.__getitem__("{symbol}")'])
def test_api_key_ownership_guard_rejects_legacy_namespace_lookup(symbol: str, lookup: str) -> None:
    source = "import legacy_app as legacy\ndependency = legacy.__dict__" + lookup.format(
        symbol=symbol
    )

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        f"app/main.py: legacy API-key dependency namespace lookup is forbidden: {symbol}"
    ]


def test_api_key_ownership_guard_allows_unrelated_star_import() -> None:

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": "from unrelated_module import *\n"},
        )
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        (
            "import importlib\n"
            'dependency = getattr(importlib.import_module("legacy_app"), '
            '"_get_api_key_dynamic", None)\n'
        ),
        (
            "from importlib import import_module as load_module\n"
            'dependency = getattr(load_module("legacy_app"), "get_api_key", None)\n'
        ),
    ],
)
def test_api_key_ownership_guard_rejects_dynamic_import_legacy_lookup(source: str) -> None:

    errors = _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    )

    expected_symbol = "_get_api_key_dynamic" if "_get_api_key_dynamic" in source else "get_api_key"
    assert errors == [
        f"app/main.py: dynamic legacy API-key dependency lookup is forbidden: {expected_symbol}"
    ]


@pytest.mark.parametrize(
    ("source", "expected_error"),
    [
        (
            "def dependency():\n"
            "    import legacy_app as legacy\n"
            "    return legacy.get_api_key\n",
            "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key",
        ),
        (
            "def dependency():\n"
            "    import importlib as il\n"
            '    return getattr(il.import_module("legacy_app"), "get_api_key")\n',
            "app/main.py: dynamic legacy API-key dependency lookup is forbidden: get_api_key",
        ),
        (
            "def dependency():\n"
            "    from importlib import import_module as load\n"
            '    return getattr(load("legacy_app"), "_get_api_key_dynamic")\n',
            "app/main.py: dynamic legacy API-key dependency lookup is forbidden: "
            "_get_api_key_dynamic",
        ),
        (
            "def dependency():\n" "    import legacy_app\n" "    return legacy_app.get_api_key\n",
            "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key",
        ),
        (
            "def dependency():\n"
            "    import importlib as il\n"
            '    legacy = il.import_module("legacy_app")\n'
            "    return legacy.get_api_key\n",
            "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key",
        ),
    ],
    ids=[
        "nested-module-alias",
        "nested-importlib-direct",
        "nested-import-from",
        "nested-module-plain",
        "nested-importlib-intermediate",
    ],
)
def test_api_key_ownership_guard_rejects_nested_legacy_aliases(
    source: str,
    expected_error: str,
) -> None:

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == [expected_error]


def test_api_key_ownership_guard_respects_parameter_shadowing_and_sibling_scopes() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy

        def safe(legacy):
            return legacy.get_api_key

        def unsafe():
            import legacy_app as compat
            return compat._get_api_key_dynamic
        """)
    expected = [
        "app/main.py: legacy API-key dependency attribute access is forbidden: "
        "_get_api_key_dynamic"
    ]

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == expected
    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == expected


def test_api_key_ownership_guard_rejects_maybe_legacy_conditional_alias() -> None:
    source = "if enabled:\n" "    import legacy_app as legacy\n" "dependency = legacy.get_api_key\n"

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


def test_api_key_ownership_guard_transfers_legacy_loop_target() -> None:
    source = (
        "import importlib\n"
        'for legacy in [importlib.import_module("legacy_app")]:\n'
        "    dependency = legacy.get_api_key\n"
    )

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = legacy
                break
                alias = object()
            else:
                alias = object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = legacy
                continue
                alias = object()
            else:
                pass
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            while enabled:
                alias = legacy
                break
                alias = object()
            else:
                alias = object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            async def dependency(values):
                import legacy_app as legacy
                async for _ in values:
                    alias = legacy
                    break
                    alias = object()
                else:
                    alias = object()
                return alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            a = b = object()
            for index in [1, 2, 3]:
                if index == 3:
                    break
                a = b
                b = legacy
            else:
                a = object()
            value = a.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            alias = carried = object()
            while (alias := carried):
                carried = legacy
                if stop:
                    break
            else:
                alias = object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            values = []
            for _ in [*values]:
                alias = object()
                break
            else:
                alias = legacy
            value = alias.get_api_key
            """),
    ],
    ids=[
        "for-break",
        "for-continue",
        "while-break",
        "async-for-break",
        "for-loop-carried-two-hop",
        "while-condition-loop-carried",
        "for-starred-may-be-empty",
    ],
)
def test_api_key_ownership_guard_preserves_loop_control_aliases(source: str) -> None:

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


def test_api_key_ownership_guard_applies_finally_to_loop_break_alias() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        for _ in [1]:
            alias = object()
            try:
                break
            finally:
                alias = legacy
            alias = object()
        else:
            alias = object()
        value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_allows_finally_to_clear_loop_break_alias() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        for _ in [1]:
            alias = legacy
            try:
                break
            finally:
                alias = object()
            alias = legacy
        else:
            alias = object()
        value = alias.get_api_key
        """)

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = legacy
                continue
            else:
                alias = object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = legacy
                for _inner in [1]:
                    break
            else:
                alias = object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = object()
                break
                alias = legacy
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = object()
                continue
                alias = legacy
            else:
                alias = object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for _ in [1]:
                alias = object()
                break
            else:
                alias = legacy
            value = alias.get_api_key
            """),
    ],
    ids=[
        "normal-continue-exhaustion",
        "nested-loop-break",
        "unreachable-after-break",
        "unreachable-after-continue",
        "unreachable-else",
    ],
)
def test_api_key_ownership_guard_preserves_loop_control_precision(source: str) -> None:

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            import legacy_app as legacy
            alias = object()
            for _ in [1]:
                match value:
                    case _:
                        break
            else:
                alias = legacy
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            alias = object()
            for _ in [1]:
                match value:
                    case captured:
                        continue
                alias = legacy
            value = alias.get_api_key
            """),
    ],
    ids=["wildcard-break", "capture-continue"],
)
def test_api_key_ownership_guard_respects_exhaustive_match_loop_control(
    source: str,
) -> None:

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


def test_api_key_ownership_guard_keeps_guarded_match_fallthrough() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = object()
        for _ in [1]:
            match value:
                case _ if enabled:
                    break
            alias = legacy
        value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_visits_match_value_patterns() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy

        match value:
            case legacy.get_api_key:
                pass
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_carries_failed_match_guard_side_effects() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = object()

        match subject:
            case _ if (alias := legacy) is None:
                pass
            case _:
                value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_transfers_match_capture_subject() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy

        match legacy:
            case captured:
                value = captured.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    "match_statement",
    [
        textwrap.dedent("""
            match {"module": legacy}:
                case {"module": alias}:
                    value = alias.get_api_key
            """),
        textwrap.dedent("""
            match [legacy]:
                case [alias]:
                    value = alias.get_api_key
            """),
    ],
    ids=["mapping", "sequence"],
)
def test_api_key_ownership_guard_transfers_nested_match_capture(
    match_statement: str,
) -> None:
    source = "import legacy_app as legacy\n" + match_statement

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_treats_match_mapping_rest_as_local_binding() -> None:
    source = textwrap.dedent("""
        import legacy_app as alias

        def dependency(payload):
            match payload:
                case {**alias}:
                    return alias.get_api_key
        """)

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


@pytest.mark.parametrize(
    ("guard", "body", "tail", "expected"),
    [
        (
            "True",
            "break",
            "alias = legacy",
            [],
        ),
        (
            "False",
            "value = legacy.get_api_key",
            "alias = object()",
            [],
        ),
    ],
)
def test_api_key_ownership_guard_respects_constant_match_guards(
    guard: str,
    body: str,
    tail: str,
    expected: list[str],
) -> None:
    source = textwrap.dedent(f"""
        import legacy_app as legacy
        alias = object()
        for _ in [1]:
            match subject:
                case _ if {guard}:
                    {body}
            {tail}
        value = alias.get_api_key
        """)

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == expected
    )


@pytest.mark.parametrize(
    ("final_action", "expected"),
    [
        ("continue", []),
        (
            "break",
            ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"],
        ),
    ],
)
def test_api_key_ownership_guard_applies_finally_control_override(
    final_action: str,
    expected: list[str],
) -> None:
    pending_action = "break" if final_action == "continue" else "continue"
    source = textwrap.dedent(f"""
        import legacy_app as legacy
        alias = legacy
        for _ in [1]:
            try:
                {pending_action}
            finally:
                {final_action}
        else:
            alias = object()
        value = alias.get_api_key
        """)

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == expected
    )


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            while False:
                import legacy_app as legacy
                value = legacy.get_api_key
            """),
        textwrap.dedent("""
            for _ in []:
                import legacy_app as legacy
                value = legacy.get_api_key
            """),
        textwrap.dedent("""
            for _ in ():
                import legacy_app as legacy
                value = legacy.get_api_key
            """),
        textwrap.dedent("""
            def dependency():
                return None
                import legacy_app as legacy
                return legacy.get_api_key
            """),
        textwrap.dedent("""
            def dependency():
                raise RuntimeError
                import legacy_app as legacy
                return legacy.get_api_key
            """),
    ],
    ids=["while-false", "empty-list", "empty-tuple", "return", "raise"],
)
def test_api_key_ownership_guard_ignores_statically_unreachable_aliases(source: str) -> None:

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


@pytest.mark.parametrize("terminal", ["return None", "raise RuntimeError"])
def test_api_key_ownership_guard_replays_terminal_state_through_finally(
    terminal: str,
) -> None:
    source = textwrap.dedent(f"""
        def dependency():
            import legacy_app as legacy
            try:
                alias = legacy
                {terminal}
            finally:
                value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    ("try_action", "finally_action", "expected"),
    [
        ("break", "return None", []),
        (
            "return None",
            "break",
            ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"],
        ),
    ],
)
def test_api_key_ownership_guard_applies_terminal_finally_override(
    try_action: str,
    finally_action: str,
    expected: list[str],
) -> None:
    source = textwrap.dedent(f"""
        def dependency():
            import legacy_app as legacy
            for _ in [1]:
                try:
                    {try_action}
                finally:
                    {finally_action}
            value = legacy.get_api_key
        """)

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == expected
    )


@pytest.mark.parametrize(
    ("handler", "expect_violation"),
    [("except:", False), ("except TypeError:", True)],
)
def test_api_key_ownership_guard_distinguishes_provably_caught_raise_paths(
    handler: str, expect_violation: bool
) -> None:
    source = textwrap.dedent(f"""
        def dependency():
            alias = object()
            try:
                import legacy_app as legacy
                alias = legacy
                raise ValueError()
            {handler}
                alias = None
            finally:
                value = alias.get_api_key
        """)
    actual = _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    )

    if expect_violation:
        assert actual == [
            "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
        ]
    else:
        assert actual == []


@pytest.mark.parametrize(
    "try_body",
    [
        textwrap.dedent("""
            if flag:
                import legacy_app as legacy
                alias = legacy
                return dangerous()
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            alias = legacy
            dangerous()
            alias = object()
            """),
    ],
    ids=["branch-return-value", "intermediate-call"],
)
def test_api_key_ownership_guard_preserves_try_exception_entry_state(
    try_body: str,
) -> None:
    indented_body = textwrap.indent(try_body, " " * 8)
    source = (
        "def dependency():\n"
        "    alias = object()\n"
        "    try:\n"
        f"{indented_body}"
        "    except Exception:\n"
        "        value = alias.get_api_key\n"
    )

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            def dependency():
                alias = object()
                try:
                    import legacy_app as legacy
                    alias = legacy
                    dangerous()
                    alias = object()
                finally:
                    value = alias.get_api_key
            """),
        textwrap.dedent("""
            def dependency():
                alias = object()
                try:
                    dangerous()
                except Exception:
                    import legacy_app as legacy
                    alias = legacy
                    dangerous()
                    alias = object()
                finally:
                    value = alias.get_api_key
            """),
        textwrap.dedent("""
            def dependency():
                alias = object()
                try:
                    pass
                except Exception:
                    pass
                else:
                    import legacy_app as legacy
                    alias = legacy
                    dangerous()
                    alias = object()
                finally:
                    value = alias.get_api_key
            """),
    ],
    ids=["try-body", "handler-body", "else-body"],
)
def test_api_key_ownership_guard_replays_implicit_exceptions_through_finally(
    source: str,
) -> None:

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_visits_exception_handler_type() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy

        try:
            dangerous()
        except legacy.get_api_key:
            pass
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            import legacy_app as legacy
            alias, other = legacy, object()
            value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for alias in [legacy, object()]:
                value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            for alias, other in [(legacy, object())]:
                value = alias.get_api_key
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            values = [alias.get_api_key for alias in [legacy]]
            """),
        textwrap.dedent("""
            import legacy_app as legacy
            values = [(alias := legacy) for _ in [1]]
            value = alias.get_api_key
            """),
    ],
    ids=[
        "assignment-destructure",
        "multi-element-loop",
        "loop-destructure",
        "comprehension-target",
        "comprehension-walrus",
    ],
)
def test_api_key_ownership_guard_transfers_structural_bindings(source: str) -> None:

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize("function_keyword", ["def", "async def"])
def test_api_key_ownership_guard_visits_parameter_annotations(
    function_keyword: str,
) -> None:
    source = (
        "import legacy_app as legacy\n"
        f"{function_keyword} dependency(value: legacy.get_api_key):\n"
        "    pass\n"
    )

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_joins_conditional_expression_alias() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = legacy if enabled else object()
        value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    "source",
    [
        textwrap.dedent("""
            alias = object()
            def dependency():
                return alias.get_api_key
            import legacy_app as alias
            """),
        textwrap.dedent("""
            import legacy_app as alias
            def dependency():
                return alias.get_api_key
            dependency()
            alias = None
            """),
        textwrap.dedent("""
            def outer():
                alias = None
                def inner():
                    return alias.get_api_key
                import legacy_app as alias
                return inner()
            """),
    ],
    ids=["late-module-import", "early-call-before-safe-rebind", "late-closure-import"],
)
def test_api_key_ownership_guard_preserves_late_bound_aliases(source: str) -> None:

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    "deferred",
    [
        "dependency = lambda alias=legacy: alias.get_api_key",
        (
            "def expose(alias):\n"
            "    return alias.get_api_key\n"
            "dependency = lambda: expose(legacy)"
        ),
    ],
    ids=["default-binding", "helper-replay"],
)
def test_api_key_ownership_guard_inspects_deferred_lambda_execution(
    deferred: str,
) -> None:
    source = "import legacy_app as legacy\n" f"{deferred}\n"

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize("operator", ["and", "or"])
def test_api_key_ownership_guard_joins_boolean_short_circuit_state(operator: str) -> None:
    source = (
        "import legacy_app as legacy\n"
        "alias = None\n"
        f"(alias := legacy) {operator} flag {operator} (alias := None)\n"
        "value = alias.get_api_key\n"
    )

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    ("lookup", "expected_kind"),
    [
        (
            "(alias := legacy).get_api_key",
            "legacy API-key dependency attribute access",
        ),
        (
            '(alias := legacy).__dict__["get_api_key"]',
            "legacy API-key dependency namespace lookup",
        ),
        (
            'getattr((alias := legacy), "get_api_key")',
            "dynamic legacy API-key dependency lookup",
        ),
    ],
    ids=["attribute", "namespace", "getattr"],
)
def test_api_key_ownership_guard_resolves_named_expression_value(
    lookup: str,
    expected_kind: str,
) -> None:
    source = f"import legacy_app as legacy\nvalue = {lookup}\n"

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == [f"app/main.py: {expected_kind} is forbidden: get_api_key"]


def test_api_key_ownership_guard_preserves_intra_expression_exception_state() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = None
        try:
            result = ((alias := legacy), dangerous(), (alias := None))
        except Exception:
            value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_isolates_deferred_lambda_exception_state() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = object()
        try:
            deferred = lambda: ((alias := legacy), dangerous())
        except Exception:
            value = alias.get_api_key
        """)

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


def test_api_key_ownership_guard_chains_exception_handler_type_state() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = object()
        try:
            dangerous()
        except ((alias := legacy), ValueError)[1]:
            pass
        except TypeError:
            value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


def test_api_key_ownership_guard_chains_exception_group_handlers() -> None:
    source = textwrap.dedent("""
        import legacy_app as legacy
        alias = object()
        try:
            dangerous()
        except* ValueError:
            alias = legacy
        except* TypeError:
            value = alias.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    ) == ["app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"]


@pytest.mark.parametrize(
    ("symbol_binding", "expected"),
    [
        (
            "symbol = get_name()",
            ["app/main.py: legacy API-key dependency namespace lookup is forbidden: <dynamic>"],
        ),
        ('symbol = "other"', []),
    ],
)
def test_api_key_ownership_guard_handles_dynamic_namespace_subscript(
    symbol_binding: str,
    expected: list[str],
) -> None:
    source = (
        "import legacy_app as legacy\n" f"{symbol_binding}\n" "value = legacy.__dict__[symbol]\n"
    )

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == expected
    )


def test_api_key_ownership_guard_fails_closed_on_loop_iteration_budget() -> None:
    aliases = [f"alias_{index}" for index in range(40)]
    initializers = " = ".join(aliases) + " = object()\n"
    transfers = "".join(
        f"    {aliases[index]} = {aliases[index + 1]}\n" for index in range(len(aliases) - 1)
    )
    source = (
        "import legacy_app as legacy\n"
        f"{initializers}"
        "for _ in values:\n"
        f"{transfers}"
        f"    {aliases[-1]} = legacy\n"
    )

    with pytest.raises(
        RuntimeError,
        match=r"loop binding analysis did not converge within 32 iterations",
    ):
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )


def test_api_key_ownership_guard_enforces_global_loop_iteration_budget() -> None:

    def source_with_loops(count: int) -> str:
        return "".join(f"for item_{index} in values:\n    pass\n" for index in range(count))

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source_with_loops(128)},
        )
        == []
    )
    with pytest.raises(
        guard.ApplicationOwnershipAnalysisError,
        match=r"app/main.py: loop binding analysis exceeded 128 total iterations",
    ):
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source_with_loops(129)},
        )


def test_api_key_ownership_guard_preserves_budget_for_loop_body_bindings() -> None:
    source = "".join(
        f"for item_{index} in values:\n    value_{index} = object()\n" for index in range(128)
    )

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


@pytest.mark.parametrize("method", ["get", "__getitem__"])
def test_api_key_ownership_guard_rejects_namespace_mapping_calls(method: str) -> None:
    source = (
        "import legacy_app as legacy\n" f'dependency = legacy.__dict__.{method}("get_api_key")\n'
    )

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency namespace lookup is forbidden: get_api_key"
    ]


@pytest.mark.parametrize(
    ("lookup", "error_kind"),
    [
        ("getattr(legacy, get_name())", "dynamic legacy API-key dependency lookup"),
        ("legacy.__dict__.get(symbol)", "legacy API-key dependency namespace lookup"),
    ],
)
def test_api_key_ownership_guard_rejects_explicitly_dynamic_member_lookup(
    lookup: str,
    error_kind: str,
) -> None:
    source = "import legacy_app as legacy\nsymbol = get_name()\ndependency = " f"{lookup}\n"

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        f"app/main.py: {error_kind} is forbidden: <dynamic>"
    ]


def test_api_key_ownership_guard_preserves_try_prefix_state_in_handler() -> None:
    source = textwrap.dedent("""
        try:
            import legacy_app as legacy
            1 / 0
        except Exception:
            dependency = legacy.get_api_key
        """)

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


def test_api_key_ownership_guard_resolves_nonlocal_alias_before_reassignment() -> None:
    source = textwrap.dedent("""
        def outer():
            import legacy_app as legacy

            def inner():
                nonlocal legacy
                dependency = legacy.get_api_key
                legacy = object()
                return dependency

            return inner
        """)

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


def test_api_key_ownership_guard_accepts_retired_legacy_surface() -> None:
    """Accept absent Legacy aliases when application consumers import the canonical owner."""
    assert (
        _validate_synthetic_api_key_ownership(
            {
                "app/main.py": (
                    "from app.routers.api_key import get_api_key, _get_api_key_dynamic\n"
                    "dependency = _get_api_key_dynamic\n"
                )
            },
        )
        == []
    )


@pytest.mark.parametrize(
    ("source", "expected_symbol"),
    [
        (
            "import importlib\n"
            'legacy = importlib.import_module("legacy_app")\n'
            "dependency = legacy.get_api_key\n",
            "get_api_key",
        ),
        (
            "import legacy_app as legacy\n"
            "compat = legacy\n"
            "dependency = compat._get_api_key_dynamic\n",
            "_get_api_key_dynamic",
        ),
        (
            "import legacy_app as legacy\n"
            'symbol = "get_api_key"\n'
            "dependency = getattr(legacy, symbol)\n",
            "get_api_key",
        ),
    ],
    ids=["literal-importlib", "one-hop-alias", "static-getattr-name"],
)
def test_api_key_ownership_guard_rejects_bounded_ordinary_aliases(
    source: str,
    expected_symbol: str,
) -> None:

    errors = _validate_synthetic_api_key_ownership(
        {"app/main.py": source},
    )

    assert errors == [
        (
            f"app/main.py: legacy API-key dependency attribute access is forbidden: {expected_symbol}"
            if "getattr" not in source
            else f"app/main.py: dynamic legacy API-key dependency lookup is forbidden: "
            f"{expected_symbol}"
        )
    ]


@pytest.mark.parametrize(
    "source",
    [
        'import importlib\nmodule = importlib.import_module("json")\nvalue = module.dumps\n',
        "import legacy_app as legacy\ncompat = object()\nvalue = compat.get_api_key\n",
        'import legacy_app as legacy\nsymbol = "other"\nvalue = getattr(legacy, symbol)\n',
    ],
    ids=["nonlegacy-import", "safe-reassignment", "unrelated-getattr-name"],
)
def test_api_key_ownership_guard_allows_bounded_ordinary_alias_controls(source: str) -> None:

    assert (
        _validate_synthetic_api_key_ownership(
            {"app/main.py": source},
        )
        == []
    )


def test_api_key_ownership_guard_rejects_lookup_before_safe_reassignment() -> None:
    source = (
        "import legacy_app as legacy\n"
        "compat = legacy\n"
        "dependency = compat.get_api_key\n"
        "compat = object()\n"
    )

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


def test_api_key_ownership_guard_allows_lookup_before_legacy_assignment() -> None:
    source = (
        "import legacy_app as legacy\n"
        "compat = object()\n"
        "dependency = compat.get_api_key\n"
        "compat = legacy\n"
    )

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == []


def test_api_key_ownership_guard_rejects_single_alias_used_in_expression() -> None:
    source = "import legacy_app as legacy\ncompat = legacy\nregister(compat.get_api_key)\n"

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == [
        "app/main.py: legacy API-key dependency attribute access is forbidden: get_api_key"
    ]


def test_api_key_ownership_guard_allows_safe_alias_used_in_expression() -> None:
    source = "import legacy_app as legacy\ncompat = object()\nregister(compat.get_api_key)\n"

    assert _validate_synthetic_api_key_ownership({"app/main.py": source}) == []


@pytest.mark.parametrize(
    "food_source",
    [
        "app.router.lifespan_context = wrapper\n",
        "del app.router.lifespan_context\n",
        'setattr(app.router, "lifespan_context", wrapper)\n',
        'import builtins\nbuiltins.setattr(app.router, "lifespan_context", wrapper)\n',
        'from builtins import setattr as assign\nassign(app.router, "lifespan_context", wrapper)\n',
        'object.__setattr__(app.router, "lifespan_context", wrapper)\n',
        'app.router.__setattr__("lifespan_context", wrapper)\n',
        'assign = object.__setattr__\nassign(app.router, "lifespan_context", wrapper)\n',
        'vars(app.router)["lifespan_context"] = wrapper\n',
        'app.router.__dict__["lifespan_context"] = wrapper\n',
        'del app.router.__dict__["lifespan_context"]\n',
        'del vars(app.router)["lifespan_context"]\n',
        'app.router.__dict__.update({"lifespan_context": wrapper})\n',
        'vars(app.router).update({"lifespan_context": wrapper})\n',
        'app.router.__dict__.update(**{"lifespan_context": wrapper})\n',
        'options = {"lifespan_context": wrapper}\nvars(app.router).update(**options)\n',
        "vars(app.router).update(**build_options())\n",
        'vars(app.router).__ior__({"lifespan_context": wrapper})\n',
        'app.router.__dict__ |= {"lifespan_context": wrapper}\n',
        'app.router.__dict__ = app.router.__dict__ | {"lifespan_context": wrapper}\n',
        'getattr(app.router, "__dict__").update({"lifespan_context": wrapper})\n',
        'app.router.__getattribute__("__dict__").update({"lifespan_context": wrapper})\n',
        'dict.__setitem__(app.router.__dict__, "lifespan_context", wrapper)\n',
        'mutate = dict.__setitem__\nmutate(vars(app.router), "lifespan_context", wrapper)\n',
        "dict.clear(vars(app.router))\n",
        'app.router.__dict__.setdefault("lifespan_context", wrapper)\n',
        'vars(app.router).setdefault("lifespan_context", wrapper)\n',
        'app.router.__dict__.pop("lifespan_context")\n',
        'vars(app.router).__delitem__("lifespan_context")\n',
        "app.router.__dict__.clear()\n",
    ],
)
def test_lifecycle_guard_rejects_food_search_lifespan_wrapping(
    food_source: str,
) -> None:
    errors = guard.validate_lifecycle_ownership(
        food_source,
        "pass\n",
    )

    lifespan_error = "app/bootstrap/food_search.py: lifespan_context mutation is forbidden"
    event_error = "app/bootstrap/food_search.py: startup/shutdown event registration is forbidden"
    assert lifespan_error in errors
    assert set(errors) <= {lifespan_error, event_error}


@pytest.mark.parametrize(
    "food_source",
    [
        'app.add_event_handler("startup", start)\n',
        "app.router.on_shutdown.append(stop)\n",
        'app.router.__dict__.update({"on_startup": [start]})\n',
        'dict.update(app.router.__dict__, {"on_startup": [start]})\n',
        'mutate = dict.update\nmutate(vars(app.router), {"on_startup": [start]})\n',
        "from builtins import dict as mapping\n"
        "mutate = mapping.update\n"
        'mutate(vars(app.router), {"on_shutdown": [stop]})\n',
        "from builtins import dict as mapping\n"
        'mapping.__setitem__(vars(app.router), "on_shutdown", [stop])\n',
    ],
)
def test_lifecycle_guard_rejects_food_search_event_registration(
    food_source: str,
) -> None:
    errors = guard.validate_lifecycle_ownership(
        food_source,
        "pass\n",
    )

    assert errors == [
        "app/bootstrap/food_search.py: startup/shutdown event registration is forbidden"
    ]


@pytest.mark.parametrize(
    "food_source",
    [
        'vars(app.state).update({"food_search_strategy": strategy})\n',
        'vars(app.state).update(**{"food_search_strategy": strategy})\n',
        'vars(app.state).__ior__({"food_search_strategy": strategy})\n',
        'getattr(app.state, "__dict__").update({"food_search_strategy": strategy})\n',
        'app.state.__dict__ = {"food_search_strategy": strategy}\n',
        'dict.update(vars(app.state), {"food_search_strategy": strategy})\n',
        'mutate = dict.update\nmutate(vars(app.state), {"food_search_strategy": strategy})\n',
        'some_object.__dict__.update({"x": value})\n',
        'vars(app.state).setdefault("food_search_strategy", strategy)\n',
    ],
)
def test_lifecycle_guard_allows_unrelated_namespace_mutation(food_source: str) -> None:
    assert guard.validate_lifecycle_ownership(food_source, "pass\n") == []


@pytest.mark.parametrize(
    ("lifespan_source", "expected"),
    [
        (
            "import legacy_app\n",
            "app/bootstrap/lifespan.py: forbidden facade import: legacy_app",
        ),
        (
            "import sys\nvalue = sys.modules.get('app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import sys as _sys\nvalue = _sys.modules.get('app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from sys import modules as loaded\nvalue = loaded.get('legacy_app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import importlib\nvalue = importlib.import_module('legacy_app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from importlib import import_module as load\nvalue = load('app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "value = __import__('legacy_app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "value = __import__('app.main')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "value = __builtins__['__import__']('legacy_app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "value = __builtins__.__import__('app.main')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import importlib\nvalue = importlib.import_module('legacy_app.runtime')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from importlib import import_module\n"
            "module_name = 'app.bootstrap.' + 'lifespan'\n"
            "value = import_module(module_name)\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from importlib import import_module\n"
            "module_name = 'json'\n"
            "module_name = 'app.main'\n"
            "value = import_module(name=module_name)\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from importlib import import_module\nvalue = import_module(resolve_module_name())\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from importlib import import_module\n"
            "module_name = 'json'\n"
            "def load(module_name):\n"
            "    return import_module(module_name)\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "from importlib import import_module\nvalue = import_module('.main', package='app')\n",
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import builtins\nvalue = builtins.__dict__["__import__"]("legacy_app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import builtins\nvalue = vars(builtins)["__import__"]("app.main")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import importlib\nvalue = importlib.__dict__["import_module"]("legacy_app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import importlib\nvalue = vars(importlib)["import_module"]("app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import importlib\nvalue = importlib.__dict__.get("import_module")("legacy_app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import builtins\nvalue = vars(builtins).get("__import__")("app.main")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import importlib\nvalue = importlib.__dict__.__getitem__("import_module")("app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import importlib\n"
            'value = object.__getattribute__(importlib, "import_module")("legacy_app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            'import importlib\nvalue = importlib.__getattribute__("import_module")("app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import importlib\n"
            "getter = importlib.__getattribute__\n"
            'value = getter("import_module")("legacy_app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import importlib\n"
            'value = getattr(importlib, "__getattribute__")("import_module")("app")\n',
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden",
        ),
        (
            "import app.main\n",
            "app/bootstrap/lifespan.py: forbidden facade import: app.main",
        ),
        (
            "from app.main import app\n",
            "app/bootstrap/lifespan.py: forbidden facade import: app.main",
        ),
        (
            "value = app_module.start_background_updates\n",
            "app/bootstrap/lifespan.py: forbidden legacy dependency lookup: app_module",
        ),
    ],
)
def test_lifecycle_guard_rejects_legacy_dependency_resolution(
    lifespan_source: str,
    expected: str,
) -> None:
    errors = guard.validate_lifecycle_ownership(
        "pass\n",
        lifespan_source,
    )

    assert expected in errors


@pytest.mark.parametrize("loop_header", ["for _ in [1]:", "while True:"])
def test_lifecycle_guard_preserves_dynamic_loader_across_loop_break_else(
    loop_header: str,
) -> None:
    lifespan_source = textwrap.dedent(f"""
        import importlib

        {loop_header}
            loader = importlib.import_module
            break
        else:
            loader = object()

        value = loader("legacy_app")
        """)

    assert guard.validate_lifecycle_ownership(
        "pass\n",
        lifespan_source,
    ) == ["app/bootstrap/lifespan.py: dynamic facade lookup is forbidden"]


@pytest.mark.parametrize("alternate", ["FastAPI", "FastAPI()"], ids=["class", "app"])
def test_lifecycle_guard_preserves_loader_possibility_across_fastapi_join(
    alternate: str,
) -> None:
    lifespan_source = textwrap.dedent(f"""
        import importlib
        from fastapi import FastAPI

        if enabled:
            loader = importlib.import_module
        else:
            loader = {alternate}

        value = loader("legacy_app")
        """)

    assert guard.validate_lifecycle_ownership(
        "pass\n",
        lifespan_source,
    ) == ["app/bootstrap/lifespan.py: dynamic facade lookup is forbidden"]


@pytest.mark.parametrize(
    "lifespan_source",
    [
        "import importlib\nif False:\n    importlib.import_module('legacy_app')",
        "from importlib import import_module\nfor _ in []:\n    import_module('legacy_app')",
        "import sys\nif False:\n    value = sys.modules['legacy_app']",
    ],
)
def test_lifecycle_guard_ignores_statically_unreachable_calls(lifespan_source: str) -> None:
    assert guard.validate_lifecycle_ownership("pass\n", lifespan_source) == []


def test_lifecycle_guard_resolves_named_expression_import_callable() -> None:
    lifespan_source = textwrap.dedent("""
        from importlib import import_module

        value = (loader := import_module)("legacy_app")
        """)

    assert guard.validate_lifecycle_ownership(
        "pass\n",
        lifespan_source,
    ) == ["app/bootstrap/lifespan.py: dynamic facade lookup is forbidden"]


def test_lifecycle_guard_allows_benign_callable_conflicts() -> None:
    lifespan_source = textwrap.dedent("""
        import json
        import pathlib

        if enabled:
            loader = json.loads
        else:
            loader = pathlib.Path

        value = loader("legacy_app")
        """)

    assert (
        guard.validate_lifecycle_ownership(
            "pass\n",
            lifespan_source,
        )
        == []
    )


def test_lifecycle_guard_allows_static_canonical_submodule_imports() -> None:
    lifespan_source = "from app.bootstrap.food_search import configure_food_search_backend\n"

    assert (
        guard.validate_lifecycle_ownership(
            "pass\n",
            lifespan_source,
        )
        == []
    )


def test_lifecycle_guard_allows_statically_known_nonfacade_dynamic_import() -> None:
    lifespan_source = textwrap.dedent("""
        from importlib import import_module

        module_name = "json"
        value = import_module(module_name)
        """)

    assert (
        guard.validate_lifecycle_ownership(
            "pass\n",
            lifespan_source,
        )
        == []
    )


def test_legacy_seam_doc_passes_contract() -> None:
    text = (REPO_ROOT / "docs/architecture/LEGACY_COMPATIBILITY_SEAM.md").read_text(
        encoding="utf-8"
    )

    assert guard.validate_legacy_seam_doc(text) == []


def test_iterable_provenance_normalization_is_bounded_idempotent_and_fail_closed() -> None:
    binding = guard._ResolvedBinding(
        reference="pulseplate.app.get",
        string=None,
    )
    for _ in range(20):
        binding = guard._ResolvedBinding(
            reference=guard._KNOWN_NON_APP_REFERENCE,
            string=None,
            iterable_element=binding,
        )

    normalized = guard._normalize_resolved_binding(binding)
    cursor = normalized
    node_count = 1
    while cursor.iterable_element is not None:
        cursor = cursor.iterable_element
        node_count += 1

    assert node_count <= guard._MAX_ITERABLE_ELEMENT_BINDING_DEPTH + 2
    assert cursor.reference == guard._POSSIBLE_APP_CALL_REFERENCE
    assert guard._normalize_resolved_binding(normalized) == normalized
    assert guard._ApiKeyLookupVisitor._argument_binding_may_register(normalized)


def test_legacy_seam_doc_rejects_missing_marker() -> None:
    text = (REPO_ROOT / "docs/architecture/LEGACY_COMPATIBILITY_SEAM.md").read_text(
        encoding="utf-8"
    )
    text = text.replace("<!-- LEGACY_SEAM_OPENAPI_CHANGED: false -->\n", "")

    errors = guard.validate_legacy_seam_doc(text)

    assert (
        "docs/architecture/LEGACY_COMPATIBILITY_SEAM.md: missing marker LEGACY_SEAM_OPENAPI_CHANGED"
        in errors
    )


def test_legacy_repo_validation_rejects_empty_doc(ownership_repo: Path) -> None:
    doc_path = ownership_repo / guard.LEGACY_SEAM_DOC
    doc_path.write_text("", encoding="utf-8")
    errors = guard.validate_repo(ownership_repo)
    assert f"{guard.LEGACY_SEAM_DOC}: missing marker LEGACY_SEAM_STATUS" in errors


@pytest.mark.parametrize("package", ["app", "core", "providers"])
def test_missing_scan_root_is_rejected(ownership_repo: Path, package: str) -> None:
    (ownership_repo / package).rename(ownership_repo / "removed")
    assert f"{package}: canonical source scan root is missing" in guard.validate_repo(
        ownership_repo
    )


def test_application_ownership_cli_reports_global_loop_budget_without_traceback(
    ownership_repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (ownership_repo / guard.CANONICAL_MAIN).open("a", encoding="utf-8") as stream:
        stream.write("".join(f"for item_{index} in values:\n    pass\n" for index in range(129)))

    exit_code = guard.main(["--repo-root", str(ownership_repo)])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "ERROR: loop binding analysis exceeded its iteration budget" in captured.err
    assert "Traceback" not in captured.err


def test_application_ownership_cli_passes(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = guard.main(["--repo-root", str(REPO_ROOT)])

    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    assert "application ownership guard passed" in captured.out


@pytest.fixture
def ownership_repo(tmp_path: Path) -> Path:
    """Start every aggregate mutation from an independent minimal valid source tree."""
    (tmp_path / "core").mkdir()
    (tmp_path / "providers").mkdir()
    sources = _api_key_sources()
    sources.update(
        {
            guard.LEGACY_SEAM_DOC: (REPO_ROOT / guard.LEGACY_SEAM_DOC).read_text(encoding="utf-8"),
            guard.FOOD_SEARCH_BOOTSTRAP: "pass\n",
            guard.CANONICAL_LIFESPAN: "pass\n",
        }
    )
    sources.update(
        zip(
            (
                guard.CANONICAL_APPLICATION_METADATA,
                guard.CANONICAL_OPENAPI,
                guard.CANONICAL_MAIN,
                guard.APP_FACADE,
            ),
            _openapi_ownership_sources(),
            strict=True,
        )
    )
    for name, source in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    assert guard.validate_repo(tmp_path) == []
    return tmp_path


@pytest.mark.parametrize(
    "source",
    [
        "",
        "api_key_header = object()",
        "validate_app_api_key: object = validator",
        "[(api_key_header := item) for item in headers]",
        "[item for item in items if (require_app_api_key := item)]",
    ],
)
def test_restored_module_is_rejected(ownership_repo: Path, source: str) -> None:
    (ownership_repo / "legacy_app.py").write_text(source, encoding="utf-8")
    assert guard.validate_repo(ownership_repo) == [
        "legacy_app.py: retired Python module must remain absent"
    ]


@pytest.mark.parametrize("kind", ["namespace", "package", "dangling"])
def test_retired_package_is_rejected(ownership_repo: Path, kind: str) -> None:
    path = ownership_repo / "legacy_app"
    if kind == "dangling":
        path.symlink_to("unavailable")
    else:
        path.mkdir()
        if kind == "package":
            (path / "__init__.py").touch()
    assert guard.validate_repo(ownership_repo) == [
        "legacy_app: retired Python module must remain absent"
    ]


@pytest.mark.parametrize(
    "source",
    [
        "import legacy_app as old",
        "from legacy_app.module import name",
        "__import__('legacy_app')",
        "import importlib\nname = 'leg' + 'acy_app'\nimportlib.import_module(name)",
        "from importlib import import_module as load\nload('legacy_app.child')",
        "import importlib as il\nil.import_module(name='legacy_app')",
        "from importlib import import_module as load\ndef later(): return load('legacy_app')",
        "load = __import__\nload('legacy_' + 'app')",
    ],
)
@pytest.mark.parametrize(
    "path", ["app/consumer.py", "core/consumer.py", "providers/consumer.py", "main.py"]
)
def test_retired_import_is_rejected(ownership_repo: Path, path: str, source: str) -> None:
    (ownership_repo / path).write_text(source, encoding="utf-8")
    assert f"{path}: import of retired legacy_app is forbidden" in guard.validate_repo(
        ownership_repo
    )


def test_ordinary_names_mentions_and_modules_are_allowed(ownership_repo: Path) -> None:
    (ownership_repo / "app/consumer.py").write_text(
        "# import legacy_app\nlegacy_app = 'legacy_app'\nimport legacy_app_tools\n",
        encoding="utf-8",
    )
    assert guard.validate_repo(ownership_repo) == []


@pytest.mark.parametrize(
    ("filename", "mutation", "reason"),
    [
        (
            guard.FOOD_SEARCH_BOOTSTRAP,
            'app.add_event_handler("startup", start)',
            "event registration",
        ),
        (guard.CANONICAL_LIFESPAN, "import legacy_app", "forbidden facade import"),
        (guard.CANONICAL_API_KEY, "pass", "canonical API-key owner symbol is missing"),
        (guard.CANONICAL_APPLICATION_METADATA, "import app.main", "reverse legacy/main import"),
        (guard.CANONICAL_OPENAPI, "import app.main", "reverse legacy/main import"),
        (guard.CANONICAL_MAIN, "pass", "canonical OpenAPI import is required"),
        (guard.APP_FACADE, "app.openapi_schema = {}", "OpenAPI callable/cache mutation"),
    ],
)
def test_live_checks_run_without_legacy(
    ownership_repo: Path, filename: str, mutation: str, reason: str
) -> None:
    target = ownership_repo / filename
    target.write_text(mutation, encoding="utf-8")
    assert any(
        error.startswith(filename + ":") and reason in error
        for error in guard.validate_repo(ownership_repo)
    )
    target.unlink()
    assert any(error.startswith(filename + ":") for error in guard.validate_repo(ownership_repo))


@pytest.mark.parametrize(
    "source",
    [
        "from importlib import import_module\nimport_module('.child', package='core')",
        "from os import sep\nfrom importlib import import_module as load\n"
        "load(sep.join(['legacy_app', 'child']))",
        "flag = False\nflag = True\nif flag: pass\nprint('legacy_app')",
        "from importlib import import_module as load\nflag = True\nflag = False\n"
        "note = 'legacy_app' if flag else 'safe_probe'\nload(runtime_name)",
        "from importlib import import_module as load\nflag = True\nflag = False\n"
        "pkg = 'legacy_app' if flag else 'time'\nload('time', package=pkg)",
        "from importlib import import_module as load\nflag = True\nflag = False\n"
        "name = 'time' if flag else 'math'\nprint('legacy_app')\nload(name)",
        "load = str if flag else repr\nload('legacy_app')",
        "def import_module(value): return value\nimport_module('legacy_app')",
        "import importlib\nother.import_module('legacy_app')",
        "from importlib import import_module as load\nload = str\nload('legacy_app')",
        "from importlib import import_module as load\ndef f(load): return load('legacy_app')",
        "def f():\n    from importlib import import_module as load\ndef g(load): return load('legacy_app')",
    ],
)
def test_unrelated_loader_names_are_allowed(ownership_repo: Path, source: str) -> None:
    (ownership_repo / "core/consumer.py").write_text(source, encoding="utf-8")
    assert guard.validate_repo(ownership_repo) == []


def test_unrelated_loader_avoids_replaying_large_modules(ownership_repo: Path) -> None:
    consumer = ownership_repo / "core/consumer.py"
    consumer.write_text(
        "import importlib\nimportlib.import_module('time')\nlabels = ('l', 'legacy', 'legacy_app')\n"
        + "".join(f"for item_{index} in values:\n    pass\n" for index in range(129)),
        encoding="utf-8",
    )
    assert guard.validate_repo(ownership_repo) == []
    with consumer.open("a", encoding="utf-8") as stream:
        stream.write("importlib.import_module('legacy_app')\n")
    assert any(
        "core/consumer.py: loop binding analysis exceeded" in error
        for error in guard.validate_repo(ownership_repo)
    )


@pytest.mark.parametrize(
    "source",
    [
        "import importlib\nimportlib.__dict__['import_module']('legacy_app')",
        "import importlib\nimportlib.__dict__.get('import_module')('legacy_app')",
        "import importlib\ngetattr(importlib, 'import_' + 'module')('legacy_app')",
        "from importlib import import_module as load\nload('.child', package='legacy_app')",
        "import importlib\nimportlib.import_module('.child', 'legacy_app')",
        "from importlib import import_module\nload = import_module if flag else str\nload('legacy_app')",
        "__builtins__['__import__']('legacy_app')",
        "import builtins\nvars(builtins)['__import__']('legacy_app')",
        "if flag:\n    load = __import__\nelse:\n    load = str\nload('legacy_app')",
    ],
)
def test_retired_loader_aliases_are_rejected(ownership_repo: Path, source: str) -> None:
    (ownership_repo / "core/consumer.py").write_text(source, encoding="utf-8")
    assert guard.validate_repo(ownership_repo) == [
        "core/consumer.py: import of retired legacy_app is forbidden"
    ]


@pytest.mark.parametrize("relative", ["app", "app/routers", guard.CANONICAL_API_KEY])
def test_symlink_cannot_replace_owner(ownership_repo: Path, relative: str) -> None:
    owner = ownership_repo / relative
    moved = owner.rename(ownership_repo / "substitute")
    owner.symlink_to(moved, target_is_directory=moved.is_dir())
    errors = guard.validate_repo(ownership_repo)
    assert any("symbolic link" in error for error in errors)


def test_cli_does_not_echo_source_values(
    ownership_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = ownership_repo / guard.LEGACY_SEAM_DOC
    doc.write_text(
        doc.read_text(encoding="utf-8").replace("python_module_retired", "PRIVATE_MARKER_VALUE"),
        encoding="utf-8",
    )
    assert guard.main(["--repo-root", str(ownership_repo)]) == 1
    captured = capsys.readouterr()
    assert "PRIVATE_MARKER_VALUE" not in captured.out + captured.err
    assert "ERROR: compatibility document check failed" in captured.err


def test_cli_reports_ownership_failures_without_raw_diagnostics(
    ownership_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (ownership_repo / guard.CANONICAL_API_KEY).unlink()
    (ownership_repo / "legacy_app.py").touch()
    assert guard.main(["--repo-root", str(ownership_repo)]) == 1
    captured = capsys.readouterr()
    assert "ERROR: API-key ownership check failed" in captured.err
    assert "ERROR: retired module or import detected" in captured.err
    assert "ERROR: application ownership validation failed" in captured.err


@pytest.mark.parametrize(
    ("source", "blocked"),
    [
        ("load(f\"{'legacy_app'}\")", True),
        ("load(f\"{'legacy_app':_>11}\")", False),
        ("load(f\"{'legacy_app'!r}\")", False),
        ("load(*('legacy_app',))", True),
        ("load(*('time',))", False),
        ("load(**{'name': 'legacy_app'})", True),
        ("load(**{'name': 'time'})", False),
        ("load('.child', **{'package': 'legacy_app'})", True),
        ("load(*('.child', 'core'))", False),
        ("__import__('legacy_app', globals(), level=1)", False),
        ("__import__('legacy_app', globals(), level=0)", True),
        ("__import__('legacy_app', globals(), None, (), 1)", False),
        ("target = 'legacy_app' if flag else 'time'\nload(target)", True),
        ("target = 'math' if flag else 'time'\nload(target)", False),
        ("pkg = 'core' if flag else 'legacy_app'\nload('.child', package=pkg)", True),
        (
            "if flag:\n    fn, name = load, 'time'\nelse:\n    fn, name = str, 'legacy_app'\nfn(name)",
            False,
        ),
        (
            "if flag:\n    fn, name = load, 'legacy_app'\nelse:\n    fn, name = str, 'time'\nfn(name)",
            True,
        ),
        ("fn = load if flag else str\nname = 'time' if flag else 'legacy_app'\nfn(name)", False),
        ("fn = load if flag else str\nname = 'legacy_app' if flag else 'time'\nfn(name)", True),
    ],
)
def test_loader_target_binding(ownership_repo: Path, source: str, blocked: bool) -> None:
    (ownership_repo / "core/consumer.py").write_text(
        "from importlib import import_module as load\n" + source, encoding="utf-8"
    )
    expected = ["core/consumer.py: import of retired legacy_app is forbidden"] if blocked else []
    assert guard.validate_repo(ownership_repo) == expected


@pytest.mark.parametrize("args", ["**{'name': 'app'}", "*('app',)", "'.mod', **{'package': 'app'}"])
def test_lifespan_checks_literal_expansions(args: str) -> None:
    source = f"from importlib import import_module\nimport_module({args})"
    assert guard.validate_lifecycle_ownership("pass", source) == [
        "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden"
    ]


def test_cli_ignores_words_in_diagnostic_paths(
    ownership_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (ownership_repo / "core/retired_API-key_notes.py").write_text("def (", encoding="utf-8")
    assert guard.main(["--repo-root", str(ownership_repo)]) == 1
    assert capsys.readouterr().err == "ERROR: application ownership validation failed\n"


@pytest.mark.parametrize("module", ["legacy_app", "time"])
def test_unpacking_matches_direct_lookup_across_owners(module: str) -> None:
    prelude = "from importlib import import_module as load\ntarget = 'time'\n"
    for expression in (
        f"load({module!r})",
        f"load(**{{'name': {module!r}}})",
        f"load(package=(target := {module!r}), name=target)",
    ):
        app_sources = _api_key_sources()
        app_sources[guard.CANONICAL_API_KEY] += f"\n{prelude}getattr({expression}, 'get_api_key')\n"
        errors = guard.validate_api_key_dependency_ownership(app_sources)
        assert errors == (
            [
                f"{guard.CANONICAL_API_KEY}: dynamic legacy API-key dependency lookup is forbidden: get_api_key"
            ]
            if module == "legacy_app"
            else []
        )
        owners = list(_openapi_ownership_sources())
        owners[2] += f"\n{prelude}{expression}.openapi\n"
        errors = guard.validate_application_metadata_openapi_ownership(*owners)
        assert errors == (
            ["app/main.py: OpenAPI symbol must not be accessed through legacy: openapi"]
            if module == "legacy_app"
            else []
        )


def test_unrelated_app_parse_error_does_not_claim_owner_failure(
    ownership_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (ownership_repo / "app/consumer.py").write_text("def (", encoding="utf-8")
    assert guard.main(["--repo-root", str(ownership_repo)]) == 1
    assert capsys.readouterr().err == "ERROR: application ownership validation failed\n"


@pytest.mark.parametrize("module", ["legacy_app", "app"])
def test_loader_observes_argument_evaluation_order(ownership_repo: Path, module: str) -> None:
    prefix = "from importlib import import_module as load\ntarget = 'time'\n"
    unchanged = prefix + f"load(package={module!r}, name=target)\n"
    changed = prefix + f"load(package=(target := {module!r}), name=target)\n"
    if module == "legacy_app":
        path = ownership_repo / "core/consumer.py"
        path.write_text(unchanged, encoding="utf-8")
        assert guard.validate_repo(ownership_repo) == []
        path.write_text(changed, encoding="utf-8")
        assert guard.validate_repo(ownership_repo) == [
            "core/consumer.py: import of retired legacy_app is forbidden"
        ]
    else:
        assert guard.validate_lifecycle_ownership("pass", unchanged) == []
        assert guard.validate_lifecycle_ownership("pass", changed) == [
            "app/bootstrap/lifespan.py: dynamic facade lookup is forbidden"
        ]


def test_unproven_relative_context_is_not_assumed_builtin(ownership_repo: Path) -> None:
    path = ownership_repo / "core/consumer.py"
    call = "__import__('child', globals(), level=1)\n"
    path.write_text(call, encoding="utf-8")
    assert guard.validate_repo(ownership_repo) == []
    path.write_text(
        "def globals(): return {'__package__': 'legacy_app'}\n" + call, encoding="utf-8"
    )
    assert any("relative import context" in error for error in guard.validate_repo(ownership_repo))


def test_rebound_import_flag_cannot_prove_branch_correlation(ownership_repo: Path) -> None:
    path = ownership_repo / "core/consumer.py"
    path.write_text(
        "from importlib import import_module as load\n"
        "from typing import TYPE_CHECKING as flag\n"
        "fn = str if flag else load\n"
        "from builtins import str as flag\n"
        "name = 'legacy_app' if flag else 'time'\n"
        "fn(name)\n",
        encoding="utf-8",
    )
    assert any("conditional import" in error for error in guard.validate_repo(ownership_repo))


def test_cli_distinguishes_unresolved_import_from_proven_target(
    ownership_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (ownership_repo / "core/consumer.py").write_text(
        "def globals(): return {'__package__': 'legacy_app'}\n"
        "__import__('child', globals(), level=1)\n",
        encoding="utf-8",
    )
    assert guard.main(["--repo-root", str(ownership_repo)]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "ERROR: potential retired import cannot be resolved",
        "ERROR: application ownership validation failed",
    ]


@pytest.mark.parametrize(
    "call",
    [
        "load(**{'name': alias})",
        "load(*(alias,))",
        "__import__(alias)",
        "load('.child', package=alias)",
    ],
)
def test_ambiguous_retired_root_survives_aliases(ownership_repo: Path, call: str) -> None:
    (ownership_repo / "core/consumer.py").write_text(
        "from importlib import import_module as load\n"
        "flag = True\nflag = False\n"
        "target = 'time' if flag else 'legacy_app.child'\nalias = target\n" + call,
        encoding="utf-8",
    )
    errors = guard.validate_repo(ownership_repo)
    assert len(errors) == 1
    assert errors[0].startswith("core/consumer.py: conditional import ")


def test_uncertain_relative_package_fails_closed(ownership_repo: Path) -> None:
    (ownership_repo / "core/consumer.py").write_text(
        "__import__('child', {'__package__': 'legacy_app', **extra}, level=1)",
        encoding="utf-8",
    )
    assert guard.validate_repo(ownership_repo) == [
        "core/consumer.py: relative import context cannot be established"
    ]


@pytest.mark.parametrize(
    "condition",
    [
        "(target := 'legacy_app') if flag else 'core'",
        "'core' if flag else (target := 'legacy_app')",
    ],
)
def test_conditional_writes_reach_later_import_arguments(
    ownership_repo: Path, condition: str
) -> None:
    path = ownership_repo / "core/consumer.py"
    source = (
        "from importlib import import_module as load\nflag = True\nflag = False\n"
        "target = 'time'\n"
        f"load(package=({condition}), name=target)\n"
    )
    path.write_text(source, encoding="utf-8")
    assert guard.validate_repo(ownership_repo) == [
        "core/consumer.py: conditional import target cannot be established"
    ]
    path.write_text(source.replace("name=target", "name='time'"), encoding="utf-8")
    assert guard.validate_repo(ownership_repo) == []


@pytest.mark.parametrize(
    "target",
    ["unknown + root", "f'{unknown}{root}'", "'.'.join([unknown, root])", "unknown.join([root])"],
)
def test_unresolved_component_cannot_hide_a_possible_root(
    ownership_repo: Path, target: str
) -> None:
    path = ownership_repo / "core/consumer.py"
    path.write_text(
        "from importlib import import_module as load\nflag = False\nflag = True\n"
        "root = 'legacy_app' if flag else 'core'\n"
        f"load({target})\n",
        encoding="utf-8",
    )
    assert guard.validate_repo(ownership_repo) == [
        "core/consumer.py: conditional import target cannot be established"
    ]


@pytest.mark.parametrize(
    "args", ["**{'name': 'time'}", "*('time',)", "'.mod', **{'package': 'core'}"]
)
def test_lifespan_accepts_safe_literal_expansions(args: str) -> None:
    source = f"from importlib import import_module as load\nload({args})"
    assert guard.validate_lifecycle_ownership("pass", source) == []


@pytest.mark.parametrize(
    ("binding", "callee", "blocked"),
    [
        ("", "load", True),
        ("load = lambda **kw: SimpleNamespace(openapi=None)", "load", False),
        ("load: object = other", "load", False),
        ("load: object", "load", True),
        ("saved = load\nload = other", "saved", True),
        ("load = load", "load", True),
        ("import importlib as lib\nload = lib.import_module", "load", True),
        ("import importlib as lib\ncopy = lib\nsaved = copy.import_module", "saved", True),
        ("import time as load", "load", False),
        ("from collections import Counter as load", "load", False),
    ],
)
def test_openapi_uses_current_loader_binding(binding: str, callee: str, blocked: bool) -> None:
    sources = list(_openapi_ownership_sources())
    assert guard.validate_application_metadata_openapi_ownership(*sources) == []
    sources[2] += (
        "\nfrom types import SimpleNamespace\nfrom importlib import import_module as load\n"
        f"{binding}\n{callee}(**{{'name': 'legacy_app'}}).openapi\n"
    )
    expected = ["app/main.py: OpenAPI symbol must not be accessed through legacy: openapi"]
    assert guard.validate_application_metadata_openapi_ownership(*sources) == (
        expected if blocked else []
    )
