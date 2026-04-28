"""Role-based access control. CLAUDE.md §7.1 matrix is the contract.

Dev-mode bypass: when `settings.dev_auth_bypass` is True, `current_principal`
returns a synthetic dev user with all four roles, so the admin UI is usable
without configuring Entra ID.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Any

from fastapi import Depends, Request

from app.config import settings
from app.lib.errors import AuthError, ForbiddenError
from app.models.user import Role


class Action(StrEnum):
    VIEW_JOB_LIST = "view_job_list"
    VIEW_JOB_DETAIL = "view_job_detail"
    RETRY_JOB = "retry_job"
    RETRIM_CUSTOM = "retrim_custom"
    DELETE_JOB = "delete_job"
    VIEW_AUDIT = "view_audit"
    MANAGE_USERS = "manage_users"
    EDIT_CONFIG = "edit_config"
    ROTATE_API_KEYS = "rotate_api_keys"


_MATRIX: dict[Action, frozenset[Role]] = {
    Action.VIEW_JOB_LIST: frozenset({Role.EDITOR, Role.MANAGER, Role.BOSS, Role.ADMIN}),
    Action.VIEW_JOB_DETAIL: frozenset({Role.EDITOR, Role.MANAGER, Role.BOSS, Role.ADMIN}),
    Action.RETRY_JOB: frozenset({Role.EDITOR, Role.MANAGER, Role.ADMIN}),
    Action.RETRIM_CUSTOM: frozenset({Role.EDITOR, Role.MANAGER, Role.ADMIN}),
    Action.DELETE_JOB: frozenset({Role.MANAGER, Role.ADMIN}),
    Action.VIEW_AUDIT: frozenset({Role.MANAGER, Role.BOSS, Role.ADMIN}),
    Action.MANAGE_USERS: frozenset({Role.MANAGER, Role.ADMIN}),
    Action.EDIT_CONFIG: frozenset({Role.MANAGER, Role.ADMIN}),
    Action.ROTATE_API_KEYS: frozenset({Role.MANAGER, Role.ADMIN}),
}


_DEV_PRINCIPAL: dict[str, Any] = {
    "email": "dev@localhost",
    "name": "Dev User",
    "oid": "dev-oid",
    "roles": [r.value for r in Role],
}


def can(roles: list[Role], action: Action) -> bool:
    return any(r in _MATRIX[action] for r in roles)


def current_principal(request: Request) -> dict[str, Any]:
    if settings.dev_auth_bypass:
        return _DEV_PRINCIPAL
    principal = request.session.get("principal")
    if not principal:
        raise AuthError("not_authenticated")
    return principal  # type: ignore[no-any-return]


def require(action: Action) -> Callable[..., dict[str, Any]]:
    def _dep(principal: dict[str, Any] = Depends(current_principal)) -> dict[str, Any]:
        roles = [Role(r) for r in principal.get("roles", []) if isinstance(r, str)]
        if not can(roles, action):
            raise ForbiddenError(action.value)
        return principal

    return _dep
