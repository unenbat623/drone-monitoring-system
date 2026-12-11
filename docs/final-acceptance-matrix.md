# Final acceptance matrix

Candidate commit `ee34562a9c265af8c3995be32a49b5b8af9c6831`, tree `2afcb12f3bea90c48ce75099b6d417a35a3437dc`. Audit date 2026-12-12, Asia/Ulaanbaatar.

**PASS** records a check completed with evidence. **FAIL** records an observed failure in its stated scope. **UNVERIFIED** records a check outside the evidence collected or awaiting a maintainer or operator. Software acceptance passed for the pinned host pre-release. Physical integration remains **UNVERIFIED**.

| Check | Result | Evidence or remaining action |
| --- | --- | --- |
| Remote baseline and PR dependencies | **PASS** | `main` is Phase 2 at `83cb572`. Phase 3 `9bebbeb` is ancestral to #1. The newest head of each draft is the next draft's current base. |
| Merge conflicts and duplicate changes | **PASS** | Merge-tree comparisons matched the expected trees, including #1 against `main`. Seven distinct patch IDs above `main`. Whitespace checks passed. |
| Required files and branch contents | **PASS** | 19 essential release artifacts checked in 125 tracked paths. No case-folding collisions. Source includes the build inputs, schemas, deployment examples, and recovery tests. |
| Existing `main` workflow at `83cb572` | **FAIL** | Python cache setup failed before tests. The first proposed merge includes the fix. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48860495919) |
| Standalone Phase 3 workflow at `9bebbeb` | **FAIL** | Same pre-test cache failure. Include Phase 3 with #1 rather than landing the standalone tree. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48862037628) |
| Latest Actions, PR #1 | **PASS** | Host checks passed at `c210c41` against the Phase 3 base. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48863841683) |
| Latest Actions, PR #2 | **PASS** | Host checks passed at `337f7f4`. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48866617214) |
| Latest Actions, PR #3 | **PASS** | Host and dashboard checks passed at `54da342`. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48870771739) |
| Latest Actions, PR #4 | **PASS** | Host, dashboard, and deployment passed at `ee34562`. [Run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48874566351) |
| Manual retargeting, review, and checks on resulting `main` | **UNVERIFIED** | PRs remain draft. Require new checks after retargeting, and verify the tree and new `main` checks after each merge. |
| Server-enforced merge policy | **UNVERIFIED** | GitHub reported `main` as unprotected and returned HTTP 403 for branch-rule enumeration. Use the maintainer gates in the audit. |
| Fresh host install and production export | **PASS** | Python 3.11 hash-locked install, dependency compatibility check, Node 24 `npm ci`, Next.js production build, and six exported dashboard routes. |
| Python tests and coverage | **PASS** | 116 tests passed. Combined branch-enabled coverage measured 86% overall. The configured core coverage gate passed at 95%. |
| Frontend lint, types, and component tests | **PASS** | ESLint and TypeScript passed. Three component tests passed. |
| Browser end-to-end | **PASS** | Three Chromium scenarios passed, covering navigation, pagination, preview, and mobile controls. |
| Previous-phase smoke checks | **PASS** | Synthetic event, legacy and native simulation, persistent media, and offline notification demos passed. |
| Strict C++11 and PlatformIO native | **PASS** | `-Wall -Wextra -Werror -pedantic` compilation, direct executable, PlatformIO build, and PlatformIO executable passed. |
| Linux build and deployment artifacts | **PASS** | Candidate Actions validated Compose, checked the example systemd directives, built the image, and passed offline container acceptance. [Deployment run](https://github.com/unenbat623/drone-monitoring-system/actions/runs/48874566351/job/150299754575) |
| Offline end-to-end acceptance | **PASS** | **SIMULATION** report passed with two verified recordings, two recovered notifications, two restarts, authentication, disk pressure, and mock emergency stop. |
| Backup integrity and independent restore | **PASS** | All 13 archived files matched restored SHA-256 and byte counts. SQLite integrity returned `ok`, preserving two delivered rows. Existing destination and a modified-media archive were rejected without publishing a failed restore. |
| Release version and publication state | **PASS** | Runtime, manifest, npm, OCI, Compose, and changelog agree on `0.7.0-rc.1`. No release tag or published release was found. |
| Host security defaults | **PASS** | Loopback and mock-only defaults, required production dashboard credentials, explicit network TLS settings, protected diagnostics, and bounded read-only media access. No tracked secret-file paths or generated recordings were found in the path inventory. |
| Locked production dependency advisory scans | **PASS** | Zero findings reported by the npm production scan and Python locked-dependency scan at audit time. This does not verify host OS or image-layer advisories. |
| Actual target-host deployment | **UNVERIFIED** | Start the services on the intended host. Verify service-user access, private state, filesystem locking, TLS provisioning, backups, and restore isolation there. |
| Controller, firmware, pins, sensors, and camera hardware | **UNVERIFIED** | Arduino, ESP32, and Raspberry Pi physical device support needs exact models, toolchains, measured pins and electrical values, and approved bench evidence. |
| Physical storage, motor interlocks, and emergency stop | **UNVERIFIED** | Host checks and the mock stop path do not establish SD durability, physical travel, or safe stop and reset behavior. |
| Live networking and provider delivery | **UNVERIFIED** | CI and the audit used mock or fixture endpoints. Verify the real interface, authorized destinations, credentials, and receiver acknowledgement separately. |

[Integration audit](release-integration-audit.md) · [Hardware onboarding plan](hardware-onboarding-plan.md) · [Release manifest](../release.json)
