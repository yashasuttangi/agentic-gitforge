/** Hash routes: #/ projects, #/p/<name> issues, #/p/<name>/dashboard, #/p/<name>/i/<issue>. */

export type Route =
  | { view: "projects" }
  | { view: "project"; project: string }
  | { view: "dashboard"; project: string }
  | { view: "issue"; project: string; issue: string };

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "p" && parts[1]) {
    const project = parts[1];
    if (parts[2] === "dashboard") return { view: "dashboard", project };
    if (parts[2] === "i" && parts[3]) return { view: "issue", project, issue: parts[3] };
    return { view: "project", project };
  }
  return { view: "projects" };
}

export function href(route: Route): string {
  const p = (s: string) => encodeURIComponent(s);
  switch (route.view) {
    case "projects":
      return "#/";
    case "project":
      return `#/p/${p(route.project)}`;
    case "dashboard":
      return `#/p/${p(route.project)}/dashboard`;
    case "issue":
      return `#/p/${p(route.project)}/i/${p(route.issue)}`;
  }
}
