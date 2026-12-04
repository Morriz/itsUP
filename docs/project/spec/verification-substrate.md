---
description: Live verification substrate for itsUP — host-installed CLI/API/shell-installer archetype, real observable surfaces, deterministic fixture seeding, exact local isolated-root and disposable-Linux-container invocation/teardown commands, concurrency cap, and declared blind spots.
delivered_by:
  - add-install-release-fetch-reliability-trigger
---

# Verification Substrate — Spec

## What it is

Project fill for the `project/<project>/spec/verification-substrate` extension
point declared by `sdlc/procedure/lifecycle/work/verify`, defining itsUP's
system archetype, real observable surfaces, execution host, deterministic
fixture seeding, exact invocation and teardown commands, concurrency cap,
external credential posture, and declared blind spots
(`sdlc/policy/live-verification`).

itsUP's own code runs directly on the host rather than inside containers
(`project/itsup/policy/repository-conventions`), and the repository maintains no
automated unit or scenario test corpus. Static checks run through `make format`,
`make lint`, and `make smoke` (`.github/workflows/test.yml`), and behavioral
verification exercises the real CLI, API, and shell entrypoints directly.

## Canonical fields

### System archetype and cheapest honest oracles

| Surface Class | Real Surface | Oracle & Tier |
| --- | --- | --- |
| Documentation, formatting, and non-runtime static changes | `docs/project/` snippets, rendered `AGENTS.md`, and Python lint/format checks | Tier 0 — `instrukt docs validate`, `instrukt docs render --check`, `make format`, and `make lint`; skip live `verifier` |
| Host-independent CLI commands (`project/itsup/spec/cli`), config validation, artifact generation (`bin/write_artifacts.py`), schema migration, and SOPS/age secrets workflows | Candidate `uv run itsup` / `uv run python` invoked against a seeded temporary `ITSUP_ROOT` carrying `pyproject.toml`, `tpl/`, `projects/`, `secrets/`, and an optional per-slot `SOPS_AGE_KEY_FILE` | Tier 1 / Tier 2 — isolated-root local live execution (`execution_host: local`), verifying CLI exit codes (`project/itsup/spec/cli`), generated `proxy/` and `upstream/` artifacts, and SOPS/age secret round-trips |
| Management REST API (`api/main.py`) — auth-gated, redirect, and file-serving endpoints | Candidate FastAPI app (`api.main:app`) served locally via `uv run uvicorn` on an ephemeral loopback port against the seeded `ITSUP_ROOT` | Tier 1 / Tier 2 — isolated loopback HTTP verification (`execution_host: local`), exercising live HTTP requests and asserting status codes, response headers/bodies, and filesystem state |
| Host dependency installer (`bin/install.sh` / `make install`) and standalone shell check/health scripts (`bin/lint.sh`, `bin/format.sh`, `bin/traefik-healthcheck.sh`, `bin/pi-healthcheck.sh`) | Candidate commit exported via `git archive <HEAD>` into an ephemeral `ubuntu:24.04` container (`git init` + `make install`) or standalone shell invocation against `$SLOT` fixtures and local loopback HTTP stubs | Tier 1 / Tier 2 — disposable Linux container live run (`docker run --rm`, `execution_host: local`) or `ubuntu-latest` CI (`.github/workflows/test.yml`), exercising live execution and adversarial failure perturbations while verifying fail-closed exits, diagnostics, installed binaries, and clean teardown |
| Off-host runtime-boundary checks: host-identity gate (`lib/host_gate.py`) and read-only supervisor template drift (`bin/install-bringup.sh --check-drift`) | Candidate `uv run itsup <host-only-cmd>` off-host refusal and `./bin/install-bringup.sh --check-drift` against an isolated `ITSUP_ROOT` and `SERVICE_DIR` | Tier 1 / Tier 2 — local off-host boundary verification (`execution_host: local`); full container-host runtime orchestration and live S3 backup/restore stay in Known caveats |

### Execution host and concurrency

- **Execution host:** `local` for isolated-root CLI/API/boundary runs and
  disposable Linux container installer verification. `.github/workflows/test.yml`
  runs the baseline `ubuntu-latest` CI pipeline (`make install`, `make format`,
  `make lint`, `make smoke`).
- **Container verification stack:** None (`verification/Dockerfile.verify` and
  `verification/docker-compose.verify.yml` omitted; itsUP's own code is
  host-installed per `project/itsup/policy/repository-conventions`).
- **Max parallel concurrency:** 4 isolated local slots (or 2 concurrent
  disposable Linux installer containers) per host, subject to the ≥20 GiB
  free-disk check (`general/policy/shared-machine-resources`).

### Deterministic fixture seeding (isolated local slot)

Allocate a per-slot temporary directory `$SLOT` outside `<slug>/work` held by a
managed temporary-directory context (for example Python
`tempfile.TemporaryDirectory`) so raw evidence stays outside the worktree and
teardown removes `$SLOT` when the holder exits
(`general/policy/shared-machine-resources`). Populate `$SLOT` from the candidate
checkout root (`$REPO`):

```bash
mkdir -p "$SLOT/secrets" "$SLOT/systemd"
cp "$REPO/pyproject.toml" "$SLOT/pyproject.toml"
cp -R "$REPO/tpl" "$SLOT/tpl"
cp -R "$REPO/samples/projects" "$SLOT/projects"
sed -i.bak 's/enabled: true/enabled: false/' "$SLOT/projects/itsup.yml" && rm -f "$SLOT/projects/itsup.yml.bak"
cat > "$SLOT/secrets/itsup.txt" <<'EOF'
API_KEY=verify-synthetic-key
LETSENCRYPT_EMAIL=verify@example.com
TRAEFIK_ADMIN=admin:$apr1$placeholder
CROWDSEC_APIKEY=verify-synthetic-crowdsec-key
EOF
```

- `pyproject.toml` supplies `lib/migrations.py`'s app-version lookup under
  `root()`.
- `tpl/` supplies `bin/write_artifacts.py`'s Jinja2 templates under
  `root() / "tpl"`.
- Toggling `crowdsec.enabled: false` in `$SLOT/projects/itsup.yml` keeps offline
  artifact-generation runs deterministic; leave `enabled: true` only when
  verifying live CrowdSec plugin resolution (`lib/traefik_plugin.py`).
- For SOPS/age workflows, generate a per-slot key with
  `age-keygen -o "$SLOT/age.key"` and pass `SOPS_AGE_KEY_FILE="$SLOT/age.key"`.
- Leave `$SLOT/.env` absent (or set `SSH_HOST` to a non-matching address) so
  `lib/host_gate.py` remains fail-closed off-host.

### Exact invocation and teardown commands

#### 1. CLI, config validation, artifact generation, migration, and secrets

Run from `<slug>/work` against the seeded `$SLOT`:

```bash
ITSUP_ROOT="$SLOT" uv run itsup validate
ITSUP_ROOT="$SLOT" uv run itsup projects
ITSUP_ROOT="$SLOT" uv run itsup migrate --list
ITSUP_ROOT="$SLOT" uv run python bin/write_artifacts.py
ITSUP_ROOT="$SLOT" SOPS_AGE_KEY_FILE="$SLOT/age.key" uv run itsup <sops-key|encrypt|decrypt|diff-secrets> ...
```

- **Expected outputs:** `validate`, `projects`, `migrate --list`, and
  `bin/write_artifacts.py` exit `0`; `write_artifacts.py` writes generated files
  under `$SLOT/proxy/` and `$SLOT/upstream/`.
- **Teardown:** Exit the temporary-directory holder (removing `$SLOT`, its
  generated artifacts, and raw evidence with zero leftover files).

#### 2. Management REST API (`api/main.py`)

Run from `<slug>/work` on an unused ephemeral loopback port `<port>` against the
seeded `$SLOT` (add fixture `.lsrules` files inside `$SLOT` when exercising
`GET /file`):

```bash
ITSUP_ROOT="$SLOT" uv run uvicorn api.main:app --host 127.0.0.1 --port <port>
```

- **Readiness probe:**
  `curl -fsS -H "X-API-KEY: verify-synthetic-key" "http://127.0.0.1:<port>/projects"`
  returns HTTP `200` with JSON `["example-project"]`.
- **Teardown:** Send `SIGTERM` to the `uvicorn` process group, `wait` for exit,
  then let the temporary-directory holder remove `$SLOT`.

#### 3. Host dependency installer (`bin/install.sh` / `make install`) and standalone shell scripts

`bin/lib/assert-canonical-checkout.sh` refuses `make install` and
`make install-runtime` inside linked git worktrees. Run Linux installer
verification by streaming `git archive <HEAD>` into a standalone git checkout
inside an ephemeral `ubuntu:24.04` container (matching `ubuntu-latest` in
`.github/workflows/test.yml`):

```bash
git archive <HEAD> | docker run --rm -i -e CONTAINER=1 -e DEBIAN_FRONTEND=noninteractive ubuntu:24.04 bash -euo pipefail -c '
  apt-get update -qq && apt-get install -y -qq --no-install-recommends ca-certificates curl wget git make tar gzip xz-utils python3 python3-dev build-essential &&
  curl -LsSf https://astral.sh/uv/install.sh | sh &&
  export PATH="$HOME/.local/bin:$PATH" &&
  mkdir -p /tmp/itsup && tar -x -C /tmp/itsup &&
  cd /tmp/itsup && git init -q && make install && make smoke
'
```

- `build-essential` and `python3-dev` provide the C toolchain and Python headers
  required by `uv sync` to build locked source distributions (`netifaces` in
  `uv.lock`); `DEBIAN_FRONTEND=noninteractive` keeps `apt-get` non-interactive
  for both prerequisite installation and `bin/install.sh`'s `age` package
  install.

- **Adversarial perturbation runs (`project/itsup/policy/reliability-checklist`):**
  Inside the same disposable `ubuntu:24.04` container holding the
  `git archive <HEAD>` checkout, start a local loopback Python HTTP server
  serving each failure fixture (HTTP error, unexpected redirect,
  empty/malformed/non-semver tag, download/install failure) and route the
  script's release-fetch calls to it via a `PATH`-prepended `curl`/`wget` shim
  or script-supported endpoint override, asserting non-zero exit, diagnostics,
  zero malformed URL interpolation, and zero leaked temp files.
- **Teardown:** `docker run --rm` removes the container and its filesystem on
  exit; confirm no verification containers remain (`docker ps -a`).
- **Standalone shell check scripts:** Invoke `./bin/lint.sh`, `./bin/format.sh`,
  `./bin/traefik-healthcheck.sh`, or `./bin/pi-healthcheck.sh` directly from
  `<slug>/work` against `$SLOT` fixtures or local loopback stubs, then release
  the `$SLOT` temporary-directory holder.

#### 4. Off-host runtime-boundary checks (host gate and template drift)

Run from `<slug>/work` against the seeded `$SLOT`:

```bash
ITSUP_ROOT="$SLOT" uv run itsup apply
ITSUP_ROOT="$SLOT" SERVICE_DIR="$SLOT/systemd" ./bin/install-bringup.sh --check-drift
```

- **Expected outputs:** `itsup apply` exits `1` with the `lib/host_gate.py`
  off-host refusal on stderr; `bin/install-bringup.sh --check-drift` runs
  read-only before `assert-canonical-checkout.sh` and `require_host`, exiting
  `0` and listing drifted units against `$SLOT/systemd` (and on Linux against
  `/etc/logrotate.d/itsup`).
- **Teardown:** Exit the temporary-directory holder removing `$SLOT`.

### External sandbox credential-pool references

- No org-level sandbox credential pool is provisioned; local CLI, API, and
  container-installer slots generate synthetic `API_KEY` values and temporary
  `age` keys per run.
- Production infrastructure and CI deployment secrets
  (`project/itsup/spec/environment-variables`, `.github/workflows/reconcile.yml`)
  stay excluded from automated verification runs and reflected artifacts
  (`sdlc/policy/live-verification`).

## Known caveats

- **Container-host-only runtime orchestration (declared blind spot):**
  Host-only CLI commands (`project/itsup/spec/cli`), `make install-runtime`
  (`bin/install-bringup.sh`), host systemd/launchd supervision,
  Traefik/CrowdSec/DNS-honeypot container orchestration, `iptables` blocking,
  and host OpenSnitch integration run only on the configured container host
  (`project/itsup/policy/repository-conventions`). Off-host verification covers
  the fail-closed host gate refusal (`lib/host_gate.py`), generated artifacts,
  and isolated template drift checks.
- **Live S3 backup and restore (declared blind spot):** No local S3-compatible
  emulator stack is maintained in this repository; `bin/backup.py` and
  `bin/restore.py` S3 upload/download paths require either an explicit external
  sandbox S3 endpoint or a declared blind-spot note in `verification-findings`.
- **Read-only OpenSnitch forensic database:** The OpenSnitch SQLite database
  (`OPENSNITCH_DB`) is strictly read-only
  (`project/itsup/policy/opensnitch-database`). Monitor verification exercises
  read paths only against an isolated temporary SQLite fixture copy.
- **Production self-update and VPN/SSH reconcile (declared blind spot):**
  `GET /update-upstream/itsUP` performs a hard reset to `origin/main` in
  production (`project/itsup/spec/api-surface`), and
  `.github/workflows/reconcile.yml` targets the live host over OpenVPN and SSH;
  automated verification covers isolated logic only and skips live production
  reconcile and self-update endpoints.
- **macOS `bin/install.sh` branch (declared blind spot on Linux hosts/CI):**
  The `Darwin` / Homebrew dependency installation path in `bin/install.sh` does
  not execute in Linux containers or `ubuntu-latest` CI; macOS-specific changes
  require a macOS host with isolated temporary boundaries or an explicit
  blind-spot note in `verification-findings`.
- **Public repository evidence boundary:** This repository is public
  (`instrukt.yaml`). Raw verification logs, transcripts, and unredacted outputs
  stay outside Git and public CI artifacts (`sdlc/policy/live-verification`).

## See Also

- [project/itsup/policy/reliability-checklist](../policy/reliability-checklist.md)
- [project/itsup/policy/repository-conventions](../policy/repository-conventions.md)
- [project/itsup/policy/opensnitch-database](../policy/opensnitch-database.md)
- [project/itsup/spec/cli](cli.md)
- [project/itsup/spec/api-surface](api-surface.md)
- [project/itsup/spec/environment-variables](environment-variables.md)
- [project/itsup/spec/runtime-operations](runtime-operations.md)
- [project/itsup/adr/0004-remove-the-test-corpus](../adr/0004-remove-the-test-corpus.md)
- sdlc/policy/live-verification
- sdlc/procedure/lifecycle/work/verify
