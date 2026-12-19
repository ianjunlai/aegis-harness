import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import {
  Activity,
  History,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  Shield,
  Sparkles,
  Terminal,
} from "lucide-react";
import { apiClient } from "./api/client";
import { ApprovalModal } from "./components/ApprovalModal";
import { GoalGateCard } from "./components/GoalGateCard";
import { RouterLedgerBar } from "./components/RouterLedgerBar";
import { SwimlaneTimeline } from "./components/SwimlaneTimeline";
import { TaskDagPanel } from "./components/TaskDagPanel";
import { useRunStream } from "./hooks/useRunStream";
import type { RunSummary } from "./types/events";

function statusBadgeClass(status: string): string {
  switch (status) {
    case "achieved":
    case "allow":
    case "completed":
      return "border-emerald-500/30 bg-emerald-500/15 text-emerald-300";
    case "running":
      return "border-sky-500/30 bg-sky-500/15 text-sky-300";
    case "waiting_approval":
    case "defer":
    case "limit":
      return "border-amber-500/30 bg-amber-500/15 text-amber-300";
    case "error":
    case "failed":
    case "block":
      return "border-rose-500/30 bg-rose-500/15 text-rose-300";
    default:
      return "border-slate-700 bg-slate-800 text-slate-300";
  }
}

export function App() {
  const [health, setHealth] = useState<{ status: string; app_mode: string } | null>(
    null
  );
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [reconnectToken, setReconnectToken] = useState(0);

  // Composer form state
  const [prompt, setPrompt] = useState("");
  const [workdir, setWorkdir] = useState("");
  const [goalCondition, setGoalCondition] = useState(
    "Verify solution and report exit_code=0"
  );
  const [planMode, setPlanMode] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const { runState, events, connected, error, refreshState } = useRunStream(
    selectedRunId,
    reconnectToken
  );

  const loadSidebarData = useCallback(async () => {
    try {
      const [healthRes, runsRes] = await Promise.all([
        apiClient.health(),
        apiClient.listRuns(30),
      ]);
      setHealth(healthRes);
      setRuns(runsRes.runs);
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Failed to reach backend API."
      );
    }
  }, []);

  useEffect(() => {
    void loadSidebarData();
  }, [loadSidebarData]);

  // Refresh sidebar statuses when active run reaches a terminal status
  useEffect(() => {
    if (
      runState &&
      ["achieved", "allow", "failed", "error", "limit", "max_turns"].includes(
        runState.status
      )
    ) {
      void loadSidebarData();
    }
  }, [runState?.status, loadSidebarData]);

  const handleCreateRun = async (event: FormEvent) => {
    event.preventDefault();
    if (!prompt.trim()) return;
    setSubmitting(true);
    setActionError(null);
    try {
      const created = await apiClient.createRun({
        prompt: prompt.trim(),
        workdir: workdir.trim() || undefined,
        goal_condition: goalCondition.trim() || null,
        plan_mode: planMode,
      });
      setPrompt("");
      setSelectedRunId(created.run_id);
      setReconnectToken((prev) => prev + 1);
      await loadSidebarData();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleResumeRun = async (targetRunId: string) => {
    setActionError(null);
    try {
      await apiClient.resumeRun(targetRunId);
      setSelectedRunId(targetRunId);
      setReconnectToken((prev) => prev + 1);
      await loadSidebarData();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleApproveDecision = async (
    approvalId: string,
    approved: boolean,
    comment: string
  ) => {
    if (!selectedRunId) return;
    setActionError(null);
    try {
      await apiClient.approve(selectedRunId, approvalId, approved, comment);
      await refreshState();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleUpdateGoal = async (condition: string | null) => {
    if (!selectedRunId) return;
    setActionError(null);
    try {
      await apiClient.updateGoal(selectedRunId, condition);
      await refreshState();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
  };

  const fillDemoPrompt = () => {
    setPrompt(
      "Audit the repository changes using the Workflow tool and verify the checks exit with code 0."
    );
    setGoalCondition("Verification command finishes with exit_code=0");
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <div className="mx-auto flex min-h-screen max-w-[1600px] flex-col lg:flex-row">
        {/* Left Control Sidebar */}
        <aside className="flex w-full flex-col gap-5 border-b border-slate-800 bg-slate-950/95 p-4 lg:w-80 lg:shrink-0 lg:border-r lg:border-b-0">
          {/* Header & Health */}
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="rounded-lg bg-sky-500/15 p-2 text-sky-400">
                <Shield className="h-5 w-5" />
              </div>
              <div>
                <h1 className="text-sm font-semibold tracking-tight text-slate-100">
                  AegisHarness
                </h1>
                <p className="text-[11px] text-slate-400">
                  Agent Runtime Workbench
                </p>
              </div>
            </div>
            <div className="flex flex-col items-end gap-1">
              <span
                className={`rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${
                  health
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                    : "border-rose-500/30 bg-rose-500/10 text-rose-300"
                }`}
              >
                {health ? health.app_mode : "offline"}
              </span>
              {selectedRunId && (
                <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      connected ? "bg-emerald-400" : "bg-slate-600"
                    }`}
                  />
                  {connected ? "SSE Live" : "SSE Idle"}
                </span>
              )}
            </div>
          </div>

          {/* New Run Composer */}
          <form
            onSubmit={(e) => void handleCreateRun(e)}
            className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/70 p-3.5"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">
                Launch New Run
              </span>
              <button
                type="button"
                onClick={fillDemoPrompt}
                className="inline-flex items-center gap-1 text-[10px] text-sky-400 hover:text-sky-300"
              >
                <Sparkles className="h-3 w-3" />
                Demo Prompt
              </button>
            </div>

            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Describe the engineering task..."
              className="w-full resize-none rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
            />

            <div>
              <label className="mb-1 block text-[10px] font-medium text-slate-400">
                Goal Condition (optional verification gate)
              </label>
              <input
                type="text"
                value={goalCondition}
                onChange={(e) => setGoalCondition(e.target.value)}
                placeholder="e.g., pytest exits with code 0"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1 block text-[10px] font-medium text-slate-400">
                Workspace Path (optional)
              </label>
              <input
                type="text"
                value={workdir}
                onChange={(e) => setWorkdir(e.target.value)}
                placeholder="Defaults to backend PROJECT_ROOT"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <label className="flex cursor-pointer items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-2 text-xs">
              <span className="text-slate-300">Plan Mode (lock writes)</span>
              <input
                type="checkbox"
                checked={planMode}
                onChange={(e) => setPlanMode(e.target.checked)}
                className="h-3.5 w-3.5 accent-sky-500"
              />
            </label>

            <button
              type="submit"
              disabled={submitting || !prompt.trim()}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" />
              {submitting ? "Starting..." : "Start Run"}
            </button>
          </form>

          {/* Recent Runs History */}
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
                <History className="h-3.5 w-3.5 text-slate-400" />
                <span>Recent Runs ({runs.length})</span>
              </div>
              <button
                type="button"
                onClick={() => void loadSidebarData()}
                title="Refresh run history"
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="flex-1 space-y-1.5 overflow-y-auto pr-1">
              {runs.length === 0 ? (
                <p className="rounded-lg border border-dashed border-slate-800 px-3 py-4 text-center text-[11px] text-slate-500">
                  No runs recorded yet.
                </p>
              ) : (
                runs.map((run) => {
                  const selected = run.run_id === selectedRunId;
                  return (
                    <button
                      key={run.run_id}
                      type="button"
                      onClick={() => {
                        setActionError(null);
                        setSelectedRunId(run.run_id);
                      }}
                      className={`w-full rounded-lg border p-2.5 text-left transition ${
                        selected
                          ? "border-sky-500/50 bg-sky-500/10"
                          : "border-slate-800/90 bg-slate-900/50 hover:border-slate-700 hover:bg-slate-900"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-[10px] text-slate-400">
                          {run.run_id}
                        </span>
                        <span
                          className={`rounded-full border px-1.5 py-0.5 font-mono text-[9px] uppercase ${statusBadgeClass(run.status)}`}
                        >
                          {run.status}
                        </span>
                      </div>
                      <p className="mt-1 line-clamp-2 text-xs text-slate-200">
                        {run.prompt}
                      </p>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </aside>

        {/* Main Observability Workspace */}
        <main className="flex-1 space-y-4 overflow-x-hidden p-4 lg:p-6">
          {(actionError || error) && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
              {actionError ?? error}
            </div>
          )}

          {!selectedRunId || !runState ? (
            <div className="flex h-full min-h-[420px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-8 text-center">
              <div className="rounded-2xl bg-slate-900 p-4 text-sky-400">
                <Activity className="h-8 w-8" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-slate-100">
                Select or launch a run to inspect live execution
              </h2>
              <p className="mt-1.5 max-w-md text-xs text-slate-400">
                AegisHarness streams Task DAG mutations, parallel workflow
                steps, goal evaluations, and tiered routing metrics over SSE.
              </p>
              <button
                type="button"
                onClick={fillDemoPrompt}
                className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-2 text-xs font-medium text-white transition hover:bg-sky-500"
              >
                <Play className="h-3.5 w-3.5" />
                Load Demo Prompt
              </button>
            </div>
          ) : (
            <>
              {/* Active Run Header */}
              <header className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-4 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs text-slate-400">
                      {runState.run_id}
                    </span>
                    <span
                      className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-medium uppercase ${statusBadgeClass(runState.status)}`}
                    >
                      {runState.status}
                    </span>
                  </div>
                  <h2 className="mt-1.5 text-sm font-semibold text-slate-100">
                    {runState.prompt}
                  </h2>
                  <p className="mt-1 truncate font-mono text-[11px] text-slate-500">
                    workdir: {runState.workdir}
                  </p>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void refreshState()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-300 transition hover:bg-slate-800"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Refresh
                  </button>
                  <button
                    type="button"
                    disabled={runState.status === "running"}
                    onClick={() => void handleResumeRun(runState.run_id)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs font-medium text-sky-200 transition hover:bg-sky-500/25 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Resume
                  </button>
                </div>
              </header>

              {/* Routing & Context Metrics Ledger */}
              <RouterLedgerBar
                ledger={runState.ledger}
                compactionCount={runState.compaction_count}
                messageCount={runState.message_count}
                events={events}
              />

              {/* Main 2-Column Observability Grid */}
              <div className="grid gap-4 xl:grid-cols-12">
                <div className="space-y-4 xl:col-span-8">
                  <TaskDagPanel tasks={runState.tasks} />
                  <SwimlaneTimeline events={events} />
                </div>

                <div className="space-y-4 xl:col-span-4">
                  <GoalGateCard
                    runState={runState}
                    events={events}
                    onUpdateGoal={handleUpdateGoal}
                    onApprovePlan={() =>
                      handleApproveDecision(
                        "plan",
                        true,
                        "Approved via workbench UI"
                      )
                    }
                  />

                  {/* Final Output Card */}
                  <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
                    <div className="mb-2 flex items-center gap-2">
                      <Terminal className="h-4 w-4 text-cyan-400" />
                      <h2 className="text-sm font-semibold text-slate-100">
                        Final Output
                      </h2>
                    </div>
                    {runState.result_text ? (
                      <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-200">
                        {runState.result_text}
                      </pre>
                    ) : (
                      <p className="text-xs text-slate-500">
                        No final assistant output recorded yet.
                      </p>
                    )}
                    {runState.result_reason && (
                      <p className="mt-2 text-[11px] text-slate-400">
                        Reason: {runState.result_reason}
                      </p>
                    )}
                  </section>

                  {/* Project Memory Snapshot */}
                  <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
                    <h2 className="mb-2 text-sm font-semibold text-slate-100">
                      Project Memory (.memory)
                    </h2>
                    {runState.memory_index ? (
                      <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
                        {runState.memory_index}
                      </pre>
                    ) : (
                      <p className="text-xs text-slate-500">
                        No durable project memories indexed in this workspace.
                      </p>
                    )}
                  </section>
                </div>
              </div>
            </>
          )}
        </main>
      </div>

      {/* Human-in-the-loop modal overlay */}
      <ApprovalModal
        approvals={runState?.pending_approvals ?? []}
        onDecision={handleApproveDecision}
      />
    </div>
  );
}

export default App;