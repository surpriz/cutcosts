"""Each control in the words of someone who does not run the cloud (V1-03).

``fix_guidance`` speaks to the technical team and names resources. These texts
do neither: they go to an executive, some of them by email. A test checks that
every registered control has its own.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PlainText:
    title: str
    why: str


@dataclass(frozen=True)
class PlainControl:
    en: PlainText
    fr: PlainText

    def text(self, locale: str) -> PlainText:
        return self.fr if locale == "fr" else self.en


def _plain(title_en: str, why_en: str, title_fr: str, why_fr: str) -> PlainControl:
    return PlainControl(PlainText(title_en, why_en), PlainText(title_fr, why_fr))


_UNUSED_DISK = _plain(
    "Delete a disk nothing uses any more",
    "It is billed every month for nothing.",
    "Supprimer un disque que plus rien n'utilise",
    "Il est facturé chaque mois sans servir.",
)
_UNUSED_ADDRESS = _plain(
    "Give back an Internet address nobody uses",
    "It is billed every month for nothing.",
    "Rendre une adresse Internet inutilisée",
    "Elle est facturée chaque mois sans servir.",
)
_OLD_COPY = _plain(
    "Delete an old copy of a disk that is gone",
    "The original no longer exists, and the copy is still billed.",
    "Supprimer une vieille copie d'un disque disparu",
    "L'original n'existe plus, et la copie est toujours facturée.",
)
_IDLE_BALANCER = _plain(
    "Delete a traffic router that leads nowhere",
    "It is billed, but no server is behind it any more.",
    "Supprimer un répartiteur de trafic qui ne mène nulle part",
    "Il est facturé, mais plus aucun serveur ne se trouve derrière.",
)
_SLEEPING_SERVER = _plain(
    "Delete a server that has been off for over a month",
    "It no longer runs, but its disks are still billed.",
    "Supprimer un serveur éteint depuis plus d'un mois",
    "Il ne tourne plus, mais ses disques sont toujours facturés.",
)
_OVERSIZED_SERVER = _plain(
    "Move a server to a smaller size",
    "It uses a small part of the power you pay for.",
    "Passer un serveur à une taille plus petite",
    "Il n'utilise qu'une petite partie de la puissance payée.",
)
_NO_COMMITMENT = _plain(
    "Commit to usage that does not change",
    "Your cloud provider gives a discount in exchange for a commitment over time.",
    "Prendre un engagement sur un usage stable",
    "Votre fournisseur cloud accorde une remise contre un engagement dans la durée.",
)
_REMOTE_ACCESS = _plain(
    "Close remote access to servers from the whole Internet",
    "Anyone can try to sign in to these servers.",
    "Fermer l'accès à distance aux serveurs depuis tout Internet",
    "N'importe qui peut tenter de se connecter à ces serveurs.",
)
_OPEN_DATABASE = _plain(
    "Close access to a database from the whole Internet",
    "Anyone can try to get into it.",
    "Fermer l'accès à une base de données depuis tout Internet",
    "N'importe qui peut tenter d'y entrer.",
)
_DANGLING_NAME = _plain(
    "Remove a web address that points to nothing",
    "Someone else could take it over and pass for you.",
    "Retirer une adresse web qui ne mène plus à rien",
    "Quelqu'un d'autre pourrait la récupérer et se faire passer pour vous.",
)
_PLAIN_SECRET = _plain(
    "Move a password written in plain text to a safe place",
    "Anyone who can read the settings of the application can read it.",
    "Mettre à l'abri un mot de passe écrit en clair",
    "Quiconque peut lire les réglages de l'application peut le lire.",
)
_UNENCRYPTED = _plain(
    "Encrypt stored data",
    "Without encryption, anyone who gets hold of a copy can read it.",
    "Chiffrer des données stockées",
    "Sans chiffrement, quiconque en obtient une copie peut les lire.",
)

PLAIN_CONTROLS: dict[str, PlainControl] = {
    "AWS-01": _plain(
        "Close public access to an AWS file store",
        "Anyone on the Internet can read what is in it.",
        "Fermer l'accès public à un espace de fichiers AWS",
        "N'importe qui sur Internet peut en lire le contenu.",
    ),
    "AWS-02": _plain(
        "Stop sharing a copy of your data with everyone",
        "Any AWS customer can copy it and read what is in it.",
        "Ne plus partager une copie de vos données avec tout le monde",
        "N'importe quel client d'AWS peut la copier et en lire le contenu.",
    ),
    "AWS-03": _REMOTE_ACCESS,
    "AWS-04": _OPEN_DATABASE,
    "AWS-05": _OPEN_DATABASE,
    "AWS-06": _plain(
        "Protect the master account of your AWS cloud",
        "It can do everything. It needs a second proof of identity, and should not be used daily.",
        "Protéger le compte principal de votre cloud AWS",
        "Il a tous les droits. Il lui faut une double vérification, et pas d'usage quotidien.",
    ),
    "AWS-07": _plain(
        "Turn on two-step sign-in for a user",
        "Today, a stolen password is enough to get into your cloud.",
        "Activer la double vérification pour un utilisateur",
        "Aujourd'hui, un mot de passe volé suffit pour entrer dans votre cloud.",
    ),
    "AWS-08": _plain(
        "Replace or remove an old access key",
        "The older a key is, the more likely it is to have leaked.",
        "Remplacer ou retirer une vieille clé d'accès",
        "Plus une clé est ancienne, plus elle risque d'avoir fuité.",
    ),
    "AWS-09": _plain(
        "Turn on the activity log of your AWS cloud",
        "Without it, nobody can tell who did what after an incident.",
        "Activer le journal d'activité de votre cloud AWS",
        "Sans lui, impossible de savoir qui a fait quoi après un incident.",
    ),
    "AWS-10": _plain(
        "Turn on AWS intrusion alerts",
        "Without them, an attack can go unnoticed.",
        "Activer les alertes d'intrusion d'AWS",
        "Sans elles, une attaque peut passer inaperçue.",
    ),
    "AWS-11": _UNENCRYPTED,
    "AWS-12": _PLAIN_SECRET,
    "AWS-13": _DANGLING_NAME,
    "AWS-14": _UNUSED_DISK,
    "AWS-15": _UNUSED_ADDRESS,
    "AWS-16": _OLD_COPY,
    "AWS-17": _IDLE_BALANCER,
    "AWS-18": _SLEEPING_SERVER,
    "AWS-19": _OVERSIZED_SERVER,
    "AWS-20": _NO_COMMITMENT,
    "AWS-21": _plain(
        "Reduce the size of an application",
        "It never uses all the power you pay for, even at its busiest.",
        "Réduire la taille d'une application",
        "Même à son pic, elle n'utilise pas toute la puissance payée.",
    ),
    "AWS-22": _plain(
        "Run test servers at a reduced rate",
        "AWS sells its spare servers for less. They can stop at any time, which is fine for tests.",
        "Passer des serveurs de test au tarif réduit",
        "AWS vend moins cher ses serveurs libres. Ils peuvent s'arrêter : acceptable en test.",
    ),
    "AZ-01": _plain(
        "Close public access to an Azure file store",
        "Anyone on the Internet can read what is in it.",
        "Fermer l'accès public à un espace de fichiers Azure",
        "N'importe qui sur Internet peut en lire le contenu.",
    ),
    "AZ-02": _plain(
        "Cancel a download link to a disk",
        "Anyone who holds the link can copy all the data without signing in.",
        "Annuler un lien de téléchargement vers un disque",
        "Quiconque a ce lien peut copier toutes les données sans se connecter.",
    ),
    "AZ-03": _REMOTE_ACCESS,
    "AZ-04": _OPEN_DATABASE,
    "AZ-05": _OPEN_DATABASE,
    "AZ-06": _plain(
        "Reduce the number of people with full rights",
        "Each of these accounts, once stolen, gives control of your Azure cloud.",
        "Réduire le nombre de personnes ayant tous les droits",
        "Chacun de ces comptes, une fois volé, donne le contrôle de votre cloud Azure.",
    ),
    "AZ-07": _plain(
        "Limit the rights of an application",
        "It controls your whole Azure cloud: if it is hacked, so is everything else.",
        "Limiter les droits d'une application",
        "Elle contrôle tout votre cloud Azure : si elle est piratée, tout le reste l'est aussi.",
    ),
    "AZ-08": _plain(
        "Replace an old key that opens a file store",
        "The older a key is, the more likely it is to have leaked.",
        "Remplacer une vieille clé d'accès à un espace de fichiers",
        "Plus une clé est ancienne, plus elle risque d'avoir fuité.",
    ),
    "AZ-09": _plain(
        "Keep the activity log for longer",
        "After 90 days, nobody can tell who did what any more.",
        "Garder le journal d'activité plus longtemps",
        "Au bout de 90 jours, impossible de savoir qui a fait quoi.",
    ),
    "AZ-10": _plain(
        "Turn on Azure security alerts",
        "Without them, an attack can go unnoticed.",
        "Activer les alertes de sécurité d'Azure",
        "Sans elles, une attaque peut passer inaperçue.",
    ),
    "AZ-11": _UNENCRYPTED,
    "AZ-12": _PLAIN_SECRET,
    "AZ-13": _DANGLING_NAME,
    "AZ-14": _UNUSED_DISK,
    "AZ-15": _UNUSED_ADDRESS,
    "AZ-16": _OLD_COPY,
    "AZ-17": _IDLE_BALANCER,
    "AZ-18": _plain(
        "Switch off for good a server that is still billed",
        "It is stopped, but Azure still bills it as if it were running.",
        "Éteindre pour de bon un serveur encore facturé",
        "Il est arrêté, mais Azure le facture comme s'il tournait.",
    ),
    "AZ-19": _OVERSIZED_SERVER,
    "AZ-20": _NO_COMMITMENT,
    "AZ-21": _plain(
        "Delete application hosting that hosts nothing",
        "It is billed every month, and no application uses it.",
        "Supprimer un hébergement d'applications vide",
        "Il est facturé chaque mois, et aucune application ne s'en sert.",
    ),
    "AZ-22": _SLEEPING_SERVER,
    "AZ-23": _plain(
        "Delete an unused Internet gateway",
        "It is billed every month, and nothing goes through it.",
        "Supprimer une passerelle Internet inutilisée",
        "Elle est facturée chaque mois, et rien n'y passe.",
    ),
    "AZ-24": _IDLE_BALANCER,
    "AZ-25": _plain(
        "Delete a private link nobody uses",
        "This connection to your offices or partners is billed, and carries nothing.",
        "Supprimer une liaison privée que personne n'utilise",
        "Cette connexion vers vos bureaux ou partenaires est facturée, et rien n'y passe.",
    ),
    "AZ-26": _plain(
        "Delete a database nobody uses",
        "Nothing connected to it for 30 days, and it is still billed.",
        "Supprimer une base de données que personne n'utilise",
        "Rien ne s'y est connecté depuis 30 jours, et elle est toujours facturée.",
    ),
    "AZ-27": _plain(
        "Delete an unused fast-storage service",
        "It is billed every month, and no application uses it.",
        "Supprimer un stockage rapide inutilisé",
        "Il est facturé chaque mois, et aucune application ne s'en sert.",
    ),
    "AZ-28": _plain(
        "Reduce the capacity booked for a database",
        "You pay for far more than it uses.",
        "Réduire la capacité réservée d'une base de données",
        "Vous payez bien plus que ce qu'elle utilise.",
    ),
}


def plain_text(control_id: str, locale: str, title_en: str, title_fr: str) -> PlainText:
    """Plain words of a control, or its own title when it has none yet."""
    known = PLAIN_CONTROLS.get(control_id)
    if known is not None:
        return known.text(locale)
    return PlainText(title_fr if locale == "fr" else title_en, "")
