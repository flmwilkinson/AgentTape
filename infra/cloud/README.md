# Cloud deploy: VPS + Neon + Vercel

How AgentTape runs in production.

| Concern                                  | Where                          | Cost             |
| ---------------------------------------- | ------------------------------ | ---------------- |
| Backend services + Redis + Caddy ingress | Contabo Cloud VPS (8 GB RAM)   | about £6.50/mo   |
| Postgres database (with backups)         | Neon Launch, pay as you go     | capped at $15/mo |
| Web frontend                             | Vercel (Hobby)                 | £0               |
| Domain                                   | your registrar                 | about £1/mo      |

Neon bills for every minute the database is awake. The services are built
around that: see [The hourly database window](#the-hourly-database-window)
before adding anything that queries Postgres.

---

## 0. Rotate the secrets you leaked (5 min)

Your old `.env` was pasted into a chat transcript. **Before any of this**,
revoke and reissue every key in it. Sources:

- `GITHUB_TOKEN` → https://github.com/settings/tokens
- `HUGGINGFACE_TOKEN` → https://huggingface.co/settings/tokens
- `ANTHROPIC_API_KEY` → https://console.anthropic.com/settings/keys
- `VOYAGE_API_KEY` → https://www.voyageai.com/
- `STACKEXCHANGE_KEY` → https://stackapps.com/apps/oauth
- `BLUESKY_APP_PASSWORD` → https://bsky.app/settings/app-passwords (delete + create new)
- `PRODUCT_HUNT_TOKEN` → https://api.producthunt.com/v2/oauth/applications

Don't paste them anywhere outside the new VPS's `.env`.

## 1. Sign up — Neon, a VPS, Vercel (~10 min)

1. **Neon** — https://console.neon.tech/signup
   - Create project: name `agenttape`, region closest to your VPS.
   - Set the **maximum compute size to 0.25 CU** and a **monthly spending
     limit of $15**. Production's database is called `neondb`. Copy the **pooled connection string** from
     "Connection Details" → "Pooled connection". It looks like:
     `postgresql://user:password@ep-xxx-pooler.region.aws.neon.tech/neondb?sslmode=require`
   - In your project settings, install the `vector` extension (Neon UI →
     Extensions → search `vector` → Enable). Without this, the migration
     fails because the agents.embedding column needs pgvector.
2. **A VPS**: Debian 12 with at least 8 GB of RAM. Production uses a
   Contabo Cloud VPS in the EU.
3. **Vercel** — https://vercel.com/signup (uses your GitHub).

## 2. Provision the VPS (~5 min)

[`cloud-init.sh`](./cloud-init.sh) installs Docker, creates the `deploy`
user and turns off password logins. Edit the `SSH_PUBKEY=` line at the top
to your public key first. Then either paste it into the provider's "cloud
config / user data" box or, if there isn't one (Contabo), copy it to the
server as root and run it there. Note the server's IPv4 address.

## 3. SSH in + clone (~3 min)

```bash
ssh deploy@<server-ip>
cd /opt/agenttape
git clone https://github.com/flmwilkinson/AgentTape .
```

## 4. Configure secrets (~5 min)

```bash
cp infra/cloud/.env.cloud.example .env
chmod 600 .env
nano .env   # or vim
```

Paste:
- Your **Neon connection string** as `DATABASE_URL`. **Replace
  `postgresql://` with `postgresql+asyncpg://`** so SQLAlchemy uses the
  async driver. Keep `?sslmode=require` at the end.
- Your **rotated** API keys.
- `NEON_COMPUTE_UNITS`: the maximum compute size you set in Neon.
- `SITE_REVALIDATE_SECRET`: any long random string. Use the same value in
  step 7.
- Save and close.

## 5. Bring up the stack (~5 min, mostly building images)

```bash
docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build
```

What happens, in order:

1. `redis` starts and reports healthy.
2. `migrate` runs `alembic upgrade head` against Neon and exits 0.
3. `api`, `snapshotter`, `realtime`, `discovery`, `ingestion` and
   `scoring` start and become healthy.
4. `caddy` starts and provisions Let's Encrypt certs as soon as DNS
   resolves.

Watch progress:

```bash
docker compose -f infra/cloud/docker-compose.cloud.yml logs -f migrate
```

When migrate exits 0, you can `Ctrl+C` and tail the api:

```bash
docker compose -f infra/cloud/docker-compose.cloud.yml logs -f api
```

## 6. DNS (~5 min, in your registrar)

Add A records pointing to the server's IP:

| Host                       | Type  | Target                |
| -------------------------- | ----- | --------------------- |
| `api.agenttape.com`         | A     | `<server-ip>`        |
| `ws.agenttape.com`          | A     | `<server-ip>`        |
| `ingestion.agenttape.com`   | A     | `<server-ip>`        |
| `scoring.agenttape.com`     | A     | `<server-ip>`        |
| `discovery.agenttape.com`   | A     | `<server-ip>`        |

Apex `agenttape.com` and `www.agenttape.com` will point at Vercel — set
those in step 7.

DNS propagation usually takes <5 min for new records. Caddy auto-grabs
TLS certs as soon as `api.agenttape.com` resolves to the box.

## 7. Vercel (web frontend) (~5 min)

- New project → import `flmwilkinson/AgentTape`.
- **Root Directory**: `apps/web`.
- **Environment Variables**:
  - `NEXT_PUBLIC_API_URL=https://api.agenttape.com/api`
  - `NEXT_PUBLIC_REALTIME_URL=wss://ws.agenttape.com`
  - `REVALIDATE_SECRET`: the same value as `SITE_REVALIDATE_SECRET` on the
    server.
- Deploy. Add `agenttape.com` and `www.agenttape.com` as custom domains
  (Vercel will tell you the exact A / CNAME records to add at your
  registrar).

## 8. Smoke test (~2 min)

From your laptop:

```bash
curl -s https://api.agenttape.com/healthz
# {"status":"ok","service":"api"}

curl -s https://api.agenttape.com/agents | head -c 200
# Should return JSON

open https://agenttape.com
# Should render the floor with live data from your new backend
```

On a brand-new server the API answers 503 until the first window has
built a snapshot. To run one straight away:

```bash
docker compose -f infra/cloud/docker-compose.cloud.yml exec scoring python -m scoring.run window
```

**Close your laptop.** Stack stays up. Welcome to "real" deployment.

---

## The hourly database window

Neon charges while the database is awake, and it goes back to sleep after
5 quiet minutes. So the services do all their database work together, once
an hour, and leave it alone in between.

```
 collectors --> Redis queue --+
                              |   once an hour
 live ticker <-- Redis        +--> Neon --> snapshot in Redis --> API, live feed --> site
```

1. **Between windows**, ingestion and discovery keep collecting on their
   normal schedules. Readings go to the live ticker at once and into a
   queue in Redis, which is saved to disk so a restart loses nothing.
2. **Every hour**, scoring opens the window. Ingestion and discovery write
   their queues, scoring recomputes everything, the indexes and the daily
   tidy-up run if they are due, and `snapshotter` builds a fresh copy of
   everything the site shows.
3. **The API and live feed read only that copy.** Visitors never wake the
   database, and the site stays up on the last copy if Neon is down.
4. Scoring then tells the site to rebuild its pages.

**Budget.** Scoring estimates the month's Neon bill as it goes. If the
month is heading over `NEON_MONTHLY_BUDGET_USD`, windows drop to one every
6 hours, and if the money has run out they stop until next month. The
estimate assumes `NEON_COMPUTE_UNITS` is the maximum compute size set in
Neon, so change both together. Neon's own spending limit is the backstop.

**Rules for new code**

- Don't query Postgres from a request or a timer. Do it inside a window
  (`window.py` in each service).
- New data for the site goes in the snapshot
  (`apps/api/src/agenttape_api/snapshot/`).

```bash
# How the last window went
docker compose -f infra/cloud/docker-compose.cloud.yml exec redis redis-cli get window:last

# Readings waiting to be saved
docker compose -f infra/cloud/docker-compose.cloud.yml exec redis redis-cli xlen q:signals

# Run a window now (costs a few minutes of database time)
docker compose -f infra/cloud/docker-compose.cloud.yml exec scoring python -m scoring.run window
```

## Day-2 ops cheatsheet

```bash
# Update to latest main
ssh deploy@<ip>
cd /opt/agenttape
git pull
docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build
# `migrate` runs alembic upgrade head automatically; safe to redeploy.
# It needs the database, so a deploy fails while Neon is suspended.

# Logs for one service
docker compose -f infra/cloud/docker-compose.cloud.yml logs -f api

# Force a slow-tier ingestor run (normally fires daily 03:30 UTC)
docker compose -f infra/cloud/docker-compose.cloud.yml \
  --profile cron run --rm slow-tier

# Manual database peek (Neon dashboard usually easier)
docker compose -f infra/cloud/docker-compose.cloud.yml exec api \
  python -c "import os; print(os.environ['DATABASE_URL'])"

# Status of the daily slow-tier timer
sudo systemctl list-timers agenttape-*
sudo journalctl -u agenttape-slow-tier --since today
```

## When to graduate

Add the next thing only when something specifically hurts:

- **"I'm worried about leaking secrets"** → install Doppler, point compose's `env_file` at `doppler run`.
- **"I lost data once"** → Neon can restore to an earlier point in time; check how far back your plan's history goes.
- **"It went down for an hour and I didn't notice"** → UptimeRobot free tier, one HTTP check per `/healthz`.
- **"VPS RAM is full"** → move to the next VPS size up.
- **"The Neon budget runs out early"** → raise `NEON_MONTHLY_BUDGET_USD` and Neon's spending limit together, or make the window less frequent with `WINDOW_INTERVAL_SECONDS`.
