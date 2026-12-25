// Read-only API over a fixed simulation snapshot. It mirrors the GET routes and limits of
// observation/dashboard/api.py. It has no storage, no secrets and no way to reach a device.
import snapshot from "./snapshot.json";

const HEADERS = {
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",
};
const json = (value, status = 200, headers = {}) => Response.json(value, { status, headers: { ...HEADERS, ...headers } });
const problem = (status, detail, headers) => json({ detail }, status, headers);

class Invalid extends Error {}

function integer(query, name, fallback, min, max) {
  const raw = query.get(name);
  if (raw === null) return fallback;
  const value = Number(raw);
  if (!/^\d{1,6}$/.test(raw) || value < min || value > max) throw new Invalid();
  return value;
}

function option(query, name, allowed) {
  const raw = query.get(name);
  if (raw !== null && !allowed.test(raw)) throw new Invalid();
  return raw;
}

const lists = {
  detections(query) {
    const sensor = option(query, "sensor", /^[A-Za-z0-9_-]{1,32}$/);
    const recorded = option(query, "recorded", /^(true|false)$/);
    return {
      fields: ["event_id", "sensor_id"],
      keep: row => (sensor === null || row.sensor_id === sensor)
        && (recorded === null || (row.recording_id !== null) === (recorded === "true")),
    };
  },
  recordings: () => ({ fields: ["recording_id", "event_id", "sensor_id"], keep: () => true }),
  notifications(query) {
    const state = option(query, "state", /^(pending|sending|delivered|dead)$/);
    return { fields: ["event_id", "provider", "notification_id"], keep: row => state === null || row.state === state };
  },
};

function list(name, query) {
  const limit = integer(query, "limit", 25, 1, 100);
  const offset = integer(query, "offset", 0, 0, 20000);
  const q = query.get("q") ?? "";
  if (q.length > 64) throw new Invalid();
  const term = q.trim().toLowerCase();
  const { fields, keep } = lists[name](query);
  const rows = snapshot[name].filter(row => keep(row) && fields.some(field => row[field].toLowerCase().includes(term)));
  return { items: rows.slice(offset, offset + limit), total: rows.length, limit, offset };
}

function answer(url) {
  const [name, id, action, ...rest] = url.pathname.slice("/api/v1/".length).split("/");
  if (rest.length) return problem(404, "Not Found");
  if (id === undefined) {
    if (["health", "status", "devices", "config"].includes(name)) return json(snapshot[name]);
    return Object.hasOwn(lists, name) ? json(list(name, url.searchParams)) : problem(404, "Not Found");
  }
  if (name === "detections" && action === undefined) {
    const row = snapshot.detections.find(item => item.event_id === id);
    return row ? json(row) : problem(404, "Detection unavailable");
  }
  if (name === "recordings") {
    const row = snapshot.recordings.find(item => item.recording_id === id);
    if (!row) return problem(404, "Recording unavailable");
    if (action === undefined) return json(row);
    if (action === "verify" || action === "preview") return json(snapshot[action][id]);
  }
  return problem(404, "Not Found");
}

export default {
  fetch(request) {
    const url = new URL(request.url);
    if (request.method !== "GET" && request.method !== "HEAD") {
      return problem(405, "Dashboard is read-only", { Allow: "GET, HEAD" });
    }
    if (url.search.length > 1024 || url.pathname.length > 512) return problem(413, "Request exceeds dashboard limits");
    if (!url.pathname.startsWith("/api/v1/")) return problem(404, "Not Found");
    try {
      return answer(url);
    } catch (error) {
      if (error instanceof Invalid) return problem(422, "Invalid dashboard query");
      throw error;
    }
  },
};
