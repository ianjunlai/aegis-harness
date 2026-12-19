import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Lock,
  ShieldCheck,
  Trash2,
  Unlock,
  XCircle,
} from "lucide-react";
import type { RunState, StreamEvent } from "../types/events";

interface GoalGateCardProps {
  runState: RunState;
  events: StreamEvent[];
  onUpdateGoal: (condition: string | null) => Promise<void>;
  onApprovePlan: () => Promise<void>;
}

const GOAL_PRESETS = [
  "pytest exits with code 0",
  "Type check and build succeed with exit_code=0",
  "All reported issues are verified against diffs",
];

export function GoalGateCard({
  runState,
  events,
  onUpdateGoal,
  onApprovePlan,
}: GoalGateCardProps) {
  const [draftCondition, setDraftCondition] = useState("");
  const [busy, setBusy] = useState(false);

  const evaluations = events.filter((ev) => ev.type === "goal_evaluation");
  const goalStatus = runState.goal_status;

  let badgeLabel = "No Goal";
  let badgeClass = "border-slate-700 bg-slate-800/80 text-slate-300";
  if (runState.goal_condition) {
    badgeLabel = "Active Gate";
    badgeClass = "border-sky-500/40 bg-sky-500/15 text-sky-300";
  } else if (goalStatus?.met) {
    badgeLabel = "Achieved";
    badgeClass = "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
  } else if (goalStatus?.failed) {
    badgeLabel = "Failed / Impossible";
    badgeClass = "border-rose-500/40 bg-rose-500/15 text-rose-300";
  }

  const handleSave = async (condition: string | null) => {
    setBusy(true);
    try {
      await onUpdateGoal(condition);
      if (condition) {
        setDraftCondition("");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            Goal Gatekeeper
          </h2>
        </div>
        <span
          className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${badgeClass}`}
        >
          {badgeLabel}
        </span>
      </div>

      {/* Active or most recent goal summary */}
      <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs">
        <div className="text-[11px] text-slate-500">Completion Condition</div>
        <div className="mt-1 font-medium text-slate-100">
          {runState.goal_condition ??
            goalStatus?.condition ??
            "None configured for this run."}
        </div>
        {goalStatus && (
          <div className="mt-2 space-y-1 border-t border-slate-800/80 pt-2 text-[11px] text-slate-400">
            <div>
              Iterations:{" "}
              <span className="font-mono text-slate-200">
                {goalStatus.iterations}
              </span>
              {typeof goalStatus.duration === "number" && (
                <>
                  {" "}
                  · Duration:{" "}
                  <span className="font-mono text-slate-200">
                    {goalStatus.duration.toFixed(1)}s
                  </span>
                </>
              )}
            </div>
            {goalStatus.reason && (
              <div className="text-slate-300">Last: {goalStatus.reason}</div>
            )}
          </div>
        )}
      </div>

      {/* Plan Mode gate status */}
      {runState.plan_mode && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs">
          <div className="flex items-center gap-2 text-amber-200">
            {runState.plan_approved ? (
              <Unlock className="h-3.5 w-3.5 text-emerald-400" />
            ) : (
              <Lock className="h-3.5 w-3.5 text-amber-400" />
            )}
            <span>
              Plan Mode: {runState.plan_approved ? "Approved" : "Write Locked"}
            </span>
          </div>
          {!runState.plan_approved && (
            <button
              type="button"
              onClick={() => void onApprovePlan()}
              className="rounded-md bg-amber-500 px-2.5 py-1 text-[11px] font-semibold text-slate-950 transition hover:bg-amber-400"
            >
              Approve Plan
            </button>
          )}
        </div>
      )}

      {/* Hot-update goal controls */}
      <div className="space-y-2">
        <label className="block text-[11px] font-medium text-slate-400">
          Update Goal Condition
        </label>
        <div className="flex gap-2">
          <input
            type="text"
            value={draftCondition}
            onChange={(e) => setDraftCondition(e.target.value)}
            placeholder="e.g., pytest exits with code 0"
            className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
          />
          <button
            type="button"
            disabled={busy || !draftCondition.trim()}
            onClick={() => void handleSave(draftCondition.trim())}
            className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Set
          </button>
          {runState.goal_condition && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSave(null)}
              title="Clear active goal"
              className="rounded-lg border border-slate-700 bg-slate-900 p-1.5 text-slate-400 transition hover:border-rose-500/50 hover:text-rose-300 disabled:opacity-40"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <div className="flex flex-wrap gap-1.5">
          {GOAL_PRESETS.map((preset) => (
            <button
              key={preset}
              type="button"
              onClick={() => setDraftCondition(preset)}
              className="rounded border border-slate-800 bg-slate-950/70 px-2 py-0.5 text-[10px] text-slate-400 transition hover:border-slate-600 hover:text-slate-200"
            >
              {preset}
            </button>
          ))}
        </div>
      </div>

      {/* Independent evaluator verdict history */}
      <div>
        <div className="mb-2 text-[11px] font-medium text-slate-400">
          Evaluator Decisions ({evaluations.length})
        </div>
        {evaluations.length === 0 ? (
          <p className="text-[11px] text-slate-500">
            No exit-boundary evaluations triggered yet.
          </p>
        ) : (
          <div className="space-y-2">
            {evaluations.map((ev) => {
              const action = String(ev.action ?? "");
              const isOk = action === "achieved" || action === "allow";
              const isErr =
                action === "block" || action === "failed" || action === "error";
              return (
                <div
                  key={ev.seq}
                  className="flex items-start gap-2 rounded-lg border border-slate-800/80 bg-slate-950/60 p-2.5 text-xs"
                >
                  {isOk ? (
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  ) : isErr ? (
                    <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                  ) : (
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                  )}
                  <div className="min-w-0 flex-1">
                    <span className="font-mono text-[11px] font-semibold uppercase text-slate-200">
                      {action}
                    </span>
                    <p className="mt-0.5 text-[11px] text-slate-400">
                      {String(ev.reason ?? "")}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}