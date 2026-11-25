/** The app server's JSON API. Every call carries the per-launch token from the page URL. */

export interface Job {
  id: string;
  project: string;
  title: string;
  status: "running" | "done" | "failed" | "cancelled";
  error: string;
  result: unknown;
  runs: string[];
}

export interface Project {
  name: string;
  path: string;
  url: string | null;
  job: Job | null;
}

export interface IssueRow {
  id: string;
  title: string;
  source: string;
  url: string | null;
  plan: "draft" | "approved" | null;
  evidence: boolean;
  pr: string | null;
}

export interface PlanView {
  text: string;
  status: string;
  approved: boolean;
  approved_by: string | null;
  approved_at: string | null;
  criteria: { id: string; text: string }[];
  tasks: { id: string; title: string; role: string; intent: string; criteria: string[] }[];
}

export interface IssueView {
  issue: { id: string; title: string; body: string; source: string; url: string | null;
           labels: string[]; pr: string | null; branch: string };
  plan: PlanView | null;
  evidence: { markdown: string; ready: boolean | null } | null;
  pr_preview: { title?: string; base?: string; head?: string; repo?: string | null;
                commands?: string[][]; error?: string } | null;
  job: Job | null;
}

export class ApiError extends Error {}

export class Api {
  constructor(readonly token: string) {}

  static fromLocation(location: { search: string }): Api {
    return new Api(new URLSearchParams(location.search).get("token") ?? "");
  }

  /** A URL for an issue file (e.g. a screenshot), usable as an image source. */
  fileUrl(project: string, issue: string, path: string): string {
    const parts = path.split("/").map(encodeURIComponent).join("/");
    return `/api/projects/${encodeURIComponent(project)}/issues/${encodeURIComponent(issue)}/files/${parts}?token=${encodeURIComponent(this.token)}`;
  }

  get<T>(path: string): Promise<T> {
    return this.call<T>("GET", path);
  }

  post<T>(path: string, body: unknown = {}): Promise<T> {
    return this.call<T>("POST", path, body);
  }

  put<T>(path: string, body: unknown): Promise<T> {
    return this.call<T>("PUT", path, body);
  }

  private async call<T>(method: string, path: string, body?: unknown): Promise<T> {
    const init: RequestInit = { method, headers: { "X-GitForge-Token": this.token } };
    if (body !== undefined) {
      init.headers = { ...init.headers, "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const response = await fetch(path, init);
    const data: unknown = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = (data as { detail?: unknown }).detail;
      throw new ApiError(typeof detail === "string" ? detail : `${method} ${path}: ${response.status}`);
    }
    return data as T;
  }
}

export function projectPath(name: string, rest = ""): string {
  return `/api/projects/${encodeURIComponent(name)}${rest}`;
}
