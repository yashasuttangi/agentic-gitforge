// Entry point: pick a run, stream its events over WebSocket, render on each animation frame.

import autoAnimate from "@formkit/auto-animate";

import { BoardView } from "./board";
import { h, reducedMotion, setText } from "./dom";
import { runLabel } from "./format";
import { hydrateIcons, icon, type IconName } from "./icons";
import { MergeGraphView } from "./graph";
import { renderCounters, renderFeed } from "./panels";
import { DashboardState } from "./state";
import type { RunInfo, ServerMessage } from "./types";
import { mountThemeSwitch } from "../../shared/theme";

const $ = <T extends HTMLElement>(selector: string): T => {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`missing element ${selector}`);
  return node;
};

hydrateIcons(document);
const themeSwitch = $("#theme");
mountThemeSwitch(themeSwitch, icon);
// Embedded in the app (Live dashboard page): the app's own switch drives the theme.
if (window.self !== window.top) themeSwitch.hidden = true;

const board = new BoardView($("#board"));
const runSelect = $<HTMLSelectElement>("#run");
const status = $("#status");
const feed = $("#feed");
const mergeGraph = new MergeGraphView($("#merges"));
if (!reducedMotion()) autoAnimate(feed, { duration: 220 });

let state = new DashboardState();
let socket: WebSocket | undefined;
let renderQueued = false;
let retryMs = 500;
let failures = 0;

function scheduleRender(): void {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    board.render(state);
    renderCounters($("#counters"), state);
    mergeGraph.render(state, $("#merge-count"));
    renderFeed(feed, state);
    renderRunMeta();
    if (socket?.readyState === WebSocket.OPEN) setStatus(state.finished ? "finished" : "live");
  });
}

function renderRunMeta(): void {
  const meta = $("#run-meta");
  const run = state.run;
  const key = run ? `${run.id}|${run.repo}` : "none";
  if (meta.dataset.key === key) return;
  meta.dataset.key = key;
  if (!run) {
    meta.replaceChildren(h("span", { class: "muted" }, "Waiting for a run…"));
    return;
  }
  const name = run.repo.split("/").filter(Boolean).at(-1) ?? run.repo;
  meta.replaceChildren(
    h("span", { class: "repo", title: run.repo }, name),
    h("span", { class: "chip" }, icon("branch", 13), run.target_branch),
    h("span", { class: "chip mono", title: run.base_commit }, icon("commit", 13), run.base_commit.slice(0, 8)),
  );
}

type Status = "connecting" | "live" | "finished" | "reconnecting" | "offline";
const STATUS: Record<Status, [string, IconName]> = {
  connecting: ["Connecting", "spinner"],
  live: ["Live", "live"],
  finished: ["Run finished", "check"],
  reconnecting: ["Reconnecting", "spinner"],
  offline: ["Offline · last known state", "offline"],
};

function setStatus(kind: Status): void {
  if (status.dataset.state === kind) return;
  status.dataset.state = kind;
  const [text, name] = STATUS[kind];
  status.replaceChildren(icon(name, 14), h("span", {}, text));
}

function connect(run: string, after = 0): void {
  socket?.close();
  const url = new URL(`ws?run=${encodeURIComponent(run)}&after=${after}`, location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(url);
  socket = ws;
  if (failures === 0) setStatus("connecting");
  ws.onopen = () => {
    retryMs = 500;
    failures = 0;
    setStatus(state.finished ? "finished" : "live");
  };
  ws.onmessage = (message) => {
    const data = JSON.parse(String(message.data)) as ServerMessage;
    if (data.type === "run") {
      if (state.run?.id !== data.run.id) {
        state = new DashboardState();
        board.clear();
      }
      state.run = data.run;
    } else {
      for (const event of data.events) state.apply(event);
    }
    scheduleRender();
  };
  ws.onclose = () => {
    if (socket !== ws) return; // replaced by a newer connection
    failures += 1;
    setStatus(failures > 2 ? "offline" : "reconnecting");
    const resumeRun = state.run?.id ?? run;
    setTimeout(() => connect(resumeRun, state.lastEventId), retryMs);
    retryMs = Math.min(retryMs * 2, 8000);
  };
}

async function loadRuns(): Promise<void> {
  try {
    const response = await fetch("api/runs");
    const runs = (await response.json()) as RunInfo[];
    const current = runSelect.value || "latest";
    runSelect.replaceChildren(
      new Option("Latest run (follow)", "latest"),
      ...runs.map((run) => new Option(runLabel(run.id, run.target_branch), run.id)),
    );
    runSelect.value = current;
  } catch {
    // the server is gone: keep the list we have
  }
}

// --- theme and legend -----------------------------------------------------------

const legend = $("#legend");
$("#legend-toggle").addEventListener("click", (event) => {
  event.stopPropagation();
  legend.hidden = !legend.hidden;
});
document.addEventListener("click", (event) => {
  if (!legend.hidden && !legend.contains(event.target as Node)) legend.hidden = true;
});

runSelect.addEventListener("change", () => {
  state = new DashboardState();
  board.clear();
  scheduleRender();
  connect(runSelect.value);
});

setText($("#run-meta"), "Waiting for a run…");
void loadRuns();
setInterval(() => void loadRuns(), 5000);
connect("latest");
scheduleRender();
