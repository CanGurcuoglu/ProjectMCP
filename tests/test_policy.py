import pytest

from erp_mcp import policy


def test_viewer_cannot_request_actions():
    assert not policy.is_allowed("viewer", "actions:request")


def test_unknown_role_has_no_permissions():
    assert policy.permissions_for("hacker") == set()
    with pytest.raises(policy.PermissionDenied):
        policy.require("hacker", "orders:read")


def test_only_manager_can_approve():
    approvers = [r for r in policy.ROLE_PERMISSIONS if policy.is_allowed(r, "actions:approve")]
    assert approvers == ["manager"]


def test_operator_can_request_but_not_approve():
    assert policy.is_allowed("operator", "actions:request")
    assert not policy.is_allowed("operator", "actions:approve")


def test_every_role_can_read_policies():
    assert all(policy.is_allowed(role, "policies:read") for role in policy.ROLE_PERMISSIONS)
