# dark-studio

Monorepo para AI-powered video creation studio.

## Marcos

### Marco 1 — Fundacao
- **API** (FastAPI + SQLite + Alembic)
- **Worker** (processo/container separado com lease, retry e heartbeat)
- **Frontend** (Next.js App Router + TypeScript + Tailwind)
- **SSE** para acompanhamento de jobs em tempo real
- **Docker Compose** com 4 servicos (migrate, api, worker, web)

### Marco 2 — Pesquisa factual + roteiro
- Fontes com URLs manuais, snapshots imutaveis e chunks
- Extração segura (SSRF) via httpx + trafilatura (sem browser automation)
- Research Pack versionado com claims e evidence_excerpt
- Roteiro versionado com claim_ids e verification_status
- Jobs: `extract_research_sources`, `build_research_pack`, `generate_script`, `regenerate_section`
- LLM: FakeLLMProvider (padrao) + OpenAI Responses API (opcional)
- CostEvent com reserva/reconciliacao de orcamento

---

## Pre-requisitos

- Docker e Docker Compose
- Para desenvolvimento local: Python 3.12+, Node.js 22+

---

## Executar com Docker

```bash
docker compose up --build
```

Servicos:

| Servico    | Porta host | URL / notas |
|-----------|------------|-------------|
| Web       | 3001       | http://localhost:3001 |
| API       | 8001       | http://localhost:8001 |
| Worker    | --         | Processo/container separado (sem porta HTTP); polling loop com lease |
| Migrate   | --         | Executa `alembic upgrade head` e encerra |

Por padrao `LLM_PROVIDER=fake` (sem chamadas pagas). Para OpenAI real, configure `OPENAI_API_KEY` e `LLM_MODEL` (modelo com Structured Outputs).

---

## Executar localmente (dev)

### API + Worker

```bash
cd apps/worker
python -m venv .venv
source .venv/bin/activate  # ou .venv\Scripts\activate no Windows
pip install -e ".[dev]"

# Migrate
DATABASE_URL=sqlite+aiosqlite:///./dark.db alembic upgrade head

# Start API
DATABASE_URL=sqlite+aiosqlite:///./dark.db LLM_PROVIDER=fake uvicorn src.main:app --reload --port 8000

# Start Worker (em outro terminal)
DATABASE_URL=sqlite+aiosqlite:///./dark.db LLM_PROVIDER=fake python -m src.worker
```

### Frontend

```bash
cd apps/web
npm install
INTERNAL_API_URL=http://localhost:8000 npm run dev
```

Abra http://localhost:3000.

Paginas Marco 2:
- `/projects/[id]/research` — fontes, extracao, Research Pack
- `/projects/[id]/script` — roteiro e aprovacao

---

## Endpoints da API (resumo)

### Marco 1
| Metodo | Path | Descricao |
|--------|------|-----------|
| GET | /api/v1/health | Health check |
| POST | /api/v1/projects | Criar projeto |
| GET | /api/v1/projects | Listar projetos |
| GET | /api/v1/projects/{id} | Detalhe do projeto |
| PATCH | /api/v1/projects/{id} | Atualizar projeto |
| POST | /api/v1/projects/{id}/jobs | Criar job (202 novo / 200 idempotente / 409 conflito) |
| GET | /api/v1/jobs/{id} | Detalhe do job |
| GET | /api/v1/jobs/{id}/events | SSE stream de eventos |
| POST | /api/v1/jobs/{id}/cancel | Cancelar job |

### Marco 2
| Metodo | Path | Descricao |
|--------|------|-----------|
| POST | /api/v1/projects/{id}/sources | Cadastrar URLs |
| GET | /api/v1/projects/{id}/sources | Listar fontes (preview) |
| GET | /api/v1/projects/{id}/sources/{sid} | Detalhe da fonte |
| GET | /api/v1/projects/{id}/sources/{sid}/snapshots | Historico de capturas |
| GET | /api/v1/projects/{id}/sources/{sid}/snapshots/{snap}/content | Conteudo completo |
| GET | /api/v1/projects/{id}/sources/{sid}/snapshots/{snap}/chunks | Chunks paginados |
| POST | /api/v1/projects/{id}/sources/{sid}/status | Aprovar/rejeitar fonte |
| GET | /api/v1/projects/{id}/research-packs | Versoes do pack |
| GET | /api/v1/projects/{id}/research-packs/current-approved | Pack aprovado corrente |
| GET | /api/v1/projects/{id}/research-packs/{pid} | Pack + claims + evidences |
| POST | /api/v1/projects/{id}/research-packs/{pid}/status | Aprovar/rejeitar pack |
| GET | /api/v1/projects/{id}/scripts | Versoes de roteiro |
| GET | /api/v1/projects/{id}/scripts/current-approved | Roteiro aprovado corrente |
| GET | /api/v1/projects/{id}/scripts/{sid} | Roteiro + secoes |
| PATCH | /api/v1/projects/{id}/scripts/{sid}/sections/{sec} | Editar secao |
| POST | /api/v1/projects/{id}/scripts/{sid}/status | Aprovar/rejeitar roteiro |
| POST | /api/v1/projects/{id}/scripts/{sid}/sections/{sec}/regenerate | Job regenerar secao |

Tipos de job: `test_job`, `extract_research_sources`, `build_research_pack`, `generate_script`, `regenerate_section`.

---

## Seguranca e escopo de deploy (Marco 2)

**Ambiente local / trusted-only.** O Marco 2 **nao possui autenticacao**. A API nao deve ser exposta publicamente.

Endpoints de pesquisa/extracao (`/sources`, jobs `extract_research_sources`) devem permanecer apenas na rede local/Docker confiavel.

### Extracao

- Apenas HTTP/HTTPS, portas 80/443, sem userinfo
- Validacao SSRF (IPs privados/reserved/loopback/link-local/multicast)
- `trust_env=false` (nao herda proxies do ambiente)
- Redirects revalidados a cada hop
- Sem browser automation
- Conteudo web tratado como nao confiavel (anti prompt-injection)
- **DNS rebinding nao esta totalmente resolvido** (risco residual): a validacao resolve DNS antes do connect, mas o cliente HTTP pode resolver novamente. Isolamento de rede dedicado do fetcher fica fora do Marco 2.

### CORS

Origens explicitas via `CORS_ORIGINS` (default `http://localhost:3000,http://localhost:3001`). Sem wildcard com credentials.

---

## Banco de dados

SQLite com WAL mode. URL de conexao nos containers:

```
sqlite+aiosqlite:////app/database/dark.db
```

Migrations: `001` (Marco 1) + `002` (Marco 2, additive).

---

## Testes

```bash
cd apps/worker
pip install -e ".[dev]"
pytest -v
```

Todos os testes usam FakeLLMProvider e fixtures HTTP locais. Nenhuma chamada paga e realizada na CI.

---

## Estrutura do monorepo

```
dark-studio/
├── docker-compose.yml
├── .env.example
├── apps/
│   ├── web/
│   └── worker/
│       ├── src/
│       │   ├── research/      # SSRF, fetch, extract, chunk
│       │   ├── llm/           # Fake + OpenAI Responses
│       │   ├── prompts/
│       │   ├── models/
│       │   ├── routers/
│       │   ├── services/
│       │   └── worker/        # handlers + lease heartbeat
│       ├── alembic/
│       └── tests/
```
