"use client";

import { useState, type FormEvent } from "react";
import { createProject } from "@/lib/api";

interface Props {
  onCreated: (id: string) => void;
}

export default function CreateProjectForm({ onCreated }: Props) {
  const [name, setName] = useState("");
  const [topic, setTopic] = useState("");
  const [contentMode, setContentMode] = useState<
    "commentary" | "factual" | "fictional"
  >("commentary");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const project = await createProject({
        name: name.trim(),
        topic: topic.trim() || undefined,
        content_mode: contentMode,
      });
      onCreated(project.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro ao criar projeto");
    } finally {
      setLoading(false);
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="max-w-lg mx-auto p-6 bg-white rounded-lg border border-gray-200"
    >
      <h2 className="text-xl font-semibold mb-4">Novo Projeto</h2>

      {error && (
        <div className="mb-4 p-3 bg-red-50 text-red-700 rounded text-sm">
          {error}
        </div>
      )}

      <div className="mb-4">
        <label className="block text-sm font-medium text-gray-700 mb-1">
          Nome
        </label>
        <input
          type="text"
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
          className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
          placeholder="Meu projeto"
        />
      </div>

      <div className="mb-4">
        <label className="block text-sm font-medium text-gray-700 mb-1">
          Topico
        </label>
        <input
          type="text"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
          className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
          placeholder="Tema do projeto"
        />
      </div>

      <div className="mb-4">
        <label className="block text-sm font-medium text-gray-700 mb-1">
          Modo de conteudo
        </label>
        <select
          value={contentMode}
          onChange={(e) =>
            setContentMode(
              e.target.value as "commentary" | "factual" | "fictional"
            )
          }
          className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
        >
          <option value="commentary">Comentario</option>
          <option value="factual">Factual</option>
          <option value="fictional">Ficcional</option>
        </select>
      </div>

      <button
        type="submit"
        disabled={loading || !name.trim()}
        className="w-full py-2 px-4 bg-blue-600 text-white font-medium rounded-md hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
      >
        {loading ? "Criando..." : "Criar Projeto"}
      </button>
    </form>
  );
}
