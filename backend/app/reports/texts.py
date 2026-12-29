"""Every sentence of the executive report, in English and in French (V1-03).

``describe`` turns figures into words once, for the PDF and for the email.
What names a resource sits in ``ActionText.technical`` only: the email never
reads it.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.domain.enums import Severity
from app.domain.money import Money
from app.domain.report import Month, ReportAction, ReportData
from app.domain.score_history import ChangeReason
from app.reports.plain_language import plain_text

NBSP = "\u00a0"
_ONE = Decimal("1")

_MONTHS = {
    "en": (
        "January February March April May June July August September October November December"
    ).split(),
    "fr": (
        "janvier février mars avril mai juin juillet août septembre octobre novembre décembre"
    ).split(),
}
_SHORT_MONTHS = {
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
    "fr": "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.".split(),
}
_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}
_SEVERITIES = {
    "en": {
        Severity.CRITICAL: ("critical", "critical"),
        Severity.HIGH: ("high", "high"),
        Severity.MEDIUM: ("medium", "medium"),
        Severity.LOW: ("low", "low"),
    },
    "fr": {
        Severity.CRITICAL: ("critique", "critiques"),
        Severity.HIGH: ("élevée", "élevées"),
        Severity.MEDIUM: ("moyenne", "moyennes"),
        Severity.LOW: ("faible", "faibles"),
    },
}
_DEADLINES = {
    "en": {
        Severity.CRITICAL: "close within 7 days",
        Severity.HIGH: "close this month",
        Severity.MEDIUM: "to be planned",
        Severity.LOW: "when possible",
    },
    "fr": {
        Severity.CRITICAL: "à fermer sous 7 jours",
        Severity.HIGH: "à fermer ce mois-ci",
        Severity.MEDIUM: "à planifier",
        Severity.LOW: "quand c'est possible",
    },
}
_PROVIDERS = {"aws": "AWS", "azure": "Azure"}


@dataclass(frozen=True)
class SeverityText:
    severity: Severity
    count: int
    label: str
    deadline: str


@dataclass(frozen=True)
class ActionText:
    title: str
    why: str
    # What it brings: the main line, then a detail.
    gain: str
    gain_detail: str
    saves_money: bool
    # Names the resource: PDF only.
    technical: str


@dataclass(frozen=True)
class ReportText:
    locale: str
    demo: str | None
    title: str
    headline: str
    score_title: str
    out_of: str
    change: str
    reason: str
    months: tuple[tuple[str, int | None], ...]
    savings_title: str
    identified: str
    saved: str
    saved_label: str
    saved_detail: str
    possible: str
    possible_label: str
    possible_detail: str
    flaws_title: str
    flaws_note: str
    flaws: tuple[SeverityText, ...]
    actions_title: str
    actions: tuple[ActionText, ...]
    total: str
    notes: tuple[str, ...]


def month_name(month: Month, locale: str) -> str:
    return _MONTHS[locale][month.month - 1]


def month_and_year(month: Month, locale: str) -> str:
    return f"{month_name(month, locale)} {month.year}"


def full_date(day: date, locale: str) -> str:
    number = "1er" if locale == "fr" and day.day == 1 else str(day.day)
    return f"{number}{NBSP}{_MONTHS[locale][day.month - 1]}{NBSP}{day.year}"


def _whole(amount: Decimal) -> Decimal:
    return amount.quantize(_ONE, rounding=ROUND_HALF_UP)


def money(value: Money, locale: str) -> str:
    """Whole units: an executive does not need the cents."""
    if 0 < value.amount < 1:
        prefix = f"moins de{NBSP}" if locale == "fr" else f"under{NBSP}"
        return prefix + money(Money(_ONE, value.currency), locale)
    digits = f"{_whole(value.amount):,}"
    symbol = _SYMBOLS.get(value.currency)
    if locale == "fr":
        return f"{digits.replace(',', NBSP)}{NBSP}{symbol or value.currency}"
    return f"{symbol}{digits}" if symbol else f"{digits}{NBSP}{value.currency}"


def _flaws(count: int, locale: str) -> str:
    word = "faille" if locale == "fr" else "flaw"
    return f"{count}{NBSP}{word}{'s' if count > 1 else ''}"


def _severity(severity: Severity, count: int, locale: str) -> str:
    # French uses the singular for zero.
    return _SEVERITIES[locale][severity][1 if count > 1 else 0]


def _headline(data: ReportData, fr: bool) -> str:
    locale = "fr" if fr else "en"
    points = abs(data.delta or 0)
    if data.delta is None:
        opening = (
            f"Votre score de santé est de {data.score} sur 100."
            if fr
            else f"Your health score is {data.score} out of 100."
        )
    elif data.delta > 0:
        opening = (
            f"Votre cloud va mieux : {points} point{'s' if points > 1 else ''} de plus."
            if fr
            else f"Your cloud is in better shape: up {points} point{'s' if points > 1 else ''}."
        )
    elif data.delta < 0:
        opening = (
            f"Votre score a baissé de {points} point{'s' if points > 1 else ''}."
            if fr
            else f"Your score dropped by {points} point{'s' if points > 1 else ''}."
        )
    else:
        opening = "Votre score n'a pas bougé." if fr else "Your score did not move."

    critical = data.flaws[Severity.CRITICAL]
    possible = data.still_possible
    flaws = f"{_flaws(critical, locale)}{NBSP}{_severity(Severity.CRITICAL, critical, locale)}"
    if not fr:
        flaws = f"{critical}{NBSP}critical{NBSP}flaw{'s' if critical > 1 else ''}"
    if possible is not None and possible.amount > 0:
        amount = money(possible, locale)
        if critical:
            rest = (
                f"Il reste {amount} par mois à récupérer et {flaws} à fermer."
                if fr
                else f"{amount} a month is still there to save, "
                f"and {flaws} {'are' if critical > 1 else 'is'} open."
            )
        else:
            rest = (
                f"Il reste {amount} par mois à récupérer. Aucune faille critique."
                if fr
                else f"{amount} a month is still there to save. No critical flaw."
            )
    elif critical:
        rest = (
            f"Il reste {flaws} à fermer."
            if fr
            else f"{flaws} {'are' if critical > 1 else 'is'} still open."
        )
    else:
        rest = "Aucune faille critique ouverte." if fr else "No critical flaw is open."
    return f"{opening} {rest}"


def _change(data: ReportData, fr: bool) -> tuple[str, str]:
    """The move since the month before, then its main reason."""
    before = month_name(data.month.shift(-1), "fr" if fr else "en")
    if data.delta is None:
        text = f"Pas de comparaison avec {before}" if fr else f"Nothing to compare with {before}"
        return text, ""
    if data.delta == 0:
        return (f"Stable depuis {before}" if fr else f"Unchanged since {before}"), ""
    plural = "s" if abs(data.delta) > 1 else ""
    change = f"{data.delta:+d} point{plural} {'depuis' if fr else 'since'} {before}"

    resolved, new = data.findings_resolved, data.new_findings
    if data.reason is ChangeReason.FINDINGS_RESOLVED:
        s = "s" if resolved > 1 else ""
        why = f"{resolved} problème{s} corrigé{s}" if fr else f"{resolved} problem{s} fixed"
    elif data.reason is ChangeReason.NEW_FINDINGS:
        s = "s" if new > 1 else ""
        if fr:
            why = f"{new} {'nouveaux problèmes' if new > 1 else 'nouveau problème'}"
        else:
            why = f"{new} new problem{s}"
    elif data.reason is ChangeReason.SAVINGS_REALIZED:
        why = "dépenses inutiles supprimées" if fr else "wasted spending is gone"
    else:
        return change, "Pas de raison principale." if fr else "No single main reason."
    return change, f"Raison principale : {why}." if fr else f"Main reason: {why}."


def _action(action: ReportAction, fr: bool) -> ActionText:
    locale = "fr" if fr else "en"
    plain = plain_text(action.control_id, locale, action.title_en, action.title_fr)
    why = plain.why
    if not action.reversible:
        why += " Action définitive : à vérifier avant." if fr else " This is final: check first."

    count = len(action.closes)
    verb = "Ferme" if fr else "Closes"
    saves = action.saving is not None and action.saving.amount > 0
    if saves and action.saving is not None:
        gain = f"{money(action.saving, locale)} {'par mois' if fr else 'a month'}"
    elif action.saving is None:
        gain = "Économie à chiffrer" if fr else "Saving not known yet"
    else:
        gain = f"{verb} {_flaws(count, locale)}"
    detail = ""
    if count:
        order = list(Severity)
        worst = min(action.closes, key=order.index)
        label = _severity(worst, 1, locale)
        if gain.startswith(verb):
            detail = label
        elif count == 1:
            detail = f"et ferme 1 faille {label}" if fr else f"and closes 1 {label} flaw"
        else:
            detail = f"et ferme {count} failles" if fr else f"and closes {count} flaws"

    parts = [action.title_fr if fr else action.title_en, action.resource, action.region]
    technical = ", ".join(part for part in parts if part)
    if action.owner:
        label = f"Responsable{NBSP}:" if fr else "Owner:"
        technical += f". {label}{NBSP}{action.owner}"
    technical = ("Pour l'équipe technique : " if fr else "For the technical team: ") + technical
    return ActionText(plain.title, why.strip(), gain, detail, saves, technical)


def _actions_title(data: ReportData, fr: bool) -> str:
    following = month_name(data.month.shift(1), "fr" if fr else "en")
    count = len(data.actions)
    if count == 0:
        return f"Rien à faire en {following}" if fr else f"Nothing to do in {following}"
    if count == 1:
        return f"L'action à mener en {following}" if fr else f"The action for {following}"
    if fr:
        return f"Les {count} actions à mener en {following}"
    return f"The {count} actions for {following}"


def _total(data: ReportData, fr: bool) -> str:
    """What the actions bring together, or nothing when there is only one."""
    if len(data.actions) < 2:
        return ""
    locale = "fr" if fr else "en"
    amounts = [a.saving for a in data.actions if a.saving is not None and a.saving.amount > 0]
    closed = [severity for a in data.actions for severity in a.closes]
    critical = closed.count(Severity.CRITICAL)
    parts = []
    if amounts:
        total = sum((amount.amount for amount in amounts), Decimal("0"))
        text = money(Money(total, amounts[0].currency), locale)
        parts.append(f"{text} par mois d'économies" if fr else f"{text} a month saved")
    if closed:
        s = "s" if len(closed) > 1 else ""
        flaws = f"{_flaws(len(closed), locale)} {'fermée' + s if fr else 'closed'}"
        if critical:
            flaws += (
                f", dont {critical} critique{'s' if critical > 1 else ''}"
                if fr
                else f", {critical} of them critical"
            )
        parts.append(flaws)
    if not parts:
        return ""
    lead = f"Ces {len(data.actions)} actions : " if fr else f"These {len(data.actions)} actions: "
    return lead + (" et " if fr else " and ").join(parts) + "."


def _notes(data: ReportData, fr: bool) -> tuple[str, ...]:
    locale = "fr" if fr else "en"
    score = (
        "Le score va de 0 à 100. Il baisse avec les failles ouvertes et avec la part de la "
        "facture dépensée pour rien. 100 : rien à signaler."
        if fr
        else "The score goes from 0 to 100. It drops with open flaws and with the share of the "
        "bill spent for nothing. 100 means nothing to report."
    )
    if data.score_partial:
        score += (
            " Facture cloud inconnue : les dépenses inutiles ne sont pas comptées dans ce score."
            if fr
            else " The cloud bill is unknown: wasted spending is not counted in this score."
        )
    if data.checks_incomplete:
        score += (
            " Des contrôles n'ont pas pu tourner : le vrai score peut être plus bas."
            if fr
            else " Some checks could not run: the real score may be lower."
        )
    savings = (
        "Une économie est comptée comme réalisée quand un scan ne retrouve plus la dépense."
        if fr
        else "A saving counts as made once a scan no longer finds the cost."
    )
    if data.fx_date is not None:
        day = full_date(data.fx_date, locale)
        savings += (
            f" Montants convertis au taux de la Banque centrale européenne du {day}."
            if fr
            else f" Amounts converted at the European Central Bank rate of {day}."
        )
    providers = ", ".join(_PROVIDERS.get(p, p) for p in data.providers)
    scan = full_date(data.last_scan, locale)
    scope = (
        f"Comptes analysés : {data.accounts} ({providers}). Score du {scan}."
        if fr
        else f"Accounts covered: {data.accounts} ({providers}). Score of {scan}."
    )
    return (score, savings, scope)


def describe(data: ReportData, locale: str) -> ReportText:
    fr = locale == "fr"
    unknown = "Inconnu" if fr else "Unknown"
    missing_rate = "il manque un taux de change" if fr else "an exchange rate is missing"
    per_month = "par mois" if fr else "a month"
    change, reason = _change(data, fr)
    month = month_name(data.month, locale)

    saved, in_month, possible = data.saved_total, data.saved_in_month, data.still_possible
    identified = missing_rate.capitalize()
    if saved is not None and possible is not None:
        # Sum of the two figures as shown, so the page always adds up.
        total = Money(_whole(saved.amount) + _whole(possible.amount), saved.currency)
        identified = (
            f"{money(total, locale)} par mois identifiés depuis le début"
            if fr
            else f"{money(total, locale)} a month identified since the start"
        )
    saved_detail = missing_rate
    if in_month is not None:
        text = money(in_month, locale)
        saved_detail = f"dont {text} en {month}" if fr else f"{text} of it in {month}"
    possible_detail = missing_rate
    if possible is not None:
        year = money(Money(possible.amount * 12, possible.currency), locale)
        possible_detail = f"soit environ {year} par an" if fr else f"about {year} a year"

    return ReportText(
        locale=locale,
        demo=(
            (
                ("Démonstration : entreprise et chiffres fictifs")
                if fr
                else "Demonstration: made-up company and figures"
            )
            if data.is_demo
            else None
        ),
        title=("Votre cloud en " if fr else "Your cloud in ") + month_and_year(data.month, locale),
        headline=_headline(data, fr),
        score_title="Score de santé" if fr else "Health score",
        out_of="sur 100" if fr else "out of 100",
        change=change,
        reason=reason,
        months=tuple(
            (_SHORT_MONTHS[locale][point.month.month - 1], point.score) for point in data.scores
        ),
        savings_title="Économies" if fr else "Savings",
        identified=identified,
        saved=money(saved, locale) if saved is not None else unknown,
        saved_label=f"{per_month}, " + ("déjà réalisés" if fr else "already saved"),
        saved_detail=saved_detail,
        possible=money(possible, locale) if possible is not None else unknown,
        possible_label=f"{per_month}, " + ("encore possibles" if fr else "still possible"),
        possible_detail=possible_detail,
        flaws_title="Failles de sécurité ouvertes" if fr else "Open security flaws",
        flaws_note=(
            "Une faille est un réglage qui laisse un accès ou des données mal protégés."
            if fr
            else "A flaw is a setting that leaves access or data poorly protected."
        ),
        flaws=tuple(
            SeverityText(
                severity,
                data.flaws[severity],
                _severity(severity, data.flaws[severity], locale),
                _DEADLINES[locale][severity],
            )
            for severity in Severity
        ),
        actions_title=_actions_title(data, fr),
        actions=tuple(_action(action, fr) for action in data.actions),
        total=_total(data, fr),
        notes=_notes(data, fr),
    )
