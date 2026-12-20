/**
 * Payloads the web reads through local interfaces in its views rather than api/types.ts
 * (Jobs, Gateway, Settings, the weather): the same shapes, the hub's answers.
 */

export interface CronJob {
  id: number;
  cluster_id: number;
  namespace: string;
  name: string;
  schedule: string | null;
  suspended: boolean;
  last_run_ts: number | null;
  last_result: string | null;
  last_duration_s: number | null;
}

export interface JobRun {
  job_name: string;
  finished_ts: number | null;
  succeeded: boolean | null;
  duration_s: number | null;
  failure_reason: string | null;
}

export interface RouteCheck {
  ok: boolean;
  status: number | null;
  latency_ms: number | null;
  cert_days: number | null;
  checked_at: number;
}

export interface GatewayRoute {
  host: string;
  node: string;
  port: number;
  container: string;
  source: 'explicit' | 'derived';
  hide: boolean;
  path?: string | null;
  check?: RouteCheck | null;
}

export interface GatewayExcluded {
  container: string;
  node: string;
  reason: string;
  detail?: string;
}

export interface GatewayIngress {
  host: string;
  namespace: string;
  name: string;
  tls: boolean;
}

export interface GatewayReport {
  domain: string;
  routes: GatewayRoute[];
  excluded: GatewayExcluded[];
  ingresses: GatewayIngress[];
}

export interface AlertRule {
  id: number;
  name: string;
  kind: string;
  min_severity: string;
  notifier: string;
  target: string;
  cooldown_s: number;
  enabled: boolean;
  match: Record<string, unknown> | null;
}

export type ThresholdMetric = 'fs.used_pct' | 'load5_per_core' | 'mem.used_pct' | 'disk.temp_c';

export interface Threshold {
  id: number;
  name: string;
  metric: ThresholdMetric;
  node: string;
  subject: string;
  op: '>' | '<';
  value: number;
  for_s: number;
  severity: 'warn' | 'fail';
  enabled: boolean;
}

/** The web's saved layout: drag orders per list ('nodes', 'jobs', 'svc:<group>', 'bm:<group>'). */
export interface DashboardLayout {
  ambient?: unknown[];
  orders?: Record<string, string[]>;
}

export interface WidgetRow {
  id: number;
  type: string;
}

export interface WeatherData {
  temp: number | null;
  weather_code: number | null;
  wind_kmh: number | null;
  humidity_pct: number | null;
  temp_max: number | null;
  temp_min: number | null;
}

export interface WeatherNow {
  data: WeatherData;
}
