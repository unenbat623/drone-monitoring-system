"use client";

import { useEffect, useState, useSyncExternalStore } from "react";

/** Set for the hosted copy, which serves a fixed simulation snapshot and has no live source. */
export const snapshotOnly = process.env.NEXT_PUBLIC_SIMULATION_SNAPSHOT === "1";
const base = process.env.NEXT_PUBLIC_API_BASE ?? "";
export const api = (path: string) => base + "/api/v1/" + path;

export async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(api(path), { signal, credentials: "same-origin" });
  if (!response.ok) {
    let message = "The monitoring service is unavailable.";
    if (response.status === 401) message = "Dashboard authentication is required.";
    if (response.status === 404 || response.status === 409 || response.status === 415) {
      const body = await response.json().catch(() => null);
      if (typeof body?.detail === "string") message = body.detail;
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

type FetchState<T> = { key: string; value?: T; error?: string };

export function useApi<T>(path: string) {
  const [attempt, retry] = useState(0);
  const key = path + "|" + attempt;
  const [state, setState] = useState<FetchState<T>>();
  useEffect(() => {
    const controller = new AbortController();
    fetchJson<T>(path, controller.signal).then(
      value => { if (!controller.signal.aborted) setState({ key, value }); },
      error => { if (!controller.signal.aborted) setState({ key, error: String(error.message) }); },
    );
    return () => controller.abort();
  }, [path, key]);
  return { ...(state?.key === key ? state : {}), reload: () => retry(value => value + 1) };
}

function subscribe(listener: () => void) {
  window.addEventListener("storage", listener);
  window.addEventListener("observation-live", listener);
  return () => {
    window.removeEventListener("storage", listener);
    window.removeEventListener("observation-live", listener);
  };
}

export function useLivePreference() {
  const enabled = useSyncExternalStore(subscribe, () => {
    try { return localStorage.getItem("observation-live") !== "off"; } catch { return true; }
  }, () => true);
  return [enabled, (value: boolean) => {
    try { localStorage.setItem("observation-live", value ? "on" : "off"); } catch { return; }
    window.dispatchEvent(new Event("observation-live"));
  }] as const;
}

export interface Page<T> { items: T[]; limit: number; offset: number; total: number }
export interface Detection {
  event_id: string; sensor_id: string; observed_at_utc_ms: number | null;
  confidence: number | null; recording_id: string | null; recording_status: string;
}
export interface Recording {
  recording_id: string; event_id: string; sensor_id: string; camera_id: string;
  started_at_utc_ms: number | null; ended_at_utc_ms: number | null; saved_at_utc_ms: number | null;
  recording_format: string; file_size: number; integrity: string; preview_available: boolean;
}
export interface Notice {
  notification_id: string; event_id: string; provider: string; provider_type: string;
  state: string; attempts: number; retry_count: number; attempted_at_ms: number | null;
  delivered_at_ms: number | null; last_failure: string | null; next_at_ms: number | null;
}
export interface StatusView {
  simulation: boolean; engine_state: string | null; uptime_ms: number; uptime_source: string;
  camera_available: boolean | null; sensors_online: number; sensors_total: number;
  detection_count: number; notification_counts: Record<string, number>;
  storage: { used_bytes: number; quota_bytes: number; free_bytes: number | null; records: number; corrupt_records: number };
  recent_errors: { timestamp: number | null; severity: string; component: string; error_code: string }[];
  reconciliation: { passes: number; examined: number; reconciled: number; deferred: number; last_run_utc_ms: number };
}
export interface Device {
  identifier: string; role: string; driver: string | null; status: string; available: boolean | null;
  hardware_verification: string; event_types: string[]; recording_supported: boolean | null; connected: boolean | null;
}
export interface ConfigView {
  platform: string; simulation: boolean; read_only: boolean; recording_duration_ms: number; event_queue_capacity: number;
  storage_quota_bytes: number; sensor_ids: string[]; outbox_capacity: number | null; providers: Record<string, string>;
}
