# Dashboard security and deployment

## Local and network binding

The local command binds to `127.0.0.1`. The Next.js export and API use read-only access. Live updates are a browser preference. Internal reconciliation is the only automatic dashboard-triggered persistence operation.

For a direct network bind, configure `OBS_DASHBOARD_USER` and an independent `OBS_DASHBOARD_PASSWORD` of at least 12 characters in a restricted service environment. Supply both TLS files and an explicit allowed HTTP host. Use a hostname covered by the certificate.

```sh
python -m observation.dashboard serve --config config/observing.local.json --ui dashboard/out \
  --host 0.0.0.0 --allowed-host monitor.example.internal \
  --tls-cert /path/to/certificate.pem --tls-key /path/to/private-key.pem
```

Serve it only on the intended private network. For a TLS reverse proxy, keep FastAPI on loopback, set `--require-auth`, allow the precise forwarded HTTP Host, and enforce TLS at the proxy. The backend does not trust forwarded origin or scheme headers. Keep credentials out of shell history and the Next.js build environment.

## Request and media boundaries

- A single HTTP Basic check protects exported pages, assets, API endpoints, and SSE. The credential comparison is constant-time. Only an explicit loopback development origin can be configured for CORS.
- Requests with bodies are rejected. Query size, parameter lengths, page sizes, preview size, stream lifetime, and concurrent connections are bounded.
- Only an opaque recording ID can select media. The server resolves it through the committed catalog and verifies the matching manifest and media under the store lock. User input cannot specify a directory, filename, codec, or remote destination.
- Responses include CSP, frame denial, MIME sniffing prevention, a no-referrer policy, and no-store caching. HTTPS responses include HSTS. Exported HTML uses content hashes for inline scripts.
- API projections omit provider credential references, URLs, topics, filesystem paths, and lease tokens. API validation errors omit rejected raw values.
- SQLite outbox permissions and recording namespace protection still apply. Give the dashboard only its designated recording and database directories. Back up both stores together to preserve notification receipts.

The dashboard provides one operator credential pair. Account management, SSO, and per-user roles are outside this deployment. Configure client allowlists and rate limiting at the reverse proxy or host firewall. Keep Next.js development mode on loopback.

## Production pre-release checklist

- Keep the standard bind on loopback. If network access is needed, configure an explicitly allowed host, provision TLS material, and restrict client access at the network boundary. The packaged service enforces TLS 1.2 or newer.
- Provision a unique dashboard credential pair through a private environment or credential files. The production entry point requires authentication even on loopback. Basic authentication is stateless. Rotate shared credentials and restart the dashboard to end existing sessions.
- Check that diagnostics, media, and exported assets reject unauthenticated requests. The packaged rate limiter applies an independent cap to failed authentication and bounds the client registry. It uses direct socket addresses. A reverse proxy requires its own client-IP rate limits.
- Run the container as its non-root UID with dropped capabilities and a read-only root. Restrict service and backup directories to the service or operator. Separate each environment's provider credentials.
- Review dependency audit findings before upgrading. Run `pip-audit --disable-pip --require-hashes -r deploy/requirements.lock` and `npm --prefix dashboard audit`. Audit results are point-in-time and depend on the advisory sources.
- Protect backups separately from the live host. Checksums detect corruption. Verify the backup's origin through your trusted backup channel or signing policy. Restore in isolation before switching the active deployment.
- Preserve degraded diagnostics and journals during investigation. Do not clear an outbox or remove a corrupt recording to make a health check pass. Administration and backup commands use operating-system access, not dashboard privileges.
