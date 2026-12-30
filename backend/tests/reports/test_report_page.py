"""The words and the page of the executive report (V1-03). No database."""

import re
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

import pytest
from pypdf import PdfReader

import app.checks.aws  # noqa: F401 - registers the controls
import app.checks.azure  # noqa: F401
from app.checks.aws import finops as aws_finops
from app.checks.azure import finops as azure_finops
from app.checks.engine import ControlSpec, registry
from app.domain.enums import Severity
from app.domain.money import Money
from app.domain.report import Month, MonthScore, ReportAction, ReportData, last_closed, pick_actions
from app.domain.score_history import ChangeReason
from app.reports.email import build_email
from app.reports.pdf import file_name, render_pdf
from app.reports.plain_language import PLAIN_CONTROLS
from app.reports.texts import describe, money

LOCALES = ("en", "fr")
ISSUED = date(2027, 1, 1)


def eur(amount: str) -> Money:
    return Money(Decimal(amount), "EUR")


def action(control: str = "AWS-14", saving: str | None = "159", **extra: object) -> ReportAction:
    values: dict[str, object] = {
        "control_id": control,
        "title_en": "Unattached EBS volume",
        "title_fr": "Volume EBS non attaché",
        "saving": eur(saving) if saving is not None else None,
        "closes": (Severity.MEDIUM,),
        "reversible": False,
        "resource": "vol-secret-1",
        "region": "eu-secret-3",
        "owner": "owner@secret.example",
    }
    return ReportAction(**{**values, **extra})  # type: ignore[arg-type]


DECEMBER = Month(2026, 12)
DATA = ReportData(
    month=DECEMBER,
    organization="Acme",
    is_demo=False,
    score=60,
    score_partial=False,
    checks_incomplete=False,
    scores=tuple(MonthScore(DECEMBER.shift(i - 5), 41 + i) for i in range(6)),
    delta=6,
    reason=ChangeReason.FINDINGS_RESOLVED,
    findings_resolved=3,
    new_findings=0,
    saved_total=eur("640"),
    saved_in_month=eur("212"),
    still_possible=eur("713"),
    flaws={Severity.CRITICAL: 3, Severity.HIGH: 1, Severity.MEDIUM: 2, Severity.LOW: 0},
    actions=(
        action("AWS-01", "0", closes=(Severity.CRITICAL,), reversible=True),
        action("AZ-01", "0", closes=(Severity.CRITICAL,), reversible=True),
        action(),
    ),
    fx_date=date(2026, 12, 31),
    providers=("aws", "azure"),
    accounts=2,
    last_scan=date(2026, 12, 31),
)


def read(pdf: bytes) -> tuple[int, str]:
    document = PdfReader(BytesIO(pdf))
    text = "\n".join(page.extract_text() for page in document.pages)
    return len(document.pages), text.replace("\u00a0", " ")


def test_months_and_periods() -> None:
    assert last_closed(datetime(2027, 1, 1, 7)) == DECEMBER
    assert Month.parse("2026-12") == DECEMBER and DECEMBER.period == "2026-12"
    assert (DECEMBER.start, DECEMBER.end) == (datetime(2026, 12, 1), datetime(2027, 1, 1))
    assert DECEMBER.shift(-12) == Month(2025, 12)


@pytest.mark.parametrize(
    ("ranked", "picked"),
    [
        ([0, 0, 0, 5, 9], [0, 0, 5]),  # the best ranked one that saves money, not the largest
        ([0, 7, 0, 5], [0, 7, 0]),
        ([0, 0, 0, 0], [0, 0, 0]),
        ([0, 0], [0, 0]),
        ([], []),
    ],
)
def test_one_action_brings_money_when_one_can(ranked: list[int], picked: list[int]) -> None:
    assert pick_actions(ranked, lambda saving: saving > 0) == picked


def test_every_control_has_plain_words_in_both_languages() -> None:
    finops = [
        value.id
        for module in (aws_finops, azure_finops)
        for value in vars(module).values()
        if isinstance(value, ControlSpec)
    ]
    controls = {*finops, *(check.spec.id for check in registry)}
    assert len(controls) == 50
    assert controls == set(PLAIN_CONTROLS)
    jargon = re.compile(
        r"\b(EBS|EC2|S3|RDS|IAM|MFA|SSH|RDP|VM|CPU|IP|DNS|bucket|snapshot|load balancer|CloudTrail"
        r"|GuardDuty|Lambda|Fargate|EKS|Spot|NAT|VPN|Redis|Cosmos|backend|provisioned)\b",
        re.IGNORECASE,
    )
    for control, plain in PLAIN_CONTROLS.items():
        for text in (plain.en, plain.fr):
            assert text.title and text.why.endswith("."), control
            assert not jargon.search(f"{text.title} {text.why}"), (control, text)


def test_the_page_says_what_the_mockup_says() -> None:
    pages, text = read(render_pdf(DATA, "fr", ISSUED))
    assert pages == 1
    for expected in (
        "Votre cloud en décembre 2026",
        "Établi le 1er janvier 2027",
        "+6 points depuis novembre",
        "Raison principale : 3 problèmes corrigés.",
        "1 353 € par mois identifiés depuis le début",
        "640 €",
        "dont 212 € en décembre",
        "soit environ 8 556 € par an",
        "Les 3 actions à mener en janvier",
        "vol-secret-1",
        "Ces 3 actions : 159 € par mois d'économies et 3 failles fermées, dont 2 critiques.",
    ):
        assert expected in text, expected
    assert "Démonstration" not in text

    pages, text = read(render_pdf(replace(DATA, is_demo=True), "en", ISSUED))
    assert pages == 1
    assert "Demonstration: made-up company and figures" in text
    assert "€1,353 a month identified since the start" in text
    assert file_name("2026-12", "fr", True) == "cutcosts-rapport-2026-12-demonstration.pdf"


@pytest.mark.parametrize("locale", LOCALES)
def test_the_worst_case_still_fits_one_page(locale: str) -> None:
    """Longest wording of every control, endless names, every warning at once."""
    endless = "W" * 400 + " <b>&amp;\n\u202e " + "nom très long " * 40
    longest = sorted(
        PLAIN_CONTROLS,
        key=lambda c: len(PLAIN_CONTROLS[c].text(locale).why),
        reverse=True,
    )[:3]
    data = replace(
        DATA,
        organization=endless,
        is_demo=True,
        delta=-88,
        score=100,
        score_partial=True,
        checks_incomplete=True,
        saved_total=eur("123456789"),
        saved_in_month=eur("123456789"),
        still_possible=eur("987654321"),
        flaws=dict.fromkeys(Severity, 12345),
        actions=tuple(
            action(c, "98765432", closes=(Severity.CRITICAL,) * 12, resource=endless, owner=endless)
            for c in longest
        ),
    )
    pages, _ = read(render_pdf(data, locale, ISSUED))
    assert pages == 1


@pytest.mark.parametrize("locale", LOCALES)
def test_an_empty_first_month_is_told_as_it_is(locale: str) -> None:
    data = replace(
        DATA,
        scores=(*(MonthScore(DECEMBER.shift(i - 5), None) for i in range(5)), DATA.scores[-1]),
        delta=None,
        reason=None,
        saved_total=eur("0"),
        saved_in_month=eur("0"),
        still_possible=eur("0"),
        flaws=dict.fromkeys(Severity, 0),
        actions=(),
        fx_date=None,
    )
    pages, text = read(render_pdf(data, locale, ISSUED))
    assert pages == 1
    assert ("Rien à faire en janvier" if locale == "fr" else "Nothing to do in January") in text
    assert ("Pas de comparaison" if locale == "fr" else "Nothing to compare") in text


@pytest.mark.parametrize("locale", LOCALES)
def test_a_missing_rate_is_said_and_never_guessed(locale: str) -> None:
    data = replace(
        DATA,
        saved_total=None,
        saved_in_month=None,
        still_possible=None,
        actions=(action(saving=None),),
    )
    text = describe(data, locale)
    assert text.saved == text.possible == ("Inconnu" if locale == "fr" else "Unknown")
    assert "€" not in text.headline
    assert read(render_pdf(data, locale, ISSUED))[0] == 1


def test_amounts_in_both_languages() -> None:
    assert money(eur("1353.4"), "fr") == "1\u00a0353\u00a0€"
    assert money(eur("1353.4"), "en") == "€1,353"
    assert money(Money(Decimal("12"), "CHF"), "en") == "12\u00a0CHF"
    assert money(eur("0.4"), "fr") == "moins de\u00a01\u00a0€"


@pytest.mark.parametrize("locale", LOCALES)
def test_the_email_names_no_resource(locale: str) -> None:
    email = build_email(
        DATA, locale, report_url="https://x.test/r", unsubscribe_url="https://x.test/u?token=T"
    )
    for part in (email.subject, email.html, email.text):
        assert "secret" not in part
        assert "EBS" not in part
    for part in (email.html, email.text):
        assert "https://x.test/r" in part and "https://x.test/u?token=T" in part
    # An unknown control falls back to its own title: still no resource.
    fallback = replace(DATA, actions=(action("NEW-99"),))
    assert "secret" not in build_email(fallback, locale, report_url="r", unsubscribe_url="u").html
