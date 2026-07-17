"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import JobProgressPanel from "@/components/JobProgressPanel";
import {
  createJob,
  formatApiError,
  getCurrentApprovedScript,
  getJob,
  listScripts,
  regenerateSection,
  updateScriptStatus,
  updateSection,
} from "@/lib/api";
import type { JobRead, Script, ScriptSection } from "@/lib/contracts";

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    approved: "bg-green-100 text-green-800",
    rejected: "bg-red-100 text-red-800",
    pending: "bg-yellow-100 text-yellow-800",
    draft: "bg-gray-100 text-gray-800",
    verified: "bg-green-100 text-green-800",
    unverified: "bg-orange-100 text-orange-800",
  };
  return (
    <span
      className={`inline-flex px-2 py-0.5 rounded-full text-xs font-medium ${
        colors[status] ?? "bg-gray-100 text-gray-800"
      }`}
    >
      {status}
    </span>
  );
}

function pickWorkingDraftScript(
  scripts: Script[],
  approved: Script | null,
  editingId?: string | null
): Script | null {
  if (editingId) {
    const editing = scripts.find((s) => s.id === editingId);
    if (
      editing &&
      editing.status === "draft" &&
      editing.id !== approved?.id
    ) {
      return editing;
    }
  }

  const drafts = scripts.filter(
    (s) => s.status === "draft" && s.id !== approved?.id
  );
  if (drafts.length === 0) return null;
  return [...drafts].sort((a, b) => b.version - a.version)[0];
}

function ScriptMeta({ script }: { script: Script }) {
  return (
    <div className="flex flex-wrap items-center gap-2 mb-4 text-sm">
      {script.title && <span className="font-medium">{script.title}</span>}
      <span className="text-gray-500">v{script.version}</span>
      <StatusBadge status={script.status} />
      <span className="text-gray-500">
        {script.word_count} palavras &middot; {script.estimated_duration_seconds}s
      </span>
    </div>
  );
}

function ReadOnlySection({ section }: { section: ScriptSection }) {
  return (
    <li className="p-4 border border-gray-100 rounded-md bg-gray-50">
      <div className="flex items-start justify-between gap-2 mb-2">
        <div>
          <span className="text-xs text-gray-500">#{section.position}</span>
          {section.title && (
            <h3 className="text-sm font-semibold text-gray-900">
              {section.title}
            </h3>
          )}
          <p className="text-xs text-gray-500">{section.section_type}</p>
        </div>
        <StatusBadge status={section.verification_status} />
      </div>
      <p className="text-sm text-gray-700 whitespace-pre-wrap">{section.narration}</p>
    </li>
  );
}

function SectionEditor({
  projectId,
  script,
  section,
  onUpdated,
  onRegenerate,
  locked,
}: {
  projectId: string;
  script: Script;
  section: ScriptSection;
  onUpdated: (script: Script) => void;
  onRegenerate: (job: JobRead) => void;
  locked?: boolean;
}) {
  const [narration, setNarration] = useState(section.narration);
  const [saving, setSaving] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      const updated = await updateSection(
        projectId,
        script.id,
        section.id,
        { narration }
      );
      onUpdated(updated);
    } catch (err) {
      setError(formatApiError(err, "Erro ao salvar"));
    } finally {
      setSaving(false);
    }
  }

  async function handleRegenerate() {
    setRegenerating(true);
    setError(null);
    try {
      const job = await regenerateSection(
        projectId,
        script.id,
        section.id
      );
      onRegenerate(job);
    } catch (err) {
      setError(formatApiError(err, "Erro ao regenerar"));
    } finally {
      setRegenerating(false);
    }
  }

  const disabled = locked || saving || regenerating;

  return (
    <li className="p-4 border border-gray-100 rounded-md bg-gray-50">
      <div className="flex items-start justify-between gap-2 mb-2">
        <div>
          <span className="text-xs text-gray-500">#{section.position}</span>
          {section.title && (
            <h3 className="text-sm font-semibold text-gray-900">
              {section.title}
            </h3>
          )}
          <p className="text-xs text-gray-500">{section.section_type}</p>
        </div>
        <StatusBadge status={section.verification_status} />
      </div>

      <div className="flex flex-wrap gap-3 text-xs text-gray-600 mb-2">
        <span>{section.word_count} palavras</span>
        <span>{section.estimated_duration_seconds}s</span>
        {section.claim_ids.length > 0 && (
          <span>claims: {section.claim_ids.join(", ")}</span>
        )}
      </div>

      <textarea
        value={narration}
        onChange={(e) => setNarration(e.target.value)}
        rows={5}
        disabled={disabled}
        className="w-full border border-gray-300 rounded-md px-3 py-2 text-sm mb-2 disabled:opacity-50"
      />

      {error && <p className="text-xs text-red-600 mb-2">{error}</p>}

      <div className="flex gap-2">
        <button
          onClick={handleSave}
          disabled={disabled || narration === section.narration}
          className="px-3 py-1 text-xs bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50"
        >
          {saving ? "Salvando..." : "Salvar"}
        </button>
        <button
          onClick={handleRegenerate}
          disabled={disabled}
          className="px-3 py-1 text-xs bg-purple-600 text-white rounded hover:bg-purple-700 disabled:opacity-50"
        >
          {regenerating ? "Regenerando..." : "Regenerar seção"}
        </button>
      </div>
    </li>
  );
}

export default function ScriptPage() {
  const { id } = useParams<{ id: string }>();
  const [approvedScript, setApprovedScript] = useState<Script | null>(null);
  const [workingScript, setWorkingScript] = useState<Script | null>(null);
  const [activeJob, setActiveJob] = useState<JobRead | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [approving, setApproving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const editingScriptIdRef = useRef<string | null>(null);

  const loadData = useCallback(async () => {
    if (!id) return;
    const [approved, scripts] = await Promise.all([
      getCurrentApprovedScript(id),
      listScripts(id),
    ]);
    setApprovedScript(approved);
    const working = pickWorkingDraftScript(
      scripts,
      approved,
      editingScriptIdRef.current
    );
    setWorkingScript(working);
    if (working) {
      editingScriptIdRef.current = working.id;
    }
  }, [id]);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    (async () => {
      try {
        setLoading(true);
        await loadData();
        if (!cancelled) setError(null);
      } catch (err) {
        if (!cancelled) {
          setError(formatApiError(err, "Erro ao carregar"));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [id, loadData]);

  function handleWorkingUpdated(script: Script) {
    editingScriptIdRef.current = script.id;
    setWorkingScript(script);
  }

  async function handleGenerate() {
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      const job = await createJob(id, { job_type: "generate_script" });
      setActiveJob(job);
    } catch (err) {
      setError(formatApiError(err, "Erro ao gerar roteiro"));
    } finally {
      setBusy(false);
    }
  }

  async function handleApprove() {
    if (!id || !workingScript) return;
    setApproving(true);
    setError(null);
    try {
      const updated = await updateScriptStatus(id, workingScript.id, "approved");
      setApprovedScript(updated);
      setWorkingScript(null);
      editingScriptIdRef.current = null;
    } catch (err) {
      setError(formatApiError(err, "Erro ao aprovar roteiro"));
    } finally {
      setApproving(false);
    }
  }

  async function handleJobComplete(status: string) {
    const jobId = activeJob?.id;
    setActiveJob(null);
    if (status !== "completed" || !jobId) return;

    try {
      const job = await getJob(jobId);
      const scriptId = job.output_json?.script_id;
      if (typeof scriptId === "string") {
        editingScriptIdRef.current = scriptId;
      }
      await loadData();
      setError(null);
    } catch (err) {
      setError(formatApiError(err, "Erro ao atualizar dados"));
    }
  }

  const actionLocked = busy || approving || !!activeJob;
  const hasUnverified =
    workingScript?.sections.some(
      (s) => s.verification_status === "unverified"
    ) ?? false;

  return (
    <main className="min-h-screen bg-gray-50 py-12">
      <div className="max-w-3xl mx-auto px-4">
        <div className="mb-6 flex items-center justify-between">
          <h1 className="text-2xl font-bold text-gray-900">Roteiro</h1>
          <Link
            href={`/projects/${id}`}
            className="text-sm text-blue-600 hover:underline"
          >
            &larr; Voltar ao projeto
          </Link>
        </div>

        {error && (
          <div className="mb-4 p-3 bg-red-50 text-red-700 rounded text-sm">
            {error}
          </div>
        )}

        {approvedScript?.is_stale && (
          <div className="mb-4 p-3 bg-amber-50 text-amber-800 rounded text-sm border border-amber-200">
            <strong>Roteiro aprovado desatualizado.</strong>
            {approvedScript.stale_reason && ` ${approvedScript.stale_reason}`}
          </div>
        )}

        {hasUnverified && (
          <div className="mb-4 p-3 bg-orange-50 text-orange-800 rounded text-sm border border-orange-200">
            Existem seções não verificadas. Revise antes de aprovar.
          </div>
        )}

        <section className="mb-6 p-6 bg-white rounded-lg border border-gray-200">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Gerar roteiro</h2>
            <button
              onClick={handleGenerate}
              disabled={actionLocked}
              className="px-4 py-2 bg-blue-600 text-white text-sm font-medium rounded-md hover:bg-blue-700 disabled:opacity-50"
            >
              {busy ? "Iniciando..." : "Gerar roteiro"}
            </button>
          </div>
        </section>

        {activeJob && (
          <div className="mb-6">
            <JobProgressPanel
              jobId={activeJob.id}
              onComplete={handleJobComplete}
            />
          </div>
        )}

        <section className="p-6 bg-white rounded-lg border border-gray-200 mb-6">
          <h2 className="text-lg font-semibold mb-3">Roteiro aprovado</h2>
          {loading ? (
            <p className="text-sm text-gray-500">Carregando...</p>
          ) : !approvedScript ? (
            <p className="text-sm text-gray-500">Nenhum roteiro aprovado ainda.</p>
          ) : (
            <>
              <ScriptMeta script={approvedScript} />
              <ul className="space-y-4">
                {approvedScript.sections
                  .slice()
                  .sort((a, b) => a.position - b.position)
                  .map((section) => (
                    <ReadOnlySection key={section.id} section={section} />
                  ))}
              </ul>
            </>
          )}
        </section>

        <section className="p-6 bg-white rounded-lg border border-gray-200">
          <h2 className="text-lg font-semibold mb-3">Rascunho em elaboração</h2>

          {loading ? (
            <p className="text-sm text-gray-500">Carregando...</p>
          ) : !workingScript ? (
            <p className="text-sm text-gray-500">Nenhum rascunho ativo.</p>
          ) : (
            <>
              <ScriptMeta script={workingScript} />

              <ul className="space-y-4">
                {workingScript.sections
                  .slice()
                  .sort((a, b) => a.position - b.position)
                  .map((section) => (
                    <SectionEditor
                      key={`${section.id}-${section.updated_at}`}
                      projectId={id}
                      script={workingScript}
                      section={section}
                      onUpdated={handleWorkingUpdated}
                      onRegenerate={setActiveJob}
                      locked={actionLocked}
                    />
                  ))}
              </ul>

              {workingScript.status !== "approved" &&
                workingScript.sections.length > 0 && (
                  <button
                    onClick={handleApprove}
                    disabled={actionLocked}
                    className="mt-4 px-4 py-2 bg-green-600 text-white text-sm font-medium rounded-md hover:bg-green-700 disabled:opacity-50"
                  >
                    {approving ? "Aprovando..." : "Aprovar roteiro"}
                  </button>
                )}
            </>
          )}
        </section>
      </div>
    </main>
  );
}
