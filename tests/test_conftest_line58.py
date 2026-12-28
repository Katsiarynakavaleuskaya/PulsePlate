"""
Specific test to ensure line 58 (yield statement) in reset_sys_modules fixture is covered.
"""

import sys
from types import ModuleType

import pytest
from fastapi.testclient import TestClient

from tests._route_patch import find_route_endpoint


def test_cover_yield_statement_line58(reset_sys_modules):
    """Test that specifically covers line 58 - the yield statement."""
    # This test uses the reset_sys_modules fixture as a function parameter
    # which should ensure that line 58 (the yield statement) is executed
    assert reset_sys_modules is None


class TestConftestLine58:
    """Test class to ensure line 58 coverage."""

    def test_reset_sys_modules_fixture_usage(self, reset_sys_modules):
        """Test using reset_sys_modules fixture to cover line 58."""
        # Using the fixture as a method parameter should cover line 58
        assert reset_sys_modules is None

    def test_multiple_fixture_usage_for_coverage(
        self, test_client: TestClient, request: pytest.FixtureRequest
    ) -> None:
        """Snapshot the VIP owner only after the managed client registers its routes."""
        assert test_client is not None
        owner = sys.modules.get("app.routers.vip")
        assert owner is not None

        def assert_vip_owner() -> None:
            assert sys.modules.get("app.routers.vip") is owner
            for path, endpoint in (
                ("/api/v1/vip/auto-repair/weekly", owner.auto_repair_weekly_plan),
                ("/api/v1/vip/menu/weekly/plan", owner.weekly_menu_plan),
            ):
                registered = find_route_endpoint(app=test_client.app, path=path, method="POST")
                assert registered is endpoint

        # Pytest runs the dynamically requested fixture's teardown before this check.
        request.addfinalizer(assert_vip_owner)
        assert request.getfixturevalue("reset_sys_modules") is None
        assert_vip_owner()

    def test_fixture_with_module_manipulation(
        self, reset_sys_modules: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Restore unrelated module state independently of the VIP-only fixture."""
        test_module = "app.line58_test"
        missing = object()
        original = sys.modules.get(test_module, missing)
        replacement = ModuleType(test_module)
        with monkeypatch.context() as scoped:
            scoped.setitem(sys.modules, test_module, replacement)
            assert sys.modules[test_module] is replacement
        assert sys.modules.get(test_module, missing) is original
        assert reset_sys_modules is None
