---
description: Diff-triggered live verification checks for itsUP born solely from confirmed real occurrences with auditable evidence, governed by sdlc/policy/live-verification.
delivered_by:
  - add-install-release-fetch-reliability-trigger
---

# Reliability Checklist — Policy

## Rules

Project fill for the `project/<project>/policy/reliability-checklist` extension
point declared by `sdlc/procedure/lifecycle/work/verify`. Semantic diff-trigger
evaluation and Promote -> Automate -> Prune maintenance follow
`sdlc/policy/live-verification`.

| Semantic Diff Trigger | Mandatory Live Check | Originating Real Occurrence |
| --- | --- | --- |
| Diff changes `bin/install.sh` (or another host-install shell script) in code that resolves external GitHub release versions/tags or constructs binary or archive download URLs | Export the exact candidate commit via `git archive <HEAD>` into an isolated disposable Linux container (`project/itsup/spec/verification-substrate`) and execute live verification covering both: (1) live external release version resolution and binary/archive download; and (2) adversarial failure perturbations for an HTTP error response, an unexpected redirect, an empty, malformed, or non-semver tag, and a download or install failure. Confirm every failure perturbation exits non-zero fail-closed with diagnostics, produces zero malformed URL interpolation, and leaves zero leaked temporary files. | [CI run 47382710729](https://github.com/Morriz/itsUP/actions/runs/47382710729) (2026-12-04: Linux `make install` constructed `https://github.com/getsops/sops/releases/download/v/sops-v.linux.amd64` -> HTTP 404), [CI run 47157037700](https://github.com/Morriz/itsUP/actions/runs/47157037700) (2026-12-03: same empty-version HTTP 404 failure), and [CI run 46994341189](https://github.com/Morriz/itsUP/actions/runs/46994341189) (2026-12-02: minified JSON caused `cut` to interpolate `https://api.github.com/...` into the SOPS release URL -> HTTP 404) |

## Rationale

Each entry captures a failure mode that escaped static review in real use and
pins it to an auditable source occurrence (`sdlc/concept/defect-evidence`),
focusing live verification on proven regression surfaces where the repository
maintains no automated test corpus.

## Scope

All Tier 1 and Tier 2 candidate verifications in the `itsup` repository.

## Enforcement

`verifier` evaluates this checklist against the candidate diff during
`sdlc/procedure/lifecycle/work/verify`. `todo-orchestrator` and `build-reviewer`
verify that every entry cites an inspectable real occurrence and complies with
`sdlc/policy/live-verification`.

## Exceptions

- Tier 0 changes skip live execution (`sdlc/policy/live-verification`).

## See Also

- [project/itsup/spec/verification-substrate](../spec/verification-substrate.md)
- [project/itsup/policy/repository-conventions](repository-conventions.md)
- [project/itsup/adr/0004-remove-the-test-corpus](../adr/0004-remove-the-test-corpus.md)
- sdlc/policy/live-verification
- sdlc/procedure/lifecycle/work/verify
