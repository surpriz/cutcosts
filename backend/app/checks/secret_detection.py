"""Tell whether a configuration variable holds a secret in plain text.

Shared by the controls of every cloud. The value is read in memory and only a
fixed label comes out: no value, no fragment, no hash, no length.
"""

import re

# Recognisable secret formats, checked on the value. Order matters: the more
# specific pattern wins (an Anthropic key also looks like a generic "sk-" key).
_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{22,})\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("stripe_secret_key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{16,}")),
    ("anthropic_api_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("azure_account_key", re.compile(r"\b(?:AccountKey|SharedAccessKey)=[A-Za-z0-9+/]{40,}={0,2}")),
    ("password_in_connection_string", re.compile(r"(?i)(?:^|;)\s*(?:password|pwd)\s*=\s*[^;\s]+")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    # Empty user allowed: redis://:password@host is the usual Redis form.
    ("password_in_url", re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s:/@]*:[^\s@/]+@")),
)

# Words in a variable name that announce a secret.
_SECRET_WORDS = frozenset(
    {"PASSWORD", "PASSWD", "PWD", "SECRET", "TOKEN", "APIKEY", "CREDENTIAL", "CREDENTIALS"}
)
_SECRET_PAIRS = frozenset(
    {("API", "KEY"), ("PRIVATE", "KEY"), ("ACCESS", "KEY"), ("SECRET", "KEY"), ("AUTH", "KEY")}
)
# ...unless the name says it holds a pointer or a setting, not the secret.
_NOT_A_SECRET_SUFFIXES = frozenset(
    {
        "ARN",
        "NAME",
        "ID",
        "PATH",
        "PARAM",
        "PARAMETER",
        "TTL",
        "EXPIRY",
        "EXPIRATION",
        "TIMEOUT",
        "LENGTH",
        "URL",
        "ENDPOINT",
        "HEADER",
        "FILE",
        "REGION",
        "TYPE",
        "ENABLED",
    }
)
# Values that point to a secret store instead of holding the secret.
_REFERENCE_PREFIXES = ("arn:", "{{resolve:", "${", "ssm:", "secretsmanager:", "/")
_HARMLESS_VALUES = frozenset({"true", "false", "none", "null", "undefined", "changeme"})
_MIN_SECRET_LENGTH = 8


def safe_name(text: str) -> str:
    """Placeholder-safe form of a customer-supplied name."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text)


def _name_label(name: str) -> str | None:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", name.upper()) if w]
    if not words or words[-1] in _NOT_A_SECRET_SUFFIXES:
        return None
    for word in words:
        if word in _SECRET_WORDS:
            return f"name:{word.lower()}"
    for pair in zip(words, words[1:], strict=False):
        if pair in _SECRET_PAIRS:
            return f"name:{pair[0].lower()}_{pair[1].lower()}"
    return None


def _looks_like_a_value(value: str) -> bool:
    stripped = value.strip()
    return (
        len(stripped) >= _MIN_SECRET_LENGTH
        and not stripped.isdigit()
        and stripped.lower() not in _HARMLESS_VALUES
        and not stripped.startswith(_REFERENCE_PREFIXES)
        and ".vault.azure.net" not in stripped.lower()
    )


def detect_secret(name: str, value: str) -> str | None:
    """Label of the pattern that makes this variable a plain-text secret.

    Returns only a fixed label (e.g. ``aws_access_key_id``, ``name:password``):
    never anything derived from the value.
    """
    for label, pattern in _VALUE_PATTERNS:
        if pattern.search(value):
            return label
    name_label = _name_label(name)
    if name_label and _looks_like_a_value(value):
        return name_label
    return None
