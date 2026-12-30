"""Application Configuration using Pydantic Settings."""

import os
from pathlib import Path
from typing import List
from urllib.parse import urlparse

from pydantic import EmailStr, PostgresDsn, RedisDsn, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def get_env_file() -> str:
    """
    Determine which .env file to load based on APP_ENV.

    Returns:
        Path to the .env file to load
    """
    app_env = os.getenv("APP_ENV", "development")
    base_dir = Path(__file__).parent.parent.parent  # backend/

    if app_env == "test":
        env_file = base_dir / ".env.test"
        if env_file.exists():
            return str(env_file)

    if app_env == "production":
        env_file = base_dir / ".env.production"
        if env_file.exists():
            return str(env_file)

    # Default to .env
    return str(base_dir / ".env")


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=get_env_file(),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "CutCosts"
    APP_ENV: str = "development"
    DEBUG: bool = True
    SECRET_KEY: str
    API_V1_PREFIX: str = "/api/v1"

    # Security
    ENCRYPTION_KEY: str
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    REFRESH_TOKEN_REMEMBER_ME_EXPIRE_DAYS: int = 30

    # Google OAuth
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/google/callback"

    # Database
    # Note: Using str instead of PostgresDsn to support SQLite for testing
    DATABASE_URL: str

    # Redis
    REDIS_URL: RedisDsn

    # Celery
    CELERY_BROKER_URL: RedisDsn
    CELERY_RESULT_BACKEND: RedisDsn

    # CORS
    ALLOWED_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    CORS_ALLOW_CREDENTIALS: bool = True
    CORS_MAX_AGE: int = 600  # Preflight cache duration in seconds

    # Email
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    EMAILS_FROM_EMAIL: str = ""  # Changed from EmailStr to str to accept empty values
    EMAILS_FROM_NAME: str = "CutCosts"

    # Email verification
    EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS: int = 168  # 7 days
    UNVERIFIED_ACCOUNT_CLEANUP_DAYS: int = 14  # Auto-delete after 14 days
    FRONTEND_URL: str = "http://localhost:3000"

    # Password reset
    PASSWORD_RESET_TOKEN_EXPIRE_HOURS: int = 1  # 1 hour (security best practice)

    # AWS (Optional - for testing)
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_DEFAULT_REGION: str = "eu-west-1"

    # AWS role-based connection (V0-04). CutCosts' own identity calls
    # sts:AssumeRole into each customer role. Its credentials come from the
    # standard AWS chain (env vars or instance role), never from the database.
    CUTCOSTS_AWS_PRINCIPAL_ARN: str = ""  # e.g. arn:aws:iam::123456789012:user/cutcosts-scanner
    AWS_ROLE_TEMPLATE_URL: str = ""  # public S3 URL of infra/aws/cutcosts-readonly-role.yaml
    AWS_ROLE_DEFAULT_NAME: str = "CutCostsReadOnlyRole"
    AWS_ROLE_STACK_NAME: str = "CutCostsReadOnly"
    AWS_ROLE_LAUNCH_REGION: str = "eu-west-3"

    # Azure connection without a customer secret (V1-10). CutCosts signs in with
    # its own certificate: a PEM file (certificate and private key) mounted
    # read-only, never in the database or the repository.
    CUTCOSTS_AZURE_CLIENT_ID: str = ""  # multi-tenant application of CutCosts
    CUTCOSTS_AZURE_CERTIFICATE_PATH: str = ""
    # Public address of this API, which serves the role template to the Azure
    # portal. Empty: same address as the website.
    CUTCOSTS_API_URL: str = ""

    # AWS SES (Optional - for cold email monitoring)
    AWS_SES_REGION: str = "eu-north-1"
    AWS_SES_ACCESS_KEY_ID: str = ""  # Optional, uses AWS_ACCESS_KEY_ID if empty
    AWS_SES_SECRET_ACCESS_KEY: str = ""  # Optional, uses AWS_SECRET_ACCESS_KEY if empty

    # AI Assistant (Anthropic)
    ANTHROPIC_API_KEY: str = ""
    CHAT_MAX_MESSAGES_PER_USER_PER_DAY: int = 50
    CHAT_CONTEXT_MAX_RESOURCES: int = 20
    CHAT_MODEL: str = "claude-haiku-4-5-20250818"

    # Error Tracking (Sentry)
    SENTRY_DSN: str = ""  # Sentry Data Source Name (URL from sentry.io dashboard)
    SENTRY_ENVIRONMENT: str = "development"  # development, staging, production
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1  # 10% of transactions for performance monitoring
    SENTRY_PROFILES_SAMPLE_RATE: float = 0.1  # 10% of transactions for profiling

    # Rate Limiting
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_AUTH_LOGIN: str = "5/minute"  # Login attempts (brute-force protection)
    RATE_LIMIT_AUTH_REGISTER: str = "3/minute"  # Registration (spam prevention)
    RATE_LIMIT_AUTH_REFRESH: str = "10/minute"  # Token refresh
    # Regions one scan visits at the same time (never twice the same one at once).
    SCAN_REGION_CONCURRENCY: int = 6
    RATE_LIMIT_SCANS: str = "10/minute"  # Cloud scans (resource-intensive)
    RATE_LIMIT_ADMIN: str = "50/minute"  # Admin endpoints
    RATE_LIMIT_API_DEFAULT: str = "100/minute"  # Default for all API endpoints

    # Stripe Payment
    STRIPE_SECRET_KEY: str = ""
    STRIPE_PUBLISHABLE_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    # Stripe Price ID of each paid plan, by plan name. Wins over the
    # subscription_plans.stripe_price_id column, so a price can be set per
    # environment (test mode on staging, live mode in production).
    STRIPE_PRICE_ID_STARTER: str = ""

    # Cloud providers that accept NEW connections, comma-separated.
    # Azure, GCP and Microsoft 365 are frozen until they connect without a
    # stored secret: existing accounts keep scanning, new ones are refused.
    ENABLED_PROVIDERS: str = "aws"

    # Vault of third-party tokens (infra/vault/README.md). The master key is a
    # file mounted by Docker, never an environment variable.
    VAULT_MASTER_KEY_PATH: str = "/run/cutcosts-vault/master.keys"
    # Services that accept a new token, e.g. "slack,openai". Empty = none.
    ENABLED_TOKEN_SERVICES: str = ""

    # Slack application of CutCosts (infra/slack/README.md). Empty = no Slack.
    SLACK_CLIENT_ID: str = ""
    SLACK_CLIENT_SECRET: str = ""

    # Staging only: mark new accounts as verified at signup (staging sends no
    # email). Ignored when APP_ENV is production.
    AUTO_VERIFY_EMAILS: bool = False

    @property
    def auto_verify_emails(self) -> bool:
        return self.AUTO_VERIFY_EMAILS and self.APP_ENV != "production"

    @property
    def enabled_providers(self) -> frozenset[str]:
        """Providers that accept new connections."""
        return frozenset(
            item.strip().lower() for item in self.ENABLED_PROVIDERS.split(",") if item.strip()
        )

    @property
    def enabled_token_services(self) -> frozenset[str]:
        """Third-party services that accept a new token."""
        return frozenset(
            item.strip().lower() for item in self.ENABLED_TOKEN_SERVICES.split(",") if item.strip()
        )

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_allowed_origins(cls, v: str | List[str]) -> List[str]:
        """Parse allowed origins from string or list."""
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",")]
        return v

    @field_validator("ALLOWED_ORIGINS", mode="after")
    @classmethod
    def validate_cors_origins(cls, origins: List[str], info) -> List[str]:
        """
        Validate CORS origins for security.

        Security rules:
        1. No wildcards ("*", "http://*", etc.)
        2. Valid URL format (scheme://host[:port])
        3. In production: HTTPS only (except localhost/127.0.0.1)
        4. No empty or whitespace-only origins

        Args:
            origins: List of origin URLs to validate
            info: ValidationInfo containing other field values

        Returns:
            Validated list of origins

        Raises:
            ValueError: If any origin violates security rules
        """
        if not origins:
            raise ValueError("ALLOWED_ORIGINS cannot be empty. At least one origin must be specified.")

        # Get APP_ENV from the validation context
        app_env = info.data.get("APP_ENV", "development")
        # Staging is public too: same HTTPS rule as production.
        is_production = app_env in ("production", "staging")

        validated_origins = []

        for origin in origins:
            origin = origin.strip()

            # Rule 1: No empty origins
            if not origin:
                raise ValueError("CORS origin cannot be empty or whitespace-only")

            # Rule 2: No wildcards
            if "*" in origin:
                raise ValueError(
                    f"CORS origin '{origin}' contains wildcard '*'. "
                    "Wildcards are not allowed for security reasons. "
                    "Specify exact domains instead."
                )

            # Rule 3: Valid URL format
            try:
                parsed = urlparse(origin)
            except Exception as e:
                raise ValueError(f"CORS origin '{origin}' is not a valid URL: {e}")

            if not parsed.scheme:
                raise ValueError(
                    f"CORS origin '{origin}' must include scheme (http:// or https://). "
                    f"Example: https://cutcosts.tech"
                )

            if not parsed.netloc:
                raise ValueError(
                    f"CORS origin '{origin}' must include hostname. "
                    f"Example: https://cutcosts.tech"
                )

            # Rule 4: Production must use HTTPS (except localhost)
            if is_production:
                is_localhost = parsed.netloc.startswith("localhost") or parsed.netloc.startswith("127.0.0.1")

                if parsed.scheme != "https" and not is_localhost:
                    raise ValueError(
                        f"CORS origin '{origin}' must use HTTPS in production. "
                        f"HTTP is only allowed for localhost/127.0.0.1. "
                        f"Change to: https://{parsed.netloc}"
                    )

            validated_origins.append(origin)

        return validated_origins


# Create global settings instance
settings = Settings()  # type: ignore


def stripe_price_id_for(plan_name: str) -> str:
    """Stripe Price ID configured in the environment for a plan, or ""."""
    return getattr(settings, f"STRIPE_PRICE_ID_{plan_name.upper()}", "") or ""
