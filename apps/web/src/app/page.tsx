"use client";

import { useRouter } from "next/navigation";
import CreateProjectForm from "@/components/CreateProjectForm";

export default function HomePage() {
  const router = useRouter();

  return (
    <main className="min-h-screen bg-gray-50 py-12">
      <div className="max-w-3xl mx-auto px-4">
        <h1 className="text-3xl font-bold text-gray-900 mb-2 text-center">
          dark-studio
        </h1>
        <p className="text-gray-500 text-center mb-8">
          Crie projetos e acompanhe jobs em tempo real
        </p>
        <CreateProjectForm
          onCreated={(id) => router.push(`/projects/${id}`)}
        />
      </div>
    </main>
  );
}
