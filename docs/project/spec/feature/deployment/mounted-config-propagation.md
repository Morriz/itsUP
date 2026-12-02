---
description: Acceptance scenario for mounted static Traefik config propagation — a
  deploy that regenerates a changed bind-mounted proxy/traefik/traefik.yml rolls out
  Traefik so the running proxy serves the new static config without a manual restart.
---
# Mounted Config Propagation — Spec

## What it is

itsUP's proxy static configuration (`proxy/traefik/traefik.yml`) is delivered to
Traefik as a read-only **bind mount** (`tpl/docker-compose.yml.j2`), not baked
into the image or the compose definition. Traefik loads that static file once at
process start and its file provider watches only the dynamic directory
(`/etc/traefik/dynamic`), never the static file — so entrypoint-level config
(the CrowdSec bouncer attachment, the default security middlewares, the
entrypoint definitions themselves) takes effect only when the process restarts.

A deploy regenerates the static config on disk but the compose definition is
unchanged, so Docker-native change detection
(`project/itsup/design/deployment-orchestration`, invariant 4) is blind to the new
file content and `docker compose up -d` no-ops. This contract closes that gap:
when the regenerated static config content actually changed, the proxy deploy
rolls out Traefik through the existing zero-downtime path so a fresh container
loads the new static config — with no manual restart. When the regenerated
content is byte-identical, no rollout fires, preserving deploy idempotence.

The business value is that a delivered change to enforcement, security
middlewares, or entrypoints goes live on the next deploy instead of sitting
inert on disk until an operator notices and restarts Traefik by hand.

## Use cases

The scenario below is bound by the path-mirrored functional test
`tests/deployment/test_mounted_config_propagation.py`, which drives the real
`deploy_proxy_stack` (and through it the real proxy artifact writer) against an
isolated itsUP tree, faking only the Docker subprocess line, and asserts whether
a `traefik` rollout is invoked.

### UC-MCP1: A changed mounted static config rolls out Traefik on deploy

```gherkin
Given Traefik is running under the proxy stack
And a proxy deploy regenerates proxy/traefik/traefik.yml with changed content
When the proxy stack is deployed
Then the deploy rolls out the traefik service so a fresh container loads the new static config
And when the regenerated static config content is unchanged the deploy does not roll out traefik on that account
And when Traefik was not running before the deploy the changed static config is served by the first-time up -d fresh container without a rollout
```

## Canonical fields

- **Change signal.** `write_proxy_artifacts()` reports whether either the
  regenerated static `proxy/traefik/traefik.yml` content changed **or** the
  bind-mounted local CrowdSec bouncer plugin release under
  `data/traefik/plugins-local/` was newly fetched or switched. In addition,
  `deploy_proxy_stack()` compares the running Traefik container's startup stamps
  (`/tmp/traefik-static-sha256` and `/tmp/traefik-bouncer-release`, recorded by
  `bin/traefik-entrypoint.sh`) against disk so running `bin/write_artifacts.py`
  separately or retrying after a failed rollout still detects drift and rolls
  out Traefik. Both static config and local plugin source are read-only bind
  mounts that Traefik loads only once at process start and that Docker's compose
  config-hash cannot observe — the dynamic router and middleware files
  hot-reload, and the proxy compose file changes the compose hash and is caught
  by normal change detection.
- **Propagation trigger.** When that change signal is true and Traefik was
  already running before the deploy, the proxy deploy rolls out `traefik`
  through the existing `rollout_service` zero-downtime path regardless of the
  compose config hash. A first-time deploy (Traefik not running before) needs no
  rollout — `docker compose up -d` starts a fresh container that reads the new
  static config and plugin source.
- **Idempotence.** Unchanged static config and an already-installed pinned
  plugin version produce no rollout on this account, preserving the deploy's
  skip-when-nothing-changed behavior (`project/itsup/design/deployment-orchestration`).

## See Also

- [project/itsup/design/deployment-orchestration](../../../design/deployment-orchestration.md)
- [project/itsup/design/artifact-generation](../../../design/artifact-generation.md)
