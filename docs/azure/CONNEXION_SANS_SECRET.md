# Connexion Azure sans secret client (V1-10, partie 1)

Statut : validée et codée le 27/12/2026. Rien n'a encore été essayé sur un vrai tenant. Exploitation : `infra/azure/README.md`.

## But

Un client connecte un abonnement Azure sans nous confier de secret (règle 7.2), en lecture seule, sans accès au contenu de ses données. Azure reste fermé dans `ENABLED_PROVIDERS`. Les comptes `legacy_keys` continuent de scanner comme aujourd'hui.

Hors périmètre : rouvrir Azure, migrer les comptes `legacy_keys`, ajouter des contrôles Azure, lire la facture Azure, connecter plusieurs abonnements d'un coup.

## Approches étudiées

| Approche | Verdict |
| --- | --- |
| Application multi-tenant + certificat CutCosts | **Retenue.** Désactiver l'application bloque les nouveaux jetons dans tous les tenants. Les jetons déjà émis durent 60 à 90 min. |
| Fédération OIDC avec notre propre émetteur | Écartée. Le domaine de l'émetteur deviendrait une clé de tous les clients, et le délai de retrait d'une clé n'est pas documenté. |
| Azure Lighthouse | Écartée. Pas de rôle personnalisé. |

## Parcours du client

1. Écran « Ce que CutCosts lit / ne touche jamais », toujours en premier.
2. Il saisit un nom et l'ID de l'abonnement.
3. « Autoriser CutCosts » ouvre le consentement Microsoft, puis revient dans CutCosts.
4. « Déployer le rôle » ouvre le portail Azure avec le modèle déjà rempli. Il choisit l'abonnement et valide.
5. « Vérifier » : CutCosts contrôle l'accès et active le compte.

Droits nécessaires : Owner (ou User Access Administrator avec le droit de déployer) sur l'abonnement. Pour le consentement, un administrateur d'applications Entra.

## Ce qui est stocké

Sur `cloud_accounts` : ID d'abonnement (`account_identifier`), `azure_tenant_id`, `azure_principal_id`, code de connexion (`external_id`, existant). Aucune de ces valeurs ne donne accès à quoi que ce soit.

- Nouvelle méthode de connexion : `app_consent`.
- Migration 018 : les deux colonnes, et une contrainte plus large : `connection_method = 'legacy_keys' OR credentials_encrypted IS NULL`. La base refuse donc elle-même un secret sur une connexion sans clés.
- Les jetons Azure restent en mémoire.

## Le code de connexion

Tous les clients font confiance à la même application. Sans autre contrôle, n'importe qui pourrait déclarer l'abonnement d'un autre client et voir ses résultats.

CutCosts génère donc un code aléatoire par compte. Le modèle l'écrit dans la description de l'attribution de rôle. CutCosts le relit et refuse l'accès s'il ne correspond pas, à la vérification **et au début de chaque scan**. Il contrôle aussi que l'attribution vise notre principal, notre rôle et cet abonnement, et que l'abonnement appartient au tenant enregistré.

Le code n'a pas besoin d'être secret : personne ne peut choisir celui que CutCosts lui attribue.

## Le rôle

Rôle personnalisé « CutCosts Read Only », créé par le modèle. Actions : `*/read`. Aucune `DataActions`.

Les exclusions ont été établies en relisant le catalogue officiel (19 catégories). La liste fait foi dans `backend/app/assets/azure/cutcosts-readonly-role.json`. Elle couvre les journaux et textes de requêtes, les clés, jetons et chaînes de connexion, les images de conteneurs, les scripts, et les valeurs de déploiement.

**Limite :** `*/read` inclut les futures opérations de lecture ajoutées par Microsoft. La liste devra être relue régulièrement. L'écran ne doit pas promettre plus que les exclusions réelles.

## Déploiement en un clic

- Source unique : `backend/app/assets/azure/cutcosts-readonly-role.json` (ARM JSON, le bouton n'accepte pas Bicep ; sous `backend/` car l'image du backend le sert), au niveau abonnement : une définition de rôle et une attribution.
- Le lien du portail n'a pas de préremplissage documenté. CutCosts sert donc ce modèle avec l'ID du principal et le code comme valeurs par défaut, à une adresse publique, aléatoire et temporaire. CORS limité au portail Azure, débit limité.
- Le nom et l'ID du rôle dépendent du code, pour que deux connexions ne se gênent pas.

## Backend

| Route | Effet |
| --- | --- |
| `POST /accounts/azure/app` | Crée le compte en attente, renvoie le lien de consentement |
| `POST /accounts/azure/consent` | Retrouve le compte dans `state`, demande un jeton dans le tenant, enregistre tenant et principal, renvoie le lien de déploiement |
| `GET /azure/role-template/{jeton}.json` | Modèle rempli, public |
| `POST /accounts/{id}/azure/verify` | Contrôle le rôle et le code, active le compte |

- L'ancienne route de création refuse tout secret Azure, même quand Azure est ouvert.
- Les trois routes de compte répondent 403 tant qu'Azure n'est pas dans `ENABLED_PROVIDERS`, et sont filtrées par organisation. Le modèle public répond 404 dans ce cas.
- Le retour de Microsoft arrive sur une page du frontend, qui appelle l'API avec la session de l'utilisateur. `state` est signé, court, lié au compte et à l'utilisateur. Le tenant reçu n'est jamais une preuve : seul le contrôle du code active le compte.
- `providers/azure_session.py` fabrique les identifiants : certificat pour `app_consent`, secret déchiffré pour `legacy_keys`. Les constructions répétées dans `azure.py` (plus de 230) et `inventory_scanner.py` passent par cette fabrique, sans changer la logique de scan.
- Tout code qui suppose aujourd'hui « pas `role` = clés stockées » est revu (`accounts.py`, `crud/cloud_account.py`, `tasks.py`, `test_detection.py`).

### Appels interdits en `app_consent`

`azure.py` demande le kubeconfig administrateur AKS, les clés des comptes de stockage, liste des blobs et lit des paramètres d'applications. Ces appels sont bloqués dans le code, en plus du rôle. Les contrôles de comptes de stockage sont bloqués en entier : sans la liste des blobs, chaque compte paraîtrait vide, donc supprimable. Les contrôles concernés sont signalés « non exécutés », jamais « rien trouvé ». Le cas des `legacy_keys` va au backlog.

## Notre certificat

- Variables : `CUTCOSTS_AZURE_CLIENT_ID`, `CUTCOSTS_AZURE_CERTIFICATE_PATH`. Fichier monté en lecture seule, jamais en base, dans le dépôt ou les logs.
- Rotation tous les 90 jours avec deux certificats actifs pendant la bascule.
- En cas de fuite : désactiver l'application, attendre 90 min, remplacer le certificat, relire les journaux de connexion, réactiver. Procédure écrite dans `infra/azure/README.md`.

## Interface

- L'écran de transparence lit un JSON généré depuis le modèle ARM, comme pour AWS. Un test échoue si le JSON n'est plus à jour.
- La page `/security` utilise la même liste, affichée seulement quand Azure est ouvert.
- Textes en anglais et en français. Étapes de révocation affichées : supprimer l'attribution, le rôle, puis l'application d'entreprise.
- Gratuit / payant : aucun changement. La connexion est disponible dans toutes les offres, avec la limite de comptes existante.

## Journal d'audit

Connexion commencée, consentement reçu, compte connecté (avec la durée), vérification refusée (avec la raison), compte supprimé. Jamais de jeton ni de certificat.

## Tests

- **Aucun secret client :** parcours complet avec des jetons témoins, puis lecture de toutes les tables pour prouver qu'aucun n'y figure. La base refuse aussi un `credentials_encrypted` sur `app_consent`. Vérifié sur Postgres.
- Code absent, faux ou d'un autre compte : refus. Même refus au début d'un scan.
- `state` expiré, modifié ou d'un autre utilisateur : refus.
- Isolation entre organisations sur chaque route de compte.
- Azure fermé par défaut : 403.
- Rôle : pas d'écriture, pas de `DataActions`, exclusions présentes, aucun rôle intégré attribué.
- `legacy_keys` : mêmes identifiants qu'avant, scan inchangé.
- Appels interdits jamais émis en `app_consent`.

## À vérifier sur un vrai tenant avant réouverture

1. L'ID du principal est lisible dans le jeton de l'application (sinon, le client le colle).
2. Le portail charge notre modèle et déploie rôle et attribution en une fois.
3. Le rôle suffit au scanner, et les journaux et images sont bien refusés.
4. Délai réel après déploiement et après révocation.

Il faut pour cela un tenant Entra CutCosts avec l'application enregistrée, et un second tenant avec un abonnement de test. La vérification d'éditeur Microsoft est à prévoir avant l'ouverture au public.
