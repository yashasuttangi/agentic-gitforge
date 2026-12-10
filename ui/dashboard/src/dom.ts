// Small DOM helpers: element construction and keyed list reconciliation.
//
// Views update existing nodes in place instead of rebuilding them, so CSS transitions and
// list animations play for what actually changed.

export type Child = Node | string | null | undefined | false;

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  for (const child of children) if (child) node.append(child);
  return node;
}

/** Make ``parent``'s children match ``items`` in order, reusing nodes by key. */
export function syncList<T>(
  parent: Element,
  items: readonly T[],
  key: (item: T) => string,
  create: (item: T) => Element,
  update: (node: Element, item: T) => void,
): void {
  const existing = new Map<string, Element>();
  for (const child of Array.from(parent.children)) {
    const k = child.getAttribute("data-key");
    if (k !== null) existing.set(k, child);
  }
  items.forEach((item, index) => {
    const k = key(item);
    let node = existing.get(k);
    if (node) {
      existing.delete(k);
    } else {
      node = create(item);
      node.setAttribute("data-key", k);
    }
    update(node, item);
    if (parent.children[index] !== node) parent.insertBefore(node, parent.children[index] ?? null);
  });
  for (const stale of existing.values()) stale.remove();
}

/** Set text only when it changed (keeps selections and avoids layout work). */
export function setText(node: Element, text: string): void {
  if (node.textContent !== text) node.textContent = text;
}

export function toggle(node: Element, cls: string, on: boolean): void {
  node.classList.toggle(cls, on);
}

/** Re-trigger a one-shot CSS animation class. */
export function flash(node: Element, cls = "flash"): void {
  node.classList.remove(cls);
  void (node as HTMLElement).offsetWidth;
  node.classList.add(cls);
}

export const reducedMotion = (): boolean =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
