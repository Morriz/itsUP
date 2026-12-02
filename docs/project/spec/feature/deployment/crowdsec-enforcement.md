---
description: Acceptance scenarios for CrowdSec enforcement attachment — when crowdsec.enabled
  is set, the generated Traefik static config loads the CrowdSec bouncer plugin from
  disk via experimental.localPlugins and attaches crowdsec@file at the HTTP entrypoints,
  with loopback, router IP, and private LAN ranges exempt from bans, and the Traefik
  healthcheck fails if entrypoint middlewares cannot load.
---

# CrowdSec Enforcement — Spec

## What it is

itsUP wires CrowdSec's detection into Traefik's request path at
artifact-generation time: when `projects/itsup.yml` sets `crowdsec.enabled`,
the generated `proxy/traefik/traefik.yml` loads the pinned
`crowdsec-bouncer-traefik-plugin` from disk via `experimental.localPlugins` (so
proxy startup needs neither DNS nor internet access) and attaches the
`crowdsec@file` bouncer middleware to the HTTP entrypoints (`web`,
`web-secure`), so every HTTP router — docker-label and file-provider alike —
inherits enforcement without per-router wiring. The middleware itself is defined
in `proxy/traefik/dynamic/middlewares.yml` (see `project/itsup/spec/itsup-config`),
and the plugin's tagged source is fetched and verified during artifact
generation into `data/traefik/plugins-local/` from `versions.crowdsec_bouncer`.

The business value is two-fold: CrowdSec enforcement stays in front of every
HTTP route without turning a boot-time DNS race into a silent fleet outage, and
if the bouncer middleware ever fails to load (keeping sites fail-closed rather
than serving unprotected), Traefik's own healthcheck exercises both public HTTP
entrypoint middleware chains and reports `unhealthy` instead of hiding behind
`/ping`. The bouncer exempts loopback, the router IP, and the private LAN ranges
from enforcement so a misresolved client IP can never mass-ban internal traffic
and local health probes remain independent of LAPI/AppSec availability.

## Use cases

### UC-CSE1: The bouncer middleware is attached at the HTTP entrypoints iff enforcement is enabled

```gherkin
Given projects/itsup.yml declares crowdsec.enabled: true and pins versions.crowdsec_bouncer
When the proxy artifacts are generated
Then proxy/traefik/traefik.yml registers bouncer under experimental.localPlugins rather than experimental.plugins
And conflicting experimental.plugins.bouncer overrides in projects/traefik.yml are rejected fail-closed
And the web and web-secure entrypoints each list crowdsec@file in their HTTP middlewares
And proxy/docker-compose.yml mounts data/traefik/plugins-local/current read-only at /plugins-local
And the generated bouncer middleware exempts loopback, the router IP, and the private LAN ranges from enforcement
And when crowdsec.enabled is false the generated static config registers no local plugin, the entrypoints list no crowdsec middleware, and middlewares.yml omits the crowdsec plugin block
```

### UC-CSE2: The proxy starts offline with the local plugin and reports unhealthy if entrypoint middlewares fail

```gherkin
Given proxy artifacts are generated with crowdsec.enabled: true and the pinned bouncer source is installed under data/traefik/plugins-local
When Traefik starts with no working DNS or internet access
Then Traefik loads the local bouncer plugin from disk and passes its container-private healthcheck across selfcheck /ping, web, and web-secure
And when the local plugin source is absent or broken so crowdsec@file cannot load
Then Traefik's healthcheck fails even while /ping or an older healthy replica sharing host ports still responds
```

## Canonical fields

- Local plugin registration: `experimental.localPlugins.bouncer.moduleName: github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin`
  in `proxy/traefik/traefik.yml`, gated on `crowdsec.enabled`. No `experimental.plugins`
  block and no template-hardcoded plugin version exist; any override in
  `projects/traefik.yml` that registers the same key under `experimental.plugins`
  is rejected fail-closed.
- Plugin source location (derived host state, excluded from S3 backups):
  immutable release directories under
  `data/traefik/plugins-local/releases/<version>-<digest12>/src/github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin`
  (stamped with `.bouncer-version` and `.bouncer-release`), serialized under
  `.install.lock`, switched atomically via the
  `data/traefik/plugins-local/current` symlink, and bind-mounted read-only into
  Traefik at `/plugins-local:ro`. Live-mount-aware retention runs on every
  install/re-check and after proxy deploy, pinning the active `current` release
  (plus the immediately superseded release on a switch, or up to one additional
  most-recently-modified unmounted release on a retry/post-deploy cleanup)
  alongside any release still mounted by a running Traefik container; release
  pruning skips deletion when live mounts cannot be inspected and logs warnings
  on removal failures.
- Attachment point: entrypoint-level `http.middlewares` on `web` and
  `web-secure` in the generated `proxy/traefik/traefik.yml`, gated on
  `crowdsec.enabled`. TCP/UDP entrypoints carry no HTTP middleware chain.
- Ban exemption: the bouncer middleware's `clientTrustedIPs` in the generated
  `proxy/traefik/dynamic/middlewares.yml` covers the router IP
  (`get_trusted_ips()`), loopback (`127.0.0.1/32`, `::1/128`), and the RFC1918
  private ranges.
- Container-private entrypoint healthcheck: `bin/traefik-entrypoint.sh` binds
  each container's unshared loopback `selfcheck` entrypoint (`127.0.0.1:<port>`,
  no `reusePort`), records startup static-config and plugin-release stamps in
  `/tmp/`, and execs Traefik with the per-container config.
  `bin/traefik-healthcheck.sh` checks `/tmp/drain`, executes a live `/ping`
  request on that private `selfcheck` port through `loopback-only@file`,
  `default-headers@file`, `rate-limit@file`, and (when enabled) `crowdsec@file`,
  and verifies via `api@internal` on the same private port that both
  `traefik-health-web@file` and `traefik-health-web-secure@file` are `enabled`
  with no errors — so a healthy old replica sharing `SO_REUSEPORT` host ports
  during rollout can never answer on behalf of a broken replacement.

## See Also

- [project/itsup/design/artifact-generation](../../../design/artifact-generation.md)
- [project/itsup/spec/itsup-config](../../itsup-config.md)
- [project/itsup/spec/feature/deployment/mounted-config-propagation](mounted-config-propagation.md)
