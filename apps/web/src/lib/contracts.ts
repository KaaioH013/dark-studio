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
