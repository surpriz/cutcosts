"""The monthly email that announces the report (V1-03).

It carries figures and plain wording, never the name or the identifier of a
resource: those are in the PDF, behind the sign-in.
"""

from dataclasses import dataclass
from html import escape

from app.domain.report import ReportData
from app.reports.texts import describe, month_and_year, month_name


@dataclass(frozen=True)
class ReportEmail:
    subject: str
    html: str
    text: str


def build_email(
    data: ReportData, locale: str, *, report_url: str, unsubscribe_url: str
) -> ReportEmail:
    fr = locale == "fr"
    text = describe(data, locale)
    month = month_and_year(data.month, locale)
    name = month_name(data.month, locale)
    score = f"{data.score} {text.out_of}"
    flaws = ", ".join(f"{f.count} {f.label}" for f in text.flaws if f.count)
    actions = [
        (
            f"{action.title}{' : ' if fr else ': '}{action.gain}"
            if action.saves_money
            else action.title
        )
        for action in text.actions
    ]
    if fr:
        subject = f"Votre cloud en {name} : score {data.score}"
        if data.still_possible is not None and data.still_possible.amount > 0:
            subject += f", {text.possible} par mois à récupérer"
        heading = f"Votre rapport de {month} est prêt"
        if name[0] in "ao":
            heading = f"Votre rapport d'{month} est prêt"
        lines = [
            f"{text.score_title} : {score}. {text.change}.",
            f"Économies réalisées : {text.saved} par mois",
            f"Encore possibles : {text.possible} par mois",
            f"Failles ouvertes : {flaws or 'aucune'}.",
        ]
        button = "Télécharger le rapport (PDF)"
        signed_in = (
            "Connexion demandée. Les ressources concernées sont nommées dans le PDF, "
            "jamais dans cet e-mail."
        )
        why = (
            "Vous recevez cet e-mail une fois par mois en tant que propriétaire de l'organisation."
        )
        stop = "Ne plus recevoir ce rapport"
    else:
        subject = f"Your cloud in {name}: score {data.score}"
        if data.still_possible is not None and data.still_possible.amount > 0:
            subject += f", {text.possible} a month to save"
        heading = f"Your {month} report is ready"
        lines = [
            f"{text.score_title}: {score}. {text.change}.",
            f"Already saved: {text.saved} a month",
            f"Still possible: {text.possible} a month",
            f"Open flaws: {flaws or 'none'}.",
        ]
        button = "Download the report (PDF)"
        signed_in = "Sign-in required. The resources are named in the PDF, never in this email."
        why = "You get this email once a month as the owner of the organization."
        stop = "Stop receiving this report"

    plain = [heading, "", *lines, "", text.actions_title]
    plain += [f"{number}. {action}" for number, action in enumerate(actions, start=1)]
    plain += ["", f"{button} : {report_url}" if fr else f"{button}: {report_url}", signed_in]
    plain += ["", why, f"{stop} : {unsubscribe_url}" if fr else f"{stop}: {unsubscribe_url}"]

    muted = "color:#52525b"
    paragraphs = "".join(f'<p style="margin:0 0 10px">{escape(line)}</p>' for line in lines)
    items = "".join(f'<li style="margin:0 0 6px">{escape(action)}</li>' for action in actions)
    html = f"""<!DOCTYPE html>
<html lang="{locale}"><head><meta charset="utf-8"><title>{escape(heading)}</title></head>
<body style="margin:0;padding:24px;background:#f4f4f5;color:#09090b;
 font:16px/1.5 Arial,sans-serif">
<div style="max-width:520px;margin:0 auto;padding:28px;background:#ffffff">
<strong>CutCosts</strong>
<h1 style="margin:14px 0;font-size:23px;line-height:1.25">{escape(heading)}</h1>
{paragraphs}
<p style="margin:20px 0 8px"><strong>{escape(text.actions_title)}</strong></p>
<ol style="margin:0;padding-left:20px">{items}</ol>
<p style="margin:24px 0 12px"><a href="{escape(report_url)}"
 style="display:inline-block;padding:12px 18px;background:#09090b;color:#ffffff;
 text-decoration:none"
>{escape(button)}</a></p>
<p style="font-size:14px;{muted}">{escape(signed_in)}</p>
<hr style="border:0;border-top:1px solid #d4d4d8">
<p style="font-size:13px;{muted}">{escape(why)}
<a href="{escape(unsubscribe_url)}" style="{muted}">{escape(stop)}</a></p>
</div></body></html>"""
    return ReportEmail(subject=subject, html=html, text="\n".join(plain))
