#!/bin/sh
set -eu

# Record the exact bind-mounted static config digest and local plugin release
# loaded by this container process so deploy drift detection can compare live
# container state against disk even across separate artifact runs or retried
# rollouts.
sha256sum /etc/traefik/traefik.yml | awk '{print $1}' > /tmp/traefik-static-sha256
if [ -f /plugins-local/.bouncer-release ]; then
    cat /plugins-local/.bouncer-release > /tmp/traefik-bouncer-release
else
    printf 'none\n' > /tmp/traefik-bouncer-release
fi

# Pick a free unshared loopback port in 18082..18181 for this container's
# private selfcheck entrypoint (no SO_REUSEPORT), so concurrent replicas during
# docker-rollout can never answer each other's health probes.
seed_hex="$(tr -d '-' < /proc/sys/kernel/random/uuid 2>/dev/null | cut -c1-4 || printf '0000')"
offset="$(( 0x${seed_hex} % 100 ))"

selfcheck_port="$(
    awk -v offset="$offset" '
        NR == FNR && FNR == 1 { next }
        FNR == 1 { next }
        {
            split($2, parts, ":")
            if (length(parts[2]) > 0) {
                used[toupper(parts[2])] = 1
            }
        }
        END {
            for (i = 0; i < 100; i++) {
                port = 18082 + ((offset + i) % 100)
                hex = sprintf("%04X", port)
                if (!(hex in used)) {
                    print port
                    exit 0
                }
            }
            exit 1
        }
    ' /proc/net/tcp /proc/net/tcp6 2>/dev/null || awk -v offset="$offset" '
        FNR == 1 { next }
        {
            split($2, parts, ":")
            if (length(parts[2]) > 0) {
                used[toupper(parts[2])] = 1
            }
        }
        END {
            for (i = 0; i < 100; i++) {
                port = 18082 + ((offset + i) % 100)
                hex = sprintf("%04X", port)
                if (!(hex in used)) {
                    print port
                    exit 0
                }
            }
            exit 1
        }
    ' /proc/net/tcp
)"

if [ -z "$selfcheck_port" ]; then
    echo "Failed to allocate a free loopback port for Traefik selfcheck" >&2
    exit 1
fi

printf '%s\n' "$selfcheck_port" > /tmp/traefik-health-port

# Render a per-container static config with the private selfcheck port bound.
awk -v port="$selfcheck_port" '
    /^entryPoints:[[:space:]]*$/ { in_ep = 1; in_sc = 0; print; next }
    in_ep && /^[^[:space:]#]/ { in_ep = 0; in_sc = 0 }
    in_ep && /^[[:space:]]+selfcheck:[[:space:]]*$/ { in_sc = 1; print; next }
    in_sc && /^[[:space:]]{2}[^[:space:]#]/ { in_sc = 0 }
    in_sc && /^[[:space:]]+address:/ {
        sub(/address:.*/, "address: \x27127.0.0.1:" port "\x27")
        replaced = 1
        print
        next
    }
    { print }
    END {
        if (!replaced) {
            exit 2
        }
    }
' /etc/traefik/traefik.yml > /tmp/traefik.yml

# Drop default image CMD "traefik" if passed as $1.
if [ "${1:-}" = "traefik" ]; then
    shift
fi

exec traefik --configFile=/tmp/traefik.yml "$@"
