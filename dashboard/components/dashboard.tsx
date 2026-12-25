"use client";

import { Activity, Antenna, Bell, Camera, ChevronRight, CircleDot, Cpu, Gauge, Radio, Settings2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, snapshotOnly, type StatusView, useApi, useLivePreference } from "./api";
import { type Section, label, sections } from "./navigation";
import { ResultState } from "./primitives";
import { Detections, Devices, Notifications, Overview, Recordings, Settings } from "./views";

const icons = { overview: Gauge, detections: Activity, recordings: Camera, notifications: Bell, devices: Cpu, settings: Settings2 };
const descriptions: Record<Section, string> = {
  overview: "Observation activity and service health.",
  detections: "Search and review accepted sensor detections.",
  recordings: "Browse, verify, and preview saved recordings.",
  notifications: "Review delivery progress and retry diagnostics.",
  devices: "Inspect platform capabilities and adapter health.",
  settings: "Review configuration and set local display preferences.",
};

export function Dashboard({ section }: { section: Section }) {
  const initial = useApi<StatusView>("status");
  const [live, update] = useLivePreference();
  const [streamed, setStreamed] = useState<StatusView>();
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    if (snapshotOnly || !live || typeof EventSource === "undefined") return;
    const stream = new EventSource(api("stream"));
    stream.onopen = () => setConnected(true);
    stream.onerror = () => setConnected(false);
    stream.addEventListener("status", event => {
      try { setStreamed(JSON.parse(event.data) as StatusView); } catch { setConnected(false); }
    });
    return () => stream.close();
  }, [live]);
  const status = streamed ?? initial.value;

  return <div className="shell">
    <a className="skip-link" href="#main-content">Skip to content</a>
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="Observation overview"><span className="brand-mark"><Antenna size={23} /></span>
        <span><strong>Observation</strong><small>PASSIVE MONITOR</small></span></a>
      <nav aria-label="Dashboard navigation">
        {([["Monitor", sections.slice(0, 4)], ["System", sections.slice(4)]] as const).map(([group, entries]) =>
          <div className="nav-group" key={group}><span className="nav-label">{group}</span>
            {entries.map(item => {
              const Icon = icons[item];
              return <a key={item} className={item === section ? "active" : ""} href={item === "overview" ? "/" : `/${item}/`}
                aria-current={item === section ? "page" : undefined}><Icon size={18} strokeWidth={1.8} />{label(item)}</a>;
            })}</div>)}
      </nav>
      <div className="side-footer"><Radio size={16} /><span>Passive observation</span></div>
    </aside>
    <div className="workspace">
      {snapshotOnly && <p className="snapshot-notice" role="note"><strong>Simulation only.</strong> Every detection, recording, alert
        and device here is made-up sample data that never changes. This page is not connected to any sensor, camera or drone.{" "}
        <span lang="mn">Энэ бол зохиомол жишээ өгөгдөл. Бодит төхөөрөмжтэй холбогдоогүй.</span></p>}
      <header className="topbar"><div className="breadcrumbs"><span>Monitor</span><ChevronRight size={14} />
        <strong>{label(section)}</strong></div>
        <div className="top-actions">
          {status?.simulation && <span className="simulation"><CircleDot size={13} />SIMULATION</span>}
          {!snapshotOnly && <button className="button live-button" aria-label="Toggle live updates" aria-pressed={live} onClick={() => update(!live)}>
            <span className={"live-dot " + (live && connected ? "on" : "")} />{live ? (connected ? "Live updates" : "Connecting") : "Live paused"}
          </button>}
        </div>
      </header>
      <main id="main-content" className="main-content">
        <div className="page-title"><h1>{label(section)}</h1><p>{descriptions[section]}</p></div>
        {section === "overview" && (status ? <Overview status={status} /> :
          <ResultState error={initial.error} loading={!initial.error} reload={initial.reload} />)}
        {section === "detections" && <Detections />}
        {section === "recordings" && <Recordings status={status} />}
        {section === "notifications" && <Notifications status={status} />}
        {section === "devices" && <Devices />}
        {section === "settings" && <Settings live={live} update={update} />}
      </main>
    </div>
  </div>;
}
