import { CheckCircle2, Circle, Clock, GitBranch, Lock } from "lucide-react";
import type { TaskNode } from "../types/events";

interface TaskDagPanelProps {
  tasks: TaskNode[];
}

function computeTaskLayers(tasks: TaskNode[]): TaskNode[][] {
  if (tasks.length === 0) return [];
  const taskMap = new Map(tasks.map((task) => [task.id, task]));
  const depthCache = new Map<string, number>();

  const getDepth = (taskId: string, visiting: Set<string>): number => {
    const cached = depthCache.get(taskId);
    if (cached !== undefined) return cached;
    if (visiting.has(taskId)) return 0;

    visiting.add(taskId);
    const task = taskMap.get(taskId);
    let maxParent = -1;
    if (task) {
      for (const depId of task.blockedBy) {
        if (taskMap.has(depId)) {
          maxParent = Math.max(maxParent, getDepth(depId, visiting));
        }
      }
    }
    visiting.delete(taskId);

    const depth = maxParent + 1;
    depthCache.set(taskId, depth);
    return depth;
  };

  const layers: TaskNode[][] = [];
  for (const task of tasks) {
    const depth = getDepth(task.id, new Set());
    if (!layers[depth]) {
      layers[depth] = [];
    }
    layers[depth].push(task);
  }
  return layers.filter(Boolean);
}

export function TaskDagPanel({ tasks }: TaskDagPanelProps) {
  const layers = computeTaskLayers(tasks);
  const completedIds = new Set(
    tasks.filter((task) => task.status === "completed").map((task) => task.id)
  );

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <GitBranch className="h-4 w-4 text-sky-400" />
          <h2 className="text-sm font-semibold text-slate-100">Task DAG</h2>
        </div>
        <span className="font-mono text-xs text-slate-400">
          {completedIds.size}/{tasks.length} completed
        </span>
      </div>

      {tasks.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/40 px-4 py-6 text-center text-xs text-slate-500">
          No DAG tasks registered yet. Multi-step runs populate nodes and{" "}
          <span className="font-mono text-slate-400">blockedBy</span> edges here.
        </div>
      ) : (
        <div className="space-y-3">
          {layers.map((layer, layerIndex) => (
            <div key={layerIndex}>
              <div className="mb-1.5 font-mono text-[10px] tracking-wider text-slate-500 uppercase">
                Stage {layerIndex + 1}
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2">
                {layer.map((task) => {
                  const isBlocked =
                    task.status === "pending" &&
                    task.blockedBy.some((depId) => !completedIds.has(depId));

                  const statusStyles =
                    task.status === "completed"
                      ? "border-emerald-500/30 bg-emerald-500/5"
                      : task.status === "in_progress"
                        ? "border-sky-500/40 bg-sky-500/10"
                        : isBlocked
                          ? "border-amber-500/30 bg-amber-500/5"
                          : "border-slate-800 bg-slate-950/60";

                  return (
                    <div
                      key={task.id}
                      className={`rounded-lg border p-3 transition-colors ${statusStyles}`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          {task.status === "completed" && (
                            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                          )}
                          {task.status === "in_progress" && (
                            <Clock className="h-4 w-4 shrink-0 text-sky-400" />
                          )}
                          {task.status === "pending" && isBlocked && (
                            <Lock className="h-4 w-4 shrink-0 text-amber-400" />
                          )}
                          {task.status === "pending" && !isBlocked && (
                            <Circle className="h-4 w-4 shrink-0 text-slate-400" />
                          )}
                          <span className="text-xs font-medium text-slate-100">
                            {task.subject}
                          </span>
                        </div>
                        <span className="shrink-0 font-mono text-[10px] text-slate-500">
                          {task.id}
                        </span>
                      </div>

                      {task.description && (
                        <p className="mt-1.5 line-clamp-2 text-[11px] text-slate-400">
                          {task.description}
                        </p>
                      )}

                      <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-300">
                          {isBlocked ? "blocked" : task.status}
                        </span>
                        {task.owner && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-sky-300">
                            @{task.owner}
                          </span>
                        )}
                        {task.blockedBy.map((depId) => (
                          <span
                            key={depId}
                            className={`rounded px-1.5 py-0.5 font-mono ${
                              completedIds.has(depId)
                                ? "bg-emerald-500/10 text-emerald-300"
                                : "bg-amber-500/10 text-amber-300"
                            }`}
                          >
                            ← {depId}
                          </span>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}