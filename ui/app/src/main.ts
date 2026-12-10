/** GitForge app: projects -> issues -> plan (approve) -> run -> evidence -> pull request. */

import { animate } from "motion";

import { Api, ApiError, projectPath, type IssueRow, type IssueView, type Job, type Project } from "./api";
import { icon, type IconName } from "./icons";
import { renderMarkdown, rewriteImages } from "./markdown";
import { issueSteps, rowStatus, rowSteps, type StepState } from "./pipeline";
import { href, parseRoute, type Route } from "./router";

const api = Api.fromLocation(location);
const root = document.getElementById("app") as HTMLElement;
const toast = document.getElementById("toast") as HTMLElement;
let renderToken = 0; // ignore results of renders that a newer navigation replaced

type Child = Node | string | null | false | undefined;

function h(tag: string, attrs: Record<string, string | boolean | ((e: Event) => void)> = {}, ...children: Child[]): HTMLElement {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (typeof value === "function") el.addEventListener(key, value);
    else if (value === true) el.setAttribute(key, "");
    else if (value !== false) el.setAttribute(key, value);
  }
  for (const child of children) if (child) el.append(child);
  return el;
}

const reducedMotion = (): boolean => matchMedia("(prefers-reduced-motion: reduce)").matches;

function showError(error: unknown): void {
  const message = error instanceof ApiError || error instanceof Error ? error.message : String(error);
  toast.replaceChildren(icon("alert", 16), h("span", {}, message));
  toast.hidden = false;
  window.setTimeout(() => (toast.hidden = true), 8000);
}

async function act(button: HTMLButtonElement, work: () => Promise<unknown>): Promise<void> {
  button.disabled = true;
  button.classList.add("busy");
  try {
    await work();
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
    button.classList.remove("busy");
  }
}

function button(label: string, onClick: (b: HTMLButtonElement) => Promise<unknown>, kind = "", iconName?: IconName): HTMLButtonElement {
  const b = h("button", { class: kind, type: "button" }, iconName ? icon(iconName, 15) : null, h("span", {}, label)) as HTMLButtonElement;
  b.addEventListener("click", () => void act(b, () => onClick(b)));
  return b;
}

function linkButton(label: string, url: string, iconName: IconName, kind = ""): HTMLElement {
  return h("a", { class: `button ${kind}`, href: url }, icon(iconName, 15), h("span", {}, label));
}

function breadcrumb(...items: [string, Route | null][]): HTMLElement {
  return h("nav", { class: "crumbs", "aria-label": "Breadcrumb" }, ...items.flatMap(([label, route], i) => [
    i ? icon("chevron", 14, "sep") : null,
    route ? h("a", { href: href(route) }, label) : h("span", { "aria-current": "page" }, label),
  ]));
}

function pageHead(title: string, subtitle: Child, ...actions: Child[]): HTMLElement {
  return h("div", { class: "page-head" },
    h("div", { class: "page-title" }, h("h1", {}, title), subtitle ? h("p", { class: "muted" }, subtitle) : null),
    actions.some(Boolean) ? h("div", { class: "actions" }, ...actions) : null);
}

function card(title: string, iconName: IconName, ...children: Child[]): HTMLElement {
  return h("section", { class: "card" }, h("h2", {}, icon(iconName, 16), title), ...children);
}

function stepIcon(state: StepState, fallback: IconName): IconName {
  return state === "done" ? "check" : state === "failed" ? "x" : state === "active" ? "dot" : fallback;
}

/** Banner for a running job; polls it and re-renders the page when it ends. */
function jobBanner(job: Job | null, project: string): HTMLElement | null {
  if (!job) return null;
  const text = h("span", {}, h("b", {}, job.title), ` · ${job.status}…`);
  const banner = h("div", { class: "banner" }, icon("spinner", 16, "spin"), text,
    linkButton("Watch live", href({ view: "dashboard", project }), "dashboard", "small"));
  const token = renderToken;
  const poll = async (): Promise<void> => {
    if (token !== renderToken) return;
    try {
      const current = await api.get<Job>(`/api/jobs/${job.id}`);
      if (current.status === "running") {
        window.setTimeout(() => void poll(), 1000);
        return;
      }
      if (current.status !== "done") showError(`${current.title}: ${current.status}. ${current.error}`);
      void render();
    } catch (error) {
      showError(error);
    }
  };
  window.setTimeout(() => void poll(), 1000);
  return banner;
}

// --- views ------------------------------------------------------------------------

async function projectsView(): Promise<HTMLElement> {
  const projects = await api.get<Project[]>("/api/projects");
  const source = h("input", { placeholder: "https://github.com/owner/repo or /path/to/repo", required: true, "aria-label": "Repository" }) as HTMLInputElement;
  const name = h("input", { placeholder: "Name (optional)", "aria-label": "Project name" }) as HTMLInputElement;
  const add = button("Add project", async () => {
    const job = await api.post<Job>("/api/projects", { source: source.value, name: name.value || null });
    root.prepend(jobBanner(job, job.project) ?? "");
  }, "primary", "plus");
  return h("div", {},
    pageHead("Projects", "Repositories your agents work on. Pick one to plan and run issues."),
    projects.length
      ? h("ul", { class: "grid" }, ...projects.map((p) => h("li", {},
          h("a", { class: "project-card", href: href({ view: "project", project: p.name }) },
            h("span", { class: "project-icon" }, icon("folder", 20)),
            h("span", { class: "project-text" },
              h("strong", {}, p.name),
              h("span", { class: "muted mono" }, p.url ?? p.path)),
            p.job ? h("span", { class: "badge running" }, icon("spinner", 12, "spin"), p.job.title) : null,
            icon("arrow", 16, "go")))))
      : h("div", { class: "empty-state" }, icon("folder", 36), h("strong", {}, "No projects yet"),
          h("span", { class: "muted" }, "Add a GitHub repository or a local clone below.")),
    card("Add a project", "plus",
      h("p", { class: "muted" }, "A GitHub URL is cloned into ~/.gitforge/projects; a local path is registered in place."),
      h("div", { class: "row" }, source, name, add)));
}

async function projectView(project: string): Promise<HTMLElement> {
  const [projects, issues] = await Promise.all([
    api.get<Project[]>("/api/projects"),
    api.get<IssueRow[]>(projectPath(project, "/issues")),
  ]);
  const info = projects.find((p) => p.name === project);
  const title = h("input", { placeholder: "Issue title", required: true, "aria-label": "Issue title" }) as HTMLInputElement;
  const body = h("textarea", { placeholder: "What should change, and why (Markdown)", rows: "3", "aria-label": "Issue description" }) as HTMLTextAreaElement;
  return h("div", {},
    breadcrumb(["Projects", { view: "projects" }], [project, null]),
    jobBanner(info?.job ?? null, project),
    pageHead(project, info ? h("span", { class: "mono path", title: info.url ?? info.path }, info.url ?? info.path) : null,
      linkButton("Live dashboard", href({ view: "dashboard", project }), "dashboard"),
      button("Pull GitHub issues", async () => {
        await api.post(projectPath(project, "/issues/pull"), {});
        void render();
      }, "", "refresh")),
    issues.length
      ? h("ul", { class: "issue-list" }, ...issues.map((i) => issueRow(project, i)))
      : h("div", { class: "empty-state" }, icon("list", 36), h("strong", {}, "No issues yet"),
          h("span", { class: "muted" }, "Pull them from GitHub, or write one below.")),
    card("New local issue", "edit", title, body,
      button("Create issue", async () => {
        const created = await api.post<{ id: string }>(projectPath(project, "/issues"), { title: title.value, body: body.value });
        location.hash = href({ view: "issue", project, issue: created.id });
      }, "primary", "plus")));
}

function issueRow(project: string, issue: IssueRow): HTMLElement {
  const status = rowStatus(issue);
  return h("li", {}, h("a", { class: "issue-row", href: href({ view: "issue", project, issue: issue.id }) },
    h("span", { class: "issue-id mono" }, issue.id),
    h("span", { class: "issue-title" }, issue.title),
    h("span", { class: `row-status ${status.state}` }, status.text),
    h("ol", { class: "mini-steps", "aria-label": "Progress" }, ...rowSteps(issue).map((s) =>
      h("li", { class: s.state, title: `${s.label}: ${s.state}` }))),
    issue.pr ? h("span", { class: "badge done" }, icon("pr", 12), "PR") : null,
    icon("arrow", 16, "go")));
}

function dashboardView(project: string): HTMLElement {
  return h("div", { class: "full" },
    breadcrumb(["Projects", { view: "projects" }], [project, { view: "project", project }], ["Live dashboard", null]),
    h("iframe", { class: "dashboard", src: `/projects/${encodeURIComponent(project)}/dashboard/`, title: "Live dashboard" }));
}

async function issueView(project: string, issueId: string): Promise<HTMLElement> {
  const view = await api.get<IssueView>(projectPath(project, `/issues/${encodeURIComponent(issueId)}`));
  const { issue, plan, evidence, pr_preview: pr } = view;
  const base = projectPath(project, `/issues/${encodeURIComponent(issueId)}`);
  const busy = view.job !== null;
  const start = (path: string, body: unknown = {}) => async () => {
    await api.post(base + path, body);
    void render();
  };

  const stepIcons: Record<string, IconName> = { describe: "file", plan: "sparkles", approve: "check", run: "bot", pr: "pr" };
  const pipeline = h("ol", { class: "pipeline", "aria-label": "Progress" }, ...issueSteps(view).map((s) =>
    h("li", { class: `step ${s.state}` },
      h("span", { class: "step-icon" }, icon(stepIcon(s.state, stepIcons[s.key] ?? "dot"), 16)),
      h("span", { class: "step-text" }, h("b", {}, s.label), h("span", {}, s.hint)))));

  const planSection = card("Acceptance criteria and tasks", "list");
  if (!plan) {
    planSection.append(
      h("p", { class: "muted" }, "The planner agent drafts criteria and tasks. Nothing runs until you approve them."),
      h("div", { class: "actions" }, button("Draft a plan", start("/plan"), "primary", "sparkles")));
  } else {
    const status = plan.approved
      ? `Approved by ${plan.approved_by} on ${new Date(plan.approved_at ?? "").toLocaleString()}`
      : plan.status === "approved" ? "Changed after approval: approve again" : "Draft: review, edit, approve";
    const editor = h("textarea", { class: "code", rows: "14", spellcheck: "false", "aria-label": "Plan YAML" }, plan.text) as HTMLTextAreaElement;
    planSection.append(
      h("p", {}, h("span", { class: `badge ${plan.approved ? "done" : "draft"}` },
        icon(plan.approved ? "check" : "edit", 12), status)),
      h("h3", {}, "Acceptance criteria"),
      h("ol", { class: "criteria" }, ...plan.criteria.map((c) => h("li", {}, h("span", { class: "tag" }, c.id), h("span", {}, c.text)))),
      h("h3", {}, "Tasks"),
      h("ul", { class: "tasks" }, ...plan.tasks.map((t) => h("li", {},
        h("div", { class: "task-head" }, h("span", { class: "tag" }, t.id), h("b", {}, t.title), h("span", { class: "role" }, icon("bot", 12), t.role)),
        h("p", { class: "muted" }, t.intent),
        h("div", { class: "task-criteria" }, ...t.criteria.map((c) => h("span", { class: "tag soft" }, c)))))),
      h("details", {}, h("summary", {}, icon("edit", 14), "Edit the plan (YAML)"), editor,
        h("div", { class: "actions" }, button("Save", async () => {
          await api.put(base + "/plan", { text: editor.value });
          void render();
        }, "", "check"))),
      h("div", { class: "actions" },
        !plan.approved && button("Approve", start("/approve"), "primary", "check"),
        plan.approved && button("Run the agents", start("/run"), "primary", "run"),
        button("Re-plan", start("/plan", { force: true }), "", "refresh")));
  }

  let evidenceSection: HTMLElement | null = null;
  if (evidence) {
    const md = h("div", { class: "md" });
    md.innerHTML = renderMarkdown(rewriteImages(evidence.markdown, (path) => api.fileUrl(project, issueId, path)));
    evidenceSection = card("Evidence", "evidence", md);
  }

  const prSection = card("Pull request", "pr");
  if (issue.pr) {
    prSection.append(h("p", {}, linkButton(issue.pr, issue.pr, "external")));
    prSection.querySelector("a")?.setAttribute("target", "_blank");
  } else if (!pr) {
    prSection.append(h("p", { class: "muted" }, "Run the issue first; the evidence becomes the pull request."));
  } else if (pr.error) {
    prSection.append(h("p", { class: "error" }, pr.error));
  } else {
    const confirm = h("div", { class: "confirm", hidden: true },
      h("p", {}, icon("alert", 16), `This pushes ${pr.head} (and the screenshots branch, if any) to origin and opens a pull request on ${pr.repo ?? "GitHub"}.`),
      button("Push and open the pull request", start("/pr", { confirm: true }), "danger", "push"));
    prSection.append(
      h("p", {}, h("b", {}, pr.title ?? ""), h("span", { class: "muted" }, " · "),
        h("span", { class: "chip mono" }, icon("branch", 12), pr.head ?? ""), h("span", { class: "muted" }, " into "),
        h("span", { class: "chip mono" }, pr.base ?? "")),
      h("pre", { class: "code" }, (pr.commands ?? []).map((c) => c.join(" ")).join("\n")),
      h("div", { class: "actions" }, button("Open pull request…", async () => {
        confirm.hidden = false;
      }, "", "pr")),
      confirm);
  }

  const bodyEl = h("div", { class: "md" });
  bodyEl.innerHTML = renderMarkdown(issue.body || "_No description._");
  const meta = h("span", { class: "meta" },
    h("span", { class: "chip mono" }, issue.id),
    issue.url ? h("a", { href: issue.url, target: "_blank", rel: "noreferrer", class: "chip" }, icon("external", 12), "GitHub") : h("span", { class: "chip" }, "local issue"),
    ...issue.labels.map((label) => h("span", { class: "chip" }, label)));
  const page = h("div", {},
    breadcrumb(["Projects", { view: "projects" }], [project, { view: "project", project }], [issue.id, null]),
    jobBanner(view.job, project),
    pageHead(issue.title, meta),
    pipeline,
    card("Description", "file", bodyEl),
    planSection, evidenceSection, prSection);
  if (busy) page.querySelectorAll("button").forEach((b) => ((b as HTMLButtonElement).disabled = true));
  return page;
}

// --- theme ------------------------------------------------------------------------

function setupTheme(): void {
  const toggle = document.getElementById("theme");
  const read = (): string | null => {
    try {
      return localStorage.getItem("gitforge-theme");
    } catch {
      return null;
    }
  };
  const apply = (theme: string | null): void => {
    if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
    const dark = theme === "dark" || (!theme && matchMedia("(prefers-color-scheme: dark)").matches);
    toggle?.replaceChildren(icon(dark ? "sun" : "moon", 16));
    toggle?.setAttribute("title", dark ? "Switch to light mode" : "Switch to dark mode");
  };
  apply(read());
  toggle?.addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme === "dark" ||
      (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
    const next = dark ? "light" : "dark";
    try {
      localStorage.setItem("gitforge-theme", next);
    } catch {
      // private window: lasts for this page only
    }
    apply(next);
  });
}

// --- routing --------------------------------------------------------------------

async function render(): Promise<void> {
  const token = ++renderToken;
  const route = parseRoute(location.hash);
  try {
    let page: HTMLElement;
    switch (route.view) {
      case "projects":
        page = await projectsView();
        break;
      case "project":
        page = await projectView(route.project);
        break;
      case "dashboard":
        page = dashboardView(route.project);
        break;
      case "issue":
        page = await issueView(route.project, route.issue);
        break;
    }
    if (token !== renderToken) return;
    root.replaceChildren(page);
    if (!reducedMotion() && route.view !== "dashboard") {
      animate(page, { opacity: [0, 1], transform: ["translateY(6px)", "none"] }, { duration: 0.25 });
    }
  } catch (error) {
    if (token === renderToken) {
      root.replaceChildren(h("div", { class: "empty-state error" }, icon("alert", 36),
        h("strong", {}, "Something went wrong"), h("span", {}, String(error instanceof Error ? error.message : error))));
    }
  }
}

const logo = document.querySelector(".logo");
logo?.replaceChildren(icon("workflow", 18));
setupTheme();
window.addEventListener("hashchange", () => void render());
void render();
