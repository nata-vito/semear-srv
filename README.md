# Semear — Backend (`semear-srv`)

API REST **multi-tenant (white-label)** para controle de **dízimos, ofertas, entradas, saídas e balancetes** de igrejas.  
Construída com **Python + FastAPI + SQLAlchemy 2.0 (async) + Alembic**, organizada em módulos independentes (*Vertical Slices*, prontos para extração em microsserviços) e preparada para conectar com o frontend (`semear-fed`), **agentes de IA** e **bots de WhatsApp**.

---

## 1. Status Atual do Projeto

- [x] **Fase 0 — Fundação & Infraestrutura**: FastAPI modular, 10 tabelas modeladas, migrations Alembic, Docker/Compose, testes isolados em memória (`pytest`) e lint (`ruff`).
- [x] **Fase 1 — White-Label, Login Google & Tickets**:
  - Cadastro de igrejas com domínio customizado, paleta de cores e categorias financeiras padrão.
  - Resolução de tema white-label por domínio customizado (com cache TTL em memória).
  - Autenticação real via **Google OAuth 2.0 (ID Token)** + modo simulado para dev local.
  - Onboarding de primeiro acesso (cadastro de membro com WhatsApp E.164 + opção de solicitar acesso ADM).
  - Painel de Tickets para `CHURCH_ADMIN` aprovar ou rejeitar solicitações de acesso ADM (com trilha de auditoria e isolamento multi-tenant).
- [x] **Fase 2 — Portal do Membro**: lançamento de dízimos/ofertas com comprovante obrigatório (JPG/PNG/WEBP/PDF até 5 MB), idempotência, download protegido, histórico filtrável e evolução mês a mês.
- [x] **Fase 3 — Gestão Financeira ADM**: conferência de entradas, lançamento manual vinculado a membro específico ou anônimo, controle de saídas, balancete mensal com fechamento/trava, exportação CSV e evolução mês a mês da igreja.
- [x] **Fase 4 — Integrações (Agentes & WhatsApp), White-Label Editável & Deploy Free Tier**: API Keys por igreja (`X-API-Key` com escopos), lookup de membro por WhatsApp, lançamento via WhatsApp com idempotência, edição de branding white-label (`PATCH /tenants/me/branding`), adaptador S3 e guia `DEPLOY.md`.
- [x] **Onda 1 — Produtividade Financeira & Tesouraria**: categorias customizadas dinâmicas (CRUD + soft-delete + flag `subject_to_tithe_of_tithes`), aprovação em lote de pendentes (`/admin/inflows/review-batch`), busca por nome de membro + relatório individual (`/admin/members/{id}/report`), balancete anual consolidado (`/admin/balance-sheet/annual`) e cálculo configurável de **Dízimo dos Dízimos** com repasse em 1 clique e snapshot imutável ao fechar mês.
- [x] **Onda 2 — Bot Global Único no WhatsApp + IA Conversacional**: número único multi-tenant por telefone E.164 (com seletor interativo para usuários em 2+ igrejas), fluxo *Photo-First* com fila para rajada de comprovantes, NLU PT-BR (texto + áudio simulado + hook `AudioTranscriber`), botão imediato de **[↩️ Desfazer]**, cofre de notas fiscais/saídas e lançamento para membro pelo ADM, resumo financeiro proativo e webhook oficial Meta Cloud API (`/api/v1/whatsapp/webhook`) + simulador local (`/api/v1/whatsapp/simulator/*`).
- [x] **Onda 3 — Governança Financeira & Escala**: estorno auditado (`POST /finance/admin/transactions/{id}/reverse`), gestão de membros e permissões (`PATCH /finance/admin/members/{id}` com trava do último ADM), recibo consolidado anual (`GET /contributions/me/annual-receipt` e `/admin/members/{id}/annual-receipt`), multi-congregações/filiais (`Transaction.congregation` + balancete por filial ou consolidado), módulo `governance` com contas recorrentes + tetos mensais por categoria (`80%` / `100%`) + conciliação bancária OFX/CSV com auto-match.
- [x] **Onda 4 — IA Vision OCR Plugável (Multiprovedor), Notificações Automáticas & Central de Auditoria**: extrator genérico de comprovantes (`POST /api/v1/ai/extract-receipt` e `GET /api/v1/ai/status`) compatível com **OpenAI**, **Claude (Anthropic)**, **Gemini (Google)**, gateways compatíveis (`openai_compatible` via `AI_BASE_URL`) e modo heurístico local gratuito, além de pré-confirmação *zero digitação* no WhatsApp quando `AI_ENABLED=true`, notificações in-app + WhatsApp (`notifications` + `/api/v1/notifications/*`) e viewer imutável de auditoria com exportação CSV (`GET /api/v1/audit/logs` e `/export`).

---

## 2. Pré-requisitos

- **Python 3.11+** (`python --version`)
- **Git**
- *(Opcional)* **Docker Desktop** — para rodar PostgreSQL e MinIO localmente. Para desenvolvimento rápido, o projeto já funciona **sem Docker** usando SQLite async (`semear_dev.db`).

---

## 3. Como rodar localmente (passo a passo)

Abra o terminal na pasta `semear-srv`:

### Passo 1: Criar e ativar o ambiente virtual (`.venv`)
**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
> Se o PowerShell bloquear o script, rode uma vez `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` ou use `.\.venv\Scripts\python.exe` diretamente.

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Passo 2: Instalar dependências
```powershell
pip install -e ".[dev]"
```

### Passo 3: Configurar `.env`
```powershell
Copy-Item .env.example .env
```
- **Banco local**: já vem configurado com `sqlite+aiosqlite:///./semear_dev.db`.
- **Google Login real**: preencha `GOOGLE_CLIENT_ID="seu-id.apps.googleusercontent.com"` (gerado no Google Cloud Console → *Google Auth Platform → Clientes*).

### Passo 4: Aplicar migrations no banco
```powershell
alembic upgrade head
```

### Passo 5: Subir o servidor
```powershell
python run.py
```

Acesse:
- **Swagger (OpenAPI interativo)**: `http://127.0.0.1:8000/docs`
- **Healthcheck**: `http://127.0.0.1:8000/api/v1/health`

---

## 4. Endpoints já implementados (v1)

| Módulo | Método & Rota | Acesso | O que faz |
|---|---|---|---|
| **Health** | `GET /api/v1/health` | Público | Verifica se a API está no ar |
| **Tenants** | `GET /api/v1/tenants/public/config` | Público | Resolve nome, logo e cores white-label pelo domínio (`X-Tenant-Domain` / `Origin` / `Host`) |
| **Tenants** | `POST /api/v1/tenants/register` | Público | Cadastra nova igreja, domínio customizado, categorias padrão e primeiro `CHURCH_ADMIN` |
| **Tenants** | `GET /api/v1/tenants` | Público | Lista igrejas ativas cadastradas |
| **Auth** | `POST /api/v1/auth/google` | Público (por igreja) | Valida Google `id_token`, cria sessão JWT (`HttpOnly` cookie + Bearer) e detecta 1º acesso |
| **Auth** | `POST /api/v1/auth/dev-google` | Dev apenas | Simula login Google em ambiente local sem credenciais |
| **Auth** | `POST /api/v1/auth/refresh` | Cookie Refresh | Renova silenciosamente o access token usando o cookie `HttpOnly` de 14 dias |
| **Auth** | `POST /api/v1/auth/onboarding` | Autenticado | Salva nome, WhatsApp (E.164), congregação e abre ticket ADM se solicitado |
| **Auth** | `GET /api/v1/auth/me` | Autenticado | Retorna dados do usuário, perfil (`MEMBER` / `CHURCH_ADMIN`) e último ticket ADM |
| **Auth** | `POST /api/v1/auth/logout` | Autenticado | Remove cookies de sessão (`access` e `refresh`) |
| **Tickets** | `POST /api/v1/tickets` | `MEMBER` | Solicita acesso ADM após o onboarding (ou reenvia após rejeição) |
| **Tickets** | `GET /api/v1/tickets` | `CHURCH_ADMIN` | Lista tickets de solicitação ADM da igreja (filtro opcional `?status=PENDING\|APPROVED\|REJECTED`) |
| **Tickets** | `POST /api/v1/tickets/{ticket_id}/review` | `CHURCH_ADMIN` | Aprova (promove para `CHURCH_ADMIN`) ou rejeita ticket + grava `AuditLog` |
| **Finance** | `GET /api/v1/finance/categories` | Autenticado | Lista categorias ativas da igreja (`?kind=INCOME\|EXPENSE`) |
| **Finance** | `POST /api/v1/finance/contributions` | Autenticado | Membro registra dízimo/oferta (`multipart/form-data`, comprovante obrigatório + `Idempotency-Key`) |
| **Finance** | `GET /api/v1/finance/contributions/me` | Autenticado | Histórico do próprio membro (`?year=&month=&status=`) |
| **Finance** | `GET /api/v1/finance/contributions/me/evolution` | Autenticado | Resumo anual e série mês a mês (12 meses) do membro |
| **Finance** | `GET /api/v1/finance/attachments/{id}/download` | Dono ou ADM | Visualiza/baixa comprovante com controle estrito de privacidade |
| **Finance ADM** | `GET /api/v1/finance/admin/members` | `CHURCH_ADMIN` | Busca/lista membros ativos (`?search=&limit=`) |
| **Finance ADM** | `GET /api/v1/finance/admin/members/{user_id}/report` | `CHURCH_ADMIN` | Relatório financeiro individual do membro (extrato e evolução anual) |
| **Finance ADM** | `GET / POST / PATCH /api/v1/finance/admin/categories` | `CHURCH_ADMIN` | CRUD dinâmico de categorias (renomear, ordem, Dízimo dos Dízimos, ativar/desativar) |
| **Finance ADM** | `GET / POST /api/v1/finance/admin/inflows` | `CHURCH_ADMIN` | Lista entradas (com `?search=`) / registra entrada manual |
| **Finance ADM** | `POST /api/v1/finance/admin/inflows/review-batch` | `CHURCH_ADMIN` | Aprovação em lote de pendentes (selecionados ou filtro atual) |
| **Finance ADM** | `POST /api/v1/finance/admin/inflows/{id}/review` | `CHURCH_ADMIN` | Confirma ou rejeita lançamento pendente de membro |
| **Finance ADM** | `GET / POST /api/v1/finance/admin/outflows` | `CHURCH_ADMIN` | Lista e registra saídas/despesas da igreja (nota fiscal opcional) |
| **Finance ADM** | `GET /api/v1/finance/admin/balance-sheet` | `CHURCH_ADMIN` | Balancete mensal consolidado + cálculo de Dízimo dos Dízimos |
| **Finance ADM** | `POST /api/v1/finance/admin/balance-sheet/tithe-transfer` | `CHURCH_ADMIN` | Lança automaticamente a saída de repasse do Dízimo dos Dízimos |
| **Finance ADM** | `POST /api/v1/finance/admin/balance-sheet/close` | `CHURCH_ADMIN` | Fecha balancete do mês (trava retroativos + congela Dízimo dos Dízimos) |
| **Finance ADM** | `GET /api/v1/finance/admin/balance-sheet/export` | `CHURCH_ADMIN` | Exporta balancete mensal em CSV (Excel) |
| **Finance ADM** | `GET /api/v1/finance/admin/balance-sheet/annual` | `CHURCH_ADMIN` | Balancete anual consolidado (12 meses + Dízimo dos Dízimos) |
| **Finance ADM** | `GET /api/v1/finance/admin/balance-sheet/annual/export` | `CHURCH_ADMIN` | Exporta balancete anual em CSV (Excel) |
| **Finance ADM** | `GET /api/v1/finance/admin/evolution` | `CHURCH_ADMIN` | Evolução mês a mês da igreja (Entradas × Saídas × Saldo) |
| **Tenants ADM** | `PATCH /api/v1/tenants/me/branding` | `CHURCH_ADMIN` | Atualiza nome, logo e paleta de cores white-label da igreja |
| **Integrações** | `GET / POST / DELETE /api/v1/integrations/api-keys` | `CHURCH_ADMIN` | Gerencia API Keys (`smr_live_...`) com escopos por igreja |
| **Integrações** | `GET /api/v1/integrations/members/by-phone` | `X-API-Key` | Localiza membro da igreja pelo número de WhatsApp (E.164) |
| **Integrações** | `POST /api/v1/integrations/whatsapp/contributions` | `X-API-Key` | Registra dízimo/oferta via WhatsApp/Agente usando telefone + comprovante + `Idempotency-Key` |
| **Integrações** | `GET /api/v1/integrations/reports/balance-sheet` | `X-API-Key` | Consulta balancete consolidado da igreja via agente |
| **WhatsApp Bot** | `GET / POST /api/v1/whatsapp/webhook` | Meta Webhook | Verificação (`hub.challenge`) e recepção de mensagens/mídias no número único global |
| **WhatsApp ADM** | `GET /api/v1/whatsapp/admin/status` & `/logs` | `CHURCH_ADMIN` | Status do bot (Simulador vs Meta Cloud API), sessões e logs de mensagens |
| **WhatsApp ADM** | `POST /api/v1/whatsapp/admin/proactive-summary` | `CHURCH_ADMIN` | Gera e envia resumo financeiro proativo do mês para os ADMs |
| **WhatsApp ADM** | `POST /api/v1/whatsapp/simulator/message` & `/reset` | `CHURCH_ADMIN` | Simula conversas Photo-First, rajada, áudio e botões interativos |
| **Finance / Recibo** | `GET /api/v1/finance/contributions/me/annual-receipt` | Autenticado | Recibo consolidado anual do membro (confirmados + código verificador) |
| **Finance ADM** | `PATCH /api/v1/finance/admin/members/{user_id}` & `/annual-receipt` | `CHURCH_ADMIN` | Edita WhatsApp/congregação/cargo do membro (trava último ADM) e emite recibo anual |
| **Finance ADM** | `POST /api/v1/finance/admin/transactions/{id}/reverse` | `CHURCH_ADMIN` | Estorno auditado de entrada/saída confirmada (nunca apaga histórico) |
| **Finance ADM** | `GET /api/v1/finance/admin/congregations` | `CHURCH_ADMIN` | Lista congregações/filiais da igreja para filtro de balancetes e lançamentos |
| **Governança ADM** | `GET / POST / PATCH /api/v1/governance/recurring-bills` & `/pay` | `CHURCH_ADMIN` | Agenda de contas recorrentes com status no mês e baixa em 1 clique |
| **Governança ADM** | `GET /api/v1/governance/budgets` | `CHURCH_ADMIN` | Uso do teto mensal por categoria de saída (`OK`, `WARNING >=80%`, `EXCEEDED >=100%`) |
| **Conciliação ADM** | `POST /api/v1/governance/reconciliation/import` & `/reconcile` | `CHURCH_ADMIN` | Importação OFX/CSV com auto-match de PIX/saídas e confirmação em 1 clique |
| **IA OCR** | `GET /api/v1/ai/status` & `POST /api/v1/ai/extract-receipt` | Autenticado | Status do provedor ativo (`openai`, `claude`, `gemini`, `openai_compatible`, `heuristic`) e extração de PDF/imagem |
| **Notificações** | `GET /api/v1/notifications/me` & `POST /read` / `/read-all` | Autenticado | Notificações in-app (e disparo WhatsApp opcional) de conferência, estorno e tickets |
| **Auditoria ADM** | `GET /api/v1/audit/logs` & `/export` | `CHURCH_ADMIN` | Consulta a trilha imutável (`AuditLog`) com filtros e exportação CSV |

---

## 5. Estrutura de Pastas (Modular / Pronta para Microsserviços)

Cada domínio vive isolado em `app/modules/<domínio>/`. Adicionar uma nova feature **não altera nem quebra features existentes**, e qualquer módulo pode ser extraído para um **microsserviço independente** no futuro.

```text
semear-srv/
├── app/
│   ├── main.py                  # Factory FastAPI (CORS, exception handlers, registry)
│   ├── core/                    # ÚNICA pasta de infraestrutura transversal
│   │   ├── config.py            # Leitura tipada do .env (Pydantic Settings)
│   │   ├── database.py          # Engine async SQLAlchemy 2.0 + get_db()
│   │   ├── deps.py              # Dependências: get_current_tenant, get_current_user, require_church_admin
│   │   ├── models_base.py       # UUIDPrimaryKeyMixin, TimestampMixin
│   │   ├── security.py          # Criação e validação de tokens JWT
│   │   ├── tenant.py            # Extração de domínio + cache TTL em memória
│   │   ├── exceptions.py        # DomainException padronizada ({ code, message, hint })
│   │   ├── events.py            # EventBus desacoplado entre módulos
│   │   └── storage/             # StorageProvider (local em dev, S3/R2/Supabase em prod)
│   └── modules/                 # Vertical Slices 100% autocontidos
│       ├── registry.py          # Registro central de routers e models (Alembic)
│       ├── health/              # router.py, schemas.py
│       ├── tenants/             # models.py, repository.py, schemas.py, service.py, router.py
│       ├── identity/            # models.py, repository.py, schemas.py, service.py, router.py
│       ├── tickets/             # models.py, repository.py, schemas.py, service.py, router.py
│       ├── finance/             # models.py (Categories, Transactions, Attachments, MonthlyClosings)
│       ├── governance/          # recurring_bills, budgets, bank_statement_imports (OFX/CSV)
│       ├── integrations/        # API Keys escopadas e endpoints X-API-Key
│       ├── whatsapp_bot/        # Bot Global WhatsApp (models, nlu, meta_client, repository, engine, router)
│       ├── notifications/       # models.py, schemas.py, service.py, router.py (In-app + Meta WhatsApp)
│       ├── ai/                  # Extrator genérico (heuristic, OpenAI, Claude, Gemini, OpenAI-compatível)
│       └── audit/               # models.py, schemas.py, service.py, router.py (AuditLog imutável + CSV)
├── alembic/
│   ├── env.py                   # Carrega todos os models via app/modules/registry.py
│   └── versions/                # Migrations versionadas (initial_schema + integration_api_keys)
├── tests/
│   ├── conftest.py              # Banco SQLite em memória isolado por teste (não toca semear_dev.db)
│   ├── test_health.py           # Testes de healthcheck e fallback white-label
│   └── test_phase1_flows.py     # Testes E2E da Fase 1 + isolamento multi-tenant
├── run.py                       # Atalho `python run.py`
├── Dockerfile                   # Imagem pronta para Render / Koyeb / Fly (Free Tier)
└── docker-compose.yml           # PostgreSQL + MinIO + API
```

---

## 6. Guia Rápido para Devs Júnior

### Adicionar uma nova feature sem quebrar nada
1. Crie `app/modules/<minha_feature>/` com:
   - `models.py` (se tiver tabelas próprias)
   - `repository.py` (queries SQLAlchemy isoladas — **sempre filtrando por `tenant_id`**)
   - `schemas.py` (contratos Pydantic V2 com `Field(description=...)`)
   - `service.py` (regras de negócio reutilizáveis por Web, Agentes e WhatsApp)
   - `router.py` (endpoints FastAPI com `operation_id` e `summary`)
2. Registre o router (e os models, se houver) em `app/modules/registry.py`.
3. Para comunicar com outro módulo sem acoplamento, publique eventos no `event_bus` (`app/core/events.py`).
4. Escreva testes em `tests/test_<minha_feature>.py` usando a fixture `client`.

### Alterar ou criar uma tabela no banco
1. Edite `app/modules/<modulo>/models.py`.
2. Gere e aplique a migration:
   ```powershell
   alembic revision --autogenerate -m "descricao_da_mudanca"
   alembic upgrade head
   ```

---

## 7. Comandos Úteis

| O que faz | Comando |
|---|---|
| Subir API em dev (hot reload) | `python run.py` |
| Rodar testes automatizados | `pytest -v` |
| Checar lint/estilo | `ruff check app tests` |
| Corrigir lint automaticamente | `ruff check --fix app tests` |
| Verificar se há drift entre models e migrations | `alembic check` |
| Aplicar migrations | `alembic upgrade head` |
| Subir tudo via Docker | `docker compose up --build` |

---

## 8. Troubleshooting

- **`ModuleNotFoundError`**: ative o `.venv` ou rode `.\.venv\Scripts\python.exe run.py`.
- **`TENANT_NOT_FOUND` (404)**: envie o header `X-Tenant-Domain` com o domínio customizado de uma igreja cadastrada em `POST /api/v1/tenants/register`.
- **Erro de CORS**: confirme que `http://localhost:5173` está em `CORS_ORIGINS` no `.env`.
- **Resetar banco local (SQLite)**: apague `semear_dev.db` e rode `alembic upgrade head`.

---

## 9. Backlog Futuro & Evolução do Produto

### Onda 1 — Produtividade Financeira & Tesouraria *(Concluída)*
- [x] **Categorias customizadas & dinâmicas**: CRUD completo de categorias de Entrada e Saída por igreja, com flag `subject_to_tithe_of_tithes` processada dinamicamente em formulários, filtros, gráficos e balancetes.
- [x] **Aprovação em lote (*Aprovar todos os pendentes*)**: confirmação em lote com resumo de quantidade e valor total antes de aprovar + `AuditLog`.
- [x] **Barra de pesquisa por nome do membro**: autocomplete pesquisável nos lançamentos manuais do ADM, filtros por membro e relatório individual consolidado.
- [x] **Balancete Anual + Dízimo dos Dízimos**: demonstrativo dos 12 meses (entradas, saídas, saldo acumulado, matriz por categoria), cálculo automático do percentual configurável de **Dízimo dos Dízimos** e exportação CSV/PDF para assembleias.

### Onda 2 — Bot Global Único no WhatsApp + IA Conversacional *(Concluída)*
- [x] **Canal único multi-tenant**: módulo `app/modules/whatsapp_bot/` atendendo todas as igrejas pelo mesmo webhook/número (resolução automática por telefone E.164 com variação do 9º dígito brasileiro e menu interativo para quem participa de 2+ igrejas).
- [x] **Fluxo "Foto-Primeiro" (*Photo-First*) & Rajada**: aceita foto/PDF direto (com ou sem legenda) e enfileira múltiplas imagens enviadas em sequência (`whatsapp_pending_media`).
- [x] **Inspirações adaptadas do *Meu Assessor***:
  - Entrada multimodal (**Foto/PDF + Áudio simulado + Texto natural PT-BR**) com recibo imediato e botões **[✅ Confirmar]** / **[✏️ Corrigir]** / **[↩️ Desfazer]**.
  - **Resumo proativo no WhatsApp** (`POST /api/v1/whatsapp/admin/proactive-summary`).
  - **Cofre de notas fiscais/despesas via WhatsApp** (ADM envia `saida energia 420` + foto da conta e arquiva em Saídas).
  - **Lançamento para membro via chat** (ADM envia `500 dizimo para Carlos` com desambiguação).

### Onda 3 — Governança & Escala (Igrejas de Grande Porte) *(Concluída)*
- [x] **Estorno auditado** de lançamentos confirmados (`REVERSED` + `AuditLog`, respeitando trava de mês fechado).
- [x] **Contas recorrentes & orçamentos por categoria**: módulo `app/modules/governance/` com vencimentos e baixa em 1 clique + alertas `>= 80%` / `>= 100%`.
- [x] **Gestão de Membros & Recibo Consolidado Anual**: edição de WhatsApp/congregação/cargo + código de verificação anual para membros e tesouraria.
- [x] **Múltiplas congregações / filiais**: filtro e rateio no Balancete Mensal e nos lançamentos.
- [x] **Conciliação bancária (OFX / CSV)**: parser dual com sugestão automática por valor, data e nome do membro + confirmação automática de pendentes. *(Evolução futura: Open Finance somente leitura.)*

### Onda 4 — IA Vision OCR (Multiprovedor), Notificações & Central de Auditoria *(Concluída)*
- [x] **Extração inteligente de comprovantes (`app/modules/ai/`)**: arquitetura genérica baseada em adapters REST (`EXTRACTOR_REGISTRY`), selecionável via `.env` sem alterar código:
  - `AI_PROVIDER="heuristic"` (padrão local gratuito para PDFs/nomes de arquivo)
  - `AI_PROVIDER="openai"` (padrão `gpt-4o-mini`)
  - `AI_PROVIDER="claude"` ou `"anthropic"` (padrão `claude-3-5-haiku-latest`)
  - `AI_PROVIDER="gemini"` ou `"google"` (padrão `gemini-2.0-flash`)
  - `AI_PROVIDER="openai_compatible"` com `AI_BASE_URL` customizada (OpenRouter, Groq, Ollama, Azure/proxy)
  - Em caso de falha HTTP ou ausência de `AI_API_KEY`, realiza fallback automático e seguro para `heuristic`.
- [x] **Notificações automáticas (`app/modules/notifications/`)**: avisos imediatos quando lançamentos são confirmados/rejeitados/estornados e quando tickets ADM são abertos ou avaliados.
- [x] **Trilha de auditoria consultável (`app/modules/audit/router.py`)**: histórico pesquisável e exportação CSV de todas as ações críticas da igreja.
