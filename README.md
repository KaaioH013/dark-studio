# dark-studio

Monorepo para AI-powered video creation studio.

## Marco 1

Estrutura base com:

- **API** (FastAPI + SQLite + Alembic)
- **Worker** (processo separado com lease e retry)
- **Frontend** (Next.js App Router + TypeScript + Tailwind)
- **SSE** para acompanhamento de jobs em tempo real
- **Docker Compose** com 4 servicos (migrate, api, worker, web)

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

| Servico    | Porta | URL                        |
|-----------|-------|----------------------------|
| Web       | 3000  | http://localhost:3000       |
| API       | 8000  | http://localhost:8000       |
| Worker    | --    | (loop interno)             |
| Migrate   | --    | (executa e encerra)        |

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
DATABASE_URL=sqlite+aiosqlite:///./dark.db uvicorn src.main:app --reload --port 8000

# Start Worker (em outro terminal)
DATABASE_URL=sqlite+aiosqlite:///./dark.db python -m src.worker
```

### Frontend

```bash
cd apps/web
npm install
INTERNAL_API_URL=http://localhost:8000 npm run dev
```

Abra http://localhost:3000.

---

## Endpoints da API

| Metodo | Path | Descricao |
|--------|------|-----------|
| GET | /api/v1/health | Health check |
| POST | /api/v1/projects | Criar projeto |
| GET | /api/v1/projects | Listar projetos |
| GET | /api/v1/projects/{id} | Detalhe do projeto |
| PATCH | /api/v1/projects/{id} | Atualizar projeto |
| POST | /api/v1/projects/{id}/jobs | Criar job |
| GET | /api/v1/jobs/{id} | Detalhe do job |
| GET | /api/v1/jobs/{id}/events | SSE stream de eventos |
| POST | /api/v1/jobs/{id}/cancel | Cancelar job |

---

## Banco de dados

SQLite com WAL mode. URL de conexao nos containers:

```
sqlite+aiosqlite:////app/database/dark.db
```

Note as 4 barras apos `://` para caminho absoluto Unix.

---

## Testes

```bash
cd apps/worker
pip install -e ".[dev]"
pytest -v
```

Os testes usam arquivos SQLite temporarios (nao `:memory:`) para simular compartilhamento realista entre API e worker.

---

## Estrutura do monorepo

```
dark-studio/
├── docker-compose.yml
├── .env.example
├── .gitignore
├── README.md
├── database/                # Volume Docker para SQLite
├── storage/                 # Volume Docker para midia
├── apps/
│   ├── web/                 # Next.js App Router
│   │   ├── src/
│   │   │   ├── app/
│   │   │   ├── lib/
│   │   │   └── components/
│   │   └── Dockerfile
│   └── worker/              # FastAPI + Worker
│       ├── src/
│       │   ├── main.py
│       │   ├── config.py
│       │   ├── database.py
│       │   ├── models/
│       │   ├── schemas/
│       │   ├── routers/
│       │   ├── services/
│       │   ├── worker/
│       │   └── utils/
│       ├── alembic/
│       ├── scripts/
│       ├── tests/
│       └── Dockerfile
```
