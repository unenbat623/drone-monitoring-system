# Operator handbook

## Installation and verification

Use a clean release checkout, Python 3.11, and Node 24. The host pre-release version is recorded in [release.json](../release.json). The installer creates a new virtual environment, checks Python package compatibility, and builds the static dashboard. It does not overwrite an existing virtual environment.

```sh
deploy/install.sh
deploy/start.sh version
```

For a local installation, copy `config/production.example.json` to an excluded `config/production.local.json`. Relative paths resolve from the deployment file. Use an empty data directory owned by the service with mode `0700`. Configure `OBS_DASHBOARD_USER` and `OBS_DASHBOARD_PASSWORD` from private environment variables, or use their corresponding `_FILE` variables with owner-only files. A release profile contains references to provider environment variables. The worker also accepts the corresponding `_FILE` variables. Keep capture, dashboard, and delivery pointed at the same data directory.

```sh
deploy/start.sh validate --config config/production.local.json
deploy/start.sh serve --config config/production.local.json
```

Visit `http://127.0.0.1:8765/`. Start notifications in a separate terminal when the provider settings are ready.

```sh
deploy/start.sh notify --config config/production.local.json
deploy/start.sh health --config config/production.local.json
```

The example is mock-only and snapshot-only by default. Set `observe` to true to supervise the configured supported host engine. Supply real provider endpoints and secrets only after authorization. `health` checks that the authenticated service responds, including in degraded mode. Add `--ready` when a probe should fail on degradation.

## Linux service and Docker options

The [systemd examples](../deploy/systemd) run a dedicated unprivileged `observation` account, use an owner-only state directory, and limit restart attempts. Install a release tree at `/opt/observation/current`, provide versioned settings under `/etc/observation`, and set the deployment file's `data_dir` to `/var/lib/observation`. Provision the two dashboard credential files at the paths in the dashboard unit. Provision provider environment references through the optional restricted `notification-environment` file or your service secret manager. The unit examples isolate devices and target the mock host profile. Run hardware acceptance separately before adapting these permissions. [systemd service directives](https://freedesktop.org/software/systemd/man/latest/systemd.service.html)

```sh
sudo install -m 644 deploy/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start observation-dashboard
sudo systemctl start observation-notifications
sudo systemctl status observation-dashboard observation-notifications
```

For Docker, copy [the container settings example](../deploy/container-deployment.example.json) to `config/deploy.local/deployment.json`. Provide the `dashboard-user`, `dashboard-password`, and TLS files in that directory. A certificate covering localhost is expected by the example. Put the CA certificate in `tls-ca.pem`. The container's UID 10001 must be able to read the files, and the credential files and TLS key must have owner-only permissions. The Compose example mounts this directory read-only and publishes only to the host loopback interface. It uses an owner-writable named volume for data and a read-only container root.

```sh
docker compose -f deploy/compose.yml config --quiet
docker compose -f deploy/compose.yml up --build dashboard
docker compose -f deploy/compose.yml --profile notifications up notifications
```

Use a trusted local Docker host. Export copies onto separately protected backup media. Treat the configuration mount as sensitive even when provider secrets are supplied through a separate manager.

## Shutdown and recovery

Send SIGTERM or use the process manager's stop command. The dashboard bounds connection and engine shutdown. The notification worker stops claiming rows and gives the active attempt its configured shutdown budget. A lease can replay after forced exit, so a provider may receive a duplicate. For systemd, keep `TimeoutStopSec` above the deployment shutdown budget. Configuration errors exit with status 78, and restart rate limiting and the journal preserve evidence.

After an unexpected restart, inspect authenticated health and diagnostics first. The dashboard can stay up in degraded mode when an adapter, recording catalog, or outbox is unavailable. The delivery worker checks SQLite integrity before starting. The reconciler restores missing outbox rows from committed verified manifests. Existing delivered rows and receipts prevent a replay caused only by retention. Production storage preserves incomplete or unverified files. Copy suspicious files out for investigation under operator control.

- Low free space. Take an external backup, identify incomplete or corrupt entries, and free space through the reviewed retention or operator process.
- SQLite recovery error. Stop the delivery worker, preserve the database and journal, and restore to a new data directory.
- Notifications pending. Check the link state, provider settings, expired lease, pending count, and recent diagnostics. Restore any configured provider IDs still referenced by committed intents.
- Camera or sensor unavailable. Check the reported HAL state without enabling motion. Reconnect only according to the approved bench plan.

## Backup, restore, and rollback

Place backups outside the managed data directory and keep access restricted. The backup holds the recording lock while it verifies and copies committed recordings and receipts and takes an online SQLite snapshot. Filesystem and SQLite state agree at the commit boundary. Use a maintenance window if the recording collection is large. Uncommitted files are left in place and excluded. An unverified committed recording fails the backup and stays untouched. [SQLite online backup API](https://docs.python.org/3.11/library/sqlite3.html#sqlite3.Connection.backup)

```sh
deploy/start.sh backup --config config/production.local.json --destination /backup/observation-001
deploy/start.sh verify-backup --snapshot /backup/observation-001/snapshot
deploy/start.sh restore --snapshot /backup/observation-001/snapshot --destination /recovery/observation-001
```

The archive includes validated application configuration, a loopback restore template, release information, committed video and metadata, notification receipts, and existing SQLite outbox and detection history. Environment credentials, TLS keys, and original TLS and UI paths are excluded. Checksum verification detects corruption and is separate from provenance authentication. Use trusted, access-controlled backup media.

Restore stages and revalidates the archive before publishing `state`. The destination must be new. Review the generated deployment settings and reapply credentials and a UI export path. Verify the restored instance on loopback without starting live delivery. The original data stays available for rollback. Stop both services before switching to restored state, then start and verify them. To roll back, stop both services and point them back to the preserved configuration and original state.

For upgrades, back up first and stage the newer release in a separate directory. Rehearse its database checks, reconciler, and authenticated access against a restored copy. Switch the service only after verification. If a newer release migrates data, roll back the executable together with the corresponding pre-upgrade snapshot.

## Diagnostics and retention

Authenticated `/api/v1/diagnostics` reports CPU, RAM, process RSS, disk capacity, recent storage failures, camera and sensor health, watchdog availability, queue occupancy, notification failures, uptime, reconciliation progress, and backup age. It returns recent samples and preserves a bounded local history across restarts. The SQLite outbox and recordings retain their configured quotas and retention rules. Outstanding notification receipts protect committed recordings until reconciliation finishes. Production retention checks media integrity before removal.

## Hardware onboarding and emergency stop

Use the [hardware validation plan](hardware.md#physical-bench-acceptance) and `deploy/start.sh hardware --manifest config/hardware.example.json`. The validation command reads evidence only. Before any powered test, get operator approval, verify wiring and power against manufacturer documentation, isolate moving parts, and confirm a physical disconnect is available. The dashboard has no hardware control action. Use the approved physical emergency stop during bench work, verify outputs are safe, then require an explicit operator reset before resuming. The tested mock reset path is not a physical safety certification.
