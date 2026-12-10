// Number, time and name formatting shared by the views (no DOM; unit-tested).

/** 559195 -> "559k"; 1234567 -> "1.2M". */
export function formatTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(1)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}k`;
  return String(Math.round(tokens));
}

/** Dollars with enough digits for cheap runs; a "+" marks calls to unpriced models, and
 * "n/a" a run whose calls were all unpriced (or recorded before costs were). */
export function formatCost(dollars: number, unpriced: number): string {
  if (dollars === 0 && unpriced > 0) return "n/a";
  const text = dollars < 1 ? `$${dollars.toFixed(4)}` : `$${dollars.toFixed(2)}`;
  return unpriced > 0 ? `${text}+` : text;
}

/** "20261210-015411" (a UTC run id) -> a Date, or undefined for other ids. */
export function runDate(runId: string): Date | undefined {
  const match = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(runId);
  if (!match) return undefined;
  const [, y, mo, d, h, mi, s] = match.map(Number) as [number, number, number, number, number, number, number];
  return new Date(Date.UTC(y, mo - 1, d, h, mi, s));
}

/** A run's label in the run picker: its start time in the viewer's time zone. */
export function runLabel(runId: string, branch: string): string {
  const date = runDate(runId);
  if (!date) return `${runId} · ${branch}`;
  const when = date.toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
  return `${when} · ${branch}`;
}

/** "2026-12-10T01:54:15.123+00:00" -> "01:54:15" in the viewer's time zone. */
export function clockTime(ts: string): string {
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return ts.slice(11, 19);
  return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

/** "shop/pricing.py::calculate_price" -> "calculate_price" */
export function shortName(entityId: string): string {
  return entityId.split("::")[1] ?? entityId;
}

/** "shop/pricing.py::calculate_price" -> "shop/pricing.py" */
export function fileOf(entityId: string): string {
  return entityId.split("::")[0] ?? entityId;
}

export type EntityKind = "test" | "method" | "class" | "function";

/** A best guess from the name alone: the event stream carries ids, not kinds. */
export function entityKind(entityId: string): EntityKind {
  const name = shortName(entityId);
  const leaf = name.split(".").at(-1) ?? name;
  if (leaf.startsWith("test_") || leaf.startsWith("Test")) return "test";
  if (name.includes(".")) return "method";
  if (/^[A-Z]/.test(leaf)) return "class";
  return "function";
}

/** Test files: collapsed by default, listed after the code they test. */
export function isTestFile(file: string): boolean {
  const base = file.split("/").at(-1) ?? file;
  return file.startsWith("tests/") || file.includes("/tests/") || base.startsWith("test_") || base.endsWith("_test.py");
}
