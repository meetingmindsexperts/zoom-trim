"""Entra ID OIDC for the admin UI (lazy-registered).

Optional in development: when `settings.oidc_configured` is False the OAuth
client is never built, and admin routes use the dev-bypass principal instead.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from authlib.integrations.starlette_client import OAuth
from starlette.requests import Request

from app.config import settings
from app.lib.errors import AuthError
from app.models.user import Role


@lru_cache(maxsize=1)
def _oauth() -> OAuth:
    if not settings.oidc_configured:
        raise AuthError("oidc_not_configured")
    assert settings.oidc_tenant_id is not None
    assert settings.oidc_client_id is not None
    assert settings.oidc_client_secret is not None

    oauth = OAuth()
    oauth.register(
        name="entra",
        client_id=settings.oidc_client_id.get_secret_value(),
        client_secret=settings.oidc_client_secret.get_secret_value(),
        server_metadata_url=(
            f"https://login.microsoftonline.com/{settings.oidc_tenant_id.get_secret_value()}"
            "/v2.0/.well-known/openid-configuration"
        ),
        client_kwargs={"scope": "openid profile email"},
    )
    return oauth


def _group_to_role_map() -> dict[str, Role]:
    return {
        settings.entra_group_admin: Role.ADMIN,
        settings.entra_group_manager: Role.MANAGER,
        settings.entra_group_editor: Role.EDITOR,
        settings.entra_group_boss: Role.BOSS,
    }


def roles_from_claims(claims: dict[str, Any]) -> list[Role]:
    """Map Entra group OIDs in `groups` claim to internal roles."""
    groups = claims.get("groups") or []
    if not isinstance(groups, list):
        return []
    mapping = _group_to_role_map()
    return sorted({mapping[g] for g in groups if g and g in mapping})


async def login_redirect(request: Request) -> Any:
    return await _oauth().entra.authorize_redirect(request, str(settings.oidc_redirect_uri))


async def handle_callback(request: Request) -> dict[str, Any]:
    token = await _oauth().entra.authorize_access_token(request)
    userinfo: dict[str, Any] = token.get("userinfo") or {}
    return userinfo
