import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "../api/client";
import type {
  PendingApproval,
  RunState,
  StreamEvent,
  StreamEventType,
  TaskNode,
} from "../types/events";

const STREAM_EVENT_TYPES: StreamEventType[] = [
  "run_started",
  "run_resumed",
  "run_finished",
  "run_failed",
  "agent_turn",
  "task_dag_updated",
  "workflow_event",
  "workflow_progress",
  "goal_evaluation",
  "goal_status",
  "approval_required",
  "approval_resolved",
  "metrics_updated",
];

export interface UseRunStreamResult {
  runState: RunState | null;
  events: StreamEvent[];
  connected: boolean;
  error: string | null;
  refreshState: () => Promise<void>;
}

export function useRunStream(
  runId: string | null,
  reconnectToken = 0
): UseRunStreamResult {
  const [runState, setRunState] = useState<RunState | null>(null);
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seenSeqRef = useRef<Set<number>>(new Set());

  const refreshState = useCallback(async () => {
    if (!runId) return;
    try {
      const snapshot = await apiClient.getState(runId);
      setRunState(snapshot);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [runId]);

  useEffect(() => {
    if (!runId) {
      setRunState(null);
      setEvents([]);
      setConnected(false);
      setError(null);
      seenSeqRef.current.clear();
      return;
    }

    let cancelled = false;
    seenSeqRef.current.clear();
    setEvents([]);
    setError(null);

    // Hydrate full snapshot immediately so page refreshes restore state cleanly
    apiClient
      .getState(runId)
      .then((snapshot) => {
        if (!cancelled) {
          setRunState(snapshot);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      });

    const source = new EventSource(
      `/api/runs/${encodeURIComponent(runId)}/stream?replay=true`
    );

    source.onopen = () => {
      if (!cancelled) setConnected(true);
    };

    const handleEvent = (raw: MessageEvent<string>) => {
      if (cancelled) return;
      let parsed: StreamEvent;
      try {
        parsed = JSON.parse(raw.data) as StreamEvent;
      } catch {
        return;
      }

      if (seenSeqRef.current.has(parsed.seq)) {
        return;
      }
      seenSeqRef.current.add(parsed.seq);
      setEvents((prev) => [...prev, parsed]);

      setRunState((prev) => {
        if (!prev) return prev;
        switch (parsed.type) {
          case "task_dag_updated":
            return {
              ...prev,
              tasks: (parsed.tasks as TaskNode[]) ?? prev.tasks,
            };
          case "metrics_updated":
            return {
              ...prev,
              ledger: (parsed.ledger as RunState["ledger"]) ?? prev.ledger,
            };
          case "goal_status": {
            const goal = parsed.goal as RunState["goal_status"];
            return {
              ...prev,
              goal_status: goal ?? prev.goal_status,
              goal_condition: goal?.active ? goal.condition : null,
            };
          }
          case "approval_required": {
            const pending: PendingApproval = {
              approval_id: String(parsed.approval_id ?? ""),
              run_id: parsed.run_id,
              tool_name: String(parsed.tool_name ?? ""),
              arguments:
                (parsed.arguments as Record<string, unknown>) ?? {},
              reason: String(parsed.reason ?? ""),
              approved: null,
              comment: "",
              created_at: Number(parsed.created_at ?? parsed.ts),
            };
            const exists = prev.pending_approvals.some(
              (item) => item.approval_id === pending.approval_id
            );
            return {
              ...prev,
              status: "waiting_approval",
              pending_approvals: exists
                ? prev.pending_approvals
                : [...prev.pending_approvals, pending],
            };
          }
          case "approval_resolved": {
            const resolvedId = String(parsed.approval_id ?? "");
            const approved = Boolean(parsed.approved);
            return {
              ...prev,
              status: prev.status === "waiting_approval" ? "running" : prev.status,
              plan_approved:
                resolvedId === "plan" && approved ? true : prev.plan_approved,
              pending_approvals: prev.pending_approvals.filter(
                (item) => item.approval_id !== resolvedId
              ),
            };
          }
          case "run_started":
          case "run_resumed":
            return { ...prev, status: "running" };
          case "run_finished":
            return {
              ...prev,
              status: String(parsed.status ?? "allow"),
              result_text: String(parsed.text ?? prev.result_text),
              result_reason: String(parsed.reason ?? prev.result_reason),
              ledger: (parsed.ledger as RunState["ledger"]) ?? prev.ledger,
            };
          case "run_failed":
            return {
              ...prev,
              status: "error",
              result_reason: String(parsed.error ?? "Run failed"),
            };
          default:
            return prev;
        }
      });

      if (parsed.type === "run_finished" || parsed.type === "run_failed") {
        source.close();
        setConnected(false);
        void apiClient.getState(runId).then((snapshot) => {
          if (!cancelled) setRunState(snapshot);
        });
      }
    };

    for (const eventType of STREAM_EVENT_TYPES) {
      source.addEventListener(eventType, handleEvent as EventListener);
    }

    source.onerror = () => {
      if (!cancelled) {
        setConnected(false);
        source.close();
      }
    };

    return () => {
      cancelled = true;
      source.close();
      setConnected(false);
    };
  }, [runId, reconnectToken]);

  return { runState, events, connected, error, refreshState };
}