"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import type { JobEventRead, JobRead } from "@/lib/contracts";

interface SSEState {
  events: JobEventRead[];
  job: JobRead | null;
  connected: boolean;
  complete: boolean;
}

export function useJobSSE(jobId: string | null): SSEState {
  const [state, setState] = useState<SSEState>({
    events: [],
    job: null,
    connected: false,
    complete: false,
  });
  const esRef = useRef<EventSource | null>(null);
  const eventsRef = useRef<JobEventRead[]>([]);

  const connect = useCallback(() => {
    if (!jobId) return;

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
        const lastId = e.lastEventId;
        if (lastId) {
          sessionStorage.setItem(storageKey, lastId);
        }
        eventsRef.current = [...eventsRef.current, data];
        setState((prev) => ({
          ...prev,
          events: eventsRef.current,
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
        setState((prev) => ({
          ...prev,
          job: {
            ...prev.job,
            id: data.job_id,
            status: data.status,
            progress_percent: data.progress_percent,
          } as JobRead,
          complete: true,
          connected: false,
        }));
      } catch {
        // ignore
      }
      es.close();
    });

    es.onerror = () => {
      setState((prev) => ({ ...prev, connected: false }));
      // EventSource will auto-reconnect with Last-Event-ID
    };
  }, [jobId]);

  useEffect(() => {
    connect();
    return () => {
      esRef.current?.close();
    };
  }, [connect]);

  return state;
}
