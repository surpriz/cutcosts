"""Words of the messages, in English and French. A test checks both have the same keys."""

from app.domain.money import Money

DEFAULT_LOCALE = "en"

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "new.subject.one": "1 new flaw or saving to look at",
        "new.subject.many": "{count} new flaws or savings to look at",
        "new.title.one": "1 new critical or high finding",
        "new.title.many": "{count} new critical or high findings",
        "new.intro": "Found during the last scan of your cloud. The most urgent come first.",
        "snooze.subject.one": "1 snoozed finding is back",
        "snooze.subject.many": "{count} snoozed findings are back",
        "snooze.title.one": "1 snoozed finding is back",
        "snooze.title.many": "{count} snoozed findings are back",
        "snooze.intro": "The date you set has passed. They are open again in your list.",
        "weekly.subject": "Your cloud this week",
        "weekly.title": "Your cloud this week",
        "weekly.intro.all": "Across all your cloud accounts.",
        "weekly.intro.scoped": "For the resources assigned to you.",
        "weekly.score": "Health score: {score}/100",
        "weekly.partial": "This score is partial: some information was missing.",
        "weekly.open": "Still to handle: {count}, including {urgent} critical or high",
        "weekly.saving": "Possible savings: {amount} per month",
        "weekly.new": "New in the last 7 days: {count}",
        "weekly.resolved": "Resolved in the last 7 days: {count}",
        "weekly.top": "What to do first:",
        "confirm.subject": "Do you want to receive these cloud alerts?",
        "confirm.title": "Confirm your address",
        "confirm.intro": (
            "{sender} wants to send you alerts about cloud resources through CutCosts: "
            "flaws found, and a weekly summary. You will receive nothing unless you confirm."
        ),
        "confirm.expires": "This link works for 7 days. If you do not know the sender, ignore it.",
        "confirm.button": "See the request",
        "confirm.unknown_sender": "A CutCosts customer",
        "email_change.subject": "Confirm your new email address - CutCosts",
        "email_change.title": "Use this address for an existing account?",
        "email_change.intro": (
            "The CutCosts account {current} asks to use this address instead. "
            "If it is yours, open the link while signed in to that account."
        ),
        "email_change.expires": (
            "This link works for 24 hours. If you did not ask for this, ignore this email."
        ),
        "email_change.button": "Confirm this address",
        "email_changed.subject": "Your email address was changed - CutCosts",
        "email_changed.title": "Your email address was changed",
        "email_changed.intro": (
            "Your CutCosts account now uses another address. "
            "If you did not do this, write to support@cutcosts.tech right away."
        ),
        "item.saving": "{amount} per month to save",
        "item.cost": "costs {amount} per month",
        "item.masked": "resource {tail}",
        "test.title": "CutCosts is connected",
        "test.intro": "The alerts you send to this channel will arrive here.",
        "more.one": "And 1 more in CutCosts.",
        "more.many": "And {count} more in CutCosts.",
        "button": "Open in CutCosts",
        "footer.member": "You receive this email because you are a member of this organization.",
        "footer.outside": "You receive this email because you agreed to get these alerts.",
        "unsubscribe": "Stop receiving this kind of email",
        "severity.critical": "Critical",
        "severity.high": "High",
        "severity.medium": "Medium",
        "severity.low": "Low",
        "environment.prod": "production",
        "environment.staging": "staging",
        "environment.dev": "development",
        "environment.unknown": "unknown environment",
    },
    "fr": {
        "new.subject.one": "1 nouvelle faille ou économie à regarder",
        "new.subject.many": "{count} nouvelles failles ou économies à regarder",
        "new.title.one": "1 nouveau constat critique ou élevé",
        "new.title.many": "{count} nouveaux constats critiques ou élevés",
        "new.intro": "Trouvé pendant le dernier scan de votre cloud. Le plus urgent d'abord.",
        "snooze.subject.one": "1 constat reporté est de retour",
        "snooze.subject.many": "{count} constats reportés sont de retour",
        "snooze.title.one": "1 constat reporté est de retour",
        "snooze.title.many": "{count} constats reportés sont de retour",
        "snooze.intro": "La date fixée est passée. Ils sont de nouveau ouverts dans votre liste.",
        "weekly.subject": "Votre cloud cette semaine",
        "weekly.title": "Votre cloud cette semaine",
        "weekly.intro.all": "Sur tous vos comptes cloud.",
        "weekly.intro.scoped": "Pour les ressources qui vous sont attribuées.",
        "weekly.score": "Score de santé : {score}/100",
        "weekly.partial": "Ce score est partiel : il manquait des informations.",
        "weekly.open": "Encore à traiter : {count}, dont {urgent} critiques ou élevés",
        "weekly.saving": "Économies possibles : {amount} par mois",
        "weekly.new": "Nouveaux depuis 7 jours : {count}",
        "weekly.resolved": "Résolus depuis 7 jours : {count}",
        "weekly.top": "À faire en premier :",
        "confirm.subject": "Voulez-vous recevoir ces alertes cloud ?",
        "confirm.title": "Confirmez votre adresse",
        "confirm.intro": (
            "{sender} souhaite vous envoyer des alertes sur des ressources cloud avec CutCosts : "
            "les failles trouvées et un résumé hebdomadaire. "
            "Vous ne recevrez rien sans votre accord."
        ),
        "confirm.expires": (
            "Ce lien fonctionne 7 jours. Si vous ne connaissez pas l'expéditeur, ignorez-le."
        ),
        "confirm.button": "Voir la demande",
        "confirm.unknown_sender": "Un client de CutCosts",
        "email_change.subject": "Confirmez votre nouvelle adresse e-mail - CutCosts",
        "email_change.title": "Utiliser cette adresse pour un compte existant ?",
        "email_change.intro": (
            "Le compte CutCosts {current} demande à utiliser cette adresse à la place. "
            "Si c'est le vôtre, ouvrez le lien en étant connecté à ce compte."
        ),
        "email_change.expires": (
            "Ce lien fonctionne 24 heures. Si vous n'avez rien demandé, ignorez cet e-mail."
        ),
        "email_change.button": "Confirmer cette adresse",
        "email_changed.subject": "Votre adresse e-mail a changé - CutCosts",
        "email_changed.title": "Votre adresse e-mail a changé",
        "email_changed.intro": (
            "Votre compte CutCosts utilise maintenant une autre adresse. "
            "Si ce n'est pas vous, écrivez tout de suite à support@cutcosts.tech."
        ),
        "item.saving": "{amount} par mois à économiser",
        "item.cost": "coûte {amount} par mois",
        "item.masked": "ressource {tail}",
        "test.title": "CutCosts est connecté",
        "test.intro": "Les alertes que vous envoyez vers ce canal arriveront ici.",
        "more.one": "Et 1 autre dans CutCosts.",
        "more.many": "Et {count} autres dans CutCosts.",
        "button": "Ouvrir dans CutCosts",
        "footer.member": "Vous recevez cet e-mail car vous êtes membre de cette organisation.",
        "footer.outside": "Vous recevez cet e-mail car vous avez accepté ces alertes.",
        "unsubscribe": "Ne plus recevoir ce type d'e-mail",
        "severity.critical": "Critique",
        "severity.high": "Élevé",
        "severity.medium": "Moyen",
        "severity.low": "Faible",
        "environment.prod": "production",
        "environment.staging": "préproduction",
        "environment.dev": "développement",
        "environment.unknown": "environnement inconnu",
    },
}

_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}


class Words:
    """Texts of one language."""

    def __init__(self, locale: str) -> None:
        self.locale = locale if locale in TEXTS else DEFAULT_LOCALE

    def __call__(self, key: str, **values: object) -> str:
        return TEXTS[self.locale][key].format(**values)

    def plural(self, key: str, count: int) -> str:
        return self(f"{key}.{'one' if count == 1 else 'many'}", count=count)

    def money(self, money: Money) -> str:
        amount = money.rounded().amount
        symbol = _SYMBOLS.get(money.currency)
        whole = amount == amount.to_integral_value()
        text = f"{amount:,.0f}" if whole else f"{amount:,.2f}"
        if self.locale == "fr":
            text = text.replace(",", "\u202f").replace(".", ",")
            return f"{text}\u00a0{symbol or money.currency}"
        return f"{symbol}{text}" if symbol else f"{money.currency}\u00a0{text}"
