"""Secret resolution: AWS Secrets Manager (prod) with env-var fallback.

CLAUDE.md §6: env vars take precedence; production additionally pulls from
AWS Secrets Manager. Local dev uses .env only.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.config import settings


@lru_cache(maxsize=128)
def get_secret(name: str) -> str | None:
    """Resolve `name` from env first, then Secrets Manager (prod only)."""
    if (env_value := os.environ.get(name.upper())) is not None:
        return env_value
    if not settings.is_production:
        return None
    return _fetch_from_secrets_manager(name)


def _fetch_from_secrets_manager(name: str) -> str | None:
    client = boto3.client("secretsmanager", region_name=settings.aws_region)
    secret_id = f"{settings.aws_secrets_prefix}{name}"
    try:
        resp = client.get_secret_value(SecretId=secret_id)
    except (BotoCoreError, ClientError):
        return None
    if "SecretString" in resp:
        value: Any = resp["SecretString"]
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict) and name in parsed:
                return str(parsed[name])
        except json.JSONDecodeError:
            pass
        return str(value)
    return None
