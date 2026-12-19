// Shared REST and SSE data contracts matching backend/api and backend/runtime

export interface ProviderStats {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  errors: number;
}

export interface RouterLedgerSnapshot {
  total_calls: number;
  fallback_count: number;
  by_role: Record<string, number>;
  by_provider: Record<string, ProviderStats>;
}

export interface TaskNode {
  id: string;
  subject: string;
  description: string;
  status: "pending" | "in_progress" | "completed";
  owner: string | null;
  blockedBy: string[];
  worktree?: string | null;
}

export interface GoalStatusRecord {
  type?: string;
  condition: string;
  active: boolean;
  met: boolean;
  failed: boolean;
  reason: string;
  iterations: number;
  duration: number;
}

export interface PendingApproval {
  approval_id: string;
  run_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  reason: string;
  approved: boolean | null;
  comment: string;
  created_at: number;
}

export interface RunState {
  run_id: string;
  workdir: string;
  prompt: string;
  status: string;
  plan_mode: boolean;
  plan_approved: boolean;
  goal_condition: string | null;
  goal_status: GoalStatusRecord | null;
  tasks: TaskNode[];
  memory_index: string;
  compaction_count: number;
  ledger: RouterLedgerSnapshot;
  pending_approvals: PendingApproval[];
  result_text: string;
  result_reason: string;
  message_count: number;
}

export interface RunSummary {
  run_id: string;
  workdir: string;
  prompt: string;
  status: string;
  plan_mode: boolean;
  goal_condition: string | null;
  result_reason: string;
  created_at: number;
  updated_at: number;
}

export interface CreateRunPayload {
  prompt: string;
  workdir?: string;
  goal_condition?: string | null;
  plan_mode?: boolean;
  max_turns?: number | null;
}

export type StreamEventType =
  | "run_started"
  | "run_resumed"
  | "run_finished"
  | "run_failed"
  | "agent_turn"
  | "task_dag_updated"
  | "workflow_event"
  | "workflow_progress"
  | "goal_evaluation"
  | "goal_status"
  | "approval_required"
  | "approval_resolved"
  | "metrics_updated";

export interface StreamEvent {
  seq: number;
  ts: number;
  run_id: string;
  type: StreamEventType;
  [key: string]: unknown;
}