import type {
  CreateRunPayload,
  RunState,
  RunSummary,
} from "../types/events";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // Fallback to status code when response body is not JSON
    }
    throw new Error(detail);
  }

  return (await response.json()) as T;
}

export const apiClient = {
  health(): Promise<{ status: string; app_mode: string }> {
    return requestJson("/api/health");
  },

  listRuns(limit = 30): Promise<{ runs: RunSummary[] }> {
    return requestJson(`/api/runs?limit=${limit}`);
  },

  createRun(
    payload: CreateRunPayload
  ): Promise<{ run_id: string; status: string }> {
    return requestJson("/api/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getState(runId: string): Promise<RunState> {
    return requestJson(`/api/runs/${encodeURIComponent(runId)}/state`);
  },

  approve(
    runId: string,
    approvalId: string,
    approved: boolean,
    comment = ""
  ): Promise<Record<string, unknown>> {
    return requestJson(`/api/runs/${encodeURIComponent(runId)}/approve`, {
      method: "POST",
      body: JSON.stringify({
        approval_id: approvalId,
        approved,
        comment,
      }),
    });
  },

  updateGoal(
    runId: string,
    condition: string | null
  ): Promise<{ run_id: string; goal_condition: string | null; message: string }> {
    return requestJson(`/api/runs/${encodeURIComponent(runId)}/goal`, {
      method: "PATCH",
      body: JSON.stringify({ condition }),
    });
  },

  resumeRun(
    runId: string,
    followUpPrompt?: string
  ): Promise<{ run_id: string; status: string }> {
    return requestJson(`/api/runs/${encodeURIComponent(runId)}/resume`, {
      method: "POST",
      body: JSON.stringify({
        follow_up_prompt: followUpPrompt || null,
      }),
    });
  },
};