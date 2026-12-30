# Backlog

Ce qui a été repéré mais ne relève pas de la version active. Rien ici n'est engagé : on y pioche quand la version concernée devient active.

## À traiter pendant V0 (dans le livrable indiqué)

| Sujet | Détail | Livrable |
| --- | --- | --- |
| Montants legacy en `Float` | `orphan_resources`, `scans.estimated_monthly_waste`, tables ML : à convertir au moment du rattachement | V0-07 |
| `$` et `€` écrits en dur | ~47 endroits dans le frontend, à remplacer par `formatMoney` écran par écran | au fil de V0 |
| Textes d'interface en dur | Seul l'écran de choix du fournisseur est traduit. Le reste suit, écran par écran | au fil de V0, fin en V1-12 |
| Modèle de rôle v3 sur les serveurs | À publier dans le bucket des templates, puis `AWS_ROLE_TEMPLATE_URL` à passer en v3 dans `.env.staging` et `.env.prod` (les exemples le sont). Un compte en v1 ou v2 voit AWS-12 « non exécuté », avec les étapes pour mettre à jour sa stack | V0-11 |
| Détections AWS legacy hors AWS-14 à AWS-19 | ~50 types (gp2→gp3, NAT, RDS inutilisée, S3, Lambda…) restent dans `orphan_resources` seulement. À rattacher contrôle par contrôle, avec un `ControlSpec` et un `fix_guidance` | V1-01 |
| Limites d'AWS-21 et AWS-22 | Services en autoscaling, tâches hors service et groupes de nœuds avec plusieurs types d'instance sont ignorés, sans le dire. Une réservation (RI) n'est jamais comptée comme une économie | V1-01 |
| Noms de plans restants | `subscription_dependencies.py` (scans illimités si plan `free`) et les messages « Pro or Enterprise » de `subscription_service.py` : hors frontière des constats, à passer sur des capacités | V1-11 |
| Interface sur `findings` | « Actions prioritaires », les totaux du tableau de bord et le haut de « Waste Detection » lisent `findings`. Restent sur `orphan_resources` : les « autres pistes » de « Waste Detection », « Impact » et les listes du tableau de bord. Les basculer, puis arrêter l'écriture legacy | V1-01 |
| Autres pistes de coût à mesurer | AWS-21 (taille Fargate) et AWS-22 (EKS hors production sans Spot) remplacent les estimations. Sur un compte réel, les plus gros postes restants ne sont couverts par aucun contrôle : DocumentDB, Client VPN, métriques CloudWatch lues par un outil externe, services Fargate presque toujours inactifs | V1-01 |
| Économies « réalisées » à tort | `resolve_missing` date l'économie comme réalisée dès qu'un constat disparaît, même s'il disparaît parce que la règle a été corrigée. Le rapport mensuel (V1-03) montre ce montant et le dit : « quand un scan ne retrouve plus la dépense ». À distinguer avant tout chiffre public ou calcul de garantie | V1-11 |
| Inventaire coupé | Un scan coupé pendant l'inventaire reste « terminé » : l'ancien inventaire s'affiche, sans le dire, jusqu'au scan suivant. Le déploiement attend désormais la fin des scans, il ne reste que les pannes du worker | V1-01 |
| Coûts de l'inventaire | EC2, RDS et Fargate sont au prix catalogue de la région. Les autres services utilisent encore une table de prix américains, et le trafic, les requêtes et les métriques n'ont pas de ligne. La vraie facture est affichée à côté | V1-01 |
| Score marqué incomplet pour toujours | Avec le rôle v3, AWS-12 n'est plus refusé que pour une Lambda chiffrée avec une clé du client. L'écran le dit, mais le score garde son avertissement | V1-02 |
| Page « Impact » | Ses économies viennent encore des estimations legacy. Le total « Already Wasted », non prouvé, est retiré | V1-02 |
| Icônes de « Waste Detection » | « Marquer pour suppression » et « Supprimer l'enregistrement » ont la même icône | V1-12 |
| Compteur public et garantie | Pas encore codés. Ils doivent lire `services/savings.py` (`identified_savings`), qui exclut la démo, et jamais sommer `savings_ledger` directement | V1-11 pour la garantie |
| Démo publique limitée aux actions | `/demo` ne montre que « Actions prioritaires ». Ajouter les autres écrans quand ils sont traduits et en euros. Les types de ressources s'y affichent encore bruts (« ebs volume »). L'historique du score (V1-02) n'y est pas : la démo n'a qu'un seul score | V1-12 |
| Prérequis de correction en anglais seulement | `fix_guidance.prerequisites` n'a pas de version française, elle s'affiche en anglais sur l'écran « Actions prioritaires » | V1-12 |
| Score après une modification | Changer un statut ou un environnement reclasse la liste tout de suite, mais le score attend le prochain scan complet | V1-02 |
| Devise d'affichage | `organizations.display_currency` (EUR par défaut) n'est modifiable dans aucun écran | V1-11 |
| Rapport mensuel : langue de départ | `organizations.locale` vaut « en » pour tout le monde. Chacun la change dans « Rapports ». La déduire de la langue du navigateur à l'inscription | V1-12 |
| Rapport mensuel : après la connexion | Le lien de l'e-mail mène à « Rapports ». Un utilisateur déconnecté arrive, une fois connecté, sur « Actions prioritaires » et doit rouvrir la page | V1-12 |
| Rapport mensuel : constats ignorés | Un constat ignoré ne garde pas la date de la décision : un rapport demandé en cours de mois l'exclut, même s'il était ouvert à la fin du mois couvert | V1-12 |
| Rapport dans la démo publique | Les rapports de démonstration existent dans le compte de démo, pas encore sur `/demo` | V1-12 |
| Purge des scans | Aucune purge : scans et ressources détectées sont gardés jusqu'à la suppression du compte cloud. Décider d'une durée, l'implémenter, puis mettre à jour `/security` et la politique de confidentialité | V0 |
| Suppression de compte utilisateur en libre-service | Seul un admin peut supprimer un utilisateur. Aujourd'hui l'utilisateur supprime ses comptes cloud lui-même et écrit à privacy@ pour le reste | V0 |
| Coût réel par ressource | Les contrôles d'exposition estiment le coût au prix catalogue (API Pricing). Brancher le CUR quand il est disponible | V0-11 (seconde moitié) |
| Premier résultat en production | Pas encore relevé : il faut un accès au serveur. Après la mise en production et un premier scan : `docker exec cloudwaste_backend python scripts/first_result_report.py --steps` (cible : moins de 10 minutes) | V0-14 |
| Reprises des clients AWS legacy | Beaucoup de détections legacy ouvrent leurs clients sans `AWSProvider.config` (reprises adaptatives). À corriger au rattachement de chaque détection | V1-01 |
| Alertes : Slack et Teams | Seconde partie de V1-04. La couche commune est prête (`app/notifications/`) : ajouter un canal dans `channels/`, une valeur dans `ChannelName` et un écran de connexion. Le jeton Slack passe par le coffre : `use_token` dans `app/vault/service.py`, puis ouvrir `slack` dans `ENABLED_TOKEN_SERVICES` | V1-04 |
| Alertes : inviter des membres | Aucune invitation n'existe : chaque organisation n'a que son propriétaire. Le routage vers un membre est codé et testé, mais ne sert qu'avec des invitations. En attendant, une règle vers une adresse confirmée fait le travail | V1-11 |
| Alertes : plusieurs comptes scannés à la même heure | Un e-mail par scan, donc un par compte cloud. À regrouper si des clients ont beaucoup de comptes | V1-04 |
| Vérification à l'inscription | Le lien de vérification agit dès l'ouverture de la page : un antivirus de messagerie peut le valider seul. Passer à un clic, comme `/auth/confirm-email`. Les anciens modèles d'e-mail insèrent aussi le nom de l'utilisateur sans l'échapper | V0 |
| Écran de changement d'e-mail | L'API (`POST /auth/me/email`) et la page de confirmation existent, pas le formulaire dans les réglages | V1-12 |
| E-mail de fin de scan | Encore en anglais, lit les détections legacy et part aussi en gratuit | V1-12 |
| Abonnement affiché lu sur l'utilisateur | L'API lit la capacité `has_finding_details` sur les propriétaires de l'organisation. `/subscriptions/current`, le chat, l'impact et les quotas lisent encore l'abonnement du membre : à basculer quand on pourra inviter des membres. `Organization.tier` n'est lu nulle part | V1-11 |

## Identifiants « cloudwaste » conservés (liste blanche V0-02)

Internes, invisibles pour un client, risqués à renommer en production :

- base et utilisateur Postgres `cloudwaste` ;
- conteneurs `cloudwaste_*` et réseau `cloudwaste_network` (scripts de sauvegarde et de déploiement en dépendent) ;
- répertoire `/opt/cloudwaste` sur le serveur ;
- nom de l'application Celery ;
- clé localStorage `cloudwaste-onboarding` ;
- nom du paquet `cloudwaste-frontend`.

Renommage possible plus tard, lors d'une migration de serveur, jamais à chaud.

`backend/tests/test_brand_name.py` échoue si « cloudwaste » réapparaît sur une surface visible (interface, SEO, OpenAPI, e-mails, README, exemples de config) en dehors de cette liste. Ajouter un identifiant ici = ajouter son motif dans `ALLOWED` du test, et inversement.

Le domaine `cloudwaste.com` n'appartient pas à CutCosts : aucune redirection possible, plus aucun lien ni adresse ne doit y pointer. Adresses existantes : `support@`, `contact@`, `privacy@`, `legal@`, `dpo@`, `noreply@cutcosts.tech`. Aucun compte social officiel pour l'instant.

Reste hors du périmètre du test (dépôt public, mais pas lu par un client) : ~80 fichiers de `docs/` (spécifications de détection) et `deployment/` (commentaires et README des scripts serveur).

## Dette technique

| Sujet | Détail |
| --- | --- |
| `workers/tasks.py` | Une fonction de 2 200 lignes, un bloc par fournisseur. À découper quand V0-11 branche le moteur de contrôles |
| Fichiers géants | `providers/azure.py` (34k lignes), `services/inventory_scanner.py` (37k), `models/detection_rule.py` (4,7k) |
| Scanner GCP | 265 méthodes jamais appelées. À reprendre ou supprimer en V2-13 |
| `app/temp_fargate_method.py` | Fichier égaré dans le paquet applicatif |
| Écart Alembic legacy | `alembic check` signale des commentaires de colonnes et d'anciennes contraintes d'unicité sur les tables legacy |
| Endpoints de test montés en production | `test_detection.py`, `test_sentry.py` : inactifs hors `DEBUG`, à retirer du routeur |
| Nom du rôle AWS fixe | `CutCostsReadOnlyRole` par défaut ; un client qui le renomme doit coller l'ARN, et la policy de l'identité CutCosts doit alors autoriser ce nom |
| Comptes `legacy_keys` AWS | Encore scannés. À migrer vers un rôle puis à supprimer avec `credentials_encrypted` pour AWS |
| Tests | Aucun test sur `tasks.py`, les fournisseurs, Stripe. Aucun test de composant côté frontend |
| Build frontend | Erreurs ESLint et TypeScript ignorées au build ; lint et types non bloquants en CI sur le legacy |
| Rendu statique | La langue est lue dans un cookie par le layout racine : toutes les pages sont rendues à la demande. À revoir si la page d'accueil doit être mise en cache (V0-15) |
| Deux layouts `/dashboard` | `app/dashboard/layout.tsx` et `app/(dashboard)/dashboard/layout.tsx` coexistent |

## Sécurité, hors V0

| Sujet | Version |
| --- | --- |
| MFA (colonne `members.mfa_enabled` déjà prévue) | V1 |
| Révocation des refresh tokens | V1 |
| Clé de chiffrement unique pour tous les secrets legacy : disparaît avec les connexions par clés | V0-04, V1-10 |
| Coffre de jetons tiers : codé, voir `infra/vault/README.md`. **À faire sur le serveur** : créer les deux fichiers de clé maîtresse et en garder une copie hors du serveur | avant d'ouvrir un service |
| Coffre de jetons tiers : au premier service ouvert, ajouter les jetons aux données stockées affichées sur `/security` et dans la politique de confidentialité | V1-04, V1-08 |
| Coffre de jetons tiers : l'adresse d'un webhook Teams est elle-même un secret. Ne pas laisser le client HTTP l'écrire dans les logs ou l'envoyer à Sentry | V1-04 |
| Erreurs 422 : FastAPI renvoie la valeur reçue. Coupé sur les routes du coffre seulement (`NoEchoRoute`), pas sur la saisie de clés cloud legacy ni les mots de passe | V1 |
| Outils d'administration du serveur à restreindre (question ouverte 15) | dès que possible |
| Déploiement : `git reset --hard` et purge Docker automatiques sur le serveur | à revoir avec le premier client payant |

## Engagements de la page /security à tenir

La page `/security` (V0-03) affiche des faits tirés de `frontend/src/lib/security/facts.ts`. Ce qui suit n'est pas encore garanti par le code.

| Sujet | Détail |
| --- | --- |
| Suppression sous 30 jours | Pas de suppression de compte en libre-service ni de purge planifiée : traitée à la main sur demande. Les sauvegardes de base, s'il y en a, ne sont pas couvertes |
| Permissions AWS à vérifier | ECS et EKS sont couverts par `SecurityAudit` et `ViewOnlyAccess` (vérifié le 26/12/2026). Restent à vérifier pour le scanner legacy : CloudWatch Logs (`DescribeLogGroups`), Backup, CloudFront, WorkSpaces, Secrets Manager (`ListSecrets`), Transfer, Kendra, CloudFormation, SageMaker notebooks. Ajouter seulement des actions de métadonnées, dans le modèle de rôle |
| `LEGACY_KEYS_IN_USE` | Passer à `false` quand le dernier compte `legacy_keys` a migré, avec un texte pour la connexion par rôle |
| Permissions Microsoft 365, GCP | À publier sur la page avant la réouverture des connexions (V2-13, V3-04) |
| Comptes Azure `legacy_keys` | Reconnexion sans secret codée (T19), à la main du client. Reste à décider : quand couper les comptes non migrés. Procédure dans `infra/azure/README.md` |
| Permissions Azure | Affichées sur `/security` seulement quand Azure est ouvert, comme les textes de connexion |
| Réouverture d'Azure (V1-10) | Connexion sans secret validée sur un vrai abonnement le 28/12/2026 (staging). Reste avant la prod : un client dans un autre tenant, le refus Log Analytics et images, les contrôles cassés ci-dessous, le délai du premier résultat, la vérification d'éditeur Microsoft. Détail dans `infra/azure/README.md` |
| Clés lues par le scanner Azure `legacy_keys` | Si le secret du client a des droits larges, le scan demande le kubeconfig administrateur AKS et les clés des comptes de stockage (`providers/azure.py`). Bloqué sur les nouvelles connexions, inchangé sur les anciennes |
| Contrôles Azure non exécutés sans secret | Comptes de stockage, partages de fichiers, charges AKS. À réécrire avec les métriques Azure Monitor et l'API de gestion, sans lire les données |
| Contrôles Azure cassés, présentés comme « rien trouvé » | Vu le 28/12/2026 sur un vrai abonnement : les 18 contrôles Redis (`RedisOperations` n'a pas de méthode `list`), Cosmos DB (`self.credential` n'existe pas), les snapshots trop fréquents (`timedelta`) et les Function Apps (`self.web_client` jamais créé). L'erreur est seulement affichée dans les logs. **À traiter avant d'ouvrir Azure** : réparer, valider chaque conseil sur de vraies ressources, et signaler sur le scan tout contrôle en échec. Décision 43 : remplacés puis arrêtés, pas réparés |
| Durée du scan Azure | Mesuré en staging le 29/12/2026 : premier constat en 3,7 s, 20 contrôles en 14 s avec le rôle CutCosts seul, puis 280 s de contrôles legacy. Le score et le lien vers les constats ne les attendent plus (décision 43) |
| Contrôles Azure AZ-01 à AZ-20 (V1-10) | Essayés le 28/12/2026 sur un vrai abonnement de test : résultats dans `testing/azure/README.md`, « Lot 5 ». Reste à voir en réel : un scan complet avec le rôle CutCosts seul, un coût facturé (`billed`), AZ-06 et AZ-07 en positif, AZ-19 et AZ-20 (semaines d'usage, montants d'Azure Advisor non documentés par Microsoft) |
| Ce que les contrôles Azure ne voient pas | MFA des utilisateurs (dans Entra ID : demande une permission Graph et un nouveau consentement). Secrets des paramètres App Service et Functions (les lire donne les clés). Deux NSG en série, celui du sous-réseau et celui de la machine, sont jugés séparément |
| Délai du premier résultat sur Azure | 3,7 s en staging, file d'attente comprise, sur un abonnement presque vide. À relever sur un abonnement qui travaille : `python scripts/first_result_report.py --provider azure --steps` |
| Détections Azure legacy | Décision 43 : AZ-21 à AZ-28 remplacent les plus utiles. **Reste à faire** : les valider sur de vraies ressources, puis ne plus lancer les autres sur Azure (`scan_all_resources` dans `workers/tasks.py`) |
| Limites d'AZ-21 à AZ-28 | Ignorés, sans le dire : bases SQL en pool élastique, Redis Enterprise et Managed Redis, Cosmos DB hors API SQL, en débit partagé, en multi-écriture ou en offre gratuite. Un service sans 28 jours de mesures n'est jamais signalé. Le prix Cosmos DB est le prix catalogue, sans remise |
| Exclusions du rôle Azure | `*/read` inclut les futures lectures ajoutées par Microsoft : relire la liste chaque trimestre |
| Données ML anonymisées | Rétention de 3 ans prévue par `cleanup_old_ml_data`, mais la tâche n'est pas planifiée. Durée non affichée tant qu'elle n'est pas appliquée (question ouverte 13) |
