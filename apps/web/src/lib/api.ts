import type { ProjectCreate, ProjectRead, JobRead } from "./contracts";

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

export async function createJob(projectId: string): Promise<JobRead> {
  return request<JobRead>(`${BASE}/projects/${projectId}/jobs`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function getJob(jobId: string): Promise<JobRead> {
  return request<JobRead>(`${BASE}/jobs/${jobId}`);
}
