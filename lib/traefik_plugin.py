"""Fetch and verify Traefik's local CrowdSec bouncer plugin source on disk.

The plugin source is derived host state (rebuilt from the pinned GitHub release
tag) stored under ``data/traefik/plugins-local/`` as immutable release
directories (``releases/<version>-<digest12>/``) with an atomically switched
``current`` symlink mounted at ``/plugins-local:ro`` inside Traefik. Traefik
loads the plugin via ``experimental.localPlugins`` with zero DNS or internet
dependency at container start, live containers keep their mounted release
untouched across upgrades or interruptions, and the nightly S3 backup (which
archives ``upstream/`` and ``proxy/``) does not ship a copy of the upstream
plugin repository.
"""

import fcntl
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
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
RELEASES_DIR_NAME = "releases"
CURRENT_LINK_NAME = "current"
INSTALL_LOCK_FILENAME = ".install.lock"
MAX_RETAINED_RELEASES = 2
VERSION_STAMP_FILENAME = ".bouncer-version"
RELEASE_STAMP_FILENAME = ".bouncer-release"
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


def find_conflicting_plugin_names(
    traefik_config: dict[str, Any],  # guard: loose-dict - raw or merged traefik.yml mapping
    crowdsec_enabled: bool = False,
) -> list[str]:
    """Return sorted plugin names registered under both experimental.localPlugins and experimental.plugins."""
    local_names: set[str] = {CROWDSEC_BOUNCER_PLUGIN_NAME} if crowdsec_enabled else set()
    remote_names: set[str] = set()
    experimental = traefik_config.get("experimental") if isinstance(traefik_config, dict) else None
    if isinstance(experimental, dict):
        local_plugins = experimental.get("localPlugins")
        remote_plugins = experimental.get("plugins")
        if isinstance(local_plugins, dict):
            local_names.update(str(name) for name in local_plugins)
        if isinstance(remote_plugins, dict):
            remote_names.update(str(name) for name in remote_plugins)
    return sorted(local_names & remote_names)


def format_conflicting_plugin_error(overlap: list[str]) -> str:
    """Format an actionable fail-closed error for duplicate local + remote Traefik plugin registrations."""
    joined = ", ".join(overlap)
    return (
        f"Conflicting Traefik plugin registration in projects/traefik.yml: {joined} is registered "
        "under both experimental.localPlugins and experimental.plugins (Traefik rejects duplicate "
        "registrations and disables plugin loading). Remove conflicting experimental.plugins entries from "
        "projects/traefik.yml and pin CrowdSec under versions.crowdsec_bouncer in projects/itsup.yml "
        "(or run 'itsup migrate')."
    )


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
    """Return the host directory holding local plugin releases and the current symlink."""
    return (base_root or root()) / PLUGINS_LOCAL_REL_PATH


def plugins_local_releases_dir(base_root: Path | None = None) -> Path:
    """Return the host directory containing immutable per-release plugin trees."""
    return plugins_local_root(base_root) / RELEASES_DIR_NAME


def plugins_local_current_link(base_root: Path | None = None) -> Path:
    """Return the symlink mounted at /plugins-local inside Traefik."""
    return plugins_local_root(base_root) / CURRENT_LINK_NAME


def plugin_module_dir(base_root: Path | None = None) -> Path:
    """Return the active CrowdSec bouncer Go module directory via current."""
    return _module_dir_under(plugins_local_current_link(base_root))


def _module_dir_under(release_root: Path) -> Path:
    """Return the Go module directory inside a given release root."""
    return release_root / "src" / Path(*CROWDSEC_BOUNCER_MODULE_NAME.split("/"))


def version_stamp_path(base_root: Path | None = None) -> Path:
    """Return the active version stamp file via current."""
    return plugins_local_current_link(base_root) / VERSION_STAMP_FILENAME


def release_stamp_path(base_root: Path | None = None) -> Path:
    """Return the active release-id stamp file via current."""
    return plugins_local_current_link(base_root) / RELEASE_STAMP_FILENAME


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


def _verify_release_dir(release_dir: Path, expected_version: str | None = None) -> str | None:
    """Return the release ID when release_dir is a valid immutable release, else None."""
    v_stamp = release_dir / VERSION_STAMP_FILENAME
    r_stamp = release_dir / RELEASE_STAMP_FILENAME
    module_dir = _module_dir_under(release_dir)
    if not (release_dir.is_dir() and v_stamp.is_file() and r_stamp.is_file() and module_dir.is_dir()):
        return None

    try:
        recorded_version = v_stamp.read_text(encoding="utf-8").strip()
        recorded_release = r_stamp.read_text(encoding="utf-8").strip()
        if not recorded_release or recorded_release != release_dir.name:
            return None
        if expected_version is not None and recorded_version != expected_version:
            return None
        _verify_plugin_tree(module_dir)
    except (OSError, RuntimeError, yaml.YAMLError):
        return None

    return recorded_release


def current_plugin_release_id(base_root: Path | None = None) -> str | None:
    """Return the verified release ID currently pointed to by current, or None."""
    current_link = plugins_local_current_link(base_root)
    if not current_link.is_symlink():
        return None

    releases_root = plugins_local_releases_dir(base_root).resolve()
    try:
        resolved = current_link.resolve(strict=True)
    except OSError:
        return None

    if resolved.parent != releases_root:
        return None

    return _verify_release_dir(resolved)


def is_plugin_installed(version: str, base_root: Path | None = None) -> bool:
    """Return True when current points to a verified immutable release matching version."""
    current_link = plugins_local_current_link(base_root)
    if not current_link.is_symlink():
        return False

    releases_root = plugins_local_releases_dir(base_root).resolve()
    try:
        resolved = current_link.resolve(strict=True)
    except OSError:
        return False

    if resolved.parent != releases_root:
        return False

    return _verify_release_dir(resolved, expected_version=version) is not None


def _safe_member_parts(member: tarfile.TarInfo) -> tuple[str, ...]:
    """Validate an archive member type and path, returning clean relative path segments."""
    if not (member.isreg() or member.isdir()):
        raise RuntimeError(
            f"Refusing unsupported member type in plugin archive (only regular files and directories allowed): "
            f"{member.name}"
        )

    raw_name = member.name
    if "\x00" in raw_name or "\\" in raw_name or raw_name.startswith("/"):
        raise RuntimeError(f"Refusing unsafe path in plugin archive: {raw_name!r}")

    parts: list[str] = []
    for segment in raw_name.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise RuntimeError(f"Refusing path traversal in plugin archive: {raw_name!r}")
        parts.append(segment)

    if not parts:
        raise RuntimeError(f"Refusing empty path in plugin archive: {raw_name!r}")

    return tuple(parts)


def _assert_no_symlinks_under(target: Path, dest_resolved: Path) -> None:
    """Ensure target and every ancestor up to dest_resolved is not a symlink and stays inside dest_resolved."""
    current = target
    while True:
        if current.is_symlink():
            raise RuntimeError(f"Refusing symlink component during plugin extraction: {current}")
        if current == dest_resolved:
            break
        if dest_resolved not in current.parents:
            raise RuntimeError(f"Refusing escaped path during plugin extraction: {target}")
        current = current.parent


def _extract_validated_member(
    archive: tarfile.TarFile,
    member: tarfile.TarInfo,
    parts: tuple[str, ...],
    dest_resolved: Path,
) -> None:
    """Extract one validated regular file or directory into dest_resolved."""
    target = dest_resolved.joinpath(*parts)
    _assert_no_symlinks_under(target, dest_resolved)

    if member.isdir():
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o755)
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    _assert_no_symlinks_under(target.parent, dest_resolved)
    if target.exists() and target.is_dir():
        raise RuntimeError(f"Plugin archive member collides with directory: {member.name}")

    extracted_stream = archive.extractfile(member)
    if extracted_stream is None:
        raise RuntimeError(f"Could not read regular file from plugin archive: {member.name}")
    with extracted_stream, open(target, "wb") as out_handle:
        shutil.copyfileobj(extracted_stream, out_handle, length=DOWNLOAD_CHUNK_BYTES)
    os.chmod(target, 0o755 if (member.mode & 0o100) else 0o644)


def _safe_extract_tarball(archive_path: Path, dest_dir: Path, expected_version: str) -> Path:
    """Safely extract regular files and directories from a GitHub tag archive.

    Extracts member-by-member without invoking ``tarfile.extractall`` so that
    archive extraction stays immune to symlink/hardlink chains and legacy
    fully-trusted tar defaults across all Python 3.11+ versions.
    """
    dest_resolved = dest_dir.resolve()
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            if not members:
                raise RuntimeError("Plugin archive is empty")

            validated_members = [(member, _safe_member_parts(member)) for member in members]
            top_levels = {parts[0] for _, parts in validated_members}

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

            for member, parts in validated_members:
                _extract_validated_member(archive, member, parts, dest_resolved)
    except tarfile.TarError as exc:
        raise RuntimeError(f"Failed to extract plugin archive for {expected_version}: {exc}") from exc

    extracted_dir = dest_resolved / top_dir_name
    if not extracted_dir.is_dir():
        raise RuntimeError(f"Expected extracted plugin directory not found: {extracted_dir}")
    return extracted_dir


def _download_archive(url: str, dest_file: Path) -> str:
    """Download the tagged source tarball to dest_file and return its 12-char SHA-256 digest."""
    digest = hashlib.sha256()
    try:
        with requests.get(url, timeout=DOWNLOAD_TIMEOUT_SECONDS, stream=True) as response:
            response.raise_for_status()
            with open(dest_file, "wb") as handle:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    if chunk:
                        digest.update(chunk)
                        handle.write(chunk)
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to download CrowdSec bouncer plugin from {url}: {exc}") from exc
    return digest.hexdigest()[:12]


def _atomic_switch_current_symlink(local_root: Path, release_id: str) -> None:
    """Atomically replace data/traefik/plugins-local/current with a relative symlink to releases/<release_id>."""
    current_link = local_root / CURRENT_LINK_NAME
    if current_link.exists() and not current_link.is_symlink():
        raise RuntimeError(
            f"Refusing to overwrite non-symlink path {current_link}; "
            "remove it manually before installing the CrowdSec bouncer plugin"
        )

    tmp_link = local_root / f".{CURRENT_LINK_NAME}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    rel_target = Path(RELEASES_DIR_NAME) / release_id
    try:
        os.symlink(rel_target, tmp_link)
        os.replace(tmp_link, current_link)
    except BaseException:
        if tmp_link.is_symlink() or tmp_link.exists():
            tmp_link.unlink()
        raise


@contextmanager
def _install_lock(local_root: Path) -> Iterator[None]:
    """Serialize plugin installation and pruning across concurrent processes."""
    local_root.mkdir(parents=True, exist_ok=True)
    lock_path = local_root / INSTALL_LOCK_FILENAME
    with open(lock_path, "a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def _publish_immutable_release(
    staged_release_dir: Path,
    releases_dir: Path,
    version: str,
    base_release_id: str,
) -> str:
    """Publish staged_release_dir into releases_dir without deleting any existing release directory."""
    target_dir = releases_dir / base_release_id
    if _verify_release_dir(target_dir, expected_version=version) is not None:
        return base_release_id

    if not target_dir.exists():
        os.replace(staged_release_dir, target_dir)
        return base_release_id

    # An unverified path already occupies base_release_id; leave it untouched in case a
    # running container holds a mount on it, and publish under a fresh unique suffix.
    unique_id = f"{base_release_id}-{secrets.token_hex(3)}"
    (staged_release_dir / RELEASE_STAMP_FILENAME).write_text(f"{unique_id}\n", encoding="utf-8")
    os.replace(staged_release_dir, releases_dir / unique_id)
    return unique_id


def _live_mounted_plugin_release_ids() -> set[str] | None:
    """Return release IDs mounted by any running proxy-traefik container, or None if indeterminable."""
    try:
        ps = subprocess.run(
            ["docker", "ps", "--filter", "name=proxy-traefik", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        logger.debug("Cannot inspect live Traefik containers for plugin pruning: %s", exc)
        return None

    containers = [line.strip() for line in ps.stdout.splitlines() if line.strip()]
    mounted: set[str] = set()
    probe_script = "cat /plugins-local/.bouncer-release 2>/dev/null || cat /tmp/traefik-bouncer-release"
    for container in containers:
        cmd = ["docker", "exec", container, "sh", "-c", probe_script]
        try:
            probe = subprocess.run(cmd, capture_output=True, text=True, check=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            logger.debug("Cannot read mounted plugin release from %s: %s", container, exc)
            return None

        rel = probe.stdout.strip()
        if rel and rel != "none":
            mounted.add(rel)

    return mounted


def _remove_dir_logged(path: Path, label: str) -> None:
    """Remove a directory and log a warning on failure instead of silently ignoring errors."""
    try:
        shutil.rmtree(path)
    except OSError as exc:
        logger.warning("Failed to prune %s (%s): %s", label, path, exc)


def _prune_superseded_releases(
    releases_dir: Path,
    protected_ids: set[str],
    live_mounted_ids: set[str] | None,
    max_retained: int = MAX_RETAINED_RELEASES,
) -> None:
    """Prune stale staging dirs and unmounted superseded releases beyond max_retained.

    When ``live_mounted_ids`` is ``None`` (Docker unreachable or a running Traefik
    container could not be inspected), only abandoned ``.staging-*`` directories
    are removed and no published release directory is deleted.
    """
    if not releases_dir.is_dir():
        return

    for entry in list(releases_dir.iterdir()):
        if entry.name.startswith(".staging-"):
            _remove_dir_logged(entry, "stale plugin staging directory")

    if live_mounted_ids is None:
        logger.warning(
            "Skipping superseded CrowdSec bouncer plugin release pruning: "
            "unable to confirm which releases are mounted by running Traefik containers"
        )
        return

    pinned_ids = protected_ids | live_mounted_ids
    candidates: list[tuple[float, Path]] = []
    for entry in releases_dir.iterdir():
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in pinned_ids:
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            mtime = 0.0
        candidates.append((mtime, entry))

    candidates.sort(key=lambda item: item[0], reverse=True)
    extra_slots = max(0, max_retained - len(protected_ids))
    for _, stale_dir in candidates[extra_slots:]:
        logger.debug("Pruning superseded CrowdSec bouncer plugin release %s", stale_dir.name)
        _remove_dir_logged(stale_dir, f"superseded CrowdSec bouncer plugin release {stale_dir.name}")


def prune_superseded_plugin_releases(
    base_root: Path | None = None,
    extra_protected_ids: set[str] | None = None,
    live_mounted_ids: set[str] | None = None,
    _inspect_live: bool = True,
) -> None:
    """Prune unmounted superseded plugin releases under the install lock."""
    local_root = plugins_local_root(base_root)
    releases_dir = plugins_local_releases_dir(base_root)
    if not releases_dir.is_dir():
        return

    with _install_lock(local_root):
        protected = set(extra_protected_ids or set())
        active = current_plugin_release_id(base_root)
        if active:
            protected.add(active)
        mounted = (
            _live_mounted_plugin_release_ids() if (_inspect_live and live_mounted_ids is None) else live_mounted_ids
        )
        _prune_superseded_releases(releases_dir, protected, mounted)


def _stage_release_tree(extracted_module_dir: Path, staging_root: Path, version: str, release_id: str) -> Path:
    """Assemble a verified immutable release directory inside staging_root."""
    staged_release = staging_root / "release"
    staged_module_target = _module_dir_under(staged_release)
    staged_module_target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(extracted_module_dir, staged_module_target)
    (staged_release / VERSION_STAMP_FILENAME).write_text(f"{version}\n", encoding="utf-8")
    (staged_release / RELEASE_STAMP_FILENAME).write_text(f"{release_id}\n", encoding="utf-8")
    return staged_release


def _fetch_and_publish_release(url: str, releases_dir: Path, validated: str) -> str:
    """Download, extract, verify, and publish one immutable release into releases_dir."""
    staging_root = Path(tempfile.mkdtemp(prefix=".staging-", dir=releases_dir))
    try:
        archive_file = staging_root / f"{validated}.tar.gz"
        extract_dir = staging_root / "extracted"
        extract_dir.mkdir()

        digest12 = _download_archive(url, archive_file)
        base_release_id = f"{validated}-{digest12}"
        extracted_module_dir = _safe_extract_tarball(archive_file, extract_dir, validated)
        _verify_plugin_tree(extracted_module_dir)

        staged_release = _stage_release_tree(extracted_module_dir, staging_root, validated, base_release_id)
        return _publish_immutable_release(staged_release, releases_dir, validated, base_release_id)
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root)


def ensure_crowdsec_bouncer_plugin(
    version: str,
    base_root: Path | None = None,
    archive_url_template: str = ARCHIVE_URL_TEMPLATE,
) -> bool:
    """Ensure the pinned CrowdSec bouncer plugin tag is present on disk.

    Serializes installation under ``.install.lock``, publishes each release into
    an immutable directory under ``data/traefik/plugins-local/releases/``,
    atomically switches ``data/traefik/plugins-local/current`` via ``os.replace``
    on a symlink, and runs live-mount-aware pruning targeting
    ``MAX_RETAINED_RELEASES`` unmounted releases (pinning the active release,
    the immediately superseded release on a switch or the most recently modified
    unmounted release on a retry, plus any release still mounted by a running
    Traefik container; release deletion is skipped if live mounts cannot be
    inspected). Any running Traefik container keeps its mounted plugin tree
    intact across upgrades, interruptions, and rollouts.

    Returns:
        True if the active plugin release was newly fetched or switched;
        False if the exact pinned version was already verified and active.

    Raises:
        ValueError: if version is not a valid tag string.
        RuntimeError: if downloading, extracting, or verifying the archive fails;
            any existing installed plugin release and ``current`` symlink are left untouched.
    """
    validated = validate_plugin_version(version)
    local_root = plugins_local_root(base_root)
    releases_dir = plugins_local_releases_dir(base_root)

    with _install_lock(local_root):
        if is_plugin_installed(validated, base_root):
            logger.debug("CrowdSec bouncer plugin %s already installed locally; skipping fetch", validated)
            active = current_plugin_release_id(base_root)
            protected = {active} if active else set()
            _prune_superseded_releases(releases_dir, protected, _live_mounted_plugin_release_ids())
            return False

        previous_release_id = current_plugin_release_id(base_root)
        releases_dir.mkdir(parents=True, exist_ok=True)
        url = archive_url_template.format(version=validated)
        logger.info("Fetching CrowdSec bouncer plugin %s from %s", validated, url)

        release_id = _fetch_and_publish_release(url, releases_dir, validated)
        _atomic_switch_current_symlink(local_root, release_id)

        protected = {release_id}
        if previous_release_id:
            protected.add(previous_release_id)
        _prune_superseded_releases(releases_dir, protected, _live_mounted_plugin_release_ids())

    logger.info("Installed CrowdSec bouncer plugin %s at %s", release_id, releases_dir / release_id)
    return True
