import { OPERATOR_HEADER, operatorHeaders } from "./operator";
import { UNAUTHORIZED_EVENT } from "./unauthorized";
import type {
  ActionInfo,
  AlertKind,
  ArgoApp,
  BookmarkInfo,
  ContainerInfo,
  CloneRow,
  ControlInfo,
  CreatedToken,
  MachineTokenInfo,
  DeviceInfo,
  MeInfo,
  SessionInfo,
  TokenKind,
  EventInfo,
  FsMount,
  GitopsCommit,
  GitopsHistoryEntry,
  GitopsInfo,
  GitopsConfig,
  GitopsDiff,
  GitopsService,
  InspectInfo,
  K8sClusterInfo,
  K8sWorkloadInfo,
  K8sYaml,
  MetricsResponse,
  NodeInfo,
  NotificationDetail,
  NotificationPage,
  Resolution,
  ScaffoldPreview,
  ScaffoldSpec,
  Snapshot,
  UpdateRow,
  UpdateTrack,
} from "./types";

const BASE = "/api/v1";

/** Sent on every call. A cross-site form can't add a custom header, so the
 * hub refuses cookie-authenticated writes without it (F17 CSRF rule). */
export const CSRF_HEADERS = { "X-Bifrost-Request": "1" } as const;

/** A non-2xx answer. `status` lets callers tell 403 (key rejected) from
 * 404 (control plane off) from 409 (node cannot do that). */
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly detail: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function readDetail(response: Response): Promise<string | null> {
  try {
    const body = await response.json();
    return typeof body?.detail === "string" ? body.detail : null;
  } catch {
    return null;
  }
}

async function raw(path: string, init?: RequestInit): Promise<Response> {
  // The operator key rides along on every call: the hub ignores it on open
  // endpoints and requires it on control ones (docs/control-plane.md).
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...CSRF_HEADERS,
      ...operatorHeaders(),
      ...(init?.headers as Record<string, string> | undefined),
    },
  });
  // The session ended under us (expired, revoked, signed out elsewhere):
  // the control store hears it and puts the login screen back.
  if (response.status === 401 && !path.startsWith("/auth/")) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      `${init?.method ?? "GET"} ${path} → ${response.status}`,
      await readDetail(response),
    );
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await raw(path, init);
  return response.status === 204 ? (undefined as T) : response.json();
}

function query(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

export const api = {
  snapshot: () => request<Snapshot>("/snapshot"),
  nodes: () => request<NodeInfo[]>("/nodes"),
  node: (uuid: string) => request<NodeInfo>(`/nodes/${uuid}`),
  patchNode: (
    uuid: string,
    body: { name?: string; url?: string; approve?: boolean; ui_port?: number },
  ) =>
    request<NodeInfo>(`/nodes/${uuid}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteNode: (uuid: string) =>
    request<void>(`/nodes/${uuid}`, { method: "DELETE" }),
  metrics: (
    node: string,
    names: string[],
    fromTs: number,
    toTs?: number,
    res: Resolution = "auto",
  ) => {
    const params = new URLSearchParams({
      node,
      m: names.join(","),
      from: String(fromTs),
      res,
    });
    if (toTs) params.set("to", String(toTs));
    return request<MetricsResponse>(`/metrics?${params}`);
  },
  nodeFs: (uuid: string) => request<FsMount[]>(`/nodes/${uuid}/fs`),
  bookmarks: () => request<BookmarkInfo[]>("/bookmarks"),
  createBookmark: (body: {
    name: string;
    url: string;
    icon?: string;
    group?: string;
  }) =>
    request<BookmarkInfo>("/bookmarks", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  patchBookmark: (
    id: number,
    body: {
      name?: string;
      url?: string;
      icon?: string;
      group?: string;
      position?: number;
    },
  ) =>
    request<BookmarkInfo>(`/bookmarks/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteBookmark: (id: number) =>
    request<void>(`/bookmarks/${id}`, { method: "DELETE" }),
  orderBookmarks: (ids: number[]) =>
    request<void>("/bookmarks/order", {
      method: "PUT",
      body: JSON.stringify({ ids }),
    }),
  resolveIcons: (names: string[]) =>
    request<Record<string, string | null>>(
      `/icons?names=${encodeURIComponent(names.join(","))}`,
    ),
  putServiceMeta: (
    nodeUuid: string,
    containerName: string,
    body: {
      name?: string;
      icon?: string;
      url?: string;
      group?: string;
      hide?: boolean;
    },
  ) =>
    request<ContainerInfo>(
      `/containers/${encodeURIComponent(nodeUuid)}/${encodeURIComponent(containerName)}/meta`,
      { method: "PUT", body: JSON.stringify(body) },
    ),

  // ── control plane ──
  control: () => request<ControlInfo>("/control"),
  me: () => request<MeInfo>("/auth/me"),
  logout: () => request<{ logout_url: string | null }>("/auth/logout", { method: "POST" }),
  sessions: () => request<SessionInfo[]>("/auth/sessions"),
  revokeSession: (id: string) => request<void>(`/auth/sessions/${id}`, { method: "DELETE" }),
  tokens: (kind?: TokenKind) => request<MachineTokenInfo[]>(`/tokens${query({ kind })}`),
  createToken: (body: { kind: "service" | "producer"; name: string; scopes?: string[] }) =>
    request<CreatedToken>("/tokens", { method: "POST", body: JSON.stringify(body) }),
  revokeToken: (id: number) => request<void>(`/tokens/${id}`, { method: "DELETE" }),
  devices: () => request<DeviceInfo[]>("/devices"),
  revokeDevice: (id: number) => request<void>(`/devices/${id}`, { method: "DELETE" }),
  /** true when the hub accepts the key, false when it rejects it (403);
   * anything else (control plane off → 404, hub down) throws. */
  verifyOperator: async (key: string): Promise<boolean> => {
    try {
      await raw("/control/verify", {
        method: "POST",
        headers: { [OPERATOR_HEADER]: key },
      });
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) return false;
      throw error;
    }
  },
  submitAction: (body: {
    kind: string;
    target: string;
    params?: Record<string, unknown>;
  }) => request<ActionInfo>("/actions", { method: "POST", body: JSON.stringify(body) }),
  listActions: (params: {
    target?: string;
    kind?: string;
    status?: string;
    limit?: number;
  } = {}) => request<ActionInfo[]>(`/actions${query(params)}`),
  getAction: (id: number) => request<ActionInfo>(`/actions/${id}`),
  actionLog: async (id: number): Promise<string> =>
    (await raw(`/actions/${id}/log`, { headers: { Accept: "text/plain" } })).text(),
  cancelAction: (id: number) =>
    request<void>(`/actions/${id}/cancel`, { method: "POST" }),
  inspect: (target: string) =>
    request<InspectInfo>(`/inspect${query({ target })}`),
  notifications: (
    params: {
      limit?: number;
      before_id?: number;
      channel?: string;
      unread?: boolean;
      tag?: string;
      archived?: boolean;
    } = {},
  ) => request<NotificationPage>(`/notifications${query(params)}`),
  notification: (id: number) => request<NotificationDetail>(`/notifications/${id}`),
  unreadCount: () => request<{ count: number }>("/notifications/unread"),
  markRead: (body: { ids: number[] } | { all_before_id: number }) =>
    request<{ updated: number }>("/notifications/read", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  archiveNotification: (id: number, archived = true) =>
    request<void>(`/notifications/${id}/${archived ? "archive" : "unarchive"}`, {
      method: "POST",
    }),
  alertKinds: () => request<AlertKind[]>("/alert-kinds"),
  events: (params: { from?: number; kind?: string; limit?: number } = {}) =>
    request<EventInfo[]>(`/events${query(params)}`),

  // ── GitOps (F10) ──
  gitops: () => request<GitopsInfo>("/gitops"),
  gitopsCommits: (target?: string, limit?: number) =>
    request<GitopsCommit[]>(`/gitops/commits${query({ target, limit })}`),
  gitopsService: (target: string) =>
    request<GitopsService>(`/gitops/service${query({ target })}`),
  /** Raw content of one repo file; operator-gated on the hub. */
  gitopsFile: async (path: string): Promise<string> =>
    (await raw(`/gitops/file${query({ path })}`, { headers: { Accept: "text/plain" } })).text(),
  gitopsHistory: (path: string, limit?: number) =>
    request<GitopsHistoryEntry[]>(`/gitops/history${query({ path, limit })}`),
  /** Commit one repo file (action gitops.file.set, F14). 409 when `base_sha`
   * is no longer the file's last commit. */
  putGitopsFile: (body: { path: string; content: string; message?: string; base_sha?: string }) =>
    request<ActionInfo>("/gitops/file", { method: "PUT", body: JSON.stringify(body) }),
  argoApps: () => request<ArgoApp[]>("/k8s/argo"),
  /** Every tracked compose clone the hub polls (F13). */
  gitopsClones: () => request<CloneRow[]>("/gitops/clones"),
  /** Live object vs Git manifest for a k8s target (F15); open endpoint. */
  gitopsDiff: (target: string) => request<GitopsDiff>(`/gitops/diff${query({ target })}`),
  /** The live object as YAML; operator-gated on the hub. */
  k8sYaml: (target: string) => request<K8sYaml>(`/k8s/yaml${query({ target })}`),

  // ── updates (F11) ──
  updates: () => request<UpdateRow[]>("/updates"),
  putUpdatePolicy: (subject: string, track: UpdateTrack, ignore_re?: string) =>
    request<void>("/updates/policy", {
      method: "PUT",
      body: JSON.stringify({ subject, track, ignore_re }),
    }),
  deleteUpdatePolicy: (subject: string) =>
    request<void>(`/updates/policy/${encodeURIComponent(subject)}`, { method: "DELETE" }),
  sweepUpdates: () => request<void>("/updates/sweep", { method: "POST" }),
  /** One action (gitops.update) for every item: one commit, then the deploys. */
  applyUpdates: (items: { target: string; image: string }[]) =>
    request<ActionInfo>("/updates/apply", { method: "POST", body: JSON.stringify({ items }) }),

  // ── scaffold and declarative edits (F12) ──
  /** The files a new service would add to the repo; operator-gated on the hub. */
  scaffoldPreview: (spec: ScaffoldSpec) =>
    request<ScaffoldPreview>("/gitops/scaffold/preview", {
      method: "POST",
      body: JSON.stringify(spec),
    }),
  gitopsConfig: (target: string) => request<GitopsConfig>(`/gitops/config${query({ target })}`),
  k8sClusters: () => request<K8sClusterInfo[]>("/k8s/clusters"),
  k8sWorkloads: () => request<K8sWorkloadInfo[]>("/k8s/workloads"),
  /** The hub's service domain (BIFROST_SERVICE_DOMAIN), "" when unset. */
  gatewayDomain: async (): Promise<string> =>
    (await request<{ domain: string | null }>("/gateway/report")).domain ?? "",
};
