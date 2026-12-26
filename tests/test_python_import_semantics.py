"""PS1–PS6. Compare fixed importer examples with isolated CPython decisions."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
from types import MappingProxyType
import unittest

from scripts.ci import check_application_ownership as guard

# These are the only programs the reference child may observe. Never substitute
# a scanned file, user input or the output of the static analyzer here.
_PRELUDE = """from importlib import import_module as load
"""
_REBOUND_ROOT = "flag = False\nflag = True\nroot = 'legacy_app' if flag else 'core'\n"
_CASES = MappingProxyType(
    {
        "singleton-list": "from os import sep\nload(sep.join(['legacy_app']))",
        "singleton-tuple": "from os import sep\nload(sep.join(('legacy_app',)))",
        "empty-list": "from os import sep\nload(sep.join([]) + 'legacy_app')",
        "empty-tuple": "from os import sep\nload(sep.join(()) + 'legacy_app')",
        "singleton-safe": (
            "from os import sep\nunused = 'legacy_app'\nload(sep.join(['safe_probe']))"
        ),
        "inline-add": (
            "flag = False\nflag = True\nload(('legacy_app' if flag else 'core') + '.child')"
        ),
        "assigned-add": (
            "flag = False\nflag = True\n"
            "target = ('legacy_app' if flag else 'core') + '.child'\nload(target)"
        ),
        "root-add": _REBOUND_ROOT + "load(root + '.child')",
        "root-format": _REBOUND_ROOT + "load(f'{root}.child')",
        "root-join": _REBOUND_ROOT + "load('.'.join((root, 'child')))",
        "root-separator": _REBOUND_ROOT + "load(root.join(['', '.child']))",
        "unused-separator": _REBOUND_ROOT + "load(root.join(['safe_probe']))",
        "empty-join": _REBOUND_ROOT + "load(root.join([]) + 'safe_probe')",
        "exact-add": _REBOUND_ROOT + "load('core' + '.child')",
        "exact-format": _REBOUND_ROOT + "name = 'core'\nload(f'{name}.child')",
        "exact-join": _REBOUND_ROOT + "load('.'.join(['core', 'child']))",
        "ordinary": "load('legacy_app')",
        "ordinary-safe": "load('safe_probe')",
        "star": "load(*('legacy_app',))",
        "kwargs": "load(**{'name': 'legacy_app'})",
        "expanded-safe": "load(**{'name': 'safe_probe'})",
        "relative": "load('.child', **{'package': 'legacy_app'})",
        "relative-safe": "load(*('.child', 'core'))",
        "dict-relative": "__import__('child', {'__package__': 'legacy_app'}, level=1)",
        "dict-safe": "__import__('child', {'__package__': 'core'}, level=1)",
        "dict-absolute": "__import__('safe_probe', {'__package__': 'legacy_app'}, level=0)",
        "dict-deep": "__import__('child', {'__package__': 'legacy_app.sub'}, level=2)",
        "unknown-zero": "zero = 0\n__import__('legacy_app', level=zero)",
        "unknown-relative": (
            "one = 1\n__import__('child', {'__package__': 'legacy_app'}, level=one)"
        ),
        "unknown-safe": (
            "note = 'legacy_app'\nzero = 0\n__import__('safe_probe', globals(), level=zero)"
        ),
        "condition-write": (
            "target = 'safe_probe'\nload(target if (target := 'legacy_app') else 'core')"
        ),
        "condition-safe": (
            "target = 'legacy_app'\nload(target if (target := 'safe_probe') else 'legacy_app')"
        ),
        "condition-empty": "load('legacy_app' if (target := '') else 'safe_probe')",
        "condition-later": (
            "target = 'safe_probe'\n"
            "load(package=('core' if (target := 'legacy_app') else 'core'), name=target)"
        ),
        "condition-literal": (
            "note = 'legacy_app'\ntarget = 'safe_probe'\nload(target if True else 'core')"
        ),
        "absolute-level": "__import__('legacy_app', globals(), level=0)",
        "relative-level": "__import__('legacy_app', globals(), level=1)",
        "relative-positional": "__import__('legacy_app', globals(), None, (), 1)",
        "builtin-star": "__import__(*('legacy_app',))",
        "builtin-kwargs": "__import__(**{'name': 'safe_probe'})",
        "earlier-write": "target = 'safe_probe'\nload(package=(target := 'legacy_app'), name=target)",
        "later-write": "target = 'safe_probe'\nload(name=target, package=(target := 'legacy_app'))",
        "no-write": "target = 'safe_probe'\nload(package='legacy_app', name=target)",
        "overwritten-write": (
            "load(package=(target := 'safe_probe'), "
            "**{'name': (target := 'legacy_app'), 'name': target})"
        ),
        "overwritten-safe": (
            "load(package=(target := 'legacy_app'), "
            "**{'name': (target := 'safe_probe'), 'name': target})"
        ),
        "inner-write": "target = 'safe_probe'\nload((target := '') + target + 'legacy_app')",
        "inner-safe": "target = 'safe_probe'\nload(target + 'legacy_app')",
        "unrelated": "flag = False\nflag = True\nif flag: pass\nstr('legacy_app')",
        "shadowed-flag": (
            "from typing import TYPE_CHECKING as flag\n"
            "fn = str if flag else load\n"
            "def run(flag: bool) -> None:\n"
            "    name = 'legacy_app' if flag else 'safe_probe'\n    fn(name)\n"
            "run(True)"
        ),
        "shadowed-globals": (
            "def globals() -> dict[str, str]: return {'__package__': 'legacy_app'}\n"
            "__import__('child', globals(), level=1)"
        ),
        "stable": "fn = load if flag else str\nname = 'legacy_app' if flag else 'safe_probe'\nfn(name)",
        "correlated-safe": (
            "if flag:\n    fn, name = load, 'safe_probe'\n"
            "else:\n    fn, name = str, 'legacy_app'\nfn(name)"
        ),
        "package-choice": "pkg = 'core' if flag else 'legacy_app'\nload('.child', package=pkg)",
        "rebound-target": (
            "flag = False\nflag = True\n"
            "target = 'legacy_app' if flag else 'safe_probe'\nload(target)"
        ),
        "rebound-package": (
            "flag = True\nflag = False\n"
            "pkg = 'core' if flag else 'legacy_app'\nload('.child', package=pkg)"
        ),
        "rebound-inline": (
            "flag = False\nflag = True\nload('legacy_app' if flag else 'safe_probe')"
        ),
        "overwritten-target": (
            "flag = False\nflag = True\ntarget = 'legacy_app' if flag else 'core'\n"
            "target = 'safe_probe'\nload(target)"
        ),
        "rebound": (
            "from typing import TYPE_CHECKING as flag\n"
            "fn = str if flag else load\n"
            "from builtins import str as flag\n"
            "name = 'legacy_app' if flag else 'safe_probe'\nfn(name)"
        ),
    }
)
# A finder observes the root CPython asks for, before any synthetic module
# can load. The child has no application checkout on sys.path.
_OBSERVER = """
import json
import sys

def deny_network(event: str, args: tuple[object, ...]) -> None:
    if event.startswith("socket."):
        raise RuntimeError("network denied")

sys.addaudithook(deny_network)
roots = {"core", "legacy_app", "safe_probe", "safe_probelegacy_app"}
assert roots.isdisjoint(sys.modules)
observed = []

class ObserveRoot:
    def find_spec(
        self, fullname: str, path: object = None, target: object = None
    ) -> None:
        if fullname in roots:
            observed.append(fullname)
            raise ModuleNotFoundError(name=fullname)
        return None

sys.meta_path.insert(0, ObserveRoot())
__package__ = "core"
flag = sys.argv[1] == "true"
try:
"""
_REPORT = """
except ModuleNotFoundError as exc:
    if observed != [exc.name]:
        raise
else:
    if observed:
        raise AssertionError("unexpected completed import")
assert roots.isdisjoint(sys.modules), "a probe target entered the child module cache"
print(json.dumps([sys.implementation.name, *sys.version_info[:2], observed]))
"""


def _observe(case: str, flag: bool) -> list[str]:
    program = _OBSERVER + textwrap.indent(_PRELUDE + _CASES[case], "    ") + _REPORT
    with tempfile.TemporaryDirectory() as empty:
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", program, str(flag).lower()],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            cwd=Path(empty),
            env={},
            close_fds=True,
            timeout=10,
            check=True,
        )
    implementation, major, minor, trace = json.loads(result.stdout)
    assert (implementation, major, minor) == ("cpython", *sys.version_info[:2])
    assert isinstance(trace, list) and all(isinstance(item, str) for item in trace)
    return trace


class TestPythonImportSemantics(unittest.TestCase):
    def _compare(self, case: str, *expected: str | None, unresolved: bool = False) -> None:
        """Keep runtime roots independent of guard predictions and diagnostic wording."""
        self.assertIn(len(expected), (1, 2))
        for flag, root in enumerate(expected):
            with self.subTest(case=case, flag=bool(flag)):
                self.assertEqual(_observe(case, bool(flag)), [] if root is None else [root])
        errors: list[str] = []
        categories: set[str] = set()
        guard._check_retired_import(_PRELUDE + _CASES[case], "core/consumer.py", errors, categories)
        if unresolved:
            self.assertEqual(categories, {"unresolved"}, case)
        else:
            self.assertEqual(categories, {"retired"} if "legacy_app" in expected else set(), case)
        self.assertEqual(bool(errors), bool(categories), case)

    def test_noncontributing_separator(self) -> None:
        for case in ("singleton-list", "singleton-tuple", "empty-list", "empty-tuple"):
            self._compare(case, "legacy_app")
        self._compare("singleton-safe", "safe_probe")

    def test_composed_targets(self) -> None:
        for case in (
            "inline-add",
            "assigned-add",
            "root-add",
            "root-format",
            "root-join",
            "root-separator",
        ):
            self._compare(case, "legacy_app", unresolved=True)
        for case in ("unused-separator", "empty-join"):
            self._compare(case, "safe_probe")
        for case in ("exact-add", "exact-format", "exact-join"):
            self._compare(case, "core")

    def test_ordinary_and_expanded_arguments(self) -> None:
        for case in ("ordinary", "star", "kwargs", "builtin-star"):
            self._compare(case, "legacy_app")
        for case in ("ordinary-safe", "expanded-safe", "builtin-kwargs"):
            self._compare(case, "safe_probe")

    def test_argument_evaluation_order(self) -> None:
        self._compare("earlier-write", "legacy_app")
        self._compare("later-write", "safe_probe")
        self._compare("no-write", "safe_probe")
        self._compare("inner-write", "legacy_app")
        self._compare("inner-safe", "safe_probelegacy_app")

    def test_overwritten_keyword_values(self) -> None:
        self._compare("overwritten-write", "legacy_app")
        self._compare("overwritten-safe", "safe_probe")

    def test_relative_names_and_levels(self) -> None:
        self._compare("relative", "legacy_app")
        self._compare("relative-safe", "core")
        self._compare("absolute-level", "legacy_app")
        self._compare("relative-level", "core")
        self._compare("relative-positional", "core")

    def test_shadowed_package_context(self) -> None:
        self._compare("shadowed-globals", "legacy_app", unresolved=True)

    def test_conditional_argument_writes(self) -> None:
        self._compare("condition-write", "legacy_app")
        self._compare("condition-safe", "safe_probe")
        self._compare("condition-empty", "safe_probe")
        self._compare("condition-later", "legacy_app")
        self._compare("condition-literal", "safe_probe")

    def test_nonliteral_level(self) -> None:
        self._compare("unknown-zero", "legacy_app", unresolved=True)
        self._compare("unknown-relative", "legacy_app", unresolved=True)
        self._compare("unknown-safe", "safe_probe")

    def test_explicit_package_context(self) -> None:
        self._compare("dict-relative", "legacy_app")
        self._compare("dict-safe", "core")
        self._compare("dict-absolute", "safe_probe")
        self._compare("dict-deep", "legacy_app")

    def test_rebound_target_of_known_loader(self) -> None:
        self._compare("rebound-target", "legacy_app", unresolved=True)
        self._compare("rebound-inline", "legacy_app", unresolved=True)
        self._compare("rebound-package", "legacy_app", unresolved=True)
        self._compare("overwritten-target", "safe_probe")

    def test_correlated_branches(self) -> None:
        self._compare("stable", None, "legacy_app")
        self._compare("correlated-safe", None, "safe_probe")
        self._compare("package-choice", "legacy_app", "core")

    def test_rebound_condition(self) -> None:
        self._compare("rebound", "legacy_app", unresolved=True)
        self._compare("shadowed-flag", "legacy_app", unresolved=True)
        self._compare("unrelated", None)
