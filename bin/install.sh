#!/usr/bin/env bash
set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Refuse to run from a linked git worktree — this binds global state (the
# ~/.local/bin/itsup symlink + editable install) to REPO_ROOT.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC2034 # read by sourced assert-canonical-checkout.sh
GUARD_OP="make install"
# shellcheck disable=SC1091 # resolved dynamically via REPO_ROOT
. "${REPO_ROOT}/bin/lib/assert-canonical-checkout.sh"

echo -e "${BLUE}🔍 Detecting platform...${NC}"

# Detect OS
OS="$(uname -s)"
case "${OS}" in
    Linux*)     PLATFORM=Linux;;
    Darwin*)    PLATFORM=Mac;;
    *)          PLATFORM="UNKNOWN:${OS}"
esac

# Detect architecture
ARCH="$(uname -m)"
case "${ARCH}" in
    x86_64)     ARCH_SOPS_DIFF="amd64";;
    aarch64)    ARCH_SOPS_DIFF="arm64";;
    arm64)      ARCH_SOPS_DIFF="arm64";;
    *)          ARCH_SOPS_DIFF="${ARCH}";;
esac

echo -e "${GREEN}✓${NC} Detected: ${PLATFORM} (${ARCH})"
echo ""

# Function to check if command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# True inside a Docker container. Containers often run as root with no `sudo`
# command, so privileged commands inside them must omit sudo.
is_container() {
    [ -f /.dockerenv ] || [ -n "${CONTAINER:-}" ]
}

# Run a command with sudo unless inside a container (root without sudo).
run_privileged() {
    if is_container; then
        "$@"
    else
        sudo "$@"
    fi
}

# Resolve the latest GitHub release tag via the web /releases/latest redirect.
# Avoids api.github.com's unauthenticated rate limit (60 req/hr on shared CI IPs)
# and avoids brittle text parsing of JSON payloads.
resolve_github_release_tag() {
    local repo="$1"
    local latest_url="https://github.com/${repo}/releases/latest"
    local effective_url
    if ! effective_url="$(curl -fsSLI --proto '=https' --tlsv1.2 --retry 3 --retry-delay 2 -o /dev/null -w '%{url_effective}' "${latest_url}")"; then
        echo -e "${RED}✗${NC} Failed to resolve latest release for ${repo} (${latest_url})" >&2
        return 1
    fi

    local expected_prefix="https://github.com/${repo}/releases/tag/"
    if [[ "${effective_url}" != "${expected_prefix}"* ]]; then
        echo -e "${RED}✗${NC} Unexpected release redirect for ${repo}: ${effective_url}" >&2
        return 1
    fi

    local tag="${effective_url#"${expected_prefix}"}"
    tag="${tag%%[?#]*}"
    tag="${tag%/}"

    local tag_pattern='^v[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z-]+)*$'
    if [[ ! "${tag}" =~ ${tag_pattern} ]]; then
        echo -e "${RED}✗${NC} Invalid release tag for ${repo}: '${tag}' (from ${effective_url})" >&2
        return 1
    fi

    printf '%s\n' "${tag}"
}

# Download and install sops-diff from the latest GitHub release for the given OS ("darwin" or "linux").
install_sops_diff() {
    local os_name="$1"
    local tag
    tag="$(resolve_github_release_tag "saltydogtechnology/sops-diff")"

    local url="https://github.com/saltydogtechnology/sops-diff/releases/download/${tag}/sops-diff-${tag}-${os_name}-${ARCH_SOPS_DIFF}.tar.gz"
    local tmp_dir
    tmp_dir="$(mktemp -d)"

    echo "  Downloading from: ${url}"
    if ! curl -fsSL --proto '=https' --tlsv1.2 --retry 3 --retry-delay 2 -o "${tmp_dir}/sops-diff.tar.gz" "${url}"; then
        rm -rf "${tmp_dir}"
        echo -e "${RED}✗${NC} Failed to download sops-diff" >&2
        echo "  URL: ${url}" >&2
        return 1
    fi

    if ! tar -xzf "${tmp_dir}/sops-diff.tar.gz" -C "${tmp_dir}"; then
        rm -rf "${tmp_dir}"
        echo -e "${RED}✗${NC} Failed to extract sops-diff archive" >&2
        return 1
    fi

    local bin_path="${tmp_dir}/sops-diff-${os_name}-${ARCH_SOPS_DIFF}"
    if [ ! -f "${bin_path}" ]; then
        rm -rf "${tmp_dir}"
        echo -e "${RED}✗${NC} Expected binary not found in archive: sops-diff-${os_name}-${ARCH_SOPS_DIFF}" >&2
        return 1
    fi

    if [ ! -d /usr/local/bin ] && ! run_privileged install -d /usr/local/bin; then
        rm -rf "${tmp_dir}"
        return 1
    fi
    if ! run_privileged install -m 0755 "${bin_path}" /usr/local/bin/sops-diff; then
        rm -rf "${tmp_dir}"
        return 1
    fi
    rm -rf "${tmp_dir}"
    echo -e "${GREEN}✓${NC} sops-diff installed"
}

# Install dependencies based on platform
if [ "$PLATFORM" = "Mac" ]; then
    echo -e "${BLUE}📦 Installing macOS dependencies...${NC}"

    # Check Homebrew
    if ! command_exists brew; then
        echo -e "${RED}✗${NC} Homebrew not found"
        echo "  Install from: https://brew.sh"
        exit 1
    fi
    echo -e "${GREEN}✓${NC} Homebrew installed"

    # Docker
    if ! command_exists docker; then
        echo -e "${YELLOW}  ⬇️  Installing Docker...${NC}"
        brew install --cask docker
        echo -e "${GREEN}✓${NC} Docker installed"
    else
        echo -e "${GREEN}✓${NC} Docker already installed"
    fi

    # SOPS
    if ! command_exists sops; then
        echo -e "${YELLOW}  ⬇️  Installing SOPS...${NC}"
        brew install sops
        echo -e "${GREEN}✓${NC} SOPS installed"
    else
        echo -e "${GREEN}✓${NC} SOPS already installed"
    fi

    # age (for SOPS encryption)
    if ! command_exists age; then
        echo -e "${YELLOW}  ⬇️  Installing age (for SOPS encryption)...${NC}"
        brew install age
        echo -e "${GREEN}✓${NC} age installed"
    else
        echo -e "${GREEN}✓${NC} age already installed"
    fi

    # sops-diff (for meaningful diffs)
    if ! command_exists sops-diff; then
        echo -e "${YELLOW}  ⬇️  Installing sops-diff...${NC}"
        install_sops_diff "darwin"
    else
        echo -e "${GREEN}✓${NC} sops-diff already installed"
    fi

    # uv (Python dependency/environment manager)
    if ! command_exists uv; then
        echo -e "${YELLOW}  ⬇️  Installing uv...${NC}"
        brew install uv
        echo -e "${GREEN}✓${NC} uv installed"
    else
        echo -e "${GREEN}✓${NC} uv already installed"
    fi

elif [ "$PLATFORM" = "Linux" ]; then
    echo -e "${BLUE}📦 Installing Linux dependencies...${NC}"

    # Docker (skip check if running in container - e.g., during tests)
    if is_container; then
        echo -e "${YELLOW}⚠${NC} Running in container - skipping Docker check"
    elif ! command_exists docker; then
        echo -e "${RED}✗${NC} Docker not found"
        echo "  Install from: https://docs.docker.com/engine/install/"
        exit 1
    else
        echo -e "${GREEN}✓${NC} Docker installed"
    fi

    # SOPS
    if ! command_exists sops; then
        echo -e "${YELLOW}  ⬇️  Installing SOPS...${NC}"
        SOPS_TAG="$(resolve_github_release_tag "getsops/sops")"

        # Determine architecture for sops binary
        case "${ARCH}" in
            x86_64)     SOPS_ARCH="amd64";;
            aarch64)    SOPS_ARCH="arm64";;
            arm64)      SOPS_ARCH="arm64";;
            *)          SOPS_ARCH="amd64";;
        esac

        # Download binary directly (more reliable than .deb for arm64)
        SOPS_URL="https://github.com/getsops/sops/releases/download/${SOPS_TAG}/sops-${SOPS_TAG}.linux.${SOPS_ARCH}"
        tmp_sops="$(mktemp)"
        echo "  Downloading from: ${SOPS_URL}"
        if curl -fsSL --proto '=https' --tlsv1.2 --retry 3 --retry-delay 2 -o "${tmp_sops}" "${SOPS_URL}"; then
            if [ ! -d /usr/local/bin ] && ! run_privileged install -d /usr/local/bin; then
                rm -f "${tmp_sops}"
                exit 1
            fi
            if ! run_privileged install -m 0755 "${tmp_sops}" /usr/local/bin/sops; then
                rm -f "${tmp_sops}"
                exit 1
            fi
            rm -f "${tmp_sops}"
            echo -e "${GREEN}✓${NC} SOPS installed"
        else
            rm -f "${tmp_sops}"
            echo -e "${RED}✗${NC} Failed to download SOPS" >&2
            echo "  URL: ${SOPS_URL}" >&2
            exit 1
        fi
    else
        echo -e "${GREEN}✓${NC} SOPS already installed"
    fi

    # age
    if ! command_exists age; then
        echo -e "${YELLOW}  ⬇️  Installing age...${NC}"
        run_privileged apt-get update
        run_privileged apt-get install -y age
        echo -e "${GREEN}✓${NC} age installed"
    else
        echo -e "${GREEN}✓${NC} age already installed"
    fi

    # sops-diff (for meaningful diffs)
    if ! command_exists sops-diff; then
        echo -e "${YELLOW}  ⬇️  Installing sops-diff...${NC}"
        install_sops_diff "linux"
    else
        echo -e "${GREEN}✓${NC} sops-diff already installed"
    fi

    # uv (Python dependency/environment manager)
    if ! command_exists uv; then
        echo -e "${RED}✗${NC} uv not found"
        echo "  Install from: https://docs.astral.sh/uv/getting-started/installation/"
        exit 1
    else
        echo -e "${GREEN}✓${NC} uv already installed"
    fi

else
    echo -e "${RED}✗${NC} Unsupported platform: ${PLATFORM}"
    exit 1
fi

echo ""
echo -e "${GREEN}✅ System dependencies installed${NC}"
echo ""

# Python environment setup
echo -e "${BLUE}🐍 Setting up Python environment...${NC}"

# uv sync: creates/updates .venv, installs runtime + dev deps from uv.lock,
# installs the project itself (mints the repo-local `.venv/bin/itsup`
# console-script with the venv interpreter baked into its shebang — runnable
# from any cwd, no sourcing), and prunes the venv to exactly the lock.
echo "Syncing Python environment with uv..."
uv sync
echo -e "${GREEN}✓${NC} Synced itsUP + dev deps via uv (minted .venv/bin/itsup)"

# Expose a global `itsup` on the user's PATH: ~/.local/bin/itsup -> the repo's
# console-script. The target is cwd-independent (venv shebang + root() resolution),
# so the bare `itsup` works from any directory. Runtime callers (systemd/launchd)
# use the absolute path and do not rely on this symlink.
LOCAL_BIN="${HOME}/.local/bin"
mkdir -p "${LOCAL_BIN}"
ln -sf "${REPO_ROOT}/.venv/bin/itsup" "${LOCAL_BIN}/itsup"
echo -e "${GREEN}✓${NC} Linked global itsup: ${LOCAL_BIN}/itsup -> ${REPO_ROOT}/.venv/bin/itsup"
if [[ ":${PATH:-}:" != *":${LOCAL_BIN}:"* ]]; then
    echo -e "${YELLOW}⚠${NC} ${LOCAL_BIN} is not on your PATH — add it to use the bare 'itsup':"
    echo "     export PATH=\"${LOCAL_BIN}:\$PATH\"   # add to your shell profile"
fi

# Shell completion (bin/itsup-completion.sh; bash + zsh, self-inits compinit).
# A human run never edits dotfiles — it prints the line to add. A non-interactive
# run (an agent/provisioning) inspects the environment and wires it automatically,
# idempotently: into ~/.config/zsh/init.local.zsh if that post-compinit hook exists,
# else the shell rc.
COMPLETION_SCRIPT="${REPO_ROOT}/bin/itsup-completion.sh"
if [ -t 0 ]; then
    echo -e "${GREEN}✓${NC} Shell completion available (bash + zsh). To enable it, add to your shell rc:"
    echo "     source \"${COMPLETION_SCRIPT}\""
else
    COMPLETION_RC="${HOME}/.config/zsh/init.local.zsh"
    if [ ! -f "${COMPLETION_RC}" ]; then
        case "$(basename "${SHELL:-}")" in
            zsh)  COMPLETION_RC="${HOME}/.zshrc" ;;
            bash) COMPLETION_RC="${HOME}/.bashrc" ;;
            *)    COMPLETION_RC="" ;;
        esac
    fi
    if [ -z "${COMPLETION_RC}" ]; then
        echo -e "${YELLOW}⚠${NC} Enable completion by sourcing ${COMPLETION_SCRIPT} from your shell rc"
    elif grep -qF "itsup-completion" "${COMPLETION_RC}" 2>/dev/null; then
        echo -e "${GREEN}✓${NC} Shell completion already wired in ${COMPLETION_RC}"
    else
        printf '\n# itsup shell completion\n[ -r "%s" ] && source "%s"\n' "${COMPLETION_SCRIPT}" "${COMPLETION_SCRIPT}" >> "${COMPLETION_RC}"
        echo -e "${GREEN}✓${NC} Wired shell completion into ${COMPLETION_RC} (open a new shell)"
    fi
fi

# Migrate checkouts from the pre-TeleClaude convention (a tracked bin/hooks/
# directory selected via core.hooksPath) back to git's native, untracked
# .git/hooks/ — TeleClaude's plumbing convergence installs there directly.
# Only clear the setting when it still points at the now-deleted directory;
# never touch an operator's own unrelated hooksPath override.
if [ "$(git config --get core.hooksPath 2>/dev/null || true)" = "bin/hooks" ]; then
    git config --unset core.hooksPath
    echo -e "${GREEN}✓${NC} Migrated off legacy core.hooksPath=bin/hooks (hooks now live in .git/hooks/)"
fi

echo ""
echo -e "${GREEN}✅ Dependencies installed!${NC}"
echo ""
echo "itsup is global: run 'itsup <cmd>' from any directory (via ~/.local/bin/itsup)."
echo "Shell completion: see the note above (auto-wired for agent installs; opt-in line to add for interactive installs)."
echo ""
echo "Next steps:"
echo ""
echo "  1. Initialize itsUP (sets up projects and secrets repos):"
echo "     itsup init"
echo ""
echo "  2. Generate SOPS encryption key (auto-updates .sops.yaml):"
echo "     itsup sops-key"
echo ""
echo "  3. Edit secrets:"
echo "     itsup edit-secret itsup"
echo ""
echo "On the container host only — make it a live deployment:"
echo ""
echo "  make install-runtime       # install boot/nightly/healthcheck integration + start the stack"
echo "  itsup apply                # deploy/redeploy the stack (host-only; never on a dev box)"
echo "  make uninstall-runtime     # decommission: stop everything, remove integration"
echo ""
