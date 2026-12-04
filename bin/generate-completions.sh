#!/usr/bin/env bash
set -euo pipefail

# Generate Click shell completion scripts for zsh and bash into the checkout's
# .venv/share/itsup/completions/ directory. Uses same-directory temporary files
# so failed generation never replaces previously usable scripts.

REPO_ROOT="$(CDPATH="" cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
ITSUP_BIN="${REPO_ROOT}/.venv/bin/itsup"
COMPLETIONS_DIR="${REPO_ROOT}/.venv/share/itsup/completions"

if [ ! -x "${ITSUP_BIN}" ]; then
    echo "Error: ${ITSUP_BIN} not found or not executable; run 'uv sync' or 'make install' first." >&2
    exit 1
fi

mkdir -p -- "${COMPLETIONS_DIR}"

tmp_zsh=""
tmp_bash=""
cleanup() {
    if [ -n "${tmp_zsh}" ]; then
        rm -f -- "${tmp_zsh}"
    fi
    if [ -n "${tmp_bash}" ]; then
        rm -f -- "${tmp_bash}"
    fi
}
trap cleanup EXIT

tmp_zsh="$(mktemp "${COMPLETIONS_DIR}/.itsup.zsh.XXXXXX")"
tmp_bash="$(mktemp "${COMPLETIONS_DIR}/.itsup.bash.XXXXXX")"

if ! ITSUP_ROOT="${REPO_ROOT}" _ITSUP_COMPLETE=zsh_source "${ITSUP_BIN}" >"${tmp_zsh}"; then
    echo "Error: failed to generate zsh completion script from ${ITSUP_BIN}." >&2
    exit 1
fi
if [ ! -s "${tmp_zsh}" ]; then
    echo "Error: generated zsh completion script was empty." >&2
    exit 1
fi

if ! ITSUP_ROOT="${REPO_ROOT}" _ITSUP_COMPLETE=bash_source "${ITSUP_BIN}" >"${tmp_bash}"; then
    echo "Error: failed to generate bash completion script from ${ITSUP_BIN}." >&2
    exit 1
fi
if [ ! -s "${tmp_bash}" ]; then
    echo "Error: generated bash completion script was empty." >&2
    exit 1
fi

chmod 644 "${tmp_zsh}" "${tmp_bash}"
mv -f -- "${tmp_zsh}" "${COMPLETIONS_DIR}/itsup.zsh"
mv -f -- "${tmp_bash}" "${COMPLETIONS_DIR}/itsup.bash"
