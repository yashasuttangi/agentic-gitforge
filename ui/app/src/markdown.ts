/** Markdown -> sanitized HTML. Issue bodies come from GitHub and evidence from agents, so
 * nothing from them may run as script; screenshot links point at the issue-files API. */

import DOMPurify from "dompurify";
import { marked } from "marked";

/** Rewrite relative `screenshots/...` image links in evidence Markdown. */
export function rewriteImages(markdown: string, url: (path: string) => string): string {
  return markdown.replace(/\]\((screenshots\/[^)\s]+)\)/g, (_, path: string) => `](${url(path)})`);
}

export function renderMarkdown(markdown: string): string {
  const html = marked.parse(markdown, { async: false, gfm: true });
  return DOMPurify.sanitize(html, { USE_PROFILES: { html: true } });
}
