# homelab-status

Service léger de supervision HTTP et laboratoire pratique de **CI/CD complète** (lint, tests, scan de secrets, SAST, SCA, build Docker durci, scan d'image, SBOM, push GHCR immuable, déploiement SSH avec approbation, smoke test et rollback automatique).

Spécification technique complète : [docs/specs.md](docs/specs.md).
Procédures d'exploitation : [docs/runbook.md](docs/runbook.md).

## Architecture

- **Backend & Worker (`app/src/`)** : FastAPI + worker asynchrone (`httpx`) + SQLite (historique 7 jours, timeline 24 h par tranches de 30 min) + logs JSON structurés avec redaction de secrets + rechargement à chaud de `targets.yaml` (`SIGHUP` et détection `mtime`).
- **Exposition (`deploy/compose.prod.yaml`)** : aucun port publié sur l'hôte, trafic entrant uniquement via `cloudflared` + Cloudflare Access.
- **Observabilité (`deploy/wazuh/`)** : règles Wazuh personnalisées `WZ-01` à `WZ-04` pour logs JSON.
- **CI/CD (`.github/workflows/`)** :
  - `ci.yaml` : `ruff`, `black`, `pytest` (couverture ≥ 70 %), `gitleaks`, `semgrep` (OWASP + Python), `trivy fs`, build multi-stage non-root (< 150 Mo), smoke test conteneur, `trivy image`, SBOM SPDX (`syft`), push GHCR (`sha-<court>` / `<semver>`), et rebuild hebdomadaire (`schedule`).
  - `cd.yaml` : déploiement sur environnement `production` (approbation manuelle), mise à jour du tag immuable via SSH, smoke test `/healthz` (timeout 30 s) et rollback automatique en cas d'échec.

## Démarrage rapide en local

### Python (dev & tests)

```bash
cd app
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

ruff check src tests
black --check src tests
pytest
```

Lancer l'application en local :

```bash
TARGETS_FILE=../deploy/targets.example.yaml \
DB_PATH=./local-status.db \
CHECK_INTERVAL_SECONDS=15 \
uvicorn src.main:create_app --factory --reload --port 8000
```

### Docker Compose (local)

```bash
docker compose -f deploy/compose.yaml up --build
```

Accès local :
- Dashboard HTML : `http://127.0.0.1:8000/`
- API JSON : `http://127.0.0.1:8000/api/status`
- Healthcheck : `http://127.0.0.1:8000/healthz`

## Configuration CI/CD GitHub

1. **Branch protection sur `main`** : exiger les status checks `1-2. Lint, format & pytest (>= 70%)`, `3-5. Secret scan, SAST & SCA`, et `6-9. Build, size/non-root check, Trivy image, SBOM & Push`.
2. **GitHub Environment `production`** : activer *Required reviewers* pour l'étape d'approbation manuelle CD.
3. **Secrets GitHub** :
   - `DEPLOY_HOST` : IP ou hostname du LXC
   - `DEPLOY_USER` : utilisateur SSH dédié au déploiement
   - `DEPLOY_SSH_KEY` : clé privée SSH de déploiement
   - `DEPLOY_SSH_KNOWN_HOSTS` *(recommandé)* : empreinte `ssh-keyscan` du LXC
   - `GHCR_READ_TOKEN` *(optionnel)* : PAT `read:packages` si le package GHCR est privé
