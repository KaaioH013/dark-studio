"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import JobProgressPanel from "@/components/JobProgressPanel";
import {
  addSources,
  createJob,
  formatApiError,
  getCurrentApprovedPack,
  getJob,
  listResearchPacks,
  listSources,
  updatePackStatus,
  updateSourceStatus,
} from "@/lib/api";
import type { JobRead, ResearchPack, SourceListItem } from "@/lib/contracts";

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    approved: "bg-green-100 text-green-800",
    rejected: "bg-red-100 text-red-800",
    pending: "bg-yellow-100 text-yellow-800",
    completed: "bg-green-100 text-green-800",
    failed: "bg-red-100 text-red-800",
    extracted: "bg-blue-100 text-blue-800",
    draft: "bg-gray-100 text-gray-800",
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

function pickWorkingDraftPack(
  packs: ResearchPack[],
  approved: ResearchPack | null,
  pipelinePackId?: string | null
): ResearchPack | null {
  if (pipelinePackId) {
    const fromPipeline = packs.find((p) => p.id === pipelinePackId);
    if (
      fromPipeline &&
      fromPipeline.status === "draft" &&
      fromPipeline.id !== approved?.id
    ) {
      return fromPipeline;
    }
  }

  const drafts = packs.filter(
    (p) => p.status === "draft" && p.id !== approved?.id
  );
  if (drafts.length === 0) return null;
  return [...drafts].sort((a, b) => b.version - a.version)[0];
}

function PackPanel({
  pack,
  title,
  onApprove,
  approveDisabled,
  approving,
}: {
  pack: ResearchPack;
  title: string;
  onApprove?: () => void;
  approveDisabled?: boolean;
  approving?: boolean;
}) {
  return (
    <div className="mb-6">
      <h3 className="text-base font-semibold text-gray-900 mb-3">{title}</h3>
      <div className="flex items-center gap-2 mb-4 text-sm">
        <span className="text-gray-600">v{pack.version}</span>
        <StatusBadge status={pack.status} />
        {pack.confidence != null && (
          <span className="text-gray-500">
            confiança: {(pack.confidence * 100).toFixed(0)}%
          </span>
        )}
      </div>

      {pack.claims.length === 0 ? (
        <p className="text-sm text-gray-500">Sem claims.</p>
      ) : (
        <ul className="space-y-4">
          {pack.claims
            .slice()
            .sort((a, b) => a.sort_order - b.sort_order)
            .map((claim) => (
              <li
                key={claim.id}
                className="p-3 border border-gray-100 rounded-md"
              >
                <p className="text-sm font-medium text-gray-900 mb-1">
                  {claim.statement}
                </p>
                <div className="flex gap-2 text-xs text-gray-500 mb-2">
                  <StatusBadge status={claim.support_status} />
                  <span>{claim.claim_type}</span>
                </div>
                {claim.evidences.length > 0 && (
                  <ul className="space-y-1">
                    {claim.evidences.map((ev, i) => (
                      <li
                        key={`${claim.id}-${i}`}
                        className="text-xs text-gray-600 pl-2 border-l-2 border-gray-200"
                      >
                        {ev.evidence_excerpt}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
        </ul>
      )}

      {onApprove && pack.status !== "approved" && pack.claims.length > 0 && (
        <button
          onClick={onApprove}
          disabled={approveDisabled}
          className="mt-4 px-4 py-2 bg-green-600 text-white text-sm font-medium rounded-md hover:bg-green-700 disabled:opacity-50"
        >
          {approving ? "Aprovando..." : "Aprovar pack"}
        </button>
      )}
    </div>
  );
}

export default function ResearchPage() {
  const { id } = useParams<{ id: string }>();
  const [urlsText, setUrlsText] = useState("");
  const [sources, setSources] = useState<SourceListItem[]>([]);
  const [approvedPack, setApprovedPack] = useState<ResearchPack | null>(null);
  const [workingPack, setWorkingPack] = useState<ResearchPack | null>(null);
  const [activeJob, setActiveJob] = useState<JobRead | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [approving, setApproving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pipelinePackIdRef = useRef<string | null>(null);

  const loadData = useCallback(
    async (pipelinePackId?: string | null) => {
      if (!id) return;
      const [srcs, approved, packs] = await Promise.all([
        listSources(id),
        getCurrentApprovedPack(id),
        listResearchPacks(id),
      ]);
      setSources(srcs);
      setApprovedPack(approved);
      setWorkingPack(
        pickWorkingDraftPack(
          packs,
          approved,
          pipelinePackId ?? pipelinePackIdRef.current
        )
      );
    },
    [id]
  );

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

  async function handleAddAndExtract() {
    if (!id) return;
    const urls = urlsText
      .split("\n")
      .map((u) => u.trim())
      .filter(Boolean);
    if (urls.length === 0) {
      setError("Informe ao menos uma URL");
      return;
    }

    setBusy(true);
    setError(null);
    try {
      await addSources(id, urls);
      setUrlsText("");
      const job = await createJob(id, { job_type: "extract_research_sources" });
      setActiveJob(job);
    } catch (err) {
      setError(formatApiError(err, "Erro ao adicionar fontes"));
    } finally {
      setBusy(false);
    }
  }

  async function handleSourceStatus(
    sourceId: string,
    status: "approved" | "rejected"
  ) {
    if (!id) return;
    setError(null);
    try {
      await updateSourceStatus(id, sourceId, status);
      await loadData();
    } catch (err) {
      setError(formatApiError(err, "Erro ao atualizar fonte"));
    }
  }

  async function handleBuildPack() {
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      const job = await createJob(id, { job_type: "build_research_pack" });
      setActiveJob(job);
    } catch (err) {
      setError(formatApiError(err, "Erro ao gerar pack"));
    } finally {
      setBusy(false);
    }
  }

  async function handleApprovePack() {
    if (!id || !workingPack) return;
    setApproving(true);
    setError(null);
    try {
      const updated = await updatePackStatus(id, workingPack.id, "approved");
      setWorkingPack(null);
      setApprovedPack(updated);
      pipelinePackIdRef.current = null;
    } catch (err) {
      setError(formatApiError(err, "Erro ao aprovar pack"));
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
      const packId = job.output_json?.research_pack_id;
      if (typeof packId === "string") {
        pipelinePackIdRef.current = packId;
      }
      await loadData(typeof packId === "string" ? packId : null);
      setError(null);
    } catch (err) {
      setError(formatApiError(err, "Erro ao atualizar dados"));
    }
  }

  const actionLocked = busy || approving;

  return (
    <main className="min-h-screen bg-gray-50 py-12">
      <div className="max-w-3xl mx-auto px-4">
        <div className="mb-6 flex items-center justify-between">
          <h1 className="text-2xl font-bold text-gray-900">Pesquisa</h1>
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

        {approvedPack?.is_stale && (
          <div className="mb-4 p-3 bg-amber-50 text-amber-800 rounded text-sm border border-amber-200">
            <strong>Pack aprovado desatualizado.</strong>
            {approvedPack.stale_reason && ` ${approvedPack.stale_reason}`}
          </div>
        )}

        <section className="mb-6 p-6 bg-white rounded-lg border border-gray-200">
          <h2 className="text-lg font-semibold mb-3">Adicionar fontes</h2>
          <textarea
            value={urlsText}
            onChange={(e) => setUrlsText(e.target.value)}
            placeholder={"Uma URL por linha\nhttps://exemplo.com/artigo"}
            rows={4}
            className="w-full border border-gray-300 rounded-md px-3 py-2 text-sm mb-3"
          />
          <button
            onClick={handleAddAndExtract}
            disabled={actionLocked}
            className="px-4 py-2 bg-blue-600 text-white text-sm font-medium rounded-md hover:bg-blue-700 disabled:opacity-50"
          >
            {busy ? "Processando..." : "Adicionar fontes e extrair"}
          </button>
        </section>

        {activeJob && (
          <div className="mb-6">
            <JobProgressPanel
              jobId={activeJob.id}
              onComplete={handleJobComplete}
            />
          </div>
        )}

        <section className="mb-6 p-6 bg-white rounded-lg border border-gray-200">
          <h2 className="text-lg font-semibold mb-3">
            Fontes ({sources.length})
          </h2>
          {loading ? (
            <p className="text-sm text-gray-500">Carregando...</p>
          ) : sources.length === 0 ? (
            <p className="text-sm text-gray-500">Nenhuma fonte adicionada.</p>
          ) : (
            <ul className="space-y-3">
              {sources.map((source) => (
                <li
                  key={source.id}
                  className="p-3 border border-gray-100 rounded-md bg-gray-50"
                >
                  <div className="flex items-start justify-between gap-2 mb-1">
                    <a
                      href={source.original_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-sm text-blue-600 hover:underline break-all"
                    >
                      {source.original_url}
                    </a>
                    <StatusBadge status={source.status} />
                  </div>
                  {source.latest_snapshot?.content_preview && (
                    <p className="text-xs text-gray-600 mt-1 line-clamp-2">
                      {source.latest_snapshot.content_preview}
                    </p>
                  )}
                  {source.latest_snapshot?.title && (
                    <p className="text-xs text-gray-500 mt-0.5">
                      {source.latest_snapshot.title}
                    </p>
                  )}
                  {source.status === "pending" && (
                    <div className="flex gap-2 mt-2">
                      <button
                        onClick={() => handleSourceStatus(source.id, "approved")}
                        disabled={actionLocked}
                        className="px-2 py-1 text-xs bg-green-600 text-white rounded hover:bg-green-700 disabled:opacity-50"
                      >
                        Aprovar
                      </button>
                      <button
                        onClick={() => handleSourceStatus(source.id, "rejected")}
                        disabled={actionLocked}
                        className="px-2 py-1 text-xs bg-red-600 text-white rounded hover:bg-red-700 disabled:opacity-50"
                      >
                        Rejeitar
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="mb-6 p-6 bg-white rounded-lg border border-gray-200">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-lg font-semibold">Research Pack</h2>
            <button
              onClick={handleBuildPack}
              disabled={actionLocked || sources.length === 0}
              className="px-4 py-2 bg-purple-600 text-white text-sm font-medium rounded-md hover:bg-purple-700 disabled:opacity-50"
            >
              Gerar research pack
            </button>
          </div>

          {loading ? (
            <p className="text-sm text-gray-500">Carregando...</p>
          ) : !approvedPack && !workingPack ? (
            <p className="text-sm text-gray-500">Nenhum pack gerado ainda.</p>
          ) : (
            <>
              {approvedPack && (
                <PackPanel pack={approvedPack} title="Pack aprovado" />
              )}
              {workingPack && (
                <PackPanel
                  pack={workingPack}
                  title="Rascunho em elaboração"
                  onApprove={handleApprovePack}
                  approveDisabled={actionLocked}
                  approving={approving}
                />
              )}
            </>
          )}
        </section>
      </div>
    </main>
  );
}
