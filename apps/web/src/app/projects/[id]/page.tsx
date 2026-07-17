"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import JobProgressPanel from "@/components/JobProgressPanel";
import { getProject, createJob } from "@/lib/api";
import type { ProjectRead, JobRead } from "@/lib/contracts";

export default function ProjectDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [project, setProject] = useState<ProjectRead | null>(null);
  const [job, setJob] = useState<JobRead | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (id) {
      getProject(id).then(setProject).catch(() => setError("Projeto nao encontrado"));
    }
  }, [id]);

  async function handleCreateJob() {
    if (!id) return;
    setCreating(true);
    setError(null);
    try {
      const newJob = await createJob(id);
      setJob(newJob);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro ao criar job");
    } finally {
      setCreating(false);
    }
  }

  if (error && !project) {
    return (
      <main className="min-h-screen bg-gray-50 py-12">
        <div className="max-w-lg mx-auto p-6 bg-red-50 text-red-700 rounded">
          {error}
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-gray-50 py-12">
      <div className="max-w-3xl mx-auto px-4">
        {project && (
          <div className="mb-6 text-center">
            <h1 className="text-2xl font-bold text-gray-900">{project.name}</h1>
            <p className="text-gray-500 text-sm mt-1">
              {project.content_mode} &middot; {project.language}
            </p>
            {project.topic && (
              <p className="text-gray-600 mt-1">{project.topic}</p>
            )}
            <nav className="flex justify-center gap-4 mt-4">
              <Link
                href={`/projects/${id}/research`}
                className="text-sm text-blue-600 hover:underline font-medium"
              >
                Pesquisa
              </Link>
              <Link
                href={`/projects/${id}/script`}
                className="text-sm text-blue-600 hover:underline font-medium"
              >
                Roteiro
              </Link>
            </nav>
          </div>
        )}

        {error && (
          <div className="mb-4 p-3 bg-red-50 text-red-700 rounded text-sm">
            {error}
          </div>
        )}

        {!job ? (
          <div className="text-center">
            <button
              onClick={handleCreateJob}
              disabled={creating}
              className="px-6 py-2 bg-green-600 text-white font-medium rounded-md hover:bg-green-700 disabled:opacity-50 transition-colors"
            >
              {creating ? "Criando job..." : "Criar Job de Teste"}
            </button>
          </div>
        ) : (
          <JobProgressPanel jobId={job.id} />
        )}
      </div>
    </main>
  );
}
