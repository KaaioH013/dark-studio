"use client";

import { useJobSSE } from "./SSEProvider";
import { getJob } from "@/lib/api";
import { useEffect, useRef, useState } from "react";
import type { JobRead } from "@/lib/contracts";

interface Props {
  jobId: string;
  onComplete?: (status: string) => void;
}

export default function JobProgressPanel({ jobId, onComplete }: Props) {
  const { events, connected, complete, terminalStatus, progressPercent } =
    useJobSSE(jobId);
  const [job, setJob] = useState<JobRead | null>(null);
  const notifiedRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    getJob(jobId)
      .then((data) => {
        if (!cancelled) setJob(data);
      })
      .catch(console.error);
    return () => {
      cancelled = true;
    };
  }, [jobId]);

  useEffect(() => {
    if (!complete || !terminalStatus || notifiedRef.current) return;
    notifiedRef.current = true;
    getJob(jobId)
      .then((fresh) => {
        setJob(fresh);
        onComplete?.(fresh.status);
      })
      .catch(() => {
        onComplete?.(terminalStatus);
      });
  }, [complete, terminalStatus, jobId, onComplete]);

  const progress =
    progressPercent ||
    job?.progress_percent ||
    events.reduce(
      (max, ev) =>
        ev.progress_percent != null && ev.progress_percent > max
          ? ev.progress_percent
          : max,
      0
    );
  const status = terminalStatus || job?.status || "pending";

  const banner =
    status === "completed"
      ? { cls: "bg-green-50 text-green-700", text: "Job concluido com sucesso!" }
      : status === "failed"
        ? {
            cls: "bg-red-50 text-red-700",
            text: job?.error_message || "Job falhou.",
          }
        : status === "cancelled"
          ? { cls: "bg-yellow-50 text-yellow-800", text: "Job cancelado." }
          : null;

  return (
    <div className="max-w-lg mx-auto p-6 bg-white rounded-lg border border-gray-200">
      <h2 className="text-xl font-semibold mb-4">
        Job{" "}
        <code className="text-sm bg-gray-100 px-2 py-0.5 rounded">
          {jobId.slice(0, 8)}...
        </code>
      </h2>

      <div className="mb-4">
        <div className="flex items-center justify-between mb-1">
          <span className="text-sm font-medium text-gray-700">Progresso</span>
          <span className="text-sm text-gray-500">{progress}%</span>
        </div>
        <div className="w-full bg-gray-200 rounded-full h-3">
          <div
            className="bg-blue-600 h-3 rounded-full transition-all duration-500"
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>

      <div className="flex items-center gap-2 mb-4">
        <span className="text-sm text-gray-700">Status:</span>
        <span
          className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${
            status === "completed"
              ? "bg-green-100 text-green-800"
              : status === "failed"
                ? "bg-red-100 text-red-800"
                : status === "cancelled"
                  ? "bg-yellow-100 text-yellow-800"
                  : status === "running"
                    ? "bg-blue-100 text-blue-800"
                    : "bg-gray-100 text-gray-800"
          }`}
        >
          {status}
        </span>
        <span
          className={`inline-block w-2 h-2 rounded-full ${
            connected ? "bg-green-500" : "bg-red-500"
          }`}
          title={connected ? "Conectado" : "Desconectado"}
        />
      </div>

      {complete && banner && (
        <div className={`mb-4 p-3 rounded text-sm ${banner.cls}`}>
          {banner.text}
        </div>
      )}

      {job?.error_message && status !== "failed" && (
        <div className="mb-4 p-3 bg-red-50 text-red-700 rounded text-sm">
          {job.error_message}
        </div>
      )}

      {events.length > 0 && (
        <div className="border-t border-gray-200 pt-4">
          <h3 className="text-sm font-medium text-gray-700 mb-2">Eventos</h3>
          <ul className="space-y-1 max-h-64 overflow-y-auto">
            {events.map((event) => (
              <li
                key={`${event.job_id}-${event.sequence}`}
                className="text-xs py-1 px-2 bg-gray-50 rounded flex justify-between"
              >
                <span>
                  [{event.sequence}] {event.label}
                </span>
                <span className="text-gray-400">
                  {event.progress_percent != null
                    ? `${event.progress_percent}%`
                    : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
