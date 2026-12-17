from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from backend.api.schemas import (
    ApproveRequest,
    CreateRunRequest,
    CreateRunResponse,
    HealthResponse,
    ResumeRunRequest,
    UpdateGoalRequest,
)
from backend.runtime import RunOrchestrator
from config import PROJECT_ROOT
from core.goal import GoalError


def create_app(orchestrator: RunOrchestrator | None = None) -> FastAPI:
    """Build the FastAPI control-plane application wired to a RunOrchestrator."""
    runtime = orchestrator or RunOrchestrator()

    app = FastAPI(
        title="AegisHarness Control Plane",
        version="0.1.0",
        description="Deterministic multi-agent coding harness REST and SSE gateway.",
    )

    # Allow local Vite dev server and browser clients during development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", app_mode=runtime.settings.app_mode)

    @app.get("/api/runs")
    def list_runs(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        return {"runs": runtime.list_runs(limit=limit)}

    @app.post("/api/runs", response_model=CreateRunResponse, status_code=201)
    def create_run(payload: CreateRunRequest) -> CreateRunResponse:
        target_dir = (
            Path(payload.workdir).expanduser().resolve()
            if payload.workdir
            else PROJECT_ROOT
        )
        if not target_dir.exists() or not target_dir.is_dir():
            raise HTTPException(
                status_code=400,
                detail=f"Workspace directory does not exist: {target_dir}",
            )
        try:
            run_id = runtime.create_run(
                prompt=payload.prompt,
                workdir=target_dir,
                goal_condition=payload.goal_condition,
                plan_mode=payload.plan_mode,
                max_turns=payload.max_turns,
            )
        except (ValueError, GoalError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return CreateRunResponse(run_id=run_id, status="running")

    @app.get("/api/runs/{run_id}/state")
    def get_run_state(run_id: str) -> dict[str, Any]:
        state = runtime.get_state(run_id)
        if state is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        return state

    @app.post("/api/runs/{run_id}/approve")
    def approve_action(run_id: str, payload: ApproveRequest) -> dict[str, Any]:
        try:
            return runtime.approve(
                run_id=run_id,
                approval_id=payload.approval_id,
                approved=payload.approved,
                comment=payload.comment,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch("/api/runs/{run_id}/goal")
    def update_goal(run_id: str, payload: UpdateGoalRequest) -> dict[str, Any]:
        try:
            return runtime.update_goal(run_id=run_id, condition=payload.condition)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, GoalError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/resume", response_model=CreateRunResponse)
    def resume_run(
        run_id: str,
        payload: ResumeRunRequest | None = None,
    ) -> CreateRunResponse:
        req = payload or ResumeRunRequest()
        try:
            runtime.resume_run(
                run_id,
                follow_up_prompt=req.follow_up_prompt,
                max_turns=req.max_turns,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return CreateRunResponse(run_id=run_id, status="running")

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run_events(
        run_id: str,
        replay: bool = Query(default=True),
    ) -> StreamingResponse:
        if runtime.get_state(run_id) is None and not runtime.event_bus.history(run_id):
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

        async def event_generator() -> AsyncGenerator[str, None]:
            try:
                async for event in runtime.event_bus.subscribe(
                    run_id,
                    replay=replay,
                    stop_on_terminal=True,
                ):
                    event_name = str(event.get("type", "message"))
                    data_json = json.dumps(event, ensure_ascii=False, default=str)
                    yield f"event: {event_name}\ndata: {data_json}\n\n"
            except asyncio.CancelledError:
                return

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()