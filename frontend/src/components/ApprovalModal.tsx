import { useState } from "react";
import { Ban, Check, ShieldAlert } from "lucide-react";
import type { PendingApproval } from "../types/events";

interface ApprovalModalProps {
  approvals: PendingApproval[];
  onDecision: (
    approvalId: string,
    approved: boolean,
    comment: string
  ) => Promise<void>;
}

export function ApprovalModal({ approvals, onDecision }: ApprovalModalProps) {
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);

  if (approvals.length === 0) {
    return null;
  }

  const current = approvals[0];

  const handleSubmit = async (approved: boolean) => {
    setSubmitting(true);
    try {
      await onDecision(current.approval_id, approved, comment.trim());
      setComment("");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm">
      <div className="w-full max-w-lg rounded-2xl border border-amber-500/40 bg-slate-900 p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="rounded-lg bg-amber-500/15 p-2 text-amber-400">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Human Approval Required
              </h3>
              <p className="font-mono text-[11px] text-amber-300">
                tool: {current.tool_name} · id: {current.approval_id}
              </p>
            </div>
          </div>
          {approvals.length > 1 && (
            <span className="rounded-full bg-amber-500/20 px-2 py-0.5 font-mono text-[10px] text-amber-200">
              +{approvals.length - 1} queued
            </span>
          )}
        </div>

        <p className="mt-3 text-xs text-slate-200">{current.reason}</p>

        <pre className="mt-3 max-h-48 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
          {JSON.stringify(current.arguments, null, 2)}
        </pre>

        <div className="mt-3">
          <label className="mb-1 block text-[11px] text-slate-400">
            Optional reviewer comment
          </label>
          <input
            type="text"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Reason for allowing or denying..."
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 focus:border-amber-400 focus:outline-none"
          />
        </div>

        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={() => void handleSubmit(false)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2 text-xs font-medium text-rose-200 transition hover:bg-rose-500/25 disabled:opacity-50"
          >
            <Ban className="h-3.5 w-3.5" />
            Deny
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => void handleSubmit(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white transition hover:bg-emerald-500 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" />
            Approve
          </button>
        </div>
      </div>
    </div>
  );
}