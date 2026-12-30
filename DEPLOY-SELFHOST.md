# Production deployment: Docker + Cloudflare Tunnel

Production runs on this host as a Docker Compose stack and is published through
a named Cloudflare Tunnel. Cloudflare terminates public TLS, so no application
container listens on a public interface and inbound ports 80/443 are not
required.

```text
api.krm.fyi -> Cloudflare -> named tunnel -> 127.0.0.1:18080 -> web:8080
legacy hosts -> Cloudflare -> named tunnel -> 127.0.0.1:18081 -> Caddy redirects
web -> redis:6379 (private Docker network)
```

The image contains the read-only SQLite database built from the vendored data.
Redis holds mutable jobs, sessions, registrations, and issued keys in the
`redis-data` Docker volume.

## Files and host services

| Component | Role |
|---|---|
| `docker-compose.prod.yml` | Runs `web`, persistent Redis, and the legacy redirect origin |
| `Caddyfile` | Internal HTTP reverse proxy and legacy-host redirects; it does not terminate public TLS |
| `.env` | Production configuration and secrets; never commit it |
| `cloudflared-transparency.service` | User-level systemd service running the named tunnel |
| `~/.cloudflared/config.yml` | Tunnel ingress rules and credentials path |

## 1. Prerequisites

- Docker Engine and the Compose plugin.
- A Cloudflare named tunnel with a DNS route for `api.krm.fyi`.
- A tunnel ingress rule forwarding the canonical hostname to
  `http://127.0.0.1:18080` and any legacy hostnames to
  `http://127.0.0.1:18081`.
- The tunnel credential file referenced by `~/.cloudflared/config.yml`.

Keep both published Compose ports bound to `127.0.0.1`. They are origins for
`cloudflared`, not public listeners.

## 2. Configure `.env`

```bash
cp .env.example .env
```

Set these production values:

| Variable | Production value |
|---|---|
| `SITE_ADDRESS` | `api.krm.fyi` |
| `DOWNLOAD_URL_SECRET` | Stable random secret, for example from `openssl rand -hex 32` |
| `ALLOW_DEMO_KEYS` | `0` |
| `GOOGLE_CLIENT_ID` | OAuth 2.0 Web client ID with `https://api.krm.fyi` as an authorized JavaScript origin |
| `ADMIN_EMAILS` | Comma-separated administrator addresses |
| `PUBLIC_BASE_URL` | `https://api.krm.fyi` |
| `APP_VERSION` | Commit SHA being deployed |
| `ANTHROPIC_API_KEY` | Optional; enables `/api/ask` |
| `ALLOWED_ORIGINS` | Empty for the same-origin bundled UI |

Leave `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` empty. Do not set
`REDIS_URL` in `.env`; Compose supplies `redis://redis:6379/0` to the web
container.

## 3. Deploy

Start the full stack the first time:

```bash
docker compose -f docker-compose.prod.yml up -d --build
systemctl --user enable --now cloudflared-transparency.service
```

For a routine application rollout, first make sure the working tree contains
only the reviewed release. Build the image, set `APP_VERSION` in `.env` to the
commit SHA, and recreate only the web container:

```bash
docker compose -f docker-compose.prod.yml build web
docker compose -f docker-compose.prod.yml up -d --no-deps --no-build --force-recreate web
```

When unrelated work is present in the checkout, build the exact committed tree
instead of the working directory:

```bash
git archive --format=tar HEAD | docker build --tag transparency-report-api-web:latest -
docker compose -f docker-compose.prod.yml up -d --no-deps --no-build --force-recreate web
```

This keeps Redis and Caddy running while the application container is replaced.

## 4. Verify

Check the containers and tunnel first:

```bash
docker compose -f docker-compose.prod.yml ps
systemctl --user status cloudflared-transparency.service
```

Then verify both the loopback origin and public route:

```bash
curl -fsS http://127.0.0.1:18080/readyz
curl -fsS http://127.0.0.1:18080/version
curl -fsS https://api.krm.fyi/readyz
curl -fsS https://api.krm.fyi/version
```

The public `/version` response and `X-Version` header should match the release
SHA, and the reported state backend should be `redis`.

## 5. Operations and rollback

```bash
# Application logs
docker compose -f docker-compose.prod.yml logs -f web

# Tunnel logs
journalctl --user -u cloudflared-transparency.service -f

# Back up Redis state
docker run --rm -v transparency-report-api_redis-data:/data -v "$PWD":/backup \
  alpine tar czf /backup/redis-backup.tar.gz -C /data .
```

To roll back, rebuild the last known-good commit, restore its SHA in
`APP_VERSION`, recreate only `web`, and repeat the verification checks. The
Redis volume is not replaced during an application rollback.

Refresh the vendored dataset before building when upstream data changes. Use
`scripts/refresh-dataset.sh` for the VLOP snapshot and
`scripts/revendor_data.py` for the other snapshots.

## Scheduled pulls

The host runs `deploy/transparency-pulls.timer` daily at 06:37 UTC with up to
15 minutes of jitter. The timer catches up after downtime. The [source registry](scripts/report_sources.py)
defines publication cadence and polling independently. Monthly sources are checked
weekly. Quarterly and half-yearly feeds are checked every 14 or 28 days, with
three-day checks in selected release months. ANPD sets ECA dates of
[1 March and 1 September](https://www.gov.br/anpd/pt-br/assuntos/relatorios-transparencia).
The ECA collector discovers new directory entries and chart CSVs. New PDF annexes
and date ranges need human extraction. DSA monthly decisions are automatic. DSA
filing templates, historical series and other manually transcribed reports keep
their existing review process.

Use separate, pinned worktrees. The schedule runs installed collectors only and
never pulls executable code from the network. The host needs Python 3.12, curl,
pdftotext, Docker Compose, git and a persistent user systemd manager. For a new
installation, start at the exact API commit already deployed and a compatible
archive checkout.

```bash
base="$HOME/.local/share/transparency-refresh"
mkdir -p "$base" "$HOME/.config/systemd/user"
git worktree add -b automatic/snapshots "$base/api" HEAD
git -C "$HOME/dsa-transparency-data" worktree add --detach "$base/sources" HEAD
python3.12 -m venv "$base/venv"
"$base/venv/bin/python" -m pip install -r requirements.txt -r requirements-pulls.txt pytest httpx
install -m644 deploy/transparency-pulls.{service,timer} "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now transparency-pulls.timer
systemctl --user start transparency-pulls.service
```

For a collection-only check, omit `--production` and use a separate state directory.
Omit `--only` to check every source. Use `--force` to bypass the due-date check.

```bash
base="$HOME/.local/share/transparency-refresh"
"$base/venv/bin/python" "$base/api/scripts/pull_reports.py" \
  --state "$base/preview" --data-repo "$base/sources" --force --only brazil-eca
systemctl --user list-timers transparency-pulls.timer
journalctl --user -u transparency-pulls.service -n 80
cat "$base/state/status.json"
```

A collector failure leaves its published data untouched. New snapshots must
retain every prior observation and pass duplicate and schema checks. Corrections
stay under `state/incoming/<source>` for review until the next attempt. A failed
source is retried the next day, independently of other schedules. The service
reports failure if any source needs attention. Review the source against its
archive before accepting a revision. The last accepted inputs are retained under
`state/accepted` for rolling feeds.

For additions, the timer reseeds SQLite and runs API tests, commits data only on
the **local** `automatic/snapshots` branch and builds that commit. The deploy script
checks the current version and validates an isolated image before recreating only
`web`. Failed readiness or query checks restore the previous image and version.
The `previous` Docker tag retains the prior image. Redis and Caddy stay running.
There are no scheduled pushes to GitHub.

Before a code release, stop the timer and let any running pull finish. Integrate
the local snapshot commits (`git log main..automatic/snapshots -- data`) into
the release and retain corresponding source archives. Fast-forward the scheduled
worktree to the new release after deploying it. Update the pinned sources
worktree when adopting reviewed collector changes and reconcile any accepted
source directories. Re-enable the timer. If another version is live, automatic
deployment stops to avoid replacing newer code.
