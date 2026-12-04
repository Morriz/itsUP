---
description: Live verification substrate for itsUP — host-installed CLI/API/shell-installer archetype, real observable surfaces, local isolated-root and disposable-Linux-container primitives, concurrency cap, and declared container-host blind spots.
delivered_by:
  - add-install-release-fetch-reliability-trigger
---

# Verification Substrate — Spec

## What it is

Project fill for the `project/<project>/spec/verification-substrate` extension
point declared by `sdlc/procedure/lifecycle/work/verify`, defining itsUP's
system archetype, real observable surfaces, execution host, isolation
primitives, concurrency cap, external credential posture, and declared blind
spots (`sdlc/policy/live-verification`).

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
| Host-independent CLI commands (`project/itsup/spec/cli`), config validation, artifact generation (`bin/write_artifacts.py`), schema migration, and SOPS/age secrets workflows | Candidate `uv run itsup` / `.venv/bin/itsup` invoked against an isolated temporary `ITSUP_ROOT` (`lib/paths.py`), temporary age key (`SOPS_AGE_KEY_FILE`), and fixture `projects/` and `secrets/` trees | Tier 1 / Tier 2 — isolated-root local live execution (`execution_host: local`), verifying CLI exit codes (`project/itsup/spec/cli`), generated `upstream/` / `proxy/` / `dns/` artifacts, and SOPS/age secret round-trips |
| Management REST API (`api/main.py`) — auth-gated, redirect, and file-serving endpoints | Candidate FastAPI application served locally via `uv run uvicorn` on an ephemeral loopback port against an isolated temporary `ITSUP_ROOT` with synthetic `secrets/itsup.txt` (`API_KEY`) and fixture files | Tier 1 / Tier 2 — isolated loopback HTTP verification (`execution_host: local`), exercising live HTTP requests and asserting status codes, response headers/bodies, and filesystem state |
| Host dependency installer (`bin/install.sh` / `make install`) and standalone shell check/health scripts (`bin/lint.sh`, `bin/format.sh`, `bin/install-bringup.sh --check-drift`, `bin/traefik-healthcheck.sh`, `bin/pi-healthcheck.sh`) | Exact candidate snapshot exported via `git archive <HEAD>` into an ephemeral Linux container (or isolated temporary directory for pure check scripts), paired with local loopback HTTP stubs or fixture templates | Tier 1 / Tier 2 — disposable Linux container live run (`docker run --rm`, `execution_host: local`) or `ubuntu-latest` CI (`.github/workflows/test.yml`), exercising live resolution/execution and adversarial failure perturbations while verifying fail-closed exits, diagnostics, installed binaries, and clean teardown |
| Host-only runtime orchestration (`project/itsup/spec/cli`), supervisor installation (`make install-runtime`), and backup/restore (`bin/backup.py`, `bin/restore.py`) | Off-host fail-closed refusal through `lib/host_gate.py`, isolated template/drift comparison (`bin/install-bringup.sh --check-drift`), and local S3-compatible emulator targets for backup/restore; live container-host execution is a declared blind spot | Tier 1 / Tier 2 — local off-host boundary checks and isolated emulator/template runs (`execution_host: local`); full container-host runtime orchestration stays in Known caveats |

### Execution host, isolation primitives, and concurrency

- **Execution host:** `local` for isolated-root CLI, loopback API, and
  disposable Linux container installer/shell verification. `.github/workflows/test.yml`
  runs the baseline `ubuntu-latest` CI pipeline (`make install`, `make format`,
  `make lint`, `make smoke`).
- **Container verification stack:** None (`verification/Dockerfile.verify` and
  `verification/docker-compose.verify.yml` omitted; itsUP's own code is
  host-installed per `project/itsup/policy/repository-conventions`).
- **Isolated-root primitive (CLI, API, and Python scripts):**
  - Run candidate code from the checked-out `<slug>/work` tree via `uv run` (or
    the worktree's `.venv/bin/itsup`), pointing `ITSUP_ROOT` at a managed
    temporary directory outside the worktree populated with fixture `projects/`
    and `secrets/` trees (and a per-slot `SOPS_AGE_KEY_FILE` when exercising
    SOPS/age).
  - Bind `uvicorn` to an ephemeral loopback port (`127.0.0.1`) for API
    verification, using a synthetic `API_KEY` inside the slot's temporary
    `secrets/itsup.txt`.
  - Keep raw verification logs and fixtures inside the slot's managed temporary
    directory outside the worktree. On teardown, stop spawned `uvicorn` or
    loopback stub process groups and let the slot's temporary-directory holder
    remove the directory cleanly (`general/policy/shared-machine-resources`).
  - `bin/lib/assert-canonical-checkout.sh` refuses `make install` and
    `make install-runtime` inside linked git worktrees; run installer
    verification inside a disposable container snapshot instead.
- **Disposable Linux container primitive (`bin/install.sh` / `make install`):**
  - Export the exact candidate commit with `git archive <HEAD>` into a
    standalone git repository (`git init`) inside an ephemeral Linux container
    (`docker run --rm` on an Ubuntu image matching `.github/workflows/test.yml`
    with `git`, `curl`, `wget`, `uv`, and `python3`);
    `bin/lib/assert-canonical-checkout.sh` admits `make install` in that
    checkout while isolating `/usr/local/bin`, `~/.local/bin`, and shell rc
    mutations to the container.
  - Pair live external resolution checks with local loopback HTTP failure stubs
    inside the container to test adversarial perturbations. Container removal
    (`--rm`) and temp-directory teardown leave zero host artifacts or orphan
    containers (`general/policy/shared-machine-resources`).
- **Max parallel concurrency:** 4 isolated local slots (or 2 concurrent
  disposable Linux installer containers) per host, subject to the ≥20 GiB
  free-disk check (`general/policy/shared-machine-resources`).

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
