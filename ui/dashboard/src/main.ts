// Entry point: pick a run, stream its events over WebSocket, render on each animation frame.

import { GraphView } from "./graph";
import { renderCounters, renderFeed, renderMerges } from "./panels";
import { DashboardState } from "./state";
import type { RunInfo, ServerMessage } from "./types";

const $ = <T extends HTMLElement>(selector: string): T => {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`missing element ${selector}`);
  return node;
};

const graph = new GraphView($("#graph"));
const runSelect = $<HTMLSelectElement>("#run");
const status = $("#status");
let state = new DashboardState();
let socket: WebSocket | undefined;
let renderQueued = false;
let retryMs = 500;

function scheduleRender(): void {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    graph.render(state);
    renderCounters($("#counters"), state);
    renderMerges($("#merges"), state);
    renderFeed($("#feed"), state);
    $("#run-info").textContent = state.run
      ? `${state.run.repo} · ${state.run.target_branch} @ ${state.run.base_commit.slice(0, 8)}`
      : "Waiting for a run…";
  });
}

function setStatus(text: string, live: boolean): void {
  status.textContent = text;
  status.classList.toggle("live", live);
}

function connect(run: string, after = 0): void {
  socket?.close();
  const url = new URL(`/ws?run=${encodeURIComponent(run)}&after=${after}`, location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(url);
  socket = ws;
  setStatus("connecting…", false);
  ws.onopen = () => {
    retryMs = 500;
    setStatus("live", true);
  };
  ws.onmessage = (message) => {
    const data = JSON.parse(String(message.data)) as ServerMessage;
    if (data.type === "run") {
      if (state.run?.id !== data.run.id) {
        state = new DashboardState();
        graph.clear();
      }
      state.run = data.run;
    } else {
      for (const event of data.events) state.apply(event);
    }
    scheduleRender();
  };
  ws.onclose = () => {
    if (socket !== ws) return; // replaced by a newer connection
    setStatus("reconnecting…", false);
    const resumeRun = state.run?.id ?? run;
    setTimeout(() => connect(resumeRun, state.lastEventId), retryMs);
    retryMs = Math.min(retryMs * 2, 8000);
  };
}

async function loadRuns(): Promise<void> {
  const response = await fetch("/api/runs");
  const runs = (await response.json()) as RunInfo[];
  const current = runSelect.value || "latest";
  runSelect.replaceChildren(
    new Option("Latest run (follow)", "latest"),
    ...runs.map((run) => new Option(`${run.id} · ${run.target_branch}`, run.id)),
  );
  runSelect.value = current;
}

runSelect.addEventListener("change", () => {
  state = new DashboardState();
  graph.clear();
  scheduleRender();
  connect(runSelect.value);
});

void loadRuns();
setInterval(() => void loadRuns(), 5000);
connect("latest");
scheduleRender();
