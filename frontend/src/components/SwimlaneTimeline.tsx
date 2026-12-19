import { useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Workflow,
  Zap,
} from "lucide-react";
import type { StreamEvent } from "../types/events";

interface SwimlaneTimelineProps {
  events: StreamEvent[];
}

type LaneFilter = "all" | "coordinator" | "workflow" | "goal" | "approval";

function classifyLane(ev: StreamEvent): Exclude<LaneFilter, "all"> | "system" {
  switch (ev.type) {
    case "agent_turn":
      return "coordinator";
    case "workflow_event":
    case "workflow_progress":
      return "workflow";
    case "goal_evaluation":
    case "goal_status":
      return "goal";
    case "approval_required":
    case "approval_resolved":
      return "approval";
    default:
      return "system";
  }
}

function formatTime(ts: number): string {
  const date = new Date(ts * 1000);
  return date.toLocaleTimeString([], {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function SwimlaneTimeline({ events }: SwimlaneTimelineProps) {
  const [filter, setFilter] = useState<LaneFilter>("all");

  // Filter out noisy low-level metric ticks from the readable event timeline
  const timelineEvents = events.filter(
    (ev) => ev.type !== "metrics_updated" && ev.type !== "task_dag_updated"
  );

  const counts = {
    coordinator: timelineEvents.filter((e) => classifyLane(e) === "coordinator")
      .length,
    workflow: timelineEvents.filter((e) => classifyLane(e) === "workflow")
      .length,
    goal: timelineEvents.filter((e) => classifyLane(e) === "goal").length,
    approval: timelineEvents.filter((e) => classifyLane(e) === "approval")
      .length,
  };

  const visibleEvents =
    filter === "all"
      ? timelineEvents
      : timelineEvents.filter((ev) => classifyLane(ev) === filter);

  const filterTabs: { id: LaneFilter; label: string; count: number }[] = [
    { id: "all", label: "All", count: timelineEvents.length },
    { id: "coordinator", label: "Coordinator", count: counts.coordinator },
    { id: "workflow", label: "Workflow", count: counts.workflow },
    { id: "goal", label: "Goal Gate", count: counts.goal },
    { id: "approval", label: "Approvals", count: counts.approval },
  ];

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-violet-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            Execution Swimlane Timeline
          </h2>
        </div>

        <div className="flex flex-wrap gap-1">
          {filterTabs.map((tab) => {
            const active = filter === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setFilter(tab.id)}
                className={`rounded-md px-2 py-1 text-[11px] font-medium transition-colors ${
                  active
                    ? "bg-slate-700 text-slate-100"
                    : "bg-slate-950/60 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                {tab.label} ({tab.count})
              </button>
            );
          })}
        </div>
      </div>

      {/* Compact lane count overview */}
      <div className="mb-3 grid grid-cols-3 gap-2">
        <div className="rounded-lg border border-sky-500/20 bg-sky-500/5 px-3 py-1.5 text-xs">
          <span className="text-sky-300">Agent Turns:</span>{" "}
          <span className="font-mono font-semibold text-slate-100">
            {counts.coordinator}
          </span>
        </div>
        <div className="rounded-lg border border-violet-500/20 bg-violet-500/5 px-3 py-1.5 text-xs">
          <span className="text-violet-300">Workflow Steps:</span>{" "}
          <span className="font-mono font-semibold text-slate-100">
            {counts.workflow}
          </span>
        </div>
        <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/5 px-3 py-1.5 text-xs">
          <span className="text-emerald-300">Goal Checks:</span>{" "}
          <span className="font-mono font-semibold text-slate-100">
            {counts.goal}
          </span>
        </div>
      </div>

      {visibleEvents.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/40 px-4 py-8 text-center text-xs text-slate-500">
          Waiting for execution events on this lane...
        </div>
      ) : (
        <div className="max-h-[460px] space-y-2 overflow-y-auto pr-1">
          {visibleEvents.map((ev) => (
            <EventRow key={ev.seq} event={ev} />
          ))}
        </div>
      )}
    </section>
  );
}

function EventRow({ event }: { event: StreamEvent }) {
  const timeLabel = formatTime(event.ts);

  if (event.type === "agent_turn") {
    const toolCalls = Array.isArray(event.tool_calls)
      ? (event.tool_calls as string[])
      : [];
    const text = String(event.text ?? "");
    return (
      <div className="rounded-lg border border-sky-500/25 bg-sky-500/5 p-3">
        <div className="flex items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-medium text-sky-300">
            <Bot className="h-3.5 w-3.5" />
            <span>Coordinator Turn #{String(event.turn ?? "?")}</span>
          </div>
          <span className="font-mono text-[10px] text-slate-500">
            {timeLabel} · {Number(event.total_tokens ?? 0).toLocaleString()} tok
          </span>
        </div>
        {text && (
          <p className="mt-1.5 whitespace-pre-wrap text-xs text-slate-200">
            {text}
          </p>
        )}
        {toolCalls.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {toolCalls.map((tool, idx) => (
              <span
                key={`${tool}-${idx}`}
                className="inline-flex items-center gap-1 rounded bg-slate-950/80 px-2 py-0.5 font-mono text-[10px] text-sky-200"
              >
                <Terminal className="h-2.5 w-2.5" />
                {tool}
              </span>
            ))}
          </div>
        )}
      </div>
    );
  }

  if (event.type === "workflow_progress" || event.type === "workflow_event") {
    const progress = (event.progress as Record<string, unknown> | undefined) ?? {};
    const pType = String(progress.type ?? event.name ?? event.type);
    const status = String(progress.status ?? event.status ?? "");
    const isCached = status === "cached";
    const label = String(
      progress.label ?? progress.title ?? progress.message ?? event.workflow ?? ""
    );

    return (
      <div className="rounded-lg border border-violet-500/25 bg-violet-500/5 p-3">
        <div className="flex items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-medium text-violet-300">
            <Workflow className="h-3.5 w-3.5" />
            <span className="font-mono">{pType}</span>
            {status && (
              <span
                className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                  isCached
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "bg-violet-500/20 text-violet-200"
                }`}
              >
                {status}
              </span>
            )}
          </div>
          <span className="font-mono text-[10px] text-slate-500">
            {timeLabel}
          </span>
        </div>
        {label && (
          <p className="mt-1 font-mono text-[11px] text-slate-300">
            {progress.phase ? `[${String(progress.phase)}] ` : ""}
            {label}
          </p>
        )}
      </div>
    );
  }

  if (event.type === "goal_evaluation") {
    const action = String(event.action ?? "");
    const isPositive = action === "achieved" || action === "allow";
    const isBlock = action === "block" || action === "failed" || action === "error";
    const tone = isPositive
      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
      : isBlock
        ? "border-rose-500/30 bg-rose-500/10 text-rose-300"
        : "border-amber-500/30 bg-amber-500/10 text-amber-300";

    return (
      <div className={`rounded-lg border p-3 ${tone}`}>
        <div className="flex items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-semibold">
            {isPositive ? (
              <ShieldCheck className="h-3.5 w-3.5" />
            ) : (
              <ShieldAlert className="h-3.5 w-3.5" />
            )}
            <span>Goal Verdict: {action.toUpperCase()}</span>
          </div>
          <span className="font-mono text-[10px] opacity-70">{timeLabel}</span>
        </div>
        {Boolean(event.reason) && (
          <p className="mt-1 text-xs text-slate-200">{String(event.reason)}</p>
        )}
      </div>
    );
  }

  if (event.type === "goal_status") {
    const goal = (event.goal as Record<string, unknown> | undefined) ?? {};
    return (
      <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs">
        <div className="flex items-center justify-between text-slate-300">
          <span className="font-mono text-[11px] text-slate-400">
            goal_status · {goal.met ? "met" : goal.failed ? "failed" : goal.active ? "active" : "closed"}
          </span>
          <span className="font-mono text-[10px] text-slate-500">{timeLabel}</span>
        </div>
        {Boolean(goal.reason) && (
          <p className="mt-0.5 text-[11px] text-slate-400">{String(goal.reason)}</p>
        )}
      </div>
    );
  }

  if (event.type === "approval_required" || event.type === "approval_resolved") {
    const resolved = event.type === "approval_resolved";
    const approved = Boolean(event.approved);
    return (
      <div
        className={`rounded-lg border px-3 py-2.5 text-xs ${
          !resolved
            ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
            : approved
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
              : "border-rose-500/30 bg-rose-500/10 text-rose-200"
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 font-medium">
            {resolved && approved ? (
              <CheckCircle2 className="h-3.5 w-3.5" />
            ) : (
              <ShieldAlert className="h-3.5 w-3.5" />
            )}
            {resolved
              ? `Approval ${approved ? "Approved" : "Denied"} (${String(event.approval_id ?? "")})`
              : `Approval Required: ${String(event.tool_name ?? "")}`}
          </span>
          <span className="font-mono text-[10px] opacity-70">{timeLabel}</span>
        </div>
        {Boolean(event.reason ?? event.comment) && (
          <p className="mt-1 text-[11px] text-slate-200">
            {String(event.reason ?? event.comment)}
          </p>
        )}
      </div>
    );
  }

  // System lifecycle events: run_started, run_resumed, run_finished, run_failed
  return (
    <div className="flex items-start justify-between gap-3 rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-xs">
      <div className="flex items-start gap-2">
        <Zap className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-400" />
        <div>
          <span className="font-mono font-medium text-slate-200">
            {event.type}
          </span>
          {Boolean(event.status) && (
            <span className="ml-2 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
              {String(event.status)}
            </span>
          )}
          {Boolean(event.reason ?? event.error ?? event.prompt) && (
            <p className="mt-0.5 text-[11px] text-slate-400">
              {String(event.reason ?? event.error ?? event.prompt)}
            </p>
          )}
        </div>
      </div>
      <span className="shrink-0 font-mono text-[10px] text-slate-500">
        {timeLabel}
      </span>
    </div>
  );
}