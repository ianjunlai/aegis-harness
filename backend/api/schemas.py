from __future__ import annotations

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Service liveness and runtime mode summary."""

    status: str = "ok"
    app_mode: str


class CreateRunRequest(BaseModel):
    """Payload to launch a new orchestrated agent run."""

    prompt: str = Field(..., min_length=1, description="User engineering request")
    workdir: str | None = Field(
        default=None,
        description="Target workspace path; defaults to the project root",
    )
    goal_condition: str | None = Field(
        default=None,
        description="Optional objective completion condition enforced by the goal gatekeeper",
    )
    plan_mode: bool = Field(
        default=False,
        description="Require explicit plan approval before mutating workspace files",
    )
    max_turns: int | None = Field(
        default=None,
        ge=1,
        description="Optional per-run maximum reasoning turns cap",
    )


class CreateRunResponse(BaseModel):
    """Envelope returned immediately after launching a run."""

    run_id: str
    status: str = "running"


class ApproveRequest(BaseModel):
    """Human-in-the-loop decision for a pending tool approval or Plan Mode gate."""

    approval_id: str = Field(
        ...,
        min_length=1,
        description="Approval ID from approval_required event, or 'plan' for Plan Mode",
    )
    approved: bool
    comment: str = ""


class UpdateGoalRequest(BaseModel):
    """Payload to set, replace, or clear (null/empty) the active goal condition."""

    condition: str | None = None


class ResumeRunRequest(BaseModel):
    """Payload to resume an interrupted or completed run from its SQLite checkpoint."""

    follow_up_prompt: str | None = None
    max_turns: int | None = Field(default=None, ge=1)