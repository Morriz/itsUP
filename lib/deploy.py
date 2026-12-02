"""
General-purpose deployment with zero-downtime rollout support

This module provides smart deployment functionality that works for any Docker Compose stack:
- DNS stack (dns/)
- Proxy stack (proxy/)
- Upstream projects (upstream/{project}/)

Key features:
- Config hash comparison to detect changes
- Zero-downtime rollout for stateless services
- Skip deployment if nothing changed
"""

import hashlib
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from instrukt_ai_logging import get_logger

from bin.write_artifacts import write_proxy_artifacts, write_upstream
from lib.data import (
    edge_network_name,
    get_env_with_secrets,
    load_itsup_config,
    load_project,
)
from lib.paths import root
from lib.traefik_plugin import (
    current_plugin_release_id,
    prune_superseded_plugin_releases,
)

logger = get_logger(f"itsup.{__name__}")

# The container-name probe: `docker ps` filtered to one project's service, printing
# bare names. Split around the filter value so the argv stays a named owner.
DOCKER_PS_ARGV_HEAD = ("docker", "ps", "--filter")
DOCKER_PS_ARGV_TAIL = ("--format", "{{.Names}}")
CONTAINER_NAME_FILTER = "name=%s-%s"


def service_is_running(compose_dir: str, service: str) -> bool:
    """Check if a service has running containers

    Args:
        compose_dir: Directory containing docker-compose.yml
        service: Service name to check

    Returns:
        True if service has running containers, False otherwise

    Raises:
        OSError: the probe could not be run at all.
        subprocess.CalledProcessError: the probe ran and failed — an unreachable
            daemon, not an absent service. `docker ps` exits zero with empty
            output when nothing matches, so a non-zero exit never carries the
            meaning "not running".

        Neither is reported as False. The caller skips a zero-downtime rollout on
        a False, so a probe that failed must not be indistinguishable from a
        service that is genuinely absent.
    """
    # Get project name from compose_dir (for container naming)
    project_name = Path(compose_dir).name

    # Find running containers for this service. Docker exposes no Python API this
    # project depends on — there is no docker SDK in its dependencies — so the CLI
    # is the only available interface to daemon state.
    container_filter = CONTAINER_NAME_FILTER % (project_name, service)
    result = subprocess.run(
        [*DOCKER_PS_ARGV_HEAD, container_filter, *DOCKER_PS_ARGV_TAIL],
        capture_output=True,
        text=True,
        check=True,
    )

    containers = [c for c in result.stdout.splitlines() if c]
    return len(containers) > 0


def service_needs_update(  # pylint: disable=too-many-return-statements  # Each probe outcome has a distinct diagnostic.
    compose_dir: str, service: str, env: Optional[Dict[str, str]] = None
) -> bool:
    """Check if a service's image or config changed via hash comparison

    Args:
        compose_dir: Directory containing docker-compose.yml
        service: Service name to check
        env: Environment variables to pass to docker compose

    Returns:
        True if service needs update, False if unchanged
    """
    try:
        # Get current config hash from docker-compose.yml
        result = subprocess.run(
            ["docker", "compose", "config", "--hash", service],
            cwd=compose_dir,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        output = result.stdout.strip()

        if not output:
            logger.debug(f"No config hash output for {service} in {compose_dir}")
            return True

        # Output format: "service hash"
        parts = output.split()
        if len(parts) < 2:
            logger.debug(f"Unexpected hash output format for {service}: {output}")
            return True

        current_hash = parts[1]

        # Get project name from compose_dir (for container naming)
        project_name = Path(compose_dir).name if compose_dir not in ("proxy", "dns") else compose_dir

        # Find running containers for this service
        container_filter = f"name={project_name}-{service}"
        result = subprocess.run(
            ["docker", "ps", "--filter", container_filter, "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            check=True,
        )

        containers = [c for c in result.stdout.strip().split("\n") if c]

        if not containers:
            logger.info(f"No running containers for {service} (filter: {container_filter})")
            return True  # Service not running, needs update

        # Get hash from first running container's label
        result = subprocess.run(
            [
                "docker",
                "inspect",
                containers[0],
                "--format",
                '{{index .Config.Labels "com.docker.compose.config-hash"}}',
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        running_hash = result.stdout.strip()

        if not running_hash:
            logger.debug(f"No config hash label on container {containers[0]}")
            return True

        if current_hash != running_hash:
            logger.info(f"{service} config changed: {running_hash[:12]} -> {current_hash[:12]}")
            return True

        logger.info(f"{service} config unchanged ({current_hash[:12]})")
        return False

    except subprocess.CalledProcessError as e:
        logger.warning(f"Error checking {service} update status: {e}")
        return True  # On error, assume update needed
    except Exception as e:  # pylint: disable=broad-exception-caught  # Probe failures intentionally fail safe.
        logger.warning(f"Unexpected error checking {service}: {e}")
        return True


def rollout_service(compose_dir: str, service: str, env: Optional[Dict[str, str]] = None) -> None:
    """Perform zero-downtime rollout for a stateless service

    Uses docker-rollout plugin to:
    1. Scale up to 2x instances
    2. Wait for new instances to be healthy
    3. Kill old instances
    4. Scale back to 1x

    Args:
        compose_dir: Directory containing docker-compose.yml
        service: Service name to rollout
        env: Environment variables to pass to docker rollout

    Raises:
        subprocess.CalledProcessError: If rollout fails
    """
    logger.info(f"Rolling out {service} from {compose_dir} (zero downtime)")

    try:
        subprocess.run(["docker", "rollout", service], cwd=compose_dir, env=env, check=True)
        logger.debug("%s rolled out successfully", service)
    except subprocess.CalledProcessError as e:
        logger.error("%s rollout failed: %s", service, e)
        raise


def smart_deploy(  # pylint: disable=too-many-positional-arguments,too-many-branches  # Public deploy API mirrors compose inputs.
    compose_dir: str,
    compose_file: str = "docker-compose.yml",
    stateless_services: Optional[List[str]] = None,
    env: Optional[Dict[str, str]] = None,
    service_filter: Optional[str] = None,
    force_rollout: set[str] | None = None,
) -> None:
    """Deploy a Docker Compose stack with smart rollout for stateless services

    Process:
    1. Pull latest images
    2. Deploy with docker compose up -d
    3. For each stateless service:
       - Check if config changed (hash comparison)
       - If changed: perform zero-downtime rollout
       - If unchanged: skip rollout

    Args:
        compose_dir: Directory containing docker-compose.yml
        compose_file: Name of compose file (default: docker-compose.yml)
        stateless_services: List of service names that are stateless and safe for rollout
        env: Environment variables to pass to docker compose
        service_filter: Optional service name to deploy (if None, deploys all)
        force_rollout: Stateless services to roll out even when their compose hash is unchanged

    Example:
        # Deploy proxy stack with traefik as stateless
        smart_deploy(
            "proxy",
            stateless_services=["traefik"],
            env=get_env_with_secrets()
        )

        # Deploy upstream project with web service as stateless
        smart_deploy(
            "upstream/myapp",
            stateless_services=["web"],
            env=get_env_with_secrets("myapp")
        )
    """
    if stateless_services is None:
        stateless_services = []
    if force_rollout is None:
        force_rollout = set()

    service_suffix = f" (service: {service_filter})" if service_filter else ""
    logger.info("Deploying %s...%s", compose_dir, service_suffix)

    # Pull images
    pull_cmd = ["docker", "compose", "-f", f"{compose_dir}/{compose_file}", "pull"]
    if service_filter:
        pull_cmd.append(service_filter)

    logger.info(f"Pulling images for {compose_dir}...")
    subprocess.run(pull_cmd, env=env, check=False)  # Don't fail on pull errors (local images)

    # Check which stateless services are currently running BEFORE docker compose up
    services_running_before = {}
    if stateless_services:
        for service in stateless_services:
            if service_filter and service != service_filter:
                continue
            services_running_before[service] = service_is_running(compose_dir, service)

    # Deploy with docker compose up -d
    up_cmd = ["docker", "compose", "-f", f"{compose_dir}/{compose_file}", "up", "-d"]
    if service_filter:
        up_cmd.append(service_filter)

    logger.info(f"Starting services in {compose_dir}...")
    subprocess.run(up_cmd, env=env, check=True)

    # Rollout stateless services for zero downtime (only if they were already running)
    if stateless_services:
        logger.info(f"Checking stateless services for rollout: {', '.join(stateless_services)}")

        for service in stateless_services:
            # Skip if specific service requested and this isn't it
            if service_filter and service != service_filter:
                continue

            # Skip rollout if service wasn't running before (first-time deployment)
            if not services_running_before.get(service, False):
                logger.info(f"Skipping rollout for {service} (first-time deployment)")
                continue

            # Check if service needs update (skip if unchanged)
            if service not in force_rollout and not service_needs_update(compose_dir, service, env):
                logger.info(f"Skipping rollout for {service} (no changes)")
                continue

            # Perform zero-downtime rollout
            try:
                rollout_service(compose_dir, service, env)
            except subprocess.CalledProcessError:
                logger.error(f"Failed to rollout {service}, but continuing...")
                # Don't fail entire deployment if rollout fails
    else:
        logger.debug(f"No stateless services configured for {compose_dir}")


# Stack-specific deployment helpers


def deploy_dns_stack(service: Optional[str] = None) -> None:
    """Deploy DNS stack with smart rollout

    DNS services that are stateless: dns-honeypot (if stateless)
    """
    smart_deploy(
        compose_dir=str(root() / "dns"),
        stateless_services=[],  # DNS services typically not stateless (has state/logs)
        env=get_env_with_secrets(),
        service_filter=service,
    )


def _running_service_containers(compose_dir: str, service: str) -> list[str]:
    """Return running container names for a compose service."""
    project_name = Path(compose_dir).name
    container_filter = CONTAINER_NAME_FILTER % (project_name, service)
    result = subprocess.run(
        [*DOCKER_PS_ARGV_HEAD, container_filter, *DOCKER_PS_ARGV_TAIL],
        capture_output=True,
        text=True,
        check=True,
    )
    return [c for c in result.stdout.splitlines() if c]


def _container_mounted_state_drifted(
    container: str,
    desired_static_sha256: str,
    desired_plugin_release: str,
) -> bool:
    """Return True when one running Traefik container differs from desired mounted state."""
    try:
        probe = subprocess.run(
            [
                "docker",
                "exec",
                container,
                "sh",
                "-c",
                "cat /tmp/traefik-static-sha256 && cat /tmp/traefik-bouncer-release",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError:
        logger.info("Traefik container %s lacks mounted-state stamps; rollout required", container)
        return True

    lines = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
    if len(lines) != 2:
        logger.info("Unexpected mounted-state stamp output from %s; rollout required", container)
        return True

    loaded_static_sha256, loaded_plugin_release = lines
    if loaded_static_sha256 != desired_static_sha256:
        logger.info(
            "Traefik container %s static config drifted (%s -> %s); rollout required",
            container,
            loaded_static_sha256[:12],
            desired_static_sha256[:12],
        )
        return True
    if loaded_plugin_release != desired_plugin_release:
        logger.info(
            "Traefik container %s local plugin drifted (%s -> %s); rollout required",
            container,
            loaded_plugin_release,
            desired_plugin_release,
        )
        return True
    return False


def traefik_mounted_state_drifted() -> bool:
    """Return True when any running Traefik container differs from disk static config or local plugin.

    Compares the container-startup digests recorded by ``bin/traefik-entrypoint.sh``
    against the current ``proxy/traefik/traefik.yml`` and active local CrowdSec
    bouncer release so separate artifact runs or retried failed rollouts never
    leave Traefik running an older bind-mounted config or plugin.
    """
    proxy_dir = root() / "proxy"
    containers = _running_service_containers(str(proxy_dir), "traefik")
    if not containers:
        return False

    traefik_config_file = proxy_dir / "traefik" / "traefik.yml"
    if not traefik_config_file.is_file():
        return True
    desired_static_sha256 = hashlib.sha256(traefik_config_file.read_bytes()).hexdigest()

    itsup_config = load_itsup_config()
    crowdsec_enabled = bool(itsup_config.get("crowdsec", {}).get("enabled", False))
    desired_plugin_release = (current_plugin_release_id() or "") if crowdsec_enabled else "none"

    return any(
        _container_mounted_state_drifted(container, desired_static_sha256, desired_plugin_release)
        for container in containers
    )


def deploy_proxy_stack(service: Optional[str] = None) -> None:
    """Deploy proxy stack with smart rollout

    Stateless services: traefik
    Stateful services: dockerproxy, dns (fast restart ok)
    """
    # Always regenerate proxy artifacts (templates depend on projects/)
    mounted_changed = write_proxy_artifacts()
    needs_mounted_rollout = mounted_changed
    if not needs_mounted_rollout and (service is None or service == "traefik"):
        needs_mounted_rollout = traefik_mounted_state_drifted()

    # Deploy with rollout for traefik only
    smart_deploy(
        compose_dir=str(root() / "proxy"),
        stateless_services=["traefik"],  # Only traefik is stateless
        env=get_env_with_secrets(),
        service_filter=service,
        force_rollout={"traefik"} if needs_mounted_rollout else set(),
    )

    if service is None or service == "traefik":
        prune_superseded_plugin_releases()


def deploy_upstream_project(project: str, service: Optional[str] = None) -> None:
    """Deploy upstream project with smart rollout

    Automatically detects stateless services using convention:
    - Services WITHOUT volumes are stateless (safe for rollout)
    - Services WITH volumes are stateful (normal restart)

    If project has enabled: false in itsup-project.yml, stops the project instead.

    Args:
        project: Project name
        service: Optional service name to deploy
    """
    # Load project config to check if it's host-only
    compose, traefik_config = load_project(project)

    # Skip deployment for host-only projects (no docker-compose.yml in projects/)
    if not compose or not compose.get("services"):
        logger.debug("%s is host-only (no services), skipping deployment", project)
        return

    # Regenerate artifacts
    logger.info(f"Regenerating {project} config...")
    write_upstream(project)

    # Fail-closed: verify declared egress edge networks exist before deploying a consumer.
    # Edge networks are created by the provider's compose-up; if absent, the consumer
    # will fail at runtime with an opaque Docker error.
    for egress_spec in traefik_config.egress:
        if not egress_spec or ":" not in egress_spec:
            continue
        provider, svc = egress_spec.split(":", 1)
        net = edge_network_name(project, provider, svc)
        result = subprocess.run(
            ["docker", "network", "inspect", net],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Edge network '{net}' does not exist. " f"Run 'itsup apply {provider}' first to create it."
            )

    # If project is disabled, stop it instead of deploying
    if not traefik_config.enabled:
        logger.info(f"{project} is disabled (enabled: false) - stopping containers...")
        compose_dir = str(root() / "upstream" / project)

        # Stop all containers for this project
        try:
            subprocess.run(
                ["docker", "compose", "down"],
                cwd=compose_dir,
                env=get_env_with_secrets(project),
                check=True,
                capture_output=True,
                text=True,
            )
            logger.debug("%s stopped", project)
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to stop {project}: {e.stderr}")
            raise

        return

    # Detect stateless services: those WITHOUT volumes
    # Exception: traefik has volumes (logs/acme/config) but we treat it as stateless
    # for zero-downtime rollouts. Assumptions we accept:
    # - ACME cert conflicts are rare during brief rollout window
    # - Log interleaving is acceptable trade-off for zero downtime
    # - Config files are read-only (safe to share)
    stateless_services = []
    for service_name, service_config in compose.get("services", {}).items():
        volumes = service_config.get("volumes", [])
        if not volumes or service_name == "traefik":
            stateless_services.append(service_name)

    if stateless_services:
        logger.info(f"Stateless services in {project}: {', '.join(stateless_services)}")
    else:
        logger.debug(f"No stateless services in {project}")

    # Deploy with smart rollout
    smart_deploy(
        compose_dir=str(root() / "upstream" / project),
        stateless_services=stateless_services,
        env=get_env_with_secrets(project),
        service_filter=service,
    )
