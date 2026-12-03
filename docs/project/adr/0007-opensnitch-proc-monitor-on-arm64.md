---
description: 'itsUP runs host OpenSnitch with ProcMonitorMethod set to proc rather than ebpf on ARM64 Linux hosts, because on the ARM64 Raspberry Pi deployment (OpenSnitch 1.8.0) eBPF process-event monitoring mis-attributed restarted proxies and daemons and used more CPU and memory than proc mode.'
date: '2026-12-03'
number: 7
---

# OpenSnitch Runs in Proc Monitor Mode on ARM64 — ADR

## Context

itsUP relies on host OpenSnitch under a default-deny posture (`DefaultAction: deny`)
both for the reverse-DNS direct-IP egress block (`project/itsup/adr/0002-block-reverse-dns-egress`)
and to restrict outbound traffic from host daemons and container proxies. Rules
match processes by executable path — including `/usr/local/bin/traefik`,
`/usr/bin/docker-proxy`, and `/usr/sbin/tailscaled`.

On the ARM64 Raspberry Pi production host (OpenSnitch `1.8.0`, Linux `6.12`
`aarch64`), OpenSnitch's default `ebpf` monitor method loads `opensnitch-procs.o`.
Upstream `ebpf_prog/opensnitch-procs.c` guards its process-event probe with
`#if defined(__arm__) || defined(__i386__) || defined(__aarch64__)` and hooks
`sys_enter_execve` (upstream ARM64 `ebpf` process-tracking defects are tracked
in `evilsocket/opensnitch#1521`). On the tested Raspberry Pi deployment, freshly
restarted processes were consistently mis-attributed in `ebpf` mode — consistent
with `sys_enter_execve` firing before `/proc/<pid>/exe` updates and populating
OpenSnitch's process cache with the pre-exec or parent binary:

- Containerized `traefik` connections were attributed to `/bin/busybox` (the
  entrypoint shell) instead of `/usr/local/bin/traefik`.
- Respawned `docker-proxy` processes were attributed to `/usr/bin/dockerd`
  instead of `/usr/bin/docker-proxy`.

When a container or host restarted on that deployment, those mis-attributed
connections missed the matching `allow` rules and were denied, breaking ingress
and CrowdSec AppSec forwarding until manually cleared.

## Decision

Host OpenSnitch on ARM64 Linux hosts runs with `"ProcMonitorMethod": "proc"` in
`/etc/opensnitchd/default-config.json` rather than `"ebpf"`.

## Alternatives Considered

**Keep `ProcMonitorMethod: "ebpf"`.** OpenSnitch's upstream default. Rejected:
on the tested ARM64 Raspberry Pi deployment it mis-attributed newly exec'd proxy
processes across container restarts and reboots, causing ingress outages under
default-deny. Live measurement on that host also showed higher steady-state
overhead in `ebpf` mode (`4.3%` CPU / `0.9%` RAM) than in `proc` mode (`1.3%`
CPU / `0.4%` RAM).

**Keep `ebpf` while omitting `opensnitch-procs.o` via `Ebpf.ModulesPath`.**
Tested to keep eBPF socket monitoring while dropping only the process-event
module. Rejected: OpenSnitch's `ReconfigureMonitorMethod`
(`daemon/procmon/monitor/init.go`) restores the previous monitor method on
initialization failure and falls back to `proc` when the previous method is
empty. On a fresh `opensnitchd` startup on the Pi configured with
`"ProcMonitorMethod": "ebpf"` and a custom `Ebpf.ModulesPath` missing
`opensnitch-procs.o`, the previous method was empty, `ReconfigureMonitorMethod`
logged `EbpfEventsErr`, fell back to `proc` anyway, and aborted loading the
remaining daemon configuration.

**Maintain a locally patched ARM64 eBPF module.** Rejected: owning a custom
kernel eBPF build pipeline for OpenSnitch adds ongoing maintenance surface for a
failure that stock `proc` mode already avoids with lower measured overhead on
the host.

## Consequences

- On the tested ARM64 Raspberry Pi deployment, restarting `traefik`,
  `docker-proxy`, and `tailscaled` resolved cleanly to their true executable
  paths using stock packaged OpenSnitch without custom builds.
- Steady-state OpenSnitch daemon CPU and memory use on that host was lower in
  `proc` mode than in `ebpf` mode.
- `proc` mode inspects `/proc` on demand when a connection is observed rather
  than receiving kernel `execve` ring-buffer events, so very short-lived
  processes that exit before `/proc` inspection completes can still lose process
  attribution.
- Package upgrades that overwrite `/etc/opensnitchd/default-config.json` must
  preserve `"ProcMonitorMethod": "proc"` until upstream resolves ARM64 `execve`
  process attribution and a subsequent ADR supersedes this choice.

## See Also

- [project/itsup/adr/0002-block-reverse-dns-egress](0002-block-reverse-dns-egress.md)
- [project/itsup/spec/runtime-operations](../spec/runtime-operations.md)
- [project/itsup/design/security-architecture](../design/security-architecture.md)
