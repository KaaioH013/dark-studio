export interface ProjectCreate {
  name: string;
  topic?: string;
  content_mode?: "factual" | "fictional" | "commentary";
  language?: string;
  target_duration_seconds?: number;
  aspect_ratio?: string;
  narrative_tone?: string;
  visual_style?: string;
  target_audience?: string;
  additional_instructions?: string;
  max_cost_usd?: number;
}

export interface ProjectRead {
  id: string;
  name: string;
  topic: string;
  content_mode: string;
  language: string;
  target_duration_seconds: number | null;
  aspect_ratio: string;
  narrative_tone: string | null;
  visual_style: string | null;
  target_audience: string | null;
  additional_instructions: string | null;
  max_cost_usd: number | null;
  status: string;
  current_stage: string | null;
  created_at: string;
  updated_at: string;
}

export type JobType =
  | "test_job"
  | "extract_research_sources"
  | "build_research_pack"
  | "generate_script"
  | "regenerate_section";

export interface JobCreate {
  job_type?: JobType;
  idempotency_key?: string;
  correlation_id?: string;
  input_json?: Record<string, unknown>;
}

export interface JobRead {
  id: string;
  project_id: string;
  job_type: string;
  status: string;
  idempotency_key: string;
  correlation_id: string | null;
  input_json: Record<string, unknown> | null;
  output_json: Record<string, unknown> | null;
  attempt: number;
  progress_percent: number;
  current_operation: string | null;
  cancel_requested: boolean;
  retryable: boolean;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface JobEventRead {
  id: number;
  job_id: string;
  sequence: number;
  operation: string;
  label: string;
  status: string;
  progress_percent: number | null;
  data: Record<string, unknown> | null;
  created_at: string;
}

export interface SourceCreate {
  urls: string[];
}

export interface SnapshotSummary {
  status: string;
  title: string | null;
  content_hash: string | null;
  content_preview: string | null;
}

export interface SourceListItem {
  id: string;
  project_id: string;
  original_url: string;
  normalized_url: string;
  status: string;
  duplicate_of_source_id: string | null;
  latest_snapshot: SnapshotSummary | null;
  created_at: string;
}

export interface Snapshot {
  id: string;
  source_id: string;
  version: number;
  final_url: string | null;
  captured_at: string;
  http_status: number | null;
  content_type: string | null;
  title: string | null;
  author: string | null;
  publisher: string | null;
  published_at: string | null;
  content_hash: string | null;
  extraction_status: string;
  extraction_method: string | null;
  extractor_version: string | null;
  duplicate_of_snapshot_id: string | null;
  error_code: string | null;
  error_message: string | null;
  content_preview: string | null;
  created_at: string;
}

export interface SnapshotContent {
  id: string;
  source_id: string;
  content_text: string | null;
}

export interface SourceDetail {
  id: string;
  project_id: string;
  original_url: string;
  normalized_url: string;
  status: string;
  duplicate_of_source_id: string | null;
  latest_snapshot: Snapshot | null;
  snapshots: Snapshot[];
  created_at: string;
  updated_at: string;
}

export interface ClaimEvidence {
  snapshot_id: string;
  evidence_excerpt: string;
  locator_json: Record<string, unknown> | null;
  relevance_score: number | null;
  created_at: string;
}

export interface Claim {
  id: string;
  research_pack_id: string;
  project_id: string;
  statement: string;
  claim_type: string;
  support_status: string;
  confidence: number;
  sort_order: number;
  evidences: ClaimEvidence[];
  created_at: string;
}

export interface ResearchPack {
  id: string;
  project_id: string;
  version: number;
  status: string;
  is_stale: boolean;
  stale_at: string | null;
  stale_reason: string | null;
  confidence: number | null;
  unresolved_questions: Record<string, unknown> | Record<string, unknown>[] | null;
  prompt_name: string | null;
  prompt_version: string | null;
  provider: string | null;
  model: string | null;
  input_hash: string | null;
  job_id: string | null;
  provider_response_id: string | null;
  claims: Claim[];
  created_at: string;
  updated_at: string;
}

export interface ScriptSection {
  id: string;
  script_id: string;
  project_id: string;
  research_pack_id: string | null;
  position: number;
  section_type: string;
  title: string | null;
  narration: string;
  narrative_goal: string | null;
  word_count: number;
  estimated_duration_seconds: number;
  verification_status: string;
  claim_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface Script {
  id: string;
  project_id: string;
  version: number;
  status: string;
  is_stale: boolean;
  stale_at: string | null;
  stale_reason: string | null;
  title: string | null;
  research_pack_id: string | null;
  word_count: number;
  estimated_duration_seconds: number;
  words_per_minute_used: number;
  prompt_name: string | null;
  prompt_version: string | null;
  provider: string | null;
  model: string | null;
  input_hash: string | null;
  job_id: string | null;
  provider_response_id: string | null;
  sections: ScriptSection[];
  created_at: string;
  updated_at: string;
}

export interface ScriptSectionUpdate {
  title?: string | null;
  narration?: string | null;
  narrative_goal?: string | null;
  section_type?: string | null;
  claim_ids?: string[] | null;
}
