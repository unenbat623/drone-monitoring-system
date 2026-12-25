"use client";

import { Activity, ArrowUpRight, Bell, Camera, CircleAlert, Database, Play, Radio, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { type ConfigView, type Detection, type Device, fetchJson, type Notice, type Page, type Recording, snapshotOnly, type StatusView, useApi } from "./api";
import { Badge, bytes, duration, FilterBar, human, Pagination, Panel, ResultState, shortId, timestamp } from "./primitives";
import { RecordingPreview } from "./recording-preview";

const LIMIT = 8;

function DetectionTable({ rows }: { rows: Detection[] }) {
  return <div className="table-scroll"><table><caption className="sr-only">Detections</caption>
    <thead><tr><th>Event ID</th><th>Sensor</th><th>Detected at · UTC</th><th>Confidence</th><th>Recording</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.event_id}>
      <td className="mono primary" title={row.event_id}>{shortId(row.event_id)}</td>
      <td>{row.sensor_id}</td><td>{timestamp(row.observed_at_utc_ms)}</td>
      <td>{row.confidence === null ? "—" : Math.round(row.confidence * 100) + "%"}</td>
      <td><Badge value={row.recording_status} /></td>
    </tr>)}</tbody></table></div>;
}

export function Detections() {
  const [q, setQ] = useState("");
  const [recorded, setRecorded] = useState("");
  const [page, setPage] = useState(0);
  const result = useApi<Page<Detection>>("detections?" + new URLSearchParams({
    q, offset: String(page), limit: String(LIMIT), ...(recorded ? { recorded } : {}),
  }));
  return <Panel title="Detection history" subtitle="Accepted sensor events. All timestamps are UTC.">
    <FilterBar q={q} setQ={value => { setQ(value); setPage(0); }} name="detections">
      <select aria-label="Filter by recording" value={recorded} onChange={e => { setRecorded(e.target.value); setPage(0); }}>
        <option value="">All recordings</option><option value="true">With recording</option><option value="false">Without recording</option>
      </select>
    </FilterBar>
    {result.value?.items.length ? <DetectionTable rows={result.value.items} /> :
      <ResultState error={result.error} loading={!result.value && !result.error} reload={result.reload} empty="No detections match these filters." />}
    {result.value && <Pagination offset={page} total={result.value.total} limit={LIMIT} onChange={setPage} />}
  </Panel>;
}

export function Recordings({ status }: { status?: StatusView }) {
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [active, setActive] = useState<Recording>();
  const [checks, setChecks] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const result = useApi<Page<Recording>>("recordings?" + new URLSearchParams({ q, offset: String(page), limit: String(LIMIT) }));
  async function verify(id: string) {
    setError("");
    setChecks(values => ({ ...values, [id]: "checking" }));
    try {
      const check = await fetchJson<{ integrity: string }>("recordings/" + id + "/verify");
      setChecks(values => ({ ...values, [id]: check.integrity }));
    } catch (error) {
      setError(error instanceof Error ? error.message : "Integrity verification failed.");
      setChecks(values => ({ ...values, [id]: "unchecked" }));
    }
  }
  return <Panel title="Recording archive" subtitle={status ? `${bytes(status.storage.used_bytes)} used of ${bytes(status.storage.quota_bytes)} quota` : undefined}>
    <FilterBar q={q} setQ={value => { setQ(value); setPage(0); }} name="recordings" />
    {error && <ResultState error={error} />}
    {result.value?.items.length ? <div className="table-scroll"><table><caption className="sr-only">Recordings</caption>
      <thead><tr><th>Recording ID</th><th>Event</th><th>Saved · UTC</th><th>Format / size</th><th>Integrity</th><th>Actions</th></tr></thead>
      <tbody>{result.value.items.map(record => <tr key={record.recording_id}>
        <td className="mono primary" title={record.recording_id}>{shortId(record.recording_id)}</td>
        <td>{shortId(record.event_id)}</td><td>{timestamp(record.saved_at_utc_ms)}</td>
        <td><div>{record.recording_format === "yuv4mpeg2" ? "Y4M" : record.recording_format}</div><small>{bytes(record.file_size)}</small></td>
        <td aria-live="polite"><Badge value={checks[record.recording_id] ?? record.integrity} /></td>
        <td><span className="inline-flex gap-2">
          <button className="button small" onClick={() => void verify(record.recording_id)}
            disabled={checks[record.recording_id] === "checking"}><ShieldCheck size={14} />Verify</button>
          {record.preview_available ? <button className="button small" onClick={() => setActive(record)}><Play size={14} />Preview</button>
            : <small>Playback unavailable</small>}</span></td>
      </tr>)}</tbody></table></div> :
      <ResultState error={result.error} loading={!result.value && !result.error} reload={result.reload} empty="No recordings match this search." />}
    {result.value && <Pagination offset={page} total={result.value.total} limit={LIMIT} onChange={setPage} />}
    {active && <RecordingPreview record={active} close={() => setActive(undefined)} />}
  </Panel>;
}

export function Notifications({ status }: { status?: StatusView }) {
  const [q, setQ] = useState("");
  const [state, setState] = useState("");
  const [page, setPage] = useState(0);
  const result = useApi<Page<Notice>>("notifications?" + new URLSearchParams({
    q, offset: String(page), limit: String(LIMIT), ...(state ? { state } : {}),
  }));
  const counts = status?.notification_counts;
  return <Panel title="Notification outbox" subtitle={counts ?
    `${counts.pending + counts.sending} pending · ${counts.delivered} delivered · ${counts.dead} failed` : undefined}>
    <FilterBar q={q} setQ={value => { setQ(value); setPage(0); }} name="notifications">
      <select aria-label="Notification state" value={state} onChange={e => { setState(e.target.value); setPage(0); }}>
        <option value="">All states</option><option value="pending">Pending</option><option value="sending">Sending</option>
        <option value="delivered">Delivered</option><option value="dead">Failed</option>
      </select>
    </FilterBar>
    {result.value?.items.length ? <div className="table-scroll"><table><caption className="sr-only">Notifications</caption>
      <thead><tr><th>Event ID</th><th>Provider</th><th>State</th><th>Retries</th><th>Last attempt · UTC</th><th>Diagnostic</th></tr></thead>
      <tbody>{result.value.items.map(row => <tr key={row.notification_id}>
        <td className="mono primary" title={row.event_id}>{shortId(row.event_id)}</td>
        <td>{row.provider}<small className="block">{human(row.provider_type)}</small></td>
        <td><Badge value={row.state} text={row.state === "dead" ? "Failed" : undefined} /></td>
        <td>{row.retry_count}</td><td>{timestamp(row.attempted_at_ms)}</td><td>{row.last_failure ? human(row.last_failure) : "—"}</td>
      </tr>)}</tbody></table></div> :
      <ResultState error={result.error} loading={!result.value && !result.error} reload={result.reload} empty="No notifications match these filters." />}
    {result.value && <Pagination offset={page} total={result.value.total} limit={LIMIT} onChange={setPage} />}
  </Panel>;
}

export function Devices() {
  const result = useApi<Device[]>("devices");
  return <Panel title="Adapter inventory" subtitle="Reported capabilities and observed availability.">
    {result.value?.length ? <div className="table-scroll"><table><caption className="sr-only">Devices</caption>
      <thead><tr><th>Adapter</th><th>Driver</th><th>Availability</th><th>Capabilities</th><th>Verification</th></tr></thead>
      <tbody>{result.value.map(row => <tr key={row.identifier}>
        <td className="primary">{row.identifier}</td><td className="mono">{row.driver ?? "—"}</td>
        <td><Badge value={row.connected === true || row.available === true && row.role !== "network" ? "online"
          : row.connected === false || row.available === false && row.status !== "disabled" ? "offline"
          : row.status === "disabled" ? "disabled" : "unknown"} /></td>
        <td>{row.event_types.join(", ") || (row.recording_supported ? "Recording" : human(row.status))}</td>
        <td><Badge value={row.hardware_verification} /></td>
      </tr>)}</tbody></table></div> : <ResultState error={result.error} loading={!result.value && !result.error} reload={result.reload} />}
  </Panel>;
}

export function Settings({ live, update }: { live: boolean; update: (value: boolean) => void }) {
  const result = useApi<ConfigView>("config");
  const config = result.value;
  return <div className="stack">
    {!snapshotOnly && <Panel title="Display preferences" subtitle="These controls apply to this browser.">
      <div className="setting-row"><div><strong>Live updates</strong><p>Receive new status snapshots on this dashboard.</p></div>
        <label className="switch"><input type="checkbox" checked={live} onChange={e => update(e.target.checked)}
          aria-label="Live updates" /><span /></label></div>
    </Panel>}
    <Panel title="Runtime configuration" subtitle="Read-only instance settings">
      {config ? <dl className="details">{[
        ["Platform", human(config.platform)], ["Data mode", config.simulation ? "Simulation" : "Observation"],
        ["Sensors", config.sensor_ids.join(", ")], ["Recording duration", config.recording_duration_ms + " ms"],
        ["Event queue capacity", config.event_queue_capacity], ["Storage quota", bytes(config.storage_quota_bytes)],
        ["Outbox capacity", config.outbox_capacity ?? "Disabled"], ["Notification providers", Object.keys(config.providers).join(", ") || "Disabled"],
      ].map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl> :
        <ResultState error={result.error} loading={!result.error} reload={result.reload} />}
    </Panel>
  </div>;
}

function ActivityChart({ rows }: { rows: Detection[] }) {
  const times = rows.flatMap(row => row.observed_at_utc_ms === null || !Number.isFinite(new Date(row.observed_at_utc_ms).valueOf()) ? [] : [row.observed_at_utc_ms]);
  if (!times.length) return <ResultState empty="No timestamped detections yet." />;
  const max = Math.max(...times);
  const min = max - Math.max(12 * 60_000, max - Math.min(...times) + 1);
  const step = (max - min + 1) / 12;
  const bars = Array<number>(12).fill(0);
  for (const value of times) bars[Math.min(11, Math.floor((value - min) / step))]++;
  const peak = Math.max(3, ...bars);
  const tick = (value: number) => new Date(value).toISOString().slice(11, 16);
  return <div className="chart" role="img" aria-label={`Detection counts across 12 intervals: ${bars.join(", ")}`}>
    <div className="chart-grid"><div className="chart-scale"><span>{peak}</span><span>0</span></div>
      <div className="chart-bars">{bars.map((value, index) => <div className="bar-track" key={index} title={value + " detections"}>
        <div className={"bar " + (value === 0 ? "zero" : "")} style={{ height: (value / peak * 100) + "%" }} />
      </div>)}</div></div>
    <div className="chart-labels"><span>{tick(min)}</span><span>{tick(min + step * 4)}</span>
      <span>{tick(min + step * 8)}</span><span>{tick(max)} UTC</span></div>
  </div>;
}

export function Overview({ status }: { status: StatusView }) {
  const history = useApi<Page<Detection>>("detections?limit=60");
  const used = status.storage.quota_bytes ? Math.min(100, status.storage.used_bytes / status.storage.quota_bytes * 100) : 0;
  const stats = [
    { label: "Detections", value: status.detection_count, detail: "Events in history", icon: Activity, tone: "violet" },
    { label: "Recordings", value: status.storage.records, detail: bytes(status.storage.used_bytes) + " stored", icon: Camera, tone: "blue" },
    { label: "Notifications", value: status.notification_counts.delivered, detail: `${status.notification_counts.pending + status.notification_counts.sending} queued`, icon: Bell, tone: "amber" },
    { label: "Sensors", value: status.sensors_online + " / " + status.sensors_total, detail: "Connected sensors", icon: Radio, tone: "green" },
  ];
  return <div className="stack">
    <div className="stats-grid">{stats.map(({ label, value, detail, icon: Icon, tone }) => <article className="metric" key={label}>
      <div className="metric-top"><span>{label}</span><span className={"metric-icon " + tone}><Icon size={17} strokeWidth={1.8} /></span></div>
      <strong>{value}</strong><p>{detail}</p>
    </article>)}</div>
    <div className="overview-grid">
      <Panel title="Detection activity" subtitle="Most recent timestamped events" className="activity">
        {history.value ? <ActivityChart rows={history.value.items} /> :
          <ResultState error={history.error} loading={!history.error} reload={history.reload} />}
      </Panel>
      <Panel title="System health" className="health-panel">
        <dl className="health-lines">
          <div><dt><Activity size={15} />Engine state</dt><dd><Badge value={status.engine_state ?? "unknown"} /></dd></div>
          <div><dt><Camera size={15} />Camera</dt><dd><Badge value={status.camera_available === null ? "unknown" : status.camera_available ? "online" : "offline"} /></dd></div>
          <div><dt><Radio size={15} />Uptime</dt><dd className="mono">{duration(status.uptime_ms)} <small>{status.uptime_source}</small></dd></div>
        </dl>
        <div className="capacity"><div><span><Database size={14} />Storage quota</span><span>{used.toFixed(1)}%</span></div>
          <progress value={used} max={100} aria-label="Storage quota used" /></div>
      </Panel>
      <Panel title="Recent detections" action={<a className="text-link" href="/detections/">View all <ArrowUpRight size={14} /></a>}>
        {history.value?.items.length ? <DetectionTable rows={history.value.items.slice(0, 5)} /> :
          <ResultState error={history.error} loading={!history.value && !history.error} reload={history.reload} empty="No detections yet." />}
      </Panel>
      <Panel title="Recent errors" subtitle="Latest engine and service diagnostics">
        {status.recent_errors.length ? <ul className="errors">{status.recent_errors.slice().reverse().slice(0, 4).map((error, index) =>
          <li key={error.error_code + index}><CircleAlert size={16} /><div><strong>{human(error.error_code)}</strong>
            <small>{human(error.component)} · {timestamp(error.timestamp)}</small></div></li>)}</ul> :
          <ResultState empty="No recent errors." />}
      </Panel>
    </div>
  </div>;
}
