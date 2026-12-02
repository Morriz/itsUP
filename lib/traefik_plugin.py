"""Fetch and verify Traefik's local CrowdSec bouncer plugin source on disk.

The plugin source is derived host state (rebuilt from the pinned GitHub release
tag) stored under ``data/traefik/plugins-local/`` so Traefik loads it via
``experimental.localPlugins`` with zero DNS or internet dependency at container
start, and so the nightly S3 backup (which archives ``upstream/`` and ``proxy/``)
does not ship a copy of the upstream plugin repository.
"""

import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import requests
import yaml
from instrukt_ai_logging import get_logger

from lib.paths import root

logger = get_logger(f"itsup.{__name__}")

CROWDSEC_BOUNCER_PLUGIN_NAME = "bouncer"
CROWDSEC_BOUNCER_MODULE_NAME = "github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin"
DEFAULT_CROWDSEC_BOUNCER_VERSION = "v1.6.0"

PLUGINS_LOCAL_REL_PATH = Path("data") / "traefik" / "plugins-local"
VERSION_STAMP_FILENAME = ".bouncer-version"
ARCHIVE_URL_TEMPLATE = (
    "https://github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin/archive/refs/tags/{version}.tar.gz"
)
ARCHIVE_TOP_DIR_PREFIX = "crowdsec-bouncer-traefik-plugin-"
DOWNLOAD_TIMEOUT_SECONDS = 30
DOWNLOAD_CHUNK_BYTES = 65536

_VALID_TAG_PATTERN = re.compile(r"^v?[0-9A-Za-z][0-9A-Za-z._-]*$")


def validate_plugin_version(version: object) -> str:
    """Validate and return a pinned plugin release tag."""
    if not isinstance(version, str):
        raise ValueError(
            "Invalid versions.crowdsec_bouncer in projects/itsup.yml: "
            f"expected a release tag string, got {type(version).__name__}"
        )
    cleaned = version.strip()
    if not cleaned or not _VALID_TAG_PATTERN.match(cleaned) or ".." in cleaned:
        raise ValueError(
            f"Invalid versions.crowdsec_bouncer tag {version!r} in projects/itsup.yml: "
            "expected a Git release tag such as 'v1.6.0'"
        )
    return cleaned


def resolve_crowdsec_bouncer_version(
    itsup_config: dict[str, Any],  # guard: loose-dict - raw itsup.yml mapping
) -> str:
    """Read and validate versions.crowdsec_bouncer from projects/itsup.yml."""
    versions = itsup_config.get("versions")
    raw_version = versions.get("crowdsec_bouncer") if isinstance(versions, dict) else None
    if raw_version is None or (isinstance(raw_version, str) and not raw_version.strip()):
        raise ValueError(
            "Missing required config: projects/itsup.yml must declare versions.crowdsec_bouncer "
            "when crowdsec.enabled is true (run 'itsup migrate' or pin a release tag such as v1.6.0)"
        )
    return validate_plugin_version(raw_version)


def plugins_local_root(base_root: Path | None = None) -> Path:
    """Return the host directory mounted at /plugins-local inside Traefik."""
    return (base_root or root()) / PLUGINS_LOCAL_REL_PATH


def plugin_module_dir(base_root: Path | None = None) -> Path:
    """Return the host directory holding the CrowdSec bouncer Go module source."""
    return plugins_local_root(base_root) / "src" / Path(*CROWDSEC_BOUNCER_MODULE_NAME.split("/"))


def version_stamp_path(base_root: Path | None = None) -> Path:
    """Return the stamp file recording which tagged release is installed on disk."""
    return plugins_local_root(base_root) / VERSION_STAMP_FILENAME


def _verify_plugin_tree(plugin_dir: Path) -> None:
    """Verify an extracted plugin directory matches the expected module and ships vendor/."""
    traefik_manifest = plugin_dir / ".traefik.yml"
    if not traefik_manifest.is_file():
        raise RuntimeError(f"Plugin archive missing .traefik.yml in {plugin_dir}")

    manifest_data = yaml.safe_load(traefik_manifest.read_text(encoding="utf-8"))
    manifest_import = manifest_data.get("import") if isinstance(manifest_data, dict) else None
    if manifest_import != CROWDSEC_BOUNCER_MODULE_NAME:
        raise RuntimeError(
            f"Plugin .traefik.yml import mismatch: expected {CROWDSEC_BOUNCER_MODULE_NAME!r}, "
            f"got {manifest_import!r}"
        )

    go_mod = plugin_dir / "go.mod"
    if not go_mod.is_file():
        raise RuntimeError(f"Plugin archive missing go.mod in {plugin_dir}")

    expected_module_line = f"module {CROWDSEC_BOUNCER_MODULE_NAME}"
    go_mod_lines = [line.strip() for line in go_mod.read_text(encoding="utf-8").splitlines()]
    if expected_module_line not in go_mod_lines:
        raise RuntimeError(f"Plugin go.mod does not declare {expected_module_line!r}")

    vendor_dir = plugin_dir / "vendor"
    if not vendor_dir.is_dir():
        raise RuntimeError(
            f"Plugin archive missing vendor/ directory in {plugin_dir}; "
            "offline Traefik local-plugin loading requires vendored dependencies"
        )


def is_plugin_installed(version: str, base_root: Path | None = None) -> bool:
    """Return True when the exact pinned version is verified and present on disk."""
    stamp = version_stamp_path(base_root)
    target = plugin_module_dir(base_root)
    if not stamp.is_file() or not target.is_dir():
        return False

    try:
        recorded = stamp.read_text(encoding="utf-8").strip()
    except OSError:
        return False

    if recorded != version:
        return False

    try:
        _verify_plugin_tree(target)
    except (OSError, RuntimeError, yaml.YAMLError):
        return False

    return True


def _validate_tar_member(member: tarfile.TarInfo, dest_resolved: Path) -> None:
    """Reject archive members that escape dest_dir or create unsafe special files."""
    if member.isdev() or member.isfifo():
        raise RuntimeError(f"Refusing special file in plugin archive: {member.name}")

    member_path = Path(member.name)
    if member_path.is_absolute() or ".." in member_path.parts:
        raise RuntimeError(f"Refusing unsafe path in plugin archive: {member.name}")

    resolved_target = (dest_resolved / member_path).resolve()
    if resolved_target != dest_resolved and dest_resolved not in resolved_target.parents:
        raise RuntimeError(f"Refusing path traversal in plugin archive: {member.name}")

    if member.issym() or member.islnk():
        link_base = resolved_target.parent if member.issym() else dest_resolved
        link_target = (link_base / member.linkname).resolve()
        if link_target != dest_resolved and dest_resolved not in link_target.parents:
            raise RuntimeError(f"Refusing escaping link in plugin archive: {member.name} -> {member.linkname}")


def _safe_extract_tarball(archive_path: Path, dest_dir: Path, expected_version: str) -> Path:
    """Safely extract a GitHub tag archive and return its single top-level directory."""
    dest_resolved = dest_dir.resolve()
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            if not members:
                raise RuntimeError("Plugin archive is empty")

            top_levels: set[str] = set()
            for member in members:
                _validate_tar_member(member, dest_resolved)
                parts = Path(member.name).parts
                if parts:
                    top_levels.add(parts[0])

            if len(top_levels) != 1:
                raise RuntimeError(f"Expected one top-level directory in plugin archive, found: {sorted(top_levels)}")

            top_dir_name = next(iter(top_levels))
            expected_names = {
                f"{ARCHIVE_TOP_DIR_PREFIX}{expected_version}",
                f"{ARCHIVE_TOP_DIR_PREFIX}{expected_version.lstrip('v')}",
            }
            if top_dir_name not in expected_names:
                raise RuntimeError(
                    f"Plugin archive root directory {top_dir_name!r} does not match pinned tag {expected_version!r}"
                )

            archive.extractall(dest_resolved, members=members)
    except tarfile.TarError as exc:
        raise RuntimeError(f"Failed to extract plugin archive for {expected_version}: {exc}") from exc

    extracted_dir = dest_resolved / top_dir_name
    if not extracted_dir.is_dir():
        raise RuntimeError(f"Expected extracted plugin directory not found: {extracted_dir}")
    return extracted_dir


def _download_archive(url: str, dest_file: Path) -> None:
    """Download the tagged source tarball to dest_file."""
    try:
        with requests.get(url, timeout=DOWNLOAD_TIMEOUT_SECONDS, stream=True) as response:
            response.raise_for_status()
            with open(dest_file, "wb") as handle:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    if chunk:
                        handle.write(chunk)
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to download CrowdSec bouncer plugin from {url}: {exc}") from exc


def _write_version_stamp_atomic(stamp_path: Path, version: str) -> None:
    """Atomically write the installed version stamp."""
    fd, tmp_name = tempfile.mkstemp(prefix=".bouncer-version.", dir=stamp_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{version}\n")
            handle.flush()
        os.replace(tmp_path, stamp_path)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _swap_plugin_dir(staged_source: Path, target_dir: Path, stamp_path: Path, version: str) -> None:
    """Replace target_dir with staged_source, restoring the previous copy on error."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    backup_dir: Path | None = None

    if target_dir.exists():
        backup_dir = target_dir.parent / f".{target_dir.name}.backup-{os.getpid()}"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        os.replace(target_dir, backup_dir)

    try:
        os.replace(staged_source, target_dir)
        _write_version_stamp_atomic(stamp_path, version)
    except BaseException:
        if target_dir.exists():
            shutil.rmtree(target_dir)
        if backup_dir is not None and backup_dir.exists():
            os.replace(backup_dir, target_dir)
        raise

    if backup_dir is not None and backup_dir.exists():
        shutil.rmtree(backup_dir)


def ensure_crowdsec_bouncer_plugin(
    version: str,
    base_root: Path | None = None,
    archive_url_template: str = ARCHIVE_URL_TEMPLATE,
) -> bool:
    """Ensure the pinned CrowdSec bouncer plugin tag is present on disk.

    Returns:
        True if the plugin source on disk was newly fetched or updated;
        False if the exact pinned version was already verified on disk.

    Raises:
        ValueError: if version is not a valid tag string.
        RuntimeError: if downloading, extracting, or verifying the archive fails;
            any existing installed plugin copy is left untouched.
    """
    validated = validate_plugin_version(version)
    if is_plugin_installed(validated, base_root):
        logger.debug("CrowdSec bouncer plugin %s already installed locally; skipping fetch", validated)
        return False

    local_root = plugins_local_root(base_root)
    local_root.mkdir(parents=True, exist_ok=True)
    target_dir = plugin_module_dir(base_root)
    stamp = version_stamp_path(base_root)
    url = archive_url_template.format(version=validated)

    logger.info("Fetching CrowdSec bouncer plugin %s from %s", validated, url)

    staging_root = Path(tempfile.mkdtemp(prefix=".staging-", dir=local_root))
    try:
        archive_file = staging_root / f"{validated}.tar.gz"
        extract_dir = staging_root / "extracted"
        extract_dir.mkdir()

        _download_archive(url, archive_file)
        extracted_module_dir = _safe_extract_tarball(archive_file, extract_dir, validated)
        _verify_plugin_tree(extracted_module_dir)
        _swap_plugin_dir(extracted_module_dir, target_dir, stamp, validated)
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root)

    logger.info("Installed CrowdSec bouncer plugin %s at %s", validated, target_dir)
    return True
