import assert from "node:assert/strict";
import { test } from "node:test";

import { Api } from "../src/api";
import { rewriteImages } from "../src/markdown";
import { href, parseRoute, type Route } from "../src/router";

test("routes round-trip", () => {
  const routes: Route[] = [
    { view: "projects" },
    { view: "project", project: "shop" },
    { view: "dashboard", project: "my shop" },
    { view: "issue", project: "shop", issue: "gh-12" },
  ];
  for (const route of routes) assert.deepEqual(parseRoute(href(route)), route);
  assert.deepEqual(parseRoute(""), { view: "projects" });
  assert.deepEqual(parseRoute("#/p/shop/unknown"), { view: "project", project: "shop" });
});

test("screenshot links point at the issue files API with the token", () => {
  const api = new Api("t k");
  const markdown = "| ![/ before](screenshots/index-before.png) | ![x](https://example.com/a.png) |";
  const rewritten = rewriteImages(markdown, (path) => api.fileUrl("my shop", "gh-1", path));
  assert.equal(
    rewritten,
    "| ![/ before](/api/projects/my%20shop/issues/gh-1/files/screenshots/index-before.png?token=t%20k) | ![x](https://example.com/a.png) |",
  );
});

test("the token comes from the page URL", () => {
  assert.equal(Api.fromLocation({ search: "?token=abc" }).token, "abc");
  assert.equal(Api.fromLocation({ search: "" }).token, "");
});
