"""Migration fixer: ensure versions.crowdsec_bouncer is pinned in projects/itsup.yml."""

from pathlib import Path

from instrukt_ai_logging import get_logger
from ruamel.yaml import YAML

from lib.traefik_plugin import DEFAULT_CROWDSEC_BOUNCER_VERSION

logger = get_logger(f"itsup.{__name__}")


def apply(projects_dir: Path, dry_run: bool = False) -> dict[str, list[str]]:
    """Add versions.crowdsec_bouncer to projects/itsup.yml if absent.

    Returns:
        {
            "renamed": [],
            "updated": ["itsup.yml"] if updated else [],
            "skipped": ["itsup.yml"] if already present/missing else [],
            "errors": []
        }
    """
    updated: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []

    itsup_file = projects_dir / "itsup.yml"
    if not itsup_file.exists():
        skipped.append("itsup.yml")
        return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}

    ryaml = YAML()
    ryaml.preserve_quotes = True
    ryaml.default_flow_style = False

    try:
        with open(itsup_file, encoding="utf-8") as handle:
            config = ryaml.load(handle) or {}

        versions = config.get("versions")
        if isinstance(versions, dict) and versions.get("crowdsec_bouncer"):
            skipped.append("itsup.yml")
            return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}

        if dry_run:
            updated.append("itsup.yml")
            logger.info(
                "Would add versions.crowdsec_bouncer: %s to %s",
                DEFAULT_CROWDSEC_BOUNCER_VERSION,
                itsup_file,
            )
            return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}

        if not isinstance(versions, dict):
            versions = {}
            config["versions"] = versions

        versions["crowdsec_bouncer"] = DEFAULT_CROWDSEC_BOUNCER_VERSION

        with open(itsup_file, "w", encoding="utf-8") as handle:
            ryaml.dump(config, handle)

        updated.append("itsup.yml")
        logger.debug("Added versions.crowdsec_bouncer: %s to %s", DEFAULT_CROWDSEC_BOUNCER_VERSION, itsup_file)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        errors.append(f"itsup.yml: {exc}")
        logger.error("Failed to update %s: %s", itsup_file, exc)

    return {"renamed": [], "updated": updated, "skipped": skipped, "errors": errors}
