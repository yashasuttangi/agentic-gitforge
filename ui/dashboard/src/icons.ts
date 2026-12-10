// Lucide icons (ISC), imported one by one so the bundle carries only these.

import {
  Bell,
  BellOff,
  Bot,
  Box,
  Braces,
  ChevronRight,
  CircleCheck,
  CircleDot,
  CircleHelp,
  CircleX,
  Coins,
  Cpu,
  FileCode,
  FlaskConical,
  Gavel,
  GitBranch,
  GitCommitHorizontal,
  GitMerge,
  Hourglass,
  LoaderCircle,
  Lock,
  LockOpen,
  MessagesSquare,
  Monitor,
  Moon,
  Pencil,
  Play,
  Radio,
  Send,
  SquareFunction,
  Sun,
  TriangleAlert,
  WifiOff,
  Workflow,
  createElement,
  type IconNode,
} from "lucide";

export const ICONS = {
  alert: TriangleAlert,
  bell: Bell,
  bellOff: BellOff,
  bot: Bot,
  branch: GitBranch,
  check: CircleCheck,
  chevron: ChevronRight,
  class: Box,
  coins: Coins,
  commit: GitCommitHorizontal,
  cpu: Cpu,
  dot: CircleDot,
  file: FileCode,
  function: SquareFunction,
  gavel: Gavel,
  help: CircleHelp,
  hourglass: Hourglass,
  live: Radio,
  lock: Lock,
  merge: GitMerge,
  messages: MessagesSquare,
  method: Braces,
  monitor: Monitor,
  moon: Moon,
  offline: WifiOff,
  pencil: Pencil,
  play: Play,
  send: Send,
  spinner: LoaderCircle,
  sun: Sun,
  test: FlaskConical,
  unlock: LockOpen,
  workflow: Workflow,
  x: CircleX,
} satisfies Record<string, IconNode>;

export type IconName = keyof typeof ICONS;

export function icon(name: IconName, size = 16, cls = ""): SVGElement {
  return createElement(ICONS[name], {
    width: size,
    height: size,
    "stroke-width": 2,
    "aria-hidden": "true",
    class: cls ? `icon ${cls}` : "icon",
  });
}

/** Replace ``<i data-icon="name">`` placeholders in static markup. */
export function hydrateIcons(root: ParentNode): void {
  for (const slot of Array.from(root.querySelectorAll<HTMLElement>("i[data-icon]"))) {
    const name = slot.dataset.icon as IconName;
    if (name in ICONS) slot.replaceWith(icon(name, Number(slot.dataset.size ?? 16), slot.className));
  }
}
