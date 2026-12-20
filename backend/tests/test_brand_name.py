"""V0-02 guard: the old "cloudwaste" brand must not come back on a visible surface.

Scans what a user, a search engine or a reader of the public repository can see:
UI code and texts, SEO files, OpenAPI docstrings, e-mail settings, READMEs and
config examples. Internal specs under docs/ and server scripts under deployment/
are out of scope.

Infrastructure identifiers kept on purpose are listed in docs/BACKLOG.md
("Identifiants « cloudwaste » conservés"). Keep ALLOWED in sync with that list.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

SCANNED_DIRS = [
    "frontend/src",
    "frontend/public",
    "frontend/messages",
    "backend/app",
]
SCANNED_FILES = [
    "README.md",
    "backend/README.md",
    "frontend/README.md",
    ".env.example",
    ".env.prod.example",
    "backend/.env.example",
    "backend/.env.production.example",
    "docker-compose.yml",
    "deployment/docker-compose.prod.yml",
]
TEXT_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".json",
    ".txt",
    ".md",
    ".html",
    ".css",
    ".xml",
    ".yml",
    ".yaml",
    ".svg",
    ".webmanifest",
}

BRAND = re.compile(r"cloudwaste", re.IGNORECASE)

# Whitelist from docs/BACKLOG.md. Each pattern is removed from the line before
# the brand check, so anything else on the same line is still caught.
ALLOWED = [
    # Docker containers, network, volumes, Postgres credentials names
    re.compile(
        r"\bcloudwaste_(?:postgres|redis|backend|frontend|celery_worker|celery_beat"
        r"|nginx|network|encryption_key|dev_password|user|prod)\b"
    ),
    # Server directory
    re.compile(r"/opt/cloudwaste\b"),
    # localStorage key and npm package name
    re.compile(r"\bcloudwaste-onboarding\b"),
    re.compile(r"\bcloudwaste-frontend\b"),
    # Postgres database and user
    re.compile(r"://cloudwaste:"),
    re.compile(r":\d+/cloudwaste\b"),
    re.compile(r"\bPOSTGRES_(?:USER|DB)\s*[:=]\s*cloudwaste\b"),
    re.compile(r":-cloudwaste\}"),
    re.compile(r"-[Ud] cloudwaste\b"),
    re.compile(r"\*\*(?:User|Database):\*\* `cloudwaste`"),
]
# Celery application name, alone on its line in celery_app.py
ALLOWED_PER_FILE = {
    "backend/app/workers/celery_app.py": [re.compile(r'^\s*"cloudwaste",\s*$')],
}


def offending(line: str, rel_path: str = "") -> bool:
    """True when the line still shows the old brand once whitelisted identifiers are removed."""
    for pattern in ALLOWED_PER_FILE.get(rel_path, []):
        if pattern.search(line):
            return False
    for pattern in ALLOWED:
        line = pattern.sub("", line)
    return bool(BRAND.search(line))


def _scanned_paths() -> list[Path]:
    paths = [REPO_ROOT / f for f in SCANNED_FILES if (REPO_ROOT / f).is_file()]
    for d in SCANNED_DIRS:
        for p in sorted((REPO_ROOT / d).rglob("*")):
            if not p.is_file() or p.suffix not in TEXT_SUFFIXES:
                continue
            # Tests are not shipped and may name the old brand to guard against it
            if {"node_modules", "__tests__"} & set(p.parts) or ".test." in p.name:
                continue
            paths.append(p)
    return paths


@pytest.mark.parametrize(
    "line",
    [
        "support@cloudwaste.com",
        "const baseUrl = 'https://cloudwaste.com'",
        "# CloudWaste Backend",
        "User name: cloudwaste-scanner",
        "docker exec cloudwaste_postgres psql -U cloudwaste -d cloudwaste  # CloudWaste",
    ],
)
def test_checker_flags_brand(line):
    assert offending(line)


@pytest.mark.parametrize(
    "line",
    [
        "container_name: cloudwaste_postgres",
        "cd /opt/cloudwaste",
        'name: "cloudwaste-onboarding",',
        "DATABASE_URL=postgresql+asyncpg://cloudwaste:cloudwaste_dev_password@postgres:5432/cloudwaste",
        "POSTGRES_USER: ${POSTGRES_USER:-cloudwaste}",
        "Detect and eliminate cloud waste",
    ],
)
def test_checker_accepts_whitelisted_identifiers(line):
    assert not offending(line)


def test_no_old_brand_on_visible_surfaces():
    if not (REPO_ROOT / "frontend").is_dir():
        pytest.skip("Full repository checkout needed (frontend/ not found)")

    hits = []
    for path in _scanned_paths():
        rel = path.relative_to(REPO_ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if offending(line, rel):
                hits.append(f"{rel}:{number}: {line.strip()[:120]}")

    assert (
        not hits
    ), "Old brand 'cloudwaste' found outside the whitelist (docs/BACKLOG.md):\n" + "\n".join(hits)
