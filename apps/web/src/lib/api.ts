import type {
  ProjectCreate,
  ProjectRead,
  JobRead,
  JobCreate,
  SourceListItem,
  SourceDetail,
  SnapshotContent,
  ResearchPack,
  Script,
  ScriptSectionUpdate,
} from "./contracts";

const BASE = "/api/v1";

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...options?.headers },
    ...options,
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status}: ${body}`);
  }
  return res.json();
}

export function formatApiError(err: unknown, fallback: string): string {
  if (!(err instanceof Error)) return fallback;
  const match = err.message.match(/^(\d{3}):\s*([\s\S]*)$/);
  if (!match) return err.message || fallback;

  const status = match[1];
  const raw = match[2].trim();
  let detail: unknown = raw;
  try {
    const json = JSON.parse(raw) as { detail?: unknown };
    detail = json.detail ?? json;
  } catch {
    /* plain text body */
  }

  if (status === "409") {
    const text = typeof detail === "string" ? detail : "";
    if (text.includes("Idempotency")) {
      return "Conflito: já existe um job com a mesma chave e parâmetros diferentes.";
    }
    return text || "Conflito: operação não pode ser concluída neste estado.";
  }

  if (status === "422") {
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object") {
      const d = detail as { code?: string; message?: string };
      const pt: Record<string, string> = {
        PACK_STALE: "Não é possível aprovar um pack desatualizado. Gere um novo pack.",
        NO_SUPPORTED_CLAIMS:
          "Projeto factual exige ao menos uma claim suportada com evidência.",
        EVIDENCE_NOT_ANCHORED: "Claim suportada sem evidência ancorada válida.",
        EMPTY_EVIDENCE_EXCERPT: "Existe evidência com trecho vazio.",
        SCRIPT_STALE: "Não é possível aprovar um roteiro desatualizado.",
        UNVERIFIED_SECTION: "Existem seções não verificadas. Revise antes de aprovar.",
        MISSING_CLAIMS: "Seção factual exige referências a claims.",
        INVALID_CLAIM: "Referência a claim inválida.",
        UNSUPPORTED_CLAIM: "Seção usa claim não suportada.",
      };
      if (d.code && pt[d.code]) return pt[d.code];
      if (d.message) return d.message;
    }
    return raw || fallback;
  }

  return err.message || fallback;
}

async function requestOptional<T>(url: string, options?: RequestInit): Promise<T | null> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...options?.headers },
    ...options,
  });
  if (res.status === 404) return null;
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status}: ${body}`);
  }
  return res.json();
}

export async function createProject(data: ProjectCreate): Promise<ProjectRead> {
  return request<ProjectRead>(`${BASE}/projects`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function listProjects(): Promise<ProjectRead[]> {
  return request<ProjectRead[]>(`${BASE}/projects`);
}

export async function getProject(id: string): Promise<ProjectRead> {
  return request<ProjectRead>(`${BASE}/projects/${id}`);
}

export async function createJob(
  projectId: string,
  body?: JobCreate
): Promise<JobRead> {
  const payload = body ?? { job_type: "test_job" as const };
  return request<JobRead>(`${BASE}/projects/${projectId}/jobs`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getJob(jobId: string): Promise<JobRead> {
  return request<JobRead>(`${BASE}/jobs/${jobId}`);
}

export async function addSources(
  projectId: string,
  urls: string[]
): Promise<SourceListItem[]> {
  return request<SourceListItem[]>(`${BASE}/projects/${projectId}/sources`, {
    method: "POST",
    body: JSON.stringify({ urls }),
  });
}

export async function listSources(projectId: string): Promise<SourceListItem[]> {
  return request<SourceListItem[]>(`${BASE}/projects/${projectId}/sources`);
}

export async function getSource(
  projectId: string,
  sourceId: string
): Promise<SourceDetail> {
  return request<SourceDetail>(
    `${BASE}/projects/${projectId}/sources/${sourceId}`
  );
}

export async function getSnapshotContent(
  projectId: string,
  sourceId: string,
  snapshotId: string
): Promise<SnapshotContent> {
  return request<SnapshotContent>(
    `${BASE}/projects/${projectId}/sources/${sourceId}/snapshots/${snapshotId}/content`
  );
}

export async function updateSourceStatus(
  projectId: string,
  sourceId: string,
  status: "approved" | "rejected"
): Promise<SourceListItem> {
  return request<SourceListItem>(
    `${BASE}/projects/${projectId}/sources/${sourceId}/status`,
    {
      method: "POST",
      body: JSON.stringify({ status }),
    }
  );
}

export async function listResearchPacks(
  projectId: string
): Promise<ResearchPack[]> {
  return request<ResearchPack[]>(
    `${BASE}/projects/${projectId}/research-packs`
  );
}

export async function getCurrentApprovedPack(
  projectId: string
): Promise<ResearchPack | null> {
  return requestOptional<ResearchPack>(
    `${BASE}/projects/${projectId}/research-packs/current-approved`
  );
}

export async function getResearchPack(
  projectId: string,
  packId: string
): Promise<ResearchPack> {
  return request<ResearchPack>(
    `${BASE}/projects/${projectId}/research-packs/${packId}`
  );
}

export async function updatePackStatus(
  projectId: string,
  packId: string,
  status: "approved" | "rejected"
): Promise<ResearchPack> {
  return request<ResearchPack>(
    `${BASE}/projects/${projectId}/research-packs/${packId}/status`,
    {
      method: "POST",
      body: JSON.stringify({ status }),
    }
  );
}

export async function listScripts(projectId: string): Promise<Script[]> {
  return request<Script[]>(`${BASE}/projects/${projectId}/scripts`);
}

export async function getCurrentApprovedScript(
  projectId: string
): Promise<Script | null> {
  return requestOptional<Script>(
    `${BASE}/projects/${projectId}/scripts/current-approved`
  );
}

export async function getScript(
  projectId: string,
  scriptId: string
): Promise<Script> {
  return request<Script>(
    `${BASE}/projects/${projectId}/scripts/${scriptId}`
  );
}

export async function updateSection(
  projectId: string,
  scriptId: string,
  sectionId: string,
  body: ScriptSectionUpdate
): Promise<Script> {
  return request<Script>(
    `${BASE}/projects/${projectId}/scripts/${scriptId}/sections/${sectionId}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    }
  );
}

export async function updateScriptStatus(
  projectId: string,
  scriptId: string,
  status: "approved" | "rejected"
): Promise<Script> {
  return request<Script>(
    `${BASE}/projects/${projectId}/scripts/${scriptId}/status`,
    {
      method: "POST",
      body: JSON.stringify({ status }),
    }
  );
}

export async function regenerateSection(
  projectId: string,
  scriptId: string,
  sectionId: string
): Promise<JobRead> {
  return request<JobRead>(
    `${BASE}/projects/${projectId}/scripts/${scriptId}/sections/${sectionId}/regenerate`,
    { method: "POST", body: JSON.stringify({}) }
  );
}
