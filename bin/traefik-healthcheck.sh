#!/bin/sh
set -eu

# Drain signal used by docker-rollout to take a replica out of rotation cleanly.
[ ! -f /tmp/drain ]

# Verify Traefik's own ping endpoint answers.
wget -q -O /dev/null -T 5 http://127.0.0.1:8082/ping

# Exercise both public HTTP entrypoints through their configured middleware
# chains (default-headers, rate-limit, and crowdsec when enabled). If an
# entrypoint middleware failed to load, Traefik rejects the router and returns
# 404, causing wget to exit non-zero.
wget -q -O /dev/null -T 5 --header="Host: traefik-health.internal" http://127.0.0.1:8080/ping
wget -q -O /dev/null -T 5 --header="Host: traefik-health.internal" http://127.0.0.1:8443/ping
