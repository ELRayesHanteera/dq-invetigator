/** TypeScript mirrors of FastAPI & Pydantic schemas from `dq_investigator`. */

export type DataBackend = "mock" | "doris";
export type LLMProvider = "gemini_api" | "vertex_enterprise" | "openai_compatible";

export type PipelineLayer = "SOURCE" | "STAGING" | "ODS" | "DDS" | "REPORT";
export type AssetStatus = "healthy" | "degraded" | "failed";
export type IncidentSeverity = "critical" | "high" | "medium" | "low";

export type ActionType =
  | "schema_change"
  | "etl_rerun"
  | "data_backfill"
  | "upstream_escalation"
  | "rule_calibration"
  | "manual_investigation";

export type ConfidenceLevel = "low" | "medium" | "high";
export type RiskLevel = "low" | "medium" | "high";
export type InvestigationStatus = "resolved_hypothesis" | "insufficient_evidence";
export type VerificationStatus = "verified" | "quarantined";
export type RunStatus = "running" | "completed" | "quarantined" | "failed";
export type ApprovalState = "pending" | "approved" | "rejected";
export type RemediationDecisionStatus = "approved" | "rejected";
export type PostValidationStatus = "pending" | "passed" | "failed";
export type FeedbackVerdict = "accurate" | "partially_accurate" | "hallucinated" | "unhelpful";

export type VerificationIssueCode =
  | "HALLUCINATED_EVIDENCE_ID"
  | "EMPTY_CONFIRMED_FACTS"
  | "EMPTY_PROBABLE_CAUSES"
  | "UNVERIFIED_ASSET";

export interface HealthResponse {
  status: "ok";
  data_backend: DataBackend;
  llm_provider: LLMProvider;
  llm_model: string;
  prompt_version: string;
  available_models: string[];
  database_ok: boolean;
  timestamp: string;
}

export interface IncidentSummary {
  evidence_id: string;
  incident_id: string;
  title: string;
  severity: IncidentSeverity;
  status: string;
  layer: PipelineLayer;
  root_table: string;
  business_domain: string;
  detected_at: string;
  run_date: string;
  blast_radius_count: number;
  impacted_reports: string[];
}

export interface IncidentQueueItem extends IncidentSummary {
  latest_run_id: string | null;
  latest_investigation_status: RunStatus | null;
  latest_report_status: InvestigationStatus | null;
  latest_run_at: string | null;
}

export interface IncidentDetail extends IncidentSummary {
  description: string;
  job_id: string;
  primary_metric: string;
  error_signature: string;
}

export interface FailedCheckRecord {
  evidence_id: string;
  check_id: string;
  incident_id: string;
  table_name: string;
  check_name: string;
  check_engine: string;
  status: string;
  severity: string;
  observed_value: string;
  expected_threshold: string;
  executed_at: string;
  details: string;
}

export interface MetricPoint {
  evidence_id: string | null;
  table_name: string;
  metric_name: string;
  unit: string;
  metric_date: string;
  weekday: string;
  value: number;
  expected_median: number;
  mad: number;
  lower_bound: number;
  upper_bound: number;
  is_anomaly: boolean;
}

export interface LineageNode {
  id: string;
  name: string;
  layer: PipelineLayer;
  status: AssetStatus;
  owner: string;
  criticality: string;
  domain: string;
  lineage_complete: boolean;
}

export interface LineageEdge {
  source: string;
  target: string;
  job_name: string;
}

export interface LineageGraph {
  evidence_id: string;
  root_table: string;
  lineage_complete: boolean;
  nodes: LineageNode[];
  edges: LineageEdge[];
  upstream_tables: string[];
  downstream_tables: string[];
  impacted_reports: string[];
}

export interface BusinessRule {
  evidence_id: string;
  rule_id: string;
  table_name: string;
  owner: string;
  domain: string;
  sla_time_eet: string | null;
  criticality: string;
  rule_type: string;
  tolerance_description: string;
  escalation_channel: string;
}

export interface LatestRunSummary {
  run_id: string;
  incident_id: string;
  status: RunStatus;
  verification_status: VerificationStatus | null;
  report_status: InvestigationStatus | null;
  model_name: string;
  provider: string;
  retry_count: number;
  latency_ms: number;
  created_at: string;
  completed_at: string | null;
}

export interface IncidentDetailResponse {
  incident: IncidentDetail;
  failed_checks: FailedCheckRecord[];
  lineage: LineageGraph;
  metric_history: MetricPoint[];
  business_rules: BusinessRule[];
  latest_run: LatestRunSummary | null;
}

export interface ConfirmedFact {
  statement: string;
  evidence_ids: string[];
}

export interface ProbableCause {
  hypothesis: string;
  confidence: ConfidenceLevel;
  supporting_evidence_ids: string[];
  is_speculative: boolean;
}

export interface RecommendedAction {
  action_id: string;
  title: string;
  action_type: ActionType;
  target_asset: string;
  risk_level: RiskLevel;
  preconditions: string[];
  post_action_validation: string;
  requires_human_approval: boolean;
}

export interface InvestigationReport {
  incident_id: string;
  status: InvestigationStatus;
  summary: string;
  confirmed_facts: ConfirmedFact[];
  probable_causes: ProbableCause[];
  impacted_assets: string[];
  recommended_next_steps: RecommendedAction[];
  missing_information: string[];
}

export interface VerificationIssue {
  code: VerificationIssueCode;
  message: string;
  offending_value: string | null;
}

export interface VerificationResult {
  is_valid: boolean;
  issues: VerificationIssue[];
  cited_ids: string[];
  unused_evidence_ids: string[];
}

export interface EvidenceSnapshotRecord {
  evidence_id: string;
  tool_name: string;
  title: string;
  summary: string;
  payload: Record<string, unknown>;
  captured_at: string;
}

export interface EngineerFeedbackRecord {
  id: number;
  run_id: string;
  reviewer_name: string;
  verdict: FeedbackVerdict;
  corrected_root_cause: string | null;
  notes: string | null;
  created_at: string;
}

export interface RemediationApprovalRecord {
  id: number;
  run_id: string;
  action_id: string;
  action_title: string;
  decision: ApprovalState;
  approver_name: string | null;
  comment: string | null;
  post_validation_status: PostValidationStatus;
  decided_at: string | null;
  executed: boolean;
}

export interface ToolTraceItem {
  event_type: string;
  tool_name: string;
  args: Record<string, unknown>;
  call_number?: number;
  budget_exceeded?: boolean;
  latency_ms?: number;
  evidence_ids?: string[];
  record_count?: number;
  message?: string;
  timestamp?: string;
}

export interface InvestigationRunDetail {
  run_id: string;
  incident_id: string;
  status: RunStatus;
  verification_status: VerificationStatus | null;
  first_pass_valid: boolean | null;
  model_name: string;
  provider: string;
  prompt_version: string;
  report: InvestigationReport | null;
  verification: VerificationResult | null;
  quarantined_draft: Record<string, unknown> | null;
  quarantine_reason: string | null;
  error_message: string | null;
  tool_trace: ToolTraceItem[];
  evidence_map: Record<string, EvidenceSnapshotRecord>;
  feedback: EngineerFeedbackRecord[];
  approvals: RemediationApprovalRecord[];
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  retry_count: number;
  created_at: string;
  completed_at: string | null;
}

export interface StartInvestigationRequest {
  model_name?: string;
  provider?: LLMProvider;
}

export interface StartInvestigationResponse {
  run_id: string;
  incident_id: string;
  status: "running";
  model_name: string;
  provider: string;
}

export interface EngineerFeedbackPayload {
  reviewer_name: string;
  verdict: FeedbackVerdict;
  corrected_root_cause?: string | null;
  notes?: string | null;
}

export interface RemediationDecisionPayload {
  decision: RemediationDecisionStatus;
  approver_name: string;
  comment?: string | null;
  post_validation_status?: PostValidationStatus;
}

export interface AnalyticsKPIs {
  active_incidents: number;
  total_incidents: number;
  active_incidents_by_severity: Record<string, number>;
  impacted_reports_count: number;
  impacted_reports: string[];
  total_runs: number;
  completed_runs: number;
  quarantined_runs: number;
  failed_runs: number;
  running_runs: number;
  verifier_groundedness_pct: number | null;
  first_pass_groundedness_pct: number | null;
  hallucination_catches_count: number;
  engineer_acceptance_rate_pct: number | null;
  total_feedback_count: number;
  accepted_feedback_count: number;
  median_investigation_latency_ms: number | null;
  total_estimated_cost_usd: number;
  approved_actions_count: number;
  rejected_actions_count: number;
  pending_actions_count: number;
  unapproved_prod_actions_count: number;
  zero_unapproved_prod_actions: boolean;
}

export interface AuditRunSummary {
  run_id: string;
  incident_id: string;
  status: RunStatus;
  verification_status: VerificationStatus | null;
  report_status: InvestigationStatus | null;
  first_pass_valid: boolean | null;
  model_name: string;
  provider: string;
  prompt_version: string;
  retry_count: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  latest_verdict: FeedbackVerdict | null;
  feedback_count: number;
  approved_actions_count: number;
  rejected_actions_count: number;
  pending_actions_count: number;
  created_at: string;
  completed_at: string | null;
}

export interface AuditLogPage {
  items: AuditRunSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface BenchmarkResultRow {
  model_name?: string;
  model?: string;
  provider?: string;
  deployment_tier?: string;
  evaluated_at?: string;
  timestamp?: string;
  cases_count?: number;
  total_cases?: number;
  schema_compliance_pct?: number;
  first_pass_groundedness_pct?: number;
  final_groundedness_pct?: number;
  abstention_accuracy_pct?: number;
  root_cause_match_pct?: number;
  impact_f1?: number;
  p50_latency_ms?: number;
  p95_latency_ms?: number;
  est_cost_per_100_incidents_usd?: number;
  notes?: string;
  [key: string]: unknown;
}

export type SSEEventType =
  | "investigation_started"
  | "tool_called"
  | "tool_returned"
  | "verification_checked"
  | "verification_failed_retrying"
  | "investigation_completed"
  | "investigation_failed";

export interface SSETraceEvent {
  seq?: number;
  event_type: SSEEventType;
  run_id?: string;
  incident_id?: string;
  timestamp?: string;
  model_name?: string;
  provider?: string;
  prompt_version?: string;
  max_tool_calls?: number;
  max_verification_retries?: number;
  tool_name?: string;
  args?: Record<string, unknown>;
  call_number?: number;
  budget_exceeded?: boolean;
  latency_ms?: number;
  evidence_ids?: string[];
  record_count?: number;
  message?: string;
  attempt?: number;
  is_valid?: boolean;
  issue_count?: number;
  issues?: VerificationIssue[];
  cited_ids?: string[];
  unused_evidence_ids?: string[];
  retry_number?: number;
  max_retries?: number;
  run_status?: RunStatus;
  verification_status?: VerificationStatus;
  report_status?: InvestigationStatus | null;
  first_pass_valid?: boolean;
  retry_count?: number;
  tool_calls_count?: number;
  input_tokens?: number;
  output_tokens?: number;
  estimated_cost_usd?: number;
  error_type?: string;
  error_message?: string;
}
