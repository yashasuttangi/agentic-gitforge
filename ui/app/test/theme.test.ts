import assert from "node:assert/strict";
import { test } from "node:test";

import { THEMES, parseTheme } from "../../shared/theme";

test("only light and dark are stored; anything else follows the system", () => {
  assert.equal(parseTheme("light"), "light");
  assert.equal(parseTheme("dark"), "dark");
  for (const value of [null, undefined, "", "system", "Dark", "sepia"]) {
    assert.equal(parseTheme(value), "system");
  }
});

test("the switch offers light, dark and system, in that order", () => {
  assert.deepEqual(THEMES.map((t) => t.value), ["light", "dark", "system"]);
});
