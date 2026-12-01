"use client";

import { useState } from "react";
import {
  CheckCircle2,
  ClipboardList,
  LockKeyhole,
  MessageSquarePlus,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { decideRemediationAction, submitEngineerFeedback } from "@/lib/api";
import type {
  EngineerFeedbackRecord,
  FeedbackVerdict,
  InvestigationRunDetail,
  PostValidationStatus,
  RecommendedAction,
  RemediationApprovalRecord,
  RemediationDecisionStatus,
} from "@/lib/types";
import { cn, formatActionType, formatShortDate, formatVerdictLabel } from "@/lib/utils";

interface ReviewActionPanelProps {
  run: InvestigationRunDetail;
  onRunUpdated: () => Promise<void>;
}

const VERDICT_OPTIONS: Array<{
  value: FeedbackVerdict;
  label: string;
  activeClass: string;
}> = [
  {
    value: "accurate",
    label: "Accurate",
    activeClass: "border-emerald-500/60 bg-emerald-500/20 text-emerald-200",
  },
  {
    value: "partially_accurate",
    label: "Partially Accurate",
    activeClass: "border-cyan-500/60 bg-cyan-500/20 text-cyan-200",
  },
  {
    value: "hallucinated",
    label: "Hallucinated",
    activeClass: "border-rose-500/60 bg-rose-500/20 text-rose-200",
  },
  {
    value: "unhelpful",
    label: "Unhelpful",
    activeClass: "border-amber-500/60 bg-amber-500/20 text-amber-200",
  },
];

function ActionCard({
  runId,
  action,
  approval,
  onDecided,
}: {
  runId: string;
  action: RecommendedAction;
  approval?: RemediationApprovalRecord;
  onDecided: () => Promise<void>;
}) {
  const [activeDecision, setActiveDecision] = useState<RemediationDecisionStatus | null>(null);
  const [approverName, setApproverName] = useState("Data Reliability Engineer");
  const [comment, setComment] = useState("");
  const [postValidation, setPostValidation] = useState<PostValidationStatus>("pending");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const riskVariant =
    action.risk_level === "high" ? "rose" : action.risk_level === "medium" ? "amber" : "emerald";

  const handleSubmitDecision = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeDecision || !approverName.trim()) {
      setError("Reviewer name is required to log a governance decision.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await decideRemediationAction(runId, action.action_id, {
        decision: activeDecision,
        approver_name: approverName.trim(),
        comment: comment.trim() || null,
        post_validation_status: postValidation,
      });
      setActiveDecision(null);
      setComment("");
      await onDecided();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to persist remediation decision.");
    } finally {
      setSubmitting(false);
    }
  };

  const state = approval?.decision ?? "pending";

  return (
    <div
      className={cn(
        "rounded-xl border bg-[#0B1120] p-4 transition-colors",
        state === "approved"
          ? "border-emerald-500/40"
          : state === "rejected"
            ? "border-rose-500/35"
            : "border-[#1E293B]",
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded border border-[#1E293B] bg-[#090D16] px-2 py-0.5 font-mono text-[10px] font-semibold text-cyan-300">
              {action.action_id}
            </span>
            <Badge variant={riskVariant} className="font-mono text-[10px] uppercase">
              {action.risk_level} risk
            </Badge>
            <Badge variant="slate" className="text-[10px]">
              {formatActionType(action.action_type)}
            </Badge>
            <span className="inline-flex items-center gap-1 font-mono text-[10px] text-emerald-400/90">
              <LockKeyhole className="h-3 w-3" />
              LOG ONLY · NO AUTO-EXECUTION
            </span>
          </div>

          <h4 className="mt-2 text-sm font-semibold text-slate-100">{action.title}</h4>
          <p className="mt-1 font-mono text-[11px] text-slate-400">
            Target Asset: <span className="text-slate-200">{action.target_asset}</span>
          </p>
        </div>

        {/* Status or decision buttons */}
        <div className="flex flex-wrap items-center gap-2">
          {state === "approved" && (
            <Badge variant="emerald" className="font-mono text-[10px]">
              <CheckCircle2 className="h-3 w-3" />
              APPROVED (LOG ONLY)
            </Badge>
          )}
          {state === "rejected" && (
            <Badge variant="rose" className="font-mono text-[10px]">
              <XCircle className="h-3 w-3" />
              REJECTED
            </Badge>
          )}

          <Button
            type="button"
            size="xs"
            variant="emerald"
            onClick={() =>
              setActiveDecision(activeDecision === "approved" ? null : "approved")
            }
          >
            <ThumbsUp className="h-3 w-3" />
            Approve Action (Log Only)
          </Button>
          <Button
            type="button"
            size="xs"
            variant="destructive"
            onClick={() =>
              setActiveDecision(activeDecision === "rejected" ? null : "rejected")
            }
          >
            <ThumbsDown className="h-3 w-3" />
            Reject
          </Button>
        </div>
      </div>

      {/* Preconditions & Post-action validation */}
      <div className="mt-3.5 grid grid-cols-1 gap-3 border-t border-[#1E293B] pt-3 md:grid-cols-2">
        <div>
          <div className="text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
            Preconditions Checklist
          </div>
          {action.preconditions.length === 0 ? (
            <p className="mt-1 text-xs text-slate-500">None specified.</p>
          ) : (
            <ul className="mt-1.5 space-y-1 text-xs text-slate-300">
              {action.preconditions.map((pre, i) => (
                <li key={i} className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400" />
                  <span>{pre}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#090D16] p-3">
          <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-emerald-400 uppercase">
            <ShieldCheck className="h-3 w-3" />
            Post-Action DQ Validation Required
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
            {action.post_action_validation}
          </p>
        </div>
      </div>

      {/* Persisted decision metadata */}
      {approval && approval.decision !== "pending" && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#1E293B] bg-[#111827] px-3 py-2 text-[11px] text-slate-300">
          <div>
            Logged as{" "}
            <strong
              className={
                approval.decision === "approved" ? "text-emerald-300" : "text-rose-300"
              }
            >
              {approval.decision.toUpperCase()}
            </strong>{" "}
            by <span className="font-medium text-slate-100">{approval.approver_name}</span>
            {approval.comment ? ` — "${approval.comment}"` : ""}
          </div>
          <div className="font-mono text-[10px] text-slate-400">
            Post-check: {approval.post_validation_status.toUpperCase()} ·{" "}
            {formatShortDate(approval.decided_at)}
          </div>
        </div>
      )}

      {/* Inline Decision Form */}
      {activeDecision && (
        <form
          onSubmit={(e) => void handleSubmitDecision(e)}
          className="mt-3 space-y-3 rounded-lg border border-cyan-500/35 bg-[#090D16] p-3.5"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-100">
              Confirm{" "}
              <span
                className={
                  activeDecision === "approved" ? "text-emerald-400" : "text-rose-400"
                }
              >
                {activeDecision === "approved" ? "Approval (Log Only)" : "Rejection"}
              </span>{" "}
              for {action.action_id}
            </span>
            <span className="font-mono text-[10px] text-slate-500">
              Zero warehouse SQL executed
            </span>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Reviewer Name *</label>
              <Input
                value={approverName}
                onChange={(e) => setApproverName(e.target.value)}
                placeholder="e.g., Marwan Fouad"
                className="h-8 text-xs"
                required
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Comment / Ticket Ref</label>
              <Input
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="e.g., Ticket JIRA-4821 opened"
                className="h-8 text-xs"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">
                Post-Validation Status
              </label>
              <select
                value={postValidation}
                onChange={(e) => setPostValidation(e.target.value as PostValidationStatus)}
                className="flex h-8 w-full rounded-lg border border-[#1E293B] bg-[#0B1120] px-2.5 text-xs text-slate-100 focus:border-cyan-500/60 focus:outline-none"
              >
                <option value="pending">Pending</option>
                <option value="passed">Passed</option>
                <option value="failed">Failed</option>
              </select>
            </div>
          </div>

          {error && <p className="text-xs text-rose-400">{error}</p>}

          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={() => setActiveDecision(null)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              size="xs"
              variant={activeDecision === "approved" ? "emerald" : "destructive"}
              disabled={submitting}
            >
              {submitting
                ? "Logging..."
                : activeDecision === "approved"
                  ? "Confirm Log-Only Approval"
                  : "Confirm Rejection"}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}

export function ReviewActionPanel({ run, onRunUpdated }: ReviewActionPanelProps) {
  const [selectedVerdict, setSelectedVerdict] = useState<FeedbackVerdict>("accurate");
  const [reviewerName, setReviewerName] = useState("Data Reliability Engineer");
  const [correctedCause, setCorrectedCause] = useState("");
  const [notes, setNotes] = useState("");
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);

  if (!run.report) return null;

  const approvalByActionId = new Map<string, RemediationApprovalRecord>(
    run.approvals.map((a) => [a.action_id, a]),
  );

  const handleFeedbackSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewerName.trim()) {
      setFeedbackError("Please enter your reviewer name.");
      return;
    }
    setSubmittingFeedback(true);
    setFeedbackError(null);
    setFeedbackSuccess(null);
    try {
      await submitEngineerFeedback(run.run_id, {
        reviewer_name: reviewerName.trim(),
        verdict: selectedVerdict,
        corrected_root_cause: correctedCause.trim() || null,
        notes: notes.trim() || null,
      });
      setCorrectedCause("");
      setNotes("");
      setFeedbackSuccess(`Feedback "${formatVerdictLabel(selectedVerdict)}" recorded to AuditStore.`);
      await onRunUpdated();
    } catch (err) {
      setFeedbackError(err instanceof Error ? err.message : "Failed to save engineer feedback.");
    } finally {
      setSubmittingFeedback(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Recommended Next Steps & HITL Gate */}
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-emerald-500/35 bg-emerald-500/10 text-emerald-400">
              <ClipboardList className="h-3.5 w-3.5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Recommended Next Steps &amp; Human-in-the-Loop Gate
              </h3>
              <p className="text-[11px] text-slate-400">
                Every action requires explicit human sign-off and is persisted as an audit log entry
                only
              </p>
            </div>
          </div>

          <Badge variant="emerald" className="font-mono text-[10px]">
            <LockKeyhole className="h-3 w-3" />
            0 AUTONOMOUS DB MUTATIONS
          </Badge>
        </div>

        <div className="space-y-3 p-5">
          {run.report.recommended_next_steps.length === 0 ? (
            <p className="text-xs text-slate-500">No remediation actions recommended.</p>
          ) : (
            run.report.recommended_next_steps.map((action) => (
              <ActionCard
                key={action.action_id}
                runId={run.run_id}
                action={action}
                approval={approvalByActionId.get(action.action_id)}
                onDecided={onRunUpdated}
              />
            ))
          )}
        </div>
      </Card>

      {/* Bottom Engineer Feedback Bar */}
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <MessageSquarePlus className="h-4 w-4 text-cyan-400" />
            <h3 className="text-sm font-semibold text-slate-100">
              Engineer Quality Verdict &amp; Feedback
            </h3>
          </div>
          <span className="font-mono text-[11px] text-slate-400">
            Feeds Acceptance Rate KPI &amp; Eval Dataset
          </span>
        </div>

        <form onSubmit={(e) => void handleFeedbackSubmit(e)} className="space-y-4 p-5">
          {/* 1-click verdict buttons */}
          <div className="flex flex-wrap items-center gap-2">
            {VERDICT_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => setSelectedVerdict(opt.value)}
                className={cn(
                  "rounded-lg border px-3.5 py-2 text-xs font-medium transition-all cursor-pointer",
                  selectedVerdict === opt.value
                    ? opt.activeClass
                    : "border-[#1E293B] bg-[#0B1120] text-slate-300 hover:border-slate-600 hover:text-slate-100",
                )}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Reviewer Name *</label>
              <Input
                value={reviewerName}
                onChange={(e) => setReviewerName(e.target.value)}
                placeholder="Your name"
                className="h-9 text-xs"
                required
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] text-slate-400">
                Corrected Root Cause (optional)
              </label>
              <Input
                value={correctedCause}
                onChange={(e) => setCorrectedCause(e.target.value)}
                placeholder="Provide ground-truth cause if inaccurate..."
                className="h-9 text-xs"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Notes (optional)</label>
              <Input
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Additional review context..."
                className="h-9 text-xs"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="text-xs">
              {feedbackSuccess && <span className="text-emerald-400">{feedbackSuccess}</span>}
              {feedbackError && <span className="text-rose-400">{feedbackError}</span>}
            </div>
            <Button type="submit" size="sm" disabled={submittingFeedback}>
              {submittingFeedback ? "Submitting..." : "Submit Engineer Verdict"}
            </Button>
          </div>
        </form>

        {/* Submitted Feedback History */}
        {run.feedback.length > 0 && (
          <div className="border-t border-[#1E293B] bg-[#090D16]/80 px-5 py-3.5">
            <div className="mb-2 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
              Recorded Engineer Reviews ({run.feedback.length})
            </div>
            <div className="space-y-2">
              {run.feedback.map((fb: EngineerFeedbackRecord) => (
                <div
                  key={fb.id}
                  className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-[#1E293B] bg-[#111827] px-3 py-2 text-xs"
                >
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={
                          fb.verdict === "accurate"
                            ? "emerald"
                            : fb.verdict === "partially_accurate"
                              ? "cyan"
                              : fb.verdict === "hallucinated"
                                ? "rose"
                                : "amber"
                        }
                        className="font-mono text-[10px]"
                      >
                        {formatVerdictLabel(fb.verdict)}
                      </Badge>
                      <span className="font-medium text-slate-200">{fb.reviewer_name}</span>
                    </div>
                    {fb.corrected_root_cause && (
                      <p className="text-[11px] text-amber-200/90">
                        Correction: {fb.corrected_root_cause}
                      </p>
                    )}
                    {fb.notes && <p className="text-[11px] text-slate-400">{fb.notes}</p>}
                  </div>
                  <span className="font-mono text-[10px] text-slate-500">
                    {formatShortDate(fb.created_at)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
