"""Migration fixer: pin versions.crowdsec_bouncer and remove legacy remote plugin overrides."""

from pathlib import Path
from typing import Any

from instrukt_ai_logging import get_logger
from ruamel.yaml import YAML

from lib.traefik_plugin import (
    CROWDSEC_BOUNCER_PLUGIN_NAME,
    DEFAULT_CROWDSEC_BOUNCER_VERSION,
    validate_plugin_version,
)

logger = get_logger(f"itsup.{__name__}")


def _extract_legacy_traefik_bouncer_version(
    traefik_config: dict[str, Any],  # guard: loose-dict - raw projects/traefik.yml mapping
) -> tuple[bool, str | None]:
    """Return (has_legacy_remote_bouncer, validated_version_or_none)."""
    experimental = traefik_config.get("experimental")
    if not isinstance(experimental, dict):
        return False, None
    plugins = experimental.get("plugins")
    if not isinstance(plugins, dict) or CROWDSEC_BOUNCER_PLUGIN_NAME not in plugins:
        return False, None

    entry = plugins.get(CROWDSEC_BOUNCER_PLUGIN_NAME)
    if isinstance(entry, dict) and entry.get("version") is not None:
        return True, validate_plugin_version(entry["version"])
    return True, None


def _remove_legacy_traefik_bouncer(
    traefik_config: dict[str, Any],  # guard: loose-dict - raw projects/traefik.yml mapping
) -> None:
    """Remove experimental.plugins.bouncer and prune empty parent maps."""
    experimental = traefik_config.get("experimental")
    if not isinstance(experimental, dict):
        return
    plugins = experimental.get("plugins")
    if not isinstance(plugins, dict):
        return

    plugins.pop(CROWDSEC_BOUNCER_PLUGIN_NAME, None)
    if not plugins:
        experimental.pop("plugins", None)
    if not experimental:
        traefik_config.pop("experimental", None)


def _update_itsup_version(itsup_file: Path, ryaml: YAML, legacy_version: str | None, dry_run: bool) -> str:
    """Ensure versions.crowdsec_bouncer is present in projects/itsup.yml; return 'updated' or 'skipped'."""
    if not itsup_file.exists():
        return "skipped"

    with open(itsup_file, encoding="utf-8") as handle:
        config = ryaml.load(handle) or {}

    versions = config.get("versions")
    if isinstance(versions, dict) and versions.get("crowdsec_bouncer"):
        return "skipped"

    pin_version = legacy_version or DEFAULT_CROWDSEC_BOUNCER_VERSION
    if dry_run:
        logger.info("Would add versions.crowdsec_bouncer: %s to %s", pin_version, itsup_file)
        return "updated"

    if not isinstance(versions, dict):
        versions = {}
        config["versions"] = versions
    versions["crowdsec_bouncer"] = pin_version
    with open(itsup_file, "w", encoding="utf-8") as handle:
        ryaml.dump(config, handle)
    logger.debug("Added versions.crowdsec_bouncer: %s to %s", pin_version, itsup_file)
    return "updated"


def apply(projects_dir: Path, dry_run: bool = False) -> dict[str, list[str]]:
    """Pin versions.crowdsec_bouncer in projects/itsup.yml and drop legacy experimental.plugins.bouncer."""
    updated: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []

    ryaml = YAML()
    ryaml.preserve_quotes = True
    ryaml.default_flow_style = False

    traefik_file = projects_dir / "traefik.yml"
    legacy_version: str | None = None
    has_legacy_remote = False
    traefik_config: dict[str, Any] | None = None

    if traefik_file.exists():
        try:
            with open(traefik_file, encoding="utf-8") as handle:
                loaded = ryaml.load(handle)
            if isinstance(loaded, dict):
                traefik_config = loaded
                has_legacy_remote, legacy_version = _extract_legacy_traefik_bouncer_version(traefik_config)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            errors.append(f"traefik.yml: {exc}")
            logger.error("Failed to inspect %s: %s", traefik_file, exc)
            return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}

    itsup_file = projects_dir / "itsup.yml"
    try:
        outcome = _update_itsup_version(itsup_file, ryaml, legacy_version, dry_run)
        (updated if outcome == "updated" else skipped).append("itsup.yml")
    except Exception as exc:  # pylint: disable=broad-exception-caught
        errors.append(f"itsup.yml: {exc}")
        logger.error("Failed to update %s: %s", itsup_file, exc)
        return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}

    if traefik_file.exists():
        if not has_legacy_remote or traefik_config is None:
            skipped.append("traefik.yml")
        elif dry_run:
            updated.append("traefik.yml")
            logger.info("Would remove conflicting experimental.plugins.bouncer from %s", traefik_file)
        else:
            try:
                _remove_legacy_traefik_bouncer(traefik_config)
                with open(traefik_file, "w", encoding="utf-8") as handle:
                    ryaml.dump(traefik_config, handle)
                updated.append("traefik.yml")
                logger.debug("Removed legacy experimental.plugins.bouncer from %s", traefik_file)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                errors.append(f"traefik.yml: {exc}")
                logger.error("Failed to update %s: %s", traefik_file, exc)

    return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}
