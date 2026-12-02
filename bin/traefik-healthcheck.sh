#!/bin/sh
set -eu

# Drain signal used by docker-rollout to take a replica out of rotation cleanly.
[ ! -f /tmp/drain ]

# Probe ONLY this container's unshared loopback selfcheck entrypoint so an older
# replica sharing SO_REUSEPORT host ports during docker-rollout can never answer
# on behalf of a broken replacement.
[ -f /tmp/traefik-health-port ]
port="$(cat /tmp/traefik-health-port)"
[ -n "$port" ]

# 1. Execute a live HTTP request through this container's full middleware chain
# (loopback-only, default-headers, rate-limit, and crowdsec when enabled).
wget -q -O /dev/null -T 5 --header="Host: traefik-health.internal" "http://127.0.0.1:${port}/ping"

# 2. Verify this container compiled both public HTTP entrypoint routers
# (web and web-secure) with status "enabled" and no middleware/load errors.
check_router() {
    router_name="$1"
    body="$(wget -q -O - -T 5 --header="Host: traefik-health.internal" "http://127.0.0.1:${port}/api/http/routers/${router_name}")"
    printf '%s' "$body" | grep -Eq '"status"[[:space:]]*:[[:space:]]*"enabled"'
    ! printf '%s' "$body" | grep -Eq '"error"[[:space:]]*:'
}

check_router "traefik-health-web@file"
check_router "traefik-health-web-secure@file"
