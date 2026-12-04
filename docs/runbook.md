# Runbook d'exploitation — `homelab-status`

Ce document décrit les opérations courantes de déploiement, diagnostic, rollback et maintenance sur l'hôte LXC de production (`/opt/homelab-status/`).

---

## 1. Prérequis sur le LXC

- Debian 12 LXC (2 vCPU, 1 Go RAM, 10 Go disque)
- Docker Engine + Docker Compose V2
- Agent Wazuh installé avec la configuration `deploy/wazuh/ossec-docker-logs.xml`
- Répertoire `/opt/homelab-status/` contenant :
  - `compose.prod.yaml` (copié depuis `deploy/compose.prod.yaml`)
  - `.env` (copié depuis `deploy/.env.example` et complété)
  - `targets.yaml` (copié depuis `deploy/targets.example.yaml` et adapté)

Vérifier les permissions :

```bash
chmod 600 /opt/homelab-status/.env
```

---

## 2. Diagnostic — Service down

1. Vérifier l'état des conteneurs et l'absence de ports exposés sur l'hôte (CA-07) :

```bash
cd /opt/homelab-status
docker compose -f compose.prod.yaml ps
```

2. Vérifier le healthcheck applicatif en interne :

```bash
docker compose -f compose.prod.yaml exec -T app curl -fsS http://localhost:8000/healthz
```

3. Consulter les journaux JSON structurés de `app` et les logs de `cloudflared` :

```bash
docker compose -f compose.prod.yaml logs app --tail 100
docker compose -f compose.prod.yaml logs cloudflared --tail 100
```

---

## 3. Rollback manuel (< 2 min, ENF-10)

### Option A — Via GitHub Actions (recommandée)

1. Ouvrir l'onglet **Actions → CD → Run workflow**.
2. Saisir le tag immuable précédent dans `image_tag` (ex. `sha-a1b2c3d` ou `v0.1.0`).
3. Valider l'approbation de l'environnement `production`.

### Option B — Directement en SSH sur le LXC

```bash
cd /opt/homelab-status
cat .previous_tag
sed -i 's|^IMAGE_TAG=.*|IMAGE_TAG=sha-PRECEDENT|' .env
docker compose -f compose.prod.yaml up -d
docker compose -f compose.prod.yaml exec -T app curl -fsS http://localhost:8000/healthz
```

---

## 4. Rotation du token Cloudflare Tunnel (SEC-06)

1. Dans **Cloudflare Zero Trust → Networks → Tunnels**, générer/récupérer le nouveau token du tunnel.
2. Mettre à jour `CLOUDFLARE_TUNNEL_TOKEN` dans `/opt/homelab-status/.env`.
3. Redémarrer uniquement `cloudflared` :

```bash
cd /opt/homelab-status
docker compose -f compose.prod.yaml up -d --force-recreate cloudflared
docker compose -f compose.prod.yaml logs -f cloudflared --tail 30
```

4. Révoquer l'ancien token dans Cloudflare une fois la connexion rétablie.

---

## 5. Ajout ou modification d'une cible (EF-07, EF-10)

1. Éditer `/opt/homelab-status/targets.yaml` (schéma `http://` ou `https://` obligatoire).
2. Le worker détecte automatiquement le changement de `mtime` au cycle suivant, ou forcer un rechargement immédiat via `SIGHUP` (sans redémarrer le conteneur) :

```bash
docker compose -f compose.prod.yaml kill -s HUP app
```

3. Vérifier dans les logs l'événement JSON `config_loaded` :

```bash
docker compose -f compose.prod.yaml logs app --tail 20
```

---

## 6. Mise en place de la supervision Wazuh

1. Sur le manager Wazuh, copier `deploy/wazuh/local_rules.xml` dans `/var/ossec/etc/rules/local_rules.xml` puis vérifier la syntaxe :

```bash
/var/ossec/bin/wazuh-analysisd -t
systemctl restart wazuh-manager
```

2. Sur le LXC hôte, ajouter l'entrée `localfile` de `deploy/wazuh/ossec-docker-logs.xml` dans `/var/ossec/etc/ossec.conf` puis redémarrer `wazuh-agent`.
3. Tester `WZ-01` en pointant une cible de test vers un port fermé pendant 5 minutes et vérifier la remontée de l'alerte niveau 8 dans Wazuh.
