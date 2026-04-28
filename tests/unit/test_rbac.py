"""RBAC matrix is the contract — every cell from CLAUDE.md §7.1 has a test."""

from __future__ import annotations

import pytest

from app.auth.rbac import Action, can
from app.models.user import Role

EDITOR = [Role.EDITOR]
MANAGER = [Role.MANAGER]
BOSS = [Role.BOSS]
ADMIN = [Role.ADMIN]
NONE: list[Role] = []


@pytest.mark.parametrize(
    "roles,action,expected",
    [
        (EDITOR, Action.VIEW_JOB_LIST, True),
        (EDITOR, Action.RETRY_JOB, True),
        (EDITOR, Action.DELETE_JOB, False),
        (EDITOR, Action.VIEW_AUDIT, False),
        (MANAGER, Action.DELETE_JOB, True),
        (MANAGER, Action.MANAGE_USERS, True),
        (BOSS, Action.VIEW_JOB_LIST, True),
        (BOSS, Action.RETRY_JOB, False),
        (BOSS, Action.DELETE_JOB, False),
        (BOSS, Action.VIEW_AUDIT, True),
        (ADMIN, Action.ROTATE_API_KEYS, True),
        (NONE, Action.VIEW_JOB_LIST, False),
    ],
)
def test_rbac_matrix(roles: list[Role], action: Action, expected: bool) -> None:
    assert can(roles, action) is expected
