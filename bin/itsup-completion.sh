#!/usr/bin/env sh
# itsUP shell completion loader (bash 4.4+ and zsh).
#
# Sourced from your shell rc by `make install`; safe to source by hand too:
#   source /path/to/itsUP/bin/itsup-completion.sh
#
# Loads pre-generated Click completion scripts from this checkout's
# .venv/share/itsup/completions/ without invoking `itsup` or Python at shell
# startup. Refresh generated scripts with `make install` or `make completions`.
# Missing scripts leave startup quiet and usable without fallback generation.

if command -v itsup >/dev/null 2>&1; then
    _itsup_script=""
    _itsup_root=""
    _itsup_completion_file=""

    if [ -n "${ZSH_VERSION:-}" ]; then
        # shellcheck disable=SC2296 # Zsh-only prompt expansion (%x) behind ZSH_VERSION guard.
        _itsup_script="${(%):-%x}"
        if [ -n "${_itsup_script}" ]; then
            _itsup_root="$(CDPATH="" cd -P -- "$(dirname -- "${_itsup_script}")/.." >/dev/null 2>&1 && pwd -P)"
            _itsup_completion_file="${_itsup_root}/.venv/share/itsup/completions/itsup.zsh"
            if [ -n "${_itsup_root}" ] && [ -r "${_itsup_completion_file}" ]; then
                # The generated script registers via compdef, which only exists after
                # compinit. Load it if the caller's rc hasn't, so this is self-sufficient
                # regardless of framework (oh-my-zsh etc. usually run compinit already).
                whence compdef >/dev/null 2>&1 || { autoload -Uz compinit && compinit; }
                # shellcheck disable=SC1090 # Path is resolved dynamically from this checkout root.
                . "${_itsup_completion_file}"
            fi
        fi
    elif [ -n "${BASH_VERSION:-}" ]; then
        # Click's generated Bash script uses `complete -o nosort`, requiring Bash 4.4+.
        # shellcheck disable=SC3028,SC3054 # Bash-only array behind BASH_VERSION guard.
        if [ "${BASH_VERSINFO[0]:-0}" -gt 4 ] || { [ "${BASH_VERSINFO[0]:-0}" -eq 4 ] && [ "${BASH_VERSINFO[1]:-0}" -ge 4 ]; }; then
            # shellcheck disable=SC3028,SC3054 # Bash-only array behind BASH_VERSION guard.
            _itsup_script="${BASH_SOURCE[0]:-}"
            if [ -n "${_itsup_script}" ]; then
                _itsup_root="$(CDPATH="" cd -P -- "$(dirname -- "${_itsup_script}")/.." >/dev/null 2>&1 && pwd -P)"
                _itsup_completion_file="${_itsup_root}/.venv/share/itsup/completions/itsup.bash"
                if [ -n "${_itsup_root}" ] && [ -r "${_itsup_completion_file}" ]; then
                    # shellcheck disable=SC1090 # Path is resolved dynamically from this checkout root.
                    . "${_itsup_completion_file}"
                fi
            fi
        fi
    fi

    unset _itsup_script _itsup_root _itsup_completion_file
fi
