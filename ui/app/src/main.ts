/** GitForge app: projects -> issues -> plan (approve) -> run -> evidence -> pull request. */

import { Api, ApiError, projectPath, type IssueRow, type IssueView, type Job, type Project } from "./api";
import { renderMarkdown, rewriteImages } from "./markdown";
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

function showError(error: unknown): void {
  toast.textContent = error instanceof ApiError || error instanceof Error ? error.message : String(error);
  toast.hidden = false;
  window.setTimeout(() => (toast.hidden = true), 8000);
}

async function act(button: HTMLButtonElement, work: () => Promise<unknown>): Promise<void> {
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
}

function button(label: string, onClick: (b: HTMLButtonElement) => Promise<unknown>, kind = ""): HTMLButtonElement {
  const b = h("button", { class: kind, type: "button" }, label) as HTMLButtonElement;
  b.addEventListener("click", () => void act(b, () => onClick(b)));
  return b;
}

function breadcrumb(...items: [string, Route | null][]): HTMLElement {
  return h("nav", { class: "crumbs" }, ...items.flatMap(([label, route], i) => [
    i ? h("span", { class: "sep" }, "/") : null,
    route ? h("a", { href: href(route) }, label) : h("span", {}, label),
  ]));
}

/** Banner for a running job; polls it and re-renders the page when it ends. */
function jobBanner(job: Job | null, project: string): HTMLElement | null {
  if (!job) return null;
  const text = h("span", {}, `${job.title}: ${job.status}…`);
  const banner = h("div", { class: "banner" }, h("span", { class: "spinner" }), text,
    h("a", { href: href({ view: "dashboard", project }) }, "Watch live"));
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
  const source = h("input", { placeholder: "https://github.com/owner/repo or /path/to/repo", required: true }) as HTMLInputElement;
  const name = h("input", { placeholder: "name (optional)" }) as HTMLInputElement;
  const add = button("Add project", async () => {
    const job = await api.post<Job>("/api/projects", { source: source.value, name: name.value || null });
    root.prepend(jobBanner(job, job.project) ?? "");
  }, "primary");
  return h("div", {},
    breadcrumb(["Projects", null]),
    h("section", { class: "card" }, h("h2", {}, "Add a project"),
      h("p", { class: "muted" }, "A GitHub URL is cloned into ~/.gitforge/projects; a local path is registered in place."),
      h("div", { class: "row" }, source, name, add)),
    projects.length
      ? h("ul", { class: "list" }, ...projects.map((p) => h("li", {},
          h("a", { href: href({ view: "project", project: p.name }), class: "title" }, p.name),
          h("span", { class: "muted" }, p.url ?? p.path),
          p.job ? h("span", { class: "badge running" }, p.job.title) : null)))
      : h("p", { class: "muted" }, "No projects yet."));
}

async function projectView(project: string): Promise<HTMLElement> {
  const [projects, issues] = await Promise.all([
    api.get<Project[]>("/api/projects"),
    api.get<IssueRow[]>(projectPath(project, "/issues")),
  ]);
  const info = projects.find((p) => p.name === project);
  const title = h("input", { placeholder: "Issue title", required: true }) as HTMLInputElement;
  const body = h("textarea", { placeholder: "What should change, and why (Markdown)", rows: "3" }) as HTMLTextAreaElement;
  return h("div", {},
    breadcrumb(["Projects", { view: "projects" }], [project, null]),
    jobBanner(info?.job ?? null, project),
    h("div", { class: "actions" },
      h("a", { class: "button", href: href({ view: "dashboard", project }) }, "Live dashboard"),
      button("Pull GitHub issues", async () => {
        await api.post(projectPath(project, "/issues/pull"), {});
        void render();
      })),
    h("table", { class: "issues" },
      h("thead", {}, h("tr", {}, ...["Issue", "Title", "Plan", "Evidence", "Pull request"].map((c) => h("th", {}, c)))),
      h("tbody", {}, ...issues.map((i) => h("tr", {},
        h("td", {}, h("a", { href: href({ view: "issue", project, issue: i.id }) }, i.id)),
        h("td", {}, i.title),
        h("td", {}, i.plan ? h("span", { class: `badge ${i.plan}` }, i.plan) : "-"),
        h("td", {}, i.evidence ? "yes" : "-"),
        h("td", {}, i.pr ? h("a", { href: i.pr, target: "_blank", rel: "noreferrer" }, "open") : "-"))))),
    h("section", { class: "card" }, h("h2", {}, "New local issue"), title, body,
      button("Create", async () => {
        const created = await api.post<{ id: string }>(projectPath(project, "/issues"), { title: title.value, body: body.value });
        location.hash = href({ view: "issue", project, issue: created.id });
      }, "primary")));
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

  const planSection = h("section", { class: "card" }, h("h2", {}, "Acceptance criteria and tasks"));
  if (!plan) {
    planSection.append(
      h("p", { class: "muted" }, "The planner agent drafts criteria and tasks. Nothing runs until you approve them."),
      button("Draft a plan", start("/plan"), "primary"));
  } else {
    const status = plan.approved
      ? `Approved by ${plan.approved_by} on ${plan.approved_at}`
      : plan.status === "approved" ? "Changed after approval: approve again" : "Draft: review, edit, approve";
    const editor = h("textarea", { class: "code", rows: "14", spellcheck: "false" }, plan.text) as HTMLTextAreaElement;
    planSection.append(
      h("p", {}, h("span", { class: `badge ${plan.approved ? "approved" : "draft"}` }, status)),
      h("ol", { class: "criteria" }, ...plan.criteria.map((c) => h("li", {}, h("b", {}, c.id), " ", c.text))),
      h("ul", { class: "tasks" }, ...plan.tasks.map((t) => h("li", {},
        h("b", {}, `${t.id} (${t.role})`), ` ${t.title}: ${t.intent} `, h("span", { class: "muted" }, t.criteria.join(", "))))),
      h("details", {}, h("summary", {}, "Edit the plan (YAML)"), editor,
        button("Save", async () => {
          await api.put(base + "/plan", { text: editor.value });
          void render();
        })),
      h("div", { class: "actions" },
        !plan.approved && button("Approve", start("/approve"), "primary"),
        plan.approved && button("Run", start("/run"), "primary"),
        button("Re-plan", start("/plan", { force: true }))));
  }

  const evidenceSection = evidence && h("section", { class: "card evidence" },
    h("div", { class: "md" }));
  if (evidence && evidenceSection) {
    const markdown = rewriteImages(evidence.markdown, (path) => api.fileUrl(project, issueId, path));
    (evidenceSection.firstChild as HTMLElement).innerHTML = renderMarkdown(markdown);
  }

  const prSection = h("section", { class: "card" }, h("h2", {}, "Pull request"));
  if (issue.pr) prSection.append(h("p", {}, h("a", { href: issue.pr, target: "_blank", rel: "noreferrer" }, issue.pr)));
  else if (!pr) prSection.append(h("p", { class: "muted" }, "Run the issue first; the evidence becomes the pull request."));
  else if (pr.error) prSection.append(h("p", { class: "error" }, pr.error));
  else {
    const confirm = h("div", { class: "confirm", hidden: true },
      h("p", {}, `This pushes ${pr.head} (and the screenshots branch, if any) to origin and opens a pull request on ${pr.repo ?? "GitHub"}.`),
      button("Push and open the pull request", start("/pr", { confirm: true }), "danger"));
    prSection.append(
      h("p", {}, `${pr.title}: ${pr.head} into ${pr.base}`),
      h("pre", { class: "code" }, (pr.commands ?? []).map((c) => c.join(" ")).join("\n")),
      button("Open pull request…", async () => {
        confirm.hidden = false;
      }),
      confirm);
  }

  const bodyEl = h("div", { class: "md" });
  bodyEl.innerHTML = renderMarkdown(issue.body || "_No description._");
  const page = h("div", {},
    breadcrumb(["Projects", { view: "projects" }], [project, { view: "project", project }], [issue.id, null]),
    jobBanner(view.job, project),
    h("h1", {}, issue.title),
    h("p", { class: "muted" }, issue.url ? h("a", { href: issue.url, target: "_blank", rel: "noreferrer" }, issue.url) : "local issue",
      issue.labels.length ? ` · ${issue.labels.join(", ")}` : ""),
    h("section", { class: "card" }, bodyEl),
    planSection, evidenceSection, prSection);
  if (busy) page.querySelectorAll("button").forEach((b) => ((b as HTMLButtonElement).disabled = true));
  return page;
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
    if (token === renderToken) root.replaceChildren(page);
  } catch (error) {
    if (token === renderToken) root.replaceChildren(h("p", { class: "error" }, String(error instanceof Error ? error.message : error)));
  }
}

window.addEventListener("hashchange", () => void render());
void render();
