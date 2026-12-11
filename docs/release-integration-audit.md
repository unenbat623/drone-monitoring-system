# Release integration audit

**Decision:** The `0.7.0-rc.1` host candidate passes integrated software and recovery verification. The four draft PRs are eligible for the manual sequence below after review and fresh checks against `main`. Current `main` and the standalone Phase 3 branch have historical CI failures. Physical integration is **UNVERIFIED**. This audit did not merge, retarget, rebase, delete, or publish anything.

| Anchor | Pinned identity |
| --- | --- |
| Audit date | 2026-12-12, Asia/Ulaanbaatar |
| Remote `main` | `83cb57246a9c4d59276e1d5c4207c5e7f7119849` |
| Integrated host candidate | `ee34562a9c265af8c3995be32a49b5b8af9c6831` |
| Integrated candidate tree | `2afcb12f3bea90c48ce75099b6d417a35a3437dc` |
| Scope | Phases 1–7 on the candidate tree, plus documentation on a separate audit branch |

## Ancestry and latest Actions results

`main` ends at Phase 2. Phase 3 is commit `9bebbeb` directly above it, without a standalone PR. Phase 4 contains Phase 3 in its ancestry, but PR #1 currently compares only Phases 4 and 3. Each later PR is based on the preceding PR head.

| Ref or PR | Current base → head | Latest checks on the listed head | Status |
| --- | --- | --- | --- |
| `main` | Phase 2 at `83cb572` | Setup failed because the Python cache lookup found neither of its default dependency filenames. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48860495919) | **FAIL** |
| Standalone Phase 3 | `83cb572` → `9bebbeb` | Same setup failure, before tests. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48862037628) | **FAIL** |
| [#1](https://github.com/unenbat623/drone-monitoring-system/pull/1) | Phase 3 `9bebbeb` → Phase 4 `c210c41` | Host checks passed on the [PR](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48863841683) and [push](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48863830275). Includes the cache-path fix. | **PASS** |
| [#2](https://github.com/unenbat623/drone-monitoring-system/pull/2) | Phase 4 `c210c41` → Phase 5 `337f7f4` | Host checks passed on the [PR](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48866617214) and [push](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48866584720). | **PASS** |
| [#3](https://github.com/unenbat623/drone-monitoring-system/pull/3) | Phase 5 `337f7f4` → Phase 6 `54da342` | Host and dashboard checks passed on the [PR](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48870771739) and [push](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48870736627). | **PASS** |
| [#4](https://github.com/unenbat623/drone-monitoring-system/pull/4) | Phase 6 `54da342` → Phase 7 `ee34562` | Host, dashboard, and deployment checks passed on the [PR](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48874566351) and [push](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48874558388). | **PASS** |

All four PRs were open, draft, and reported mergeable against their current bases. These check results do not cover a future retargeting to `main`. The old cache failure is corrected in `c210c41`, in the proposed first integration step. The earlier Phase 7 workflow syntax failure at `f09251e` is corrected by `ee34562`; the latest deployment workflow passed.

## Solo-developer release approval

On December 12, 2026, the repository owner confirmed solo ownership and authorized documented self-review plus automated verification in place of the internal second-reviewer gate. Record the audited head and base, review the complete retargeted diff against the expected tree, and retain the fresh PR and post-merge main CI results for each step. The owner's authorization supplies the internal approval. Any enforced GitHub reviewer requirement or required check still applies, and an unresolved or failed gate stops integration. Use merge commits and preserve feature branches. All existing security, regression, offline acceptance, backup and restore, and deployment gates remain in effect.

GitHub permitted merge commits and reported main as unprotected. GraphQL listed no branch protection rules or repository rulesets, including inherited rulesets. The detailed REST protection and ruleset endpoints returned a plan-level HTTP 403.

## Candidate integrity and verification

Git ancestry checks confirmed one continuous chain above `main`. Computed merge trees matched the intended heads at every edge, including a hypothetical PR #1 comparison against `main` and the full candidate comparison. `git diff --check` passed, the seven candidate commits had seven distinct stable patch IDs, and the integration adds the original commits once. The candidate had 125 tracked paths with no case-folding collision. All 19 expected release artifacts checked were present, including the manifest, locks, deployment examples, schemas, and acceptance code. Build products and local data are generated out of tree or ignored.

A detached checkout of the pinned candidate was installed using the hash-locked Python dependencies and npm lock with Python 3.11 and Node 24. It passed 116 Python tests, the existing 90% coverage gate at 95%, three frontend component tests, three Chromium tests, ESLint, TypeScript, the production export, strict C++11, PlatformIO native, and earlier event, simulation, media, and notification smoke checks. Combined branch-enabled coverage for the Python suite and acceptance subprocesses was 86% across the measured packages. Linux Actions also passed the Docker build and offline container test, Compose validation, and systemd example directive verification. These checks did not start systemd services on the intended deployment host.

The offline acceptance run was tagged `SIMULATION`. It verified two recordings and two recovered notifications, service restart, authentication, disk pressure, mock emergency-stop propagation, backup, and restore. An independent restore matched all 13 archived files by SHA-256 and byte count and recovered both delivered outbox rows with SQLite integrity `ok`. A repeat restore rejected the existing destination. An archive with deliberately modified test media was rejected before any restore destination was published.

The runtime, release manifest, changelog, frontend package and lock, OCI image label, and Compose tag agree on `0.7.0-rc.1`. No matching release tag or published release was found. The deployment sample binds to loopback, requires dashboard credentials, and selects synthetic recordings and mock notifications. Authenticated diagnostics, trusted certificates, read-only API boundaries, media-ID access, and SQLite and backup integrity had software test coverage. The locked Python advisory scan and production npm scan reported zero known findings at audit time. This is not an assessment of the deployed OS image, live providers, or the physical installation. See the [acceptance matrix](final-acceptance-matrix.md) for individual results and the [security guide](security.md) for deployment controls.

## Approved merge sequence

Use **Create a merge commit** for each step so the original phase heads remain ancestors of `main`. Preserve all feature branches. For each PR, first retarget it to `main`, review the resulting diff, mark it ready, and verify fresh checks and record the solo self-review. Merge only after those gates pass, then wait for the new `main` workflow before proceeding. If an unexpected base update changes the expected tree, stop and re-audit.

| Order | Manual action | What enters `main` | Expected `main^{tree}` |
| --- | --- | --- | --- |
| 1 | Retarget and merge [#1](https://github.com/unenbat623/drone-monitoring-system/pull/1) from `feat/phase-4-camera-storage` | Phase 3 `9bebbeb`, Phase 4 `96e98af`, and the CI cache fix `c210c41` | `dcf68c32ad036dbed972249c5db559b3d5c895de` |
| 2 | Retarget and merge [#2](https://github.com/unenbat623/drone-monitoring-system/pull/2) from `feat/phase-5-notifications` | Phase 5 `337f7f4` | `2408edbc1c7a9d3bfb71ed23a77bf252470b5a85` |
| 3 | Retarget and merge [#3](https://github.com/unenbat623/drone-monitoring-system/pull/3) from `feat/phase-6-dashboard` | Phase 6 `54da342` | `e5c557b107113ed4acfdc0d2ce4026c362698fc7` |
| 4 | Retarget and merge [#4](https://github.com/unenbat623/drone-monitoring-system/pull/4) from `feat/phase-7-production` | Phase 7 `f09251e` and the workflow quoting fix `ee34562` | `2afcb12f3bea90c48ce75099b6d417a35a3437dc` |

After step 4, fetch and compare both the ancestry and content. These verification commands do not merge anything.

```sh
git fetch --no-tags origin
git merge-base --is-ancestor ee34562a9c265af8c3995be32a49b5b8af9c6831 origin/main
git diff --exit-code ee34562a9c265af8c3995be32a49b5b8af9c6831 origin/main
git rev-parse 'origin/main^{tree}'
```

The merge commit SHA will depend on the maintainer actions. The expected application tree is the exact audited host pre-release, with Phases 1–7 and physical integration still `UNVERIFIED`. The three audit documents are separate from that expected application tree and can be reviewed independently.

## Remaining gates

- Retarget and review each pull request in order. Reconfirm checks for the retargeted base and for each resulting `main` head.
- Run the deployment and restore rehearsal on the intended host with its actual service user, filesystem, storage, TLS material, and backup destination. Linux CI unit validation is not live systemd activation.
- Keep physical and live-provider acceptance deferred until the [onboarding plan](hardware-onboarding-plan.md) has approved evidence for the actual configuration. A green software integration does not authorize publication or a field deployment.


## Approved integration results

The four implementation PRs landed as merge commits in the authorized order. For each retargeted PR, the fresh Actions checkout was verified against the audited head, the current main parent, and the expected tree. The solo-developer policy supplied the internal approval. GitHub reported no enforced reviewer requirement.

| PR | Main merge commit | Fresh PR CI | Main CI |
| --- | --- | --- | --- |
| [#1](https://github.com/unenbat623/drone-monitoring-system/pull/1) | `ed98ccd347ee916bf8ad4a1111129f58c4c0cbd6` | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48877487667) | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48878235896) |
| [#2](https://github.com/unenbat623/drone-monitoring-system/pull/2) | `915ab3f3ea634d71de60fa0de77c48b5ae8b99f4` | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48878811468) | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48878981302) |
| [#3](https://github.com/unenbat623/drone-monitoring-system/pull/3) | `56cfaea77a873f21b46c9d1fed73028b0f3211d8` | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48880383740) | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48880639019) |
| [#4](https://github.com/unenbat623/drone-monitoring-system/pull/4) | `efb65f2e7fd0f278d13407645c08af027c5b1e31` | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48881228843) | [PASS](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48881493437) |

The implementation tree on main is `2afcb12f3bea90c48ce75099b6d417a35a3437dc` at `efb65f2e7fd0f278d13407645c08af027c5b1e31`. This documentation is reviewed separately from the implementation.

Final acceptance passed on the exact implementation commit. The fresh install used the hash-locked Python runtime dependencies and the npm lock. All 116 Python tests passed, with 95% on the gated core modules and 80% across the measured Python packages. Frontend lint, TypeScript, three component tests, three Playwright browser tests using installed Chrome 158 locally and Playwright Chromium in CI, the production dashboard build, PlatformIO native, and strict C++11 passed. The offline acceptance run verified two recordings, two recovered notifications, two service restarts, authentication, disk pressure, and emergency-stop handling in simulation. Independent restore matched all 13 archived files and retained both delivered notifications. SQLite integrity checks passed and a tampered archive was rejected before a restore destination was created.

The version remains `0.7.0-rc.1`. The intended production host, physical hardware, and live notification providers remain **UNVERIFIED**. No production release was published.
