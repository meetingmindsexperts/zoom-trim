"""Application configuration. Fail fast at boot if anything is missing.

Resolution order (highest precedence first):
    1. Environment variables
    2. AWS Secrets Manager (production only)
    3. .env (development only)

Dev-mode bypass: when APP_ENV=development AND OIDC is not configured AND
TRIGGER_HMAC_SECRET is left at the placeholder, the admin UI auto-logs in as
a dev principal with all roles, and POST /jobs/fetch accepts unsigned calls.
This is purely a local-development convenience. Staging/prod always require
real auth — see `validate_consistency`.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_BYPASS_PLACEHOLDER = "dev-no-auth"


class AppEnv(StrEnum):
    development = "development"
    staging = "staging"
    production = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- App -----------------------------------------------------------------
    app_env: AppEnv = AppEnv.development
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    port: int = 8080
    public_base_url: AnyHttpUrl = Field(default=AnyHttpUrl("http://localhost:8080"))
    session_secret_key: SecretStr = SecretStr("dev-session-secret-change-me-32bytes")
    scratch_dir: str = "/var/lib/zoom-trim/scratch"
    output_dir: str = "/var/lib/zoom-trim/output"
    max_recording_bytes: int = 21_474_836_480  # 20 GB hard limit
    trim_timeout_seconds: int = 3600

    # --- Database / Cache ----------------------------------------------------
    database_url: SecretStr
    redis_url: SecretStr

    # --- Zoom (Server-to-Server OAuth) — REQUIRED to run anything useful ----
    zoom_s2s_account_id: SecretStr
    zoom_s2s_client_id: SecretStr
    zoom_s2s_client_secret: SecretStr
    zoom_preferred_file_types: tuple[str, ...] = (
        "shared_screen_with_speaker_view",
        "speaker_view",
        "shared_screen",
        # Gallery-view fallbacks for panel discussions (CLAUDE.md §17): some
        # meetings don't enable speaker view at all, in which case we'd
        # otherwise skip the meeting and have nothing to trim.
        "shared_screen_with_gallery_view",
        "gallery_view",
    )
    # Secret Token from Zoom Marketplace > Webhooks tab. Required only if you
    # register the /webhooks/zoom endpoint with Zoom; otherwise leave unset and
    # use /jobs/fetch instead.
    zoom_webhook_secret_token: SecretStr | None = None

    # --- Entra ID OIDC (admin UI) — OPTIONAL in development -----------------
    oidc_tenant_id: SecretStr | None = None
    oidc_client_id: SecretStr | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_redirect_uri: AnyHttpUrl = Field(
        default=AnyHttpUrl("http://localhost:8080/admin/auth/callback")
    )
    entra_group_editor: str = ""
    entra_group_manager: str = ""
    entra_group_boss: str = ""
    entra_group_admin: str = ""

    # --- Trigger HMAC (for cron / scheduler) — OPTIONAL in development ------
    trigger_hmac_secret: SecretStr = SecretStr(DEV_BYPASS_PLACEHOLDER)

    # --- AWS -----------------------------------------------------------------
    aws_region: str = "ap-south-1"
    aws_secrets_prefix: str = "zoom-trim/prod/"

    # --- Observability -------------------------------------------------------
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "zoom-trim"
    prometheus_metrics_path: str = "/metrics"

    @field_validator("log_level")
    @classmethod
    def _debug_only_in_dev(cls, v: str, info: object) -> str:
        return v

    # ------------------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.app_env == AppEnv.production

    @property
    def is_development(self) -> bool:
        return self.app_env == AppEnv.development

    @property
    def oidc_configured(self) -> bool:
        # Empty values in .env load as empty SecretStr / "", not None — treat
        # those as "unconfigured" so dev-bypass kicks in when keys are blank.
        cid = self.oidc_client_id.get_secret_value() if self.oidc_client_id else ""
        csec = self.oidc_client_secret.get_secret_value() if self.oidc_client_secret else ""
        return bool(cid) and bool(csec)

    @property
    def hmac_configured(self) -> bool:
        return self.trigger_hmac_secret.get_secret_value() != DEV_BYPASS_PLACEHOLDER

    @property
    def dev_auth_bypass(self) -> bool:
        """True iff we should skip OIDC and HMAC checks (dev convenience)."""
        return self.is_development and not self.oidc_configured and not self.hmac_configured

    def validate_consistency(self) -> None:
        if self.app_env != AppEnv.development and self.log_level == "DEBUG":
            raise ValueError("LOG_LEVEL=DEBUG is forbidden outside development.")
        if self.app_env != AppEnv.development:
            # Staging & production must have real auth.
            if not self.oidc_configured:
                raise ValueError("OIDC_* must be set in staging/production.")
            if not self.hmac_configured:
                raise ValueError("TRIGGER_HMAC_SECRET must be set in staging/production.")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings()  # type: ignore[call-arg]
    s.validate_consistency()
    return s


settings = get_settings()
