# Spécification technique — `homelab-status`

| Champ | Valeur |
| :--- | :--- |
| **Nom du projet** | `homelab-status` |
| **Version du document** | 0.1 (draft) |
| **Statut** | En revue |
| **Auteur** | *(toi)* |
| **Date** | *(date)* |
| **Repo** | `github.com/<toi>/homelab-status` |
| **Cible de déploiement** | LXC Proxmox dédié, Docker Compose, Cloudflare Tunnel |

---

## 1. Contexte et objectifs

### 1.1 Contexte

Le homelab comporte plusieurs services auto-hébergés (Proxmox, Wazuh, services Docker) dont la disponibilité n’est pas supervisée de manière centralisée et historique. Wazuh couvre la sécurité mais pas la disponibilité applicative. Il manque un tableau de bord simple, consultable depuis un navigateur, donnant l’état UP/DOWN et l’historique récent de chaque cible.

### 1.2 Objectifs

- **O1** — Fournir un tableau de bord web listant l’état de disponibilité de cibles HTTP configurables.
- **O2** — Conserver un historique glissant sur 7 jours minimum, consultable dans l’UI.
- **O3** — Exposer le service via Cloudflare Tunnel + Cloudflare Access, sans ouverture de port sur la box.
- **O4** — Mettre en place une pipeline CI/CD complète (lint, tests, sécurité, build, scan, déploiement, smoke test, rollback) servant de support d’apprentissage.
- **O5** — Remonter les événements applicatifs dans Wazuh via des logs JSON structurés et des règles custom.

### 1.3 Non-objectifs

- **N1** — Pas de supervision système (CPU, RAM, disque) : ce n’est pas un remplaçant de Prometheus/Grafana.
- **N2** — Pas de gestion multi-utilisateurs : l’auth est déléguée à Cloudflare Access.
- **N3** — Pas de haute disponibilité : un seul nœud, redémarrage manuel acceptable.
- **N4** — Pas d’alerting sortant (mail, Slack) dans le MVP : Wazuh assure la notification.

---

## 2. Périmètre

### 2.1 Inclus (MVP)

- Application web (backend + page HTML statique).
- Worker de vérification périodique.
- Configuration des cibles via fichier YAML monté.
- Stockage SQLite sur volume Docker.
- Exposition via Cloudflare Tunnel + Access.
- Pipeline CI/CD GitHub Actions.
- Agent Wazuh + règles custom minimales.

### 2.2 Exclu (MVP)

- Interface d’ajout/suppression de cibles via l’UI.
- Authentification applicative.
- Notifications (mail, webhook).
- Métriques Prometheus.

---

## 3. Exigences fonctionnelles

| ID | Exigence | Priorité |
| :--- | :--- | :--- |
| **EF-01** | L’application expose `GET /` retournant une page HTML listant les cibles avec statut courant, dernière vérification et latence. | Must |
| **EF-02** | L’application expose `GET /api/status` retournant un JSON avec l’état courant de toutes les cibles. | Must |
| **EF-03** | L’application expose `GET /healthz` retournant `200 OK` si l’app et la base sont opérationnelles. | Must |
| **EF-04** | Un worker interne vérifie chaque cible toutes les 60 s (configurable) avec un timeout de 5 s. | Must |
| **EF-05** | Chaque vérification enregistre : horodatage UTC, code HTTP, latence en ms, message d’erreur éventuel. | Must |
| **EF-06** | L’historique est conservé 7 jours, puis purgé automatiquement. | Must |
| **EF-07** | Les cibles sont déclarées dans un fichier `targets.yaml` monté dans le conteneur, avec `name`, `url`, `expected_status` optionnel. | Must |
| **EF-08** | La page HTML affiche l’historique des 24 dernières heures sous forme de timeline simple par cible. | Should |
| **EF-09** | L’application journalise chaque événement en JSON structuré sur stdout (voir §8.1). | Must |
| **EF-10** | L’application recharge `targets.yaml` sans redémarrage (SIGHUP ou polling). | Could |

---

## 4. Exigences non-fonctionnelles

| ID | Exigence | Priorité |
| :--- | :--- | :--- |
| **ENF-01** | L’image Docker finale doit peser moins de 150 Mo et tourner en utilisateur non-root. | Must |
| **ENF-02** | Le Dockerfile doit être multi-stage et produire une image reproductible (tag de base épinglé). | Must |
| **ENF-03** | Le temps de démarrage de l’app doit être inférieur à 5 s (healthcheck Docker). | Must |
| **ENF-04** | La consommation mémoire doit rester sous 256 Mo en régime nominal. | Should |
| **ENF-05** | Aucun port ne doit être publié sur l’hôte ; seul `cloudflared` initie une connexion sortante. | Must |
| **ENF-06** | L’accès au service est protégé par Cloudflare Access (allowlist d’e-mails). | Must |
| **ENF-07** | Toutes les communications client → service sont en HTTPS. | Must |
| **ENF-08** | Aucun secret ne doit être présent dans le repo, dans l’image ou dans les logs. | Must |
| **ENF-09** | Les logs applicatifs doivent être parsables par Wazuh (une ligne JSON = un événement). | Must |
| **ENF-10** | Le déploiement doit être réversible en moins de 2 minutes via rollback de tag. | Must |

---

## 5. Architecture technique

### 5.1 Vue d’ensemble

```text
Client (navigateur)
   │  HTTPS + Cloudflare Access
   ▼
Cloudflare Edge
   │  Tunnel (connexion sortante établie par cloudflared)
   ▼
LXC Proxmox "status"
   ├── conteneur cloudflared
   ├── conteneur app (FastAPI ou Node, non-root, image minimale)
   │     └── volume nommé : /data (SQLite)
   └── agent Wazuh (sur l’hôte LXC)
         └── logcollector → logs Docker de app et cloudflared
```

### 5.2 Composants

| Composant | Rôle | Techno proposée |
| :--- | :--- | :--- |
| `app` | API + UI + worker de vérification | FastAPI (Python 3.12) ou Fastify (Node 20) |
| `cloudflared` | Tunnel sortant vers Cloudflare | Image officielle `cloudflare/cloudflared` |
| `db` | Stockage historique | SQLite (fichier sur volume) |
| Agent Wazuh | Collecte et forwarding des logs | Agent Wazuh installé sur l’hôte LXC |

### 5.3 Choix techniques et justifications

- **SQLite plutôt que Postgres** : volumétrie négligeable (une ligne par cible par minute, soit ~10 k lignes/semaine), pas de concurrence en écriture significative, simplicité opérationnelle.
- **Un seul conteneur applicatif** (API + UI + worker) : évite la complexité d’un scheduler séparé pour un MVP.
- **Cloudflare Access pour l’auth** : supprime le besoin d’implémenter login/session, aligné avec le principe « ne pas réinventer l’auth ».
- **Push SSH pour le déploiement** : simple, explicite, suffisant pour un MVP ; migration vers GitOps possible en V2.

### 5.4 Structure du repo (cible)

```text
homelab-status/
├── .github/workflows/
│   ├── ci.yaml
│   └── cd.yaml
├── app/
│   ├── src/
│   ├── tests/
│   └── pyproject.toml (ou package.json)
├── deploy/
│   ├── compose.yaml
│   ├── compose.prod.yaml
│   ├── targets.example.yaml
│   └── .env.example
├── docs/
│   ├── spec.md
│   └── runbook.md
├── Dockerfile
├── .dockerignore
├── .gitignore
└── README.md
```

---

## 6. Sécurité

### 6.1 Surface d’attaque

Le service n’est **pas** exposé publiquement (Cloudflare Access), mais reste accessible depuis Internet après authentification. La surface se limite à :
- l’endpoint `/` et `/api/status` (lecture),
- `/healthz` (lecture, non authentifié côté Cloudflare si tu veux un monitoring externe — à décider).

### 6.2 Exigences de sécurité

| ID | Exigence |
| :--- | :--- |
| **SEC-01** | Aucun port publié sur l’hôte ; seul le trafic sortant vers Cloudflare est autorisé. |
| **SEC-02** | Cloudflare Access : allowlist d’e-mails, session limitée à 24 h. |
| **SEC-03** | Aucune URL cible ne peut être ajoutée depuis l’UI (liste blanche en YAML). |
| **SEC-04** | Les URLs dans `targets.yaml` sont validées au chargement : schéma `http`/`https`, host non vide. |
| **SEC-05** | Headers de sécurité : `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy` minimale, pas de `Server` header détaillé. |
| **SEC-06** | Tokens (Cloudflare Tunnel, éventuel token Wazuh/Proxmox) injectés via `.env` sur l’hôte, jamais dans l’image. |
| **SEC-07** | Les secrets ne doivent jamais apparaître dans les logs ; filtre de redaction en place. |
| **SEC-08** | L’image est scannée à chaque build ; aucune CVE `CRITICAL` non traitée au moment du déploiement. |
| **SEC-09** | L’image de base est reconstruite au moins une fois par semaine (build planifié). |

---

## 7. Pipeline CI/CD

### 7.1 Déclencheurs

| Événement | Pipeline exécutée |
| :--- | :--- |
| Pull request vers `main` | CI seule |
| Merge dans `main` | CI + CD (avec approbation manuelle) |
| `schedule` hebdomadaire | Build + scan de l’image de base (détection de nouvelles CVE) |

### 7.2 Étapes CI

| # | Étape | Outil | Critère de succès |
| :--- | :--- | :--- | :--- |
| 1 | Lint + format | `ruff`, `black` | Aucune erreur |
| 2 | Tests unitaires | `pytest` | Couverture ≥ 70 % sur `src/` |
| 3 | Secret scan | `gitleaks` | Aucun secret détecté |
| 4 | SAST | `semgrep` (ruleset OWASP) | Aucun finding HIGH/CRITICAL |
| 5 | SCA | `trivy fs .` | Aucune CVE HIGH/CRITICAL non whitelistée |
| 6 | Build multi-stage | BuildKit | Image < 150 Mo, user non-root |
| 7 | Scan image | `trivy image` | Aucune CVE CRITICAL |
| 8 | SBOM | `syft` | Fichier SBOM généré et archivé en artefact |
| 9 | Push GHCR | `docker/build-push-action` | Tags `sha-<court>` et `<semver>` |

### 7.3 Étapes CD

| # | Étape | Détail |
| :--- | :--- | :--- |
| 1 | Approbation | GitHub Environment `production`, reviewer requis |
| 2 | Déploiement | SSH sur le LXC : `export TAG=sha-xxxx && docker compose pull && docker compose up -d` |
| 3 | Smoke test | `curl -f http://localhost:8000/healthz` sur le LXC, timeout 30 s |
| 4 | Rollback | Si smoke test KO, redéploiement avec le tag précédent et alerte |

### 7.4 Contraintes

- **Artefact immuable** : l’image déployée est exactement celle scannée en CI.
- **Secrets** : `GITHUB_TOKEN` (GHCR), clé SSH de déploiement en GitHub Secrets.
- **Pas de `latest`** en production.
- **Reproductibilité** : tags d’image de base épinglés, `--pull` en CI.

---

## 8. Observabilité

### 8.1 Format des logs

Une ligne JSON par événement sur stdout :

```json
{"ts":"2026-12-03T14:22:01Z","level":"info","event":"check_ok","target":"wazuh","status_code":200,"latency_ms":42}
{"ts":"2026-12-03T14:22:01Z","level":"warn","event":"check_failed","target":"proxmox","error":"timeout"}
{"ts":"2026-12-03T14:22:00Z","level":"info","event":"config_loaded","targets_count":5}
```

Champs obligatoires : `ts`, `level`, `event`. Champs spécifiques selon l’événement.

### 8.2 Règles Wazuh minimales

| ID | Règle | Sévérité |
| :--- | :--- | :--- |
| **WZ-01** | `check_failed` répété > 3 fois en 5 min pour une même cible | 8 |
| **WZ-02** | `config_loaded` avec `targets_count` = 0 | 10 |
| **WZ-03** | Erreurs `cloudflared` répétées (> 5 en 5 min) | 7 |
| **WZ-04** | Redémarrage du conteneur `app` détecté | 6 |

### 8.3 Healthcheck

- Docker `healthcheck` sur `app` : `curl -f http://localhost:8000/healthz` toutes les 30 s.
- `cloudflared` : healthcheck natif de l’image.

---

## 9. Déploiement et exploitation

### 9.1 Prérequis sur le LXC

- LXC Debian 12, 2 vCPU, 1 Go RAM, 10 Go disque.
- Docker Engine + Compose V2.
- Agent Wazuh configuré avec `logcollector` sur les logs Docker.
- `/opt/homelab-status/` contenant `compose.yaml`, `.env`, `targets.yaml`.

### 9.2 Procédure de déploiement

1. Merge PR → pipeline CD déclenchée.
2. Approbation manuelle.
3. SSH sur le LXC, `docker compose pull` + `up -d`.
4. Smoke test automatique.
5. En cas d’échec, rollback automatique.

### 9.3 Runbook minimal (`docs/runbook.md`)

- **Service down** : `docker compose ps`, `docker compose logs app --tail 100`, vérifier `cloudflared`.
- **Rollback manuel** : éditer `.env` avec le tag précédent, `docker compose up -d`.
- **Rotation du token Cloudflare** : procédure documentée, mise à jour de `.env`, redémarrage `cloudflared`.
- **Ajout d’une cible** : éditer `targets.yaml`, `docker compose restart app` (ou SIGHUP si EF-10 implémenté).

---

## 10. Jalons

| Jalon | Contenu | Critère de sortie |
| :--- | :--- | :--- |
| **J1 — App locale** | App + worker + SQLite + Dockerfile multi-stage + Compose local | `docker compose up` fonctionne, `/healthz` OK, 1 cible vérifiée |
| **J2 — Exposition** | LXC + cloudflared + Cloudflare Access + domaine | Accès à `/` depuis un navigateur externe via Access |
| **J3 — CI** | Workflow `ci.yaml` complet | PR bloquée si une étape échoue |
| **J4 — CD** | Workflow `cd.yaml` + smoke test + rollback | Déploiement automatique après merge, rollback testé |
| **J5 — Observabilité** | Logs JSON + agent Wazuh + règles WZ-01 à WZ-03 | Alerte Wazuh déclenchée sur arrêt simulé d’une cible |

---

## 11. Critères d’acceptation

- **CA-01** : depuis un navigateur externe, l’accès à `/` nécessite une authentification Cloudflare Access et affiche l’état des cibles.
- **CA-02** : l’arrêt d’un service cible déclenche un passage à DOWN en moins de 2 minutes dans l’UI.
- **CA-03** : une PR qui introduit un secret ou une vulnérabilité HIGH est bloquée par la CI.
- **CA-04** : un merge dans `main` déclenche le déploiement, le smoke test passe, et le rollback est démontré une fois.
- **CA-05** : `docker images` montre une image finale < 150 Mo et `docker inspect` confirme un utilisateur non-root.
- **CA-06** : un `check_failed` répété génère une alerte dans Wazuh.
- **CA-07** : aucun port n’est publié sur le LXC (`docker compose ps` ne montre que `cloudflared` sans `0.0.0.0:xxx` sur l’app).

---

## 12. Risques et points d’attention

| Risque | Mitigation |
| :--- | :--- |
| Cloudflare Access mal configuré → service public | Test d’accès depuis un navigateur non authentifié avant mise en prod |
| Token Cloudflare commité par erreur | `gitleaks` en CI + rotation documentée |
| Wazuh ne parse pas les logs JSON | Test unitaire sur le format + validation côté Wazuh avant J5 |
| Fuite du volume SQLite | Volume local uniquement, pas de backup dans le MVP (documenté) |
| Pipeline trop lente → contournée | Mesurer la durée CI, garder < 5 min, fail fast sur étapes 1–3 |

---

