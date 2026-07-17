"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import type { JobEventRead, JobRead } from "@/lib/contracts";

interface SSEState {
  events: JobEventRead[];
  job: Partial<JobRead> | null;
  connected: boolean;
  complete: boolean;
  terminalStatus: string | null;
  progressPercent: number;
}

export function useJobSSE(jobId: string | null): SSEState {
  const [state, setState] = useState<SSEState>({
    events: [],
    job: null,
    connected: false,
    complete: false,
    terminalStatus: null,
    progressPercent: 0,
  });
  const esRef = useRef<EventSource | null>(null);
  const seenSequences = useRef<Set<number>>(new Set());

  const connect = useCallback(() => {
    if (!jobId) return;

    seenSequences.current = new Set();
    const storageKey = `dark-studio-sse-${jobId}`;
    const lastSequence = sessionStorage.getItem(storageKey);

    let url = `/api/v1/jobs/${jobId}/events`;
    if (lastSequence) {
      url += `?after_sequence=${lastSequence}`;
    }

    const es = new EventSource(url);
    esRef.current = es;

    es.onopen = () => {
      setState((prev) => ({ ...prev, connected: true }));
    };

    es.addEventListener("progress", (e: MessageEvent) => {
      try {
        const data: JobEventRead = JSON.parse(e.data);
        if (seenSequences.current.has(data.sequence)) {
          return;
        }
        seenSequences.current.add(data.sequence);
        const lastId = e.lastEventId;
        if (lastId) {
          sessionStorage.setItem(storageKey, lastId);
        }
        setState((prev) => ({
          ...prev,
          events: [...prev.events, data],
          progressPercent:
            data.progress_percent != null
              ? data.progress_percent
              : prev.progressPercent,
        }));
      } catch {
        // ignore parse errors
      }
    });

    es.addEventListener("complete", (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data) as {
          job_id: string;
          status: string;
          progress_percent: number;
        };
        sessionStorage.removeItem(storageKey);
        setState((prev) => ({
          ...prev,
          job: {
            ...prev.job,
            id: data.job_id,
            status: data.status,
            progress_percent: data.progress_percent,
          },
          complete: true,
          terminalStatus: data.status,
          progressPercent: data.progress_percent ?? prev.progressPercent,
          connected: false,
        }));
      } catch {
        // ignore
      }
      es.close();
    });

    es.onerror = () => {
      setState((prev) => ({ ...prev, connected: false }));
    };
  }, [jobId]);

  useEffect(() => {
    connect();
    return () => {
      esRef.current?.close();
      esRef.current = null;
    };
  }, [connect]);

  return state;
}
