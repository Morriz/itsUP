---
description: 'itsUP runs host OpenSnitch with ProcMonitorMethod set to proc rather than ebpf on ARM64 Linux hosts, because OpenSnitch''s ARM64 eBPF process-event probe fires before execve updates /proc/<pid>/exe and mis-attributes restarted proxies and daemons, while proc mode avoids the mis-attribution and uses less CPU and memory.'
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

On ARM64 Linux hosts (such as the Raspberry Pi production host), OpenSnitch's
default `ebpf` monitor method loads `opensnitch-procs.o`, whose
`#if defined(__arm__) || defined(__i386__) || defined(__aarch64__)` probe hooks
`sys_enter_execve` (`ebpf_prog/opensnitch-procs.c`, tracked upstream in
`evilsocket/opensnitch#1521`). That hook fires before the kernel replaces
`/proc/<pid>/exe`, poisoning OpenSnitch's `EventsCache` with the pre-exec or
parent binary path:

- Containerized `traefik` connections are attributed to `/bin/busybox` (the
  entrypoint shell) instead of `/usr/local/bin/traefik`.
- Respawned `docker-proxy` processes are attributed to `/usr/bin/dockerd`
  instead of `/usr/bin/docker-proxy`.

When a container or host restarts, those mis-attributed connections miss the
matching `allow` rules and are denied, breaking ingress or CrowdSec AppSec
forwarding until manually cleared.

## Decision

Host OpenSnitch on ARM64 Linux hosts runs with `"ProcMonitorMethod": "proc"` in
`/etc/opensnitchd/default-config.json` rather than `"ebpf"`.

## Alternatives Considered

**Keep `ProcMonitorMethod: "ebpf"`.** OpenSnitch's upstream default. Rejected:
on ARM64 it mis-attributes newly exec'd proxy processes across container
restarts and reboots, causing ingress outages under default-deny. Live
measurement on the Raspberry Pi host also showed higher steady-state overhead
in `ebpf` mode (`4.3%` CPU / `0.9%` RAM) than in `proc` mode (`1.3%` CPU /
`0.4%` RAM).

**Keep `ebpf` while omitting `opensnitch-procs.o` via `Ebpf.ModulesPath`.**
Attempted to keep eBPF socket monitoring while dropping only the broken
process-event module. Rejected: OpenSnitch's `ReconfigureMonitorMethod`
(`daemon/procmon/monitor/init.go`) treats a missing `opensnitch-procs.o`
(`EbpfEventsErr`) as an initialization error, rolls the monitor method back to
`proc` anyway, and aborts loading the remaining daemon configuration.

**Maintain a locally patched ARM64 eBPF module.** Rejected: owning a custom
kernel eBPF build pipeline for OpenSnitch adds ongoing maintenance surface for a
failure that stock `proc` mode already avoids at lower resource cost.

## Consequences

- Long-lived host daemons and container proxies (`traefik`, `docker-proxy`,
  `tailscaled`) resolve to their true executable paths across restarts and
  reboots using stock packaged OpenSnitch without custom builds.
- Steady-state OpenSnitch daemon CPU and memory use on ARM64 is lower than in
  `ebpf` mode.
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
