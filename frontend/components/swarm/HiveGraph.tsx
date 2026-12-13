"use client";

import { useEffect, useMemo, useRef } from "react";
import type { SwarmMessage } from "@/lib/types";
import { ACTIVITY, ROLE_COLOR, initials } from "./parts";
import { roleOf, type AgentState, type SwarmSnapshot } from "./model";

const CX = 380;
const CY = 340;
const MARGIN = 8;
const R = 122; // hexagon radius (flat-top)
const STEP = Math.sqrt(3) * R + 10; // centre-to-centre distance of neighbouring cells
const BADGE = 17;

// Neighbouring cells of a flat-top hexagon sit at 30° + k·60°. SVG y grows downward.
const SLOT = { top: 270, topRight: 330, bottomRight: 30, bottom: 90, bottomLeft: 150, topLeft: 210 } as const;
const POD_SLOTS = [SLOT.topLeft, SLOT.topRight, SLOT.bottomLeft, SLOT.bottomRight];
// Human review and Integration take the free cells, so few pods give a compact, wide hive.
const REVIEW_SLOTS = [SLOT.bottomLeft, SLOT.top];
const INTEGRATION_SLOTS = [SLOT.bottomRight, SLOT.bottom];
const REVIEW = "@human-review";
const INTEGRATION = "@integration";

type Point = { x: number; y: number };

function cell(angle: number | null): Point {
  if (angle === null) return { x: CX, y: CY };
  const a = (angle * Math.PI) / 180;
  return { x: CX + STEP * Math.cos(a), y: CY + STEP * Math.sin(a) };
}

function hexPoints(c: Point, r: number): string {
  return Array.from({ length: 6 }, (_, i) => {
    const a = (Math.PI / 3) * i;
    return `${(c.x + r * Math.cos(a)).toFixed(1)},${(c.y + r * Math.sin(a)).toFixed(1)}`;
  }).join(" ");
}

/** Curved path from a to b, trimmed so it starts and ends at the badges' rims. */
function curve(a: Point, b: Point, bend = 0.18, trim = BADGE + 4): string {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const ux = dx / len;
  const uy = dy / len;
  const s = { x: a.x + ux * trim, y: a.y + uy * trim };
  const e = { x: b.x - ux * trim, y: b.y - uy * trim };
  const c = { x: (s.x + e.x) / 2 - uy * len * bend, y: (s.y + e.y) / 2 + ux * len * bend };
  return `M${s.x.toFixed(1)},${s.y.toFixed(1)} Q${c.x.toFixed(1)},${c.y.toFixed(1)} ${e.x.toFixed(1)},${e.y.toFixed(1)}`;
}

interface Layout {
  positions: Map<string, Point>;
  pods: { pod: number; center: Point; agents: AgentState[] }[];
  review: Point;
  integration: Point;
  viewBox: string;
}

function layout(snapshot: SwarmSnapshot): Layout {
  const positions = new Map<string, Point>();
  const center = cell(null);
  positions.set("Coordinator", { x: center.x, y: center.y - 8 });

  const podIds = [...new Set(snapshot.agents.map((a) => a.pod).filter((p): p is number => p !== null))].sort((a, b) => a - b);
  const used = new Set<number>(POD_SLOTS.slice(0, Math.max(1, Math.min(podIds.length, POD_SLOTS.length))));
  const pods = podIds.slice(0, POD_SLOTS.length).map((pod, i) => {
    const c = cell(POD_SLOTS[i]);
    const agents = snapshot.agents.filter((a) => a.pod === pod);
    const workers = agents.filter((a) => a.role === "worker");
    const verifier = agents.find((a) => a.role === "verifier");
    workers.forEach((w, j) => {
      const spread = workers.length === 1 ? 0 : j === 0 ? -42 : 42;
      positions.set(w.name, { x: c.x + spread, y: c.y - 8 });
    });
    if (verifier) positions.set(verifier.name, { x: c.x, y: c.y + 56 });
    return { pod, center: c, agents };
  });

  const reviewSlot = REVIEW_SLOTS.find((a) => !used.has(a)) ?? SLOT.top;
  used.add(reviewSlot);
  const integrationSlot = INTEGRATION_SLOTS.find((a) => !used.has(a)) ?? SLOT.bottom;
  used.add(integrationSlot);
  const review = cell(reviewSlot);
  const integration = cell(integrationSlot);
  positions.set(REVIEW, { x: review.x, y: review.y + 10 });
  positions.set(INTEGRATION, { x: integration.x, y: integration.y - 4 });
  // Fit the view to the cells in use.
  const centers = [center, ...[...used].map((a) => cell(a))];
  const hh = (Math.sqrt(3) / 2) * R;
  const x0 = Math.min(...centers.map((c) => c.x)) - R - MARGIN;
  const x1 = Math.max(...centers.map((c) => c.x)) + R + MARGIN;
  const y0 = Math.min(...centers.map((c) => c.y)) - hh - MARGIN;
  const y1 = Math.max(...centers.map((c) => c.y)) + hh - MARGIN + 2 * MARGIN;
  const viewBox = `${x0.toFixed(0)} ${y0.toFixed(0)} ${(x1 - x0).toFixed(0)} ${(y1 - y0).toFixed(0)}`;
  return { positions, pods, review, integration, viewBox };
}

/** Where a post goes in the graph: from its author to everyone it tags (and to the hexes it touches). */
function routes(message: SwarmMessage): [string, string][] {
  const out: [string, string][] = message.mentions.map((m) => [message.author, m]);
  if (message.kind === "integration") out.push([message.author, INTEGRATION]);
  if (message.kind === "escalation" || message.status === "ESCALATED") out.push(["Coordinator", REVIEW]);
  if (message.kind === "summary") out.push([message.author, REVIEW]);
  return out;
}

interface HiveGraphProps {
  snapshot: SwarmSnapshot;
  recent: SwarmMessage[]; // the current post last
  selectedAgent: string | null;
  onSelectAgent: (name: string) => void;
  animate: boolean;
}

export function HiveGraph({ snapshot, recent, selectedAgent, onSelectAgent, animate }: HiveGraphProps) {
  const L = useMemo(() => layout(snapshot), [snapshot]);
  const tasksDone = snapshot.tasks.filter((t) => t.status === "DONE").length;
  const total = snapshot.tasks.length || snapshot.plan?.tasks.length || 0;
  const current = recent[recent.length - 1];

  const podTasks = (pod: number) => snapshot.tasks.filter((t) => t.verifier && Number(t.verifier.split("-")[1]) === pod);

  return (
    <svg viewBox={L.viewBox} className="h-auto max-h-[600px] w-full" role="img" aria-label="Swarm hive graph">
      <defs>
        <marker id="hive-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#8a8d95" />
        </marker>
      </defs>

      {/* Cells */}
      <Cell
        center={cell(null)}
        title="Coordinator"
        subtitle={total ? `${tasksDone} of ${total} done` : "planning"}
        tone={snapshot.finished && snapshot.escalated.length === 0 ? "done" : "active"}
        titleY={-62}
        subtitleY={-44}
      />
      {L.pods.map(({ pod, center, agents }) => {
        const tasks = podTasks(pod);
        const done = tasks.filter((t) => t.status === "DONE").length;
        const escalated = tasks.some((t) => t.status === "ESCALATED");
        const allDone = tasks.length > 0 && done === tasks.length;
        return (
          <Cell
            key={pod}
            center={center}
            title={`Pod ${pod}`}
            subtitle={`${done}/${tasks.length} · ${agents.filter((a) => a.role === "worker").length} workers`}
            tone={escalated ? "alert" : allDone ? "done" : agents.some((a) => a.activity !== "idle") ? "active" : "idle"}
            titleY={-86}
          />
        );
      })}
      <Cell
        center={L.review}
        title="Human review"
        subtitle={snapshot.escalated.length ? `${snapshot.escalated.join(", ")} escalated` : "nothing escalated"}
        tone={snapshot.escalated.length ? "alert" : "idle"}
        subtitleY={50}
      />
      <Cell
        center={L.integration}
        title="Integration"
        subtitle={
          snapshot.integration.replay
            ? summarizeReplay(snapshot.integration.replay)
            : snapshot.integration.candidate
              ? "branches merged · replaying"
              : `${tasksDone}/${total || "–"} branches ready`
        }
        tone={snapshot.integration.done ? "done" : snapshot.integration.candidate ? "active" : "idle"}
        titleY={-86}
        subtitleY={-66}
      />

      {/* Station glyphs for the two non-agent cells */}
      <Station at={L.positions.get(REVIEW)!} glyph="alert" color={snapshot.escalated.length ? "var(--color-st-urgent)" : "#4a4d54"} />
      <Station at={L.positions.get(INTEGRATION)!} glyph="merge" color={snapshot.integration.done ? "var(--color-st-done)" : "#4a4d54"} />

      {/* Waiting-on edges */}
      {snapshot.waiting.map(([a, b]) => {
        const pa = L.positions.get(a);
        const pb = L.positions.get(b);
        if (!pa || !pb) return null;
        return (
          <path
            key={`w-${a}-${b}`}
            d={curve(pa, pb, -0.12)}
            fill="none"
            stroke="var(--color-st-progress)"
            strokeOpacity={0.6}
            strokeWidth={1.4}
            strokeDasharray="5 5"
            className={animate ? "swarm-dash" : undefined}
          />
        );
      })}

      {/* Recent posts: the current one brightest, with a packet travelling along it */}
      {recent.map((m, i) => {
        const staleness = recent.length - 1 - i;
        const color = ROLE_COLOR[roleOf(m.author)].solid;
        return routes(m).map(([a, b]) => {
          const pa = L.positions.get(a);
          const pb = L.positions.get(b);
          if (!pa || !pb || a === b) return null;
          const d = curve(pa, pb);
          return (
            <g key={`m-${m.id}-${b}`} opacity={staleness === 0 ? 1 : 0.35 / staleness}>
              <path d={d} fill="none" stroke={color} strokeWidth={staleness === 0 ? 2 : 1.4} markerEnd="url(#hive-arrow)" />
              {staleness === 0 && animate && (
                <Packet path={d} color={color} />
              )}
            </g>
          );
        });
      })}

      {/* Agents */}
      {snapshot.agents.map((agent) => {
        const at = L.positions.get(agent.name);
        if (!at) return null;
        const speaking = current?.author === agent.name;
        const tagged = current?.mentions.includes(agent.name) ?? false;
        return (
          <AgentNode
            key={agent.name}
            agent={agent}
            at={at}
            speaking={speaking}
            tagged={tagged}
            selected={selectedAgent === agent.name}
            onClick={() => onSelectAgent(agent.name)}
            animate={animate}
          />
        );
      })}
    </svg>
  );
}

function summarizeReplay(text: string): string {
  const m = text.match(/(\d+)\/(\d+) matched/);
  return m ? `replay ${m[1]}/${m[2]} matched` : "replay finished";
}

const TONE = {
  idle: { fill: "#131417", stroke: "rgb(255 255 255 / 0.06)", title: "#6c6f77" },
  active: { fill: "#16171b", stroke: "rgb(255 255 255 / 0.11)", title: "#eeeef0" },
  done: { fill: "#15162a", stroke: "#7079e0", title: "#eeeef0" },
  alert: { fill: "#1f1416", stroke: "#ef5f5f", title: "#ffc4c4" },
};

function Cell({
  center,
  title,
  subtitle,
  tone,
  titleY = -78,
  subtitleY,
}: {
  center: Point;
  title: string;
  subtitle: string;
  tone: keyof typeof TONE;
  titleY?: number;
  subtitleY?: number;
}) {
  const t = TONE[tone];
  return (
    <g>
      <polygon
        points={hexPoints(center, R)}
        fill={t.fill}
        stroke={t.stroke}
        strokeWidth={tone === "done" || tone === "alert" ? 1.5 : 1}
        strokeLinejoin="round"
      />
      <text x={center.x} y={center.y + titleY} textAnchor="middle" fill={t.title} fontSize={13} fontWeight={500}>
        {title}
      </text>
      <text
        x={center.x}
        y={center.y + (subtitleY ?? titleY + 18)}
        textAnchor="middle"
        fill="#6c6f77"
        fontSize={11}
      >
        {subtitle.length > 30 ? `${subtitle.slice(0, 29)}…` : subtitle}
      </text>
    </g>
  );
}

/** A dot that travels once along a post's line. SVG animations added after load would start in the
 * past, so each one is started when it mounts, and stays hidden until then. */
function Packet({ path, color }: { path: string; color: string }) {
  const circle = useRef<SVGCircleElement>(null);
  const motion = useRef<SVGAnimateMotionElement>(null);
  useEffect(() => {
    motion.current?.beginElement();
    circle.current?.setAttribute("visibility", "visible");
  }, [path]);
  return (
    <circle ref={circle} r={4} fill={color} visibility="hidden">
      <animateMotion ref={motion} dur="0.9s" begin="indefinite" fill="freeze" path={path} />
    </circle>
  );
}

function Station({ at, glyph, color }: { at: Point; glyph: "alert" | "merge"; color: string }) {
  return (
    <g>
      <circle cx={at.x} cy={at.y} r={BADGE - 2} fill="#1b1c20" stroke={color} strokeWidth={1.2} />
      {glyph === "alert" ? (
        <text x={at.x} y={at.y + 5} textAnchor="middle" fill={color} fontSize={15} fontWeight={700}>
          !
        </text>
      ) : (
        <path
          d={`M${at.x - 6},${at.y - 8} L${at.x - 6},${at.y - 2} Q${at.x - 6},${at.y + 2} ${at.x},${at.y + 3} M${at.x + 6},${at.y - 8} L${at.x + 6},${at.y - 2} Q${at.x + 6},${at.y + 2} ${at.x},${at.y + 3} L${at.x},${at.y + 9}`}
          fill="none"
          stroke={color}
          strokeWidth={1.8}
          strokeLinecap="round"
        />
      )}
    </g>
  );
}

function AgentNode({
  agent,
  at,
  speaking,
  tagged,
  selected,
  onClick,
  animate,
}: {
  agent: AgentState;
  at: Point;
  speaking: boolean;
  tagged: boolean;
  selected: boolean;
  onClick: () => void;
  animate: boolean;
}) {
  const c = ROLE_COLOR[agent.role];
  const ring = ACTIVITY[agent.activity].color;
  const busy = agent.activity === "working" || agent.activity === "reviewing";
  const ringed = agent.activity !== "idle" && agent.activity !== "waiting";
  return (
    <g
      onClick={onClick}
      className="cursor-pointer"
      role="button"
      aria-label={`${agent.name}, ${ACTIVITY[agent.activity].label}`}
      opacity={agent.activity === "idle" && !speaking && !tagged ? 0.5 : 1}
    >
      {(speaking || selected) && (
        <circle cx={at.x} cy={at.y} r={BADGE + 7} fill="none" stroke={selected ? "#eeeef0" : c.solid} strokeOpacity={0.55} strokeWidth={1.2} />
      )}
      {busy && animate && (
        <circle cx={at.x} cy={at.y} r={BADGE + 4} fill="none" stroke={ring} strokeWidth={1.5} className="soft-pulse" />
      )}
      {ringed && <circle cx={at.x} cy={at.y} r={BADGE + 2.5} fill="none" stroke={ring} strokeWidth={1.5} />}
      <circle cx={at.x} cy={at.y} r={BADGE} fill={c.solid} />
      <text x={at.x} y={at.y + 4} textAnchor="middle" fill="#ffffff" fillOpacity={0.95} fontSize={11} fontWeight={600}>
        {initials(agent.name)}
      </text>
      {agent.activity === "done" && <Corner at={at} kind="done" />}
      {agent.activity === "escalated" && <Corner at={at} kind="urgent" />}
      {agent.role !== "coordinator" && (
        <text x={at.x} y={at.y + BADGE + 15} textAnchor="middle" fill={tagged ? "#eeeef0" : "#8a8d95"} fontSize={11}>
          {agent.name}
        </text>
      )}
    </g>
  );
}

/** A small status icon on the avatar's corner. */
function Corner({ at, kind }: { at: Point; kind: "done" | "urgent" }) {
  const x = at.x + 13;
  const y = at.y - 13;
  return kind === "done" ? (
    <g>
      <circle cx={x} cy={y} r={6.5} fill="#7079e0" stroke="#0f1012" strokeWidth={1.5} />
      <path d={`M${x - 2.6},${y + 0.2} L${x - 0.8},${y + 2} L${x + 2.8},${y - 1.8}`} fill="none" stroke="#0f1012" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" />
    </g>
  ) : (
    <g>
      <rect x={x - 6} y={y - 6} width={12} height={12} rx={3} fill="#ef5f5f" stroke="#0f1012" strokeWidth={1.5} />
      <path d={`M${x},${y - 3} L${x},${y + 0.8}`} stroke="#0f1012" strokeWidth={1.6} strokeLinecap="round" />
      <circle cx={x} cy={y + 3} r={0.9} fill="#0f1012" />
    </g>
  );
}
