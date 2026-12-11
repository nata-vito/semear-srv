# Relatório Completo de Auditoria QA, Segurança & Contratos — Plataforma Semear

**Data da Auditoria:** 2026-12-11  
**Escopo Auditado:** [semear-srv](file:///c:/proj/semear-srv) (11 módulos, 65 paths / 72 operações OpenAPI) + [semear-fed](file:///c:/proj/semear-fed) (18 rotas / 20 telas + camada `api.ts`/`AuthContext`) + configuração `.env` de IA (`AI_PROVIDER="openai"`, `AI_MODEL="gpt-6-luna"`).  
**Regra desta execução:** Apenas auditoria, testes automatizados e registro de evidências — **nenhum código de produção foi alterado**.

---

## 1. Resumo Executivo das Execuções

| Verificação | Resultado | Observação / Evidência |
| :--- | :--- | :--- |
| **Ruff Lint (`semear-srv`)** | **PASS** | `.\.venv\Scripts\ruff.exe check app tests` → `All checks passed!` |
| **Alembic Schema Check** | **PASS** | `.\.venv\Scripts\alembic.exe check` → `No new upgrade operations detected.` |
| **TypeScript + Vite Build (`semear-fed`)** | **PASS** | `npx tsc --noEmit && npm run build` → `✓ built in 4.83s` (`0` erros de compilação) |
| **Suíte Pytest (`tests/`)** | **19 PASSED + 20 XFAIL (strict)** | `tests/test_qa_audit_contracts_and_bugs.py` comprova **19 invariantes/fluxos passando** e **20 provas reproduzíveis de bugs reais (`XFAIL`)** |
| **Probe Real IA (`.env` `openai` / `gpt-6-luna`)** | **FALHOU (`HTTP 400`)** | `gpt-6-luna` rejeita `"temperature": 0` (`unsupported_value`) → todas as chamadas caem silenciosamente em `heuristic` |
| **Varredura E2E Browser (`http://localhost:5175/`)** | **15 telas navegadas / 5 probes reproduzidos** | Zero crashes/telas brancas; reproduzidos ao vivo: 422 genérico (3 telas), loading infinito em erro (`?memberId=` 404), fallback `heuristic` na IA e quirk visual inicial de `<select>` |

---

## 2. Cobertura por User Stories (US-01 a US-28) & Matriz (CT-01 a CT-06)

| ID | Descrição Resumida | Como foi testado | Status | Achados Relacionados |
| :--- | :--- | :--- | :--- | :--- |
| **US-01** | Cadastro de igreja white-label (`/cadastrar-igreja`) | Pytest + Browser (sufixo `8842`) | **PARCIAL (Bugs)** | `BUG-11`, `BUG-12`, `CTR-01`, `BUG-30` |
| **US-02** | Resolução de tenant & seletor no login (`/`) | Pytest + Browser | **PASS (com ressalvas)** | `CTR-06`, `CTR-11` |
| **US-03** | White-label & Dízimo dos Dízimos (`/admin/configuracoes`) | Pytest + Browser | **FALHA (Contrato)** | `CTR-04`, `BUG-30` |
| **US-04** | Login, sessão, refresh (`/auth/refresh`) e logout | Pytest + Browser + Auditoria | **PARCIAL (Bugs)** | `BUG-03`, `BUG-22`, `BUG-25`, `CTR-06`, `CTR-11` |
| **US-05** | Onboarding inicial (`/onboarding`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-19`, `CTR-01` |
| **US-06** | Gestão de Tickets ADM (`/admin/tickets`) | Pytest + Browser | **PARCIAL (Bug)** | `BUG-32`, `CTR-11` |
| **US-07** | Reenvio de ticket após rejeição (`/membro`) | Pytest | **PASS** | — |
| **US-08** | Lançamento do membro (`/membro/novo-lancamento`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-04`, `BUG-06`, `BUG-15`, `BUG-23`, `CTR-12` |
| **US-09** | Leitura de comprovante com IA + `/ai/status` | Probe real OpenAI + Pytest + Browser | **FALHA (IA Real + Guard)** | `AI-01`, `BUG-16`, `CTR-12` |
| **US-10** | Extrato, evolução e download de anexos (`/membro`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-18`, `BUG-23`, `CTR-03`, `CTR-12` |
| **US-11** | Recibo Consolidado Anual (`/membro/recibo-anual`) | Pytest + Browser | **FALHA (UX em erro)** | `CTR-08` |
| **US-12** | Conferência individual e em lote (`/admin/entradas`) | Pytest + Browser | **PARCIAL (Bug)** | `BUG-09` |
| **US-13** | Lançamento manual ADM (`/admin/entradas`) | Pytest + Browser | **PARCIAL (Bug)** | `BUG-05`, `BUG-15` |
| **US-14** | Saídas e estorno auditado (`/admin/saidas`) | Pytest + Browser | **PARCIAL (Quirk/Bug)** | `BUG-18`, `BUG-21`, `CTR-03`, `UI-01` |
| **US-15** | Categorias dinâmicas & tetos (`/admin/categorias`) | Pytest + Browser | **PARCIAL (Bug)** | `BUG-10` |
| **US-16** | Gestão de membros e trava de último ADM (`/admin/membros`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-14`, `BUG-26`, `CTR-08`, `CTR-10`, `CTR-11` |
| **US-17** | Balancete Mensal, filiais e CSV (`/admin/balancete`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-20`, `BUG-29`, `CTR-02`, `CTR-03`, `CTR-08` |
| **US-18** | Dízimo dos Dízimos & Fechamento (`/admin/balancete`) | Pytest + Browser | **FALHA (Integridade)** | `BUG-04`, `BUG-05`, `BUG-10`, `CTR-02` |
| **US-19** | Balancete Anual & exportação CSV (`/admin/balancete-anual`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-20`, `BUG-29`, `CTR-03`, `CTR-08` |
| **US-20** | Contas recorrentes e baixa (`/admin/governanca`) | Pytest + Browser | **FALHA (Duplicidade)** | `BUG-07`, `BUG-31`, `CTR-12` |
| **US-21** | Tetos orçamentários mensais (`GET /governance/budgets`) | Pytest + Browser | **PASS** | — |
| **US-22** | Conciliação bancária OFX/CSV (`/admin/governanca`) | Pytest + Browser | **FALHA (Integridade)** | `BUG-08`, `BUG-31`, `CTR-09` |
| **US-23** | Bot Global multi-tenant & simulador (`/admin/whatsapp-bot`) | Pytest + Browser | **FALHA (Crítico)** | `BUG-02`, `BUG-13` |
| **US-24** | Bot Photo-First, OCR, NLU & Desfazer | Pytest | **PARCIAL (Bugs)** | `BUG-21`, `BUG-31`, `AI-01` |
| **US-25** | Webhook oficial Meta Cloud API & Resumo Proativo | Pytest | **FALHA (Crítico)** | `BUG-01`, `BUG-24` |
| **US-26** | Integrações externas `X-API-Key` | Pytest | **FALHA (Médio)** | `BUG-17` |
| **US-27** | Sino de Notificações In-App (`NotificationBell`) | Auditoria + E2E prévio | **PARCIAL (Cache/Link)** | `CTR-11` |
| **US-28** | Trilha de Auditoria & CSV (`/admin/auditoria`) | Pytest + Browser | **PARCIAL (Bugs)** | `BUG-20`, `CTR-03`, `CTR-07`, `BUG-31` |
| **CT-01..06** | Contratos, RBAC, Multi-Tenant, Integridade, Build | Análise linha a linha + Testes | **CONCLUÍDO** | Ver Seção 3 |

---

## 3. Catálogo Consolidado de Bugs, Erros e Contratos Indevidos

> Todos os itens abaixo foram confirmados por **inspeção direta do código-fonte**, **testes automatizados (`tests/test_qa_audit_contracts_and_bugs.py`)**, **probe real contra a OpenAI** ou **varredura no navegador**.

### CRÍTICO

#### `[AI-01]` Modelo configurado no `.env` (`AI_MODEL="gpt-6-luna"`) falha com HTTP `400` em 100% das extrações reais
- **O que foi testado:** US-09 / US-24 — Probe direto contra OpenAI com `.env` ativo (`AI_PROVIDER="openai"`, `AI_MODEL="gpt-6-luna"`) usando PNG válido e PDF válido + teste E2E em `/membro/novo-lancamento`.
- **Arquivos e linhas:**
  - [extractors.py](file:///c:/proj/semear-srv/app/modules/ai/extractors.py#L342-L356)
  - [task-1482.log](file:///C:/Users/yasmi/.gemini/antigravity/brain/4c09e993-d8e5-47fb-891b-7446009d9369/.system_generated/tasks/task-1482.log#L290-L291)
- **Erro encontrado:** `OpenAIVisionExtractor` envia `"temperature": 0` fixo no payload de `/chat/completions`. A API da OpenAI rejeita todas as requisições com:
  `HTTP 400 invalid_request_error (unsupported_value): "Unsupported value: 'temperature' does not support 0 with this model. Only the default (1) value is supported."`
  No browser (`/membro/novo-lancamento`), o log do servidor registrou `openai extraction failed (HTTPStatusError); falling back to heuristic.`, devolvendo `provider: "heuristic"`, `model: null` em vez de usar a IA real. Em fotos reais de celular (sem texto embutido), o usuário recebe `amount=None`.
- **Comportamento ideal:** Enviar a requisição de visão compatível com modelos OpenAI que exigem `temperature` padrão (`1` ou parâmetro omitido), além de registrar/informar claramente quando ocorrer fallback por erro do provedor.
- **Possível solução:** Remover `"temperature": 0` do payload padrão em `OpenAIVisionExtractor` (ou só enviá-lo se `AI_TEMPERATURE` estiver configurado / não for modelo com restrição), ou retentar automaticamente sem `temperature` em caso de `HTTP 400` com `param == "temperature"`.

---

#### `[BUG-01]` Webhook oficial do WhatsApp aceita requisições sem assinatura em produção (`WHATSAPP_APP_SECRET` *fail-open*)
- **O que foi testado:** US-25 / CT-02 — `test_bug01_whatsapp_webhook_accepts_unsigned_payload_in_production` (`XFAIL`).
- **Arquivos e linhas:**
  - [meta_client.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/meta_client.py#L33-L36)
  - [router.py (whatsapp_bot)](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/router.py#L83-L95)
  - [config.py](file:///c:/proj/semear-srv/app/core/config.py#L54)
- **Erro encontrado:** Quando `WHATSAPP_APP_SECRET == ""` (valor padrão), `verify_meta_signature()` retorna `True` incondicionalmente, mesmo com `APP_ENV="production"`. Qualquer atacante externo pode forjar eventos `POST /api/v1/whatsapp/webhook` se passando pelo telefone de qualquer ADM de igreja.
- **Comportamento ideal:** Fora de `development`/`test` (ou quando `WHATSAPP_ACCESS_TOKEN` estiver ativo), `WHATSAPP_APP_SECRET` vazio deve falhar fechado (`403` ou `503`), exigindo `X-Hub-Signature-256` válida.
- **Possível solução:** Bloquear `verify_meta_signature()` sempre que `not app_secret` em `APP_ENV not in ("development", "test")` e validar no `@model_validator` de `Settings`.

---

#### `[BUG-02]` Sequestro de conta `CHURCH_ADMIN` cross-tenant via Simulador WhatsApp + telefones sem unicidade global
- **O que foi testado:** US-23 / CT-02 / CT-03 — `test_bug02_whatsapp_simulator_cross_tenant_switch_and_prod` (`XFAIL`).
- **Arquivos e linhas:**
  - [router.py (whatsapp_bot)](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/router.py#L41-L55)
  - [router.py (whatsapp_bot simulator)](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/router.py#L188-L287)
  - [engine.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/engine.py#L285-L354)
  - [models.py (identity)](file:///c:/proj/semear-srv/app/modules/identity/models.py#L26)
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L1348-L1359)
- **Erro encontrado:**
  1. `/api/v1/whatsapp/simulator/*` permanece ativo mesmo com `APP_ENV="production"`.
  2. `_ensure_simulator_phone_allowed_for_tenant` só verifica se existe *algum* vínculo na igreja atual; se o mesmo telefone também for `CHURCH_ADMIN` na Igreja B, `process_inbound_event()` aceita `action_id="tenant:{tenant_B_id}"`, permitindo que o ADM da Igreja A opere dentro da Igreja B.
  3. `User.phone` não tem índice de unicidade nem validação no onboarding/edição de membro, permitindo que um ADM associe o telefone do ADM de outra igreja a um membro local e entre via simulador.
- **Comportamento ideal:** Simulador desabilitado em produção (`403`), sempre travado ao `tenant.id` do chamador (sem troca de igreja), e unicidade garantida para `User.phone` normalizado.
- **Possível solução:** Passar `forced_tenant_id=tenant.id` no simulador, bloquear `/simulator/*` fora de `development`/`test` e criar índice/checagem de unicidade em `User.phone` (ou telefone isolado por `TenantMembership`).

---

#### `[BUG-03]` Tokens JWT (`access_token` e `refresh_token`) não validam `tenant_id` contra `X-Tenant-Domain`
- **O que foi testado:** US-04 / CT-02 / CT-03 — `test_bug03_jwt_access_token_cross_tenant_reuse` (`XFAIL`).
- **Arquivos e linhas:**
  - [deps.py](file:///c:/proj/semear-srv/app/core/deps.py#L46-L108)
  - [security.py](file:///c:/proj/semear-srv/app/core/security.py#L24-L32)
  - [service.py (identity)](file:///c:/proj/semear-srv/app/modules/identity/service.py#L155-L158)
- **Erro encontrado:** `create_access_token()` grava `tenant_id` no payload, mas `get_current_user()`/`get_current_membership()` ignoram esse campo; além disso, `create_refresh_token()` não inclui `tenant_id`. Um token obtido na Igreja A funciona diretamente contra o domínio da Igreja B para usuários com vínculo em ambas (escalando de `MEMBER` na A para `CHURCH_ADMIN` na B).
- **Comportamento ideal:** Cada token deve ser estritamente vinculado ao tenant em que foi emitido, retornando `401`/`403 TENANT_TOKEN_MISMATCH` ao ser reutilizado em outro domínio.
- **Possível solução:** Incluir `tenant_id` também no `refresh_token` e exigir `payload.get("tenant_id") == tenant.id` em `get_current_membership()` e `refresh_access_session()`.

---

#### `[BUG-03B]` `JWT_SECRET_KEY` padrão hardcoded sem trava de inicialização em produção
- **O que foi testado:** CT-02 (Inspeção de `core/config.py` e `core/security.py`).
- **Arquivos e linhas:**
  - [config.py](file:///c:/proj/semear-srv/app/core/config.py#L14-L22)
  - [security.py](file:///c:/proj/semear-srv/app/core/security.py#L8-L40)
- **Erro encontrado:** `JWT_SECRET_KEY` tem valor padrão público `"dev-secret-key-change-me-in-production-32bytes"` sem `@model_validator` que impeça o boot caso `APP_ENV="production"` suba com a chave padrão ou `DEBUG=True`.
- **Comportamento ideal:** A aplicação deve recusar iniciar em produção com chave JWT padrão/fraca ou `DEBUG=True`.
- **Possível solução:** Adicionar `@model_validator(mode="after")` em `Settings` validando `JWT_SECRET_KEY`, `DEBUG=False` e `WHATSAPP_APP_SECRET` quando `APP_ENV == "production"`.

---

### ALTO

#### `[BUG-04]` Mês fechado NÃO bloqueia envios de contribuições (`POST /finance/contributions`, Integrações e Bot WhatsApp)
- **O que foi testado:** US-08 / US-18 / CT-04 — `test_bug04_closed_month_allows_member_contribution` (`XFAIL`).
- **Arquivos e linhas:**
  - [service.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/service.py#L104-L199)
  - [router.py (integrations)](file:///c:/proj/semear-srv/app/modules/integrations/router.py#L129-L182)
  - [engine.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/engine.py#L680-L692)
- **Erro encontrado:** `create_member_contribution()` não chama `_ensure_period_not_closed()`. Após fechar o mês `2026-03`, membros, agentes externos e bot ainda conseguem inserir lançamentos `PENDING` dentro de `2026-03` (`201 Created`), criando pendências órfãs que não podem mais ser confirmadas e poluindo o balancete fechado.
- **Comportamento ideal:** Rejeitar com `409 PERIOD_CLOSED` qualquer lançamento cuja `competence_date` pertença a um mês fechado.
- **Possível solução:** Compartilhar `_ensure_period_not_closed()` e invocá-lo no início de `create_member_contribution()`.

---

#### `[BUG-05]` Quebra da cadeia contábil: fechar mês `N` ainda permite alterar meses anteriores abertos (`< N`)
- **O que foi testado:** US-18 / CT-04 — `test_bug05_retroactive_mutation_before_closed_month_breaks_chain` (`XFAIL`).
- **Arquivos e linhas:**
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L128-L146)
  - [admin_service.py (balance_sheet)](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L807-L932)
- **Erro encontrado:** Ao fechar `2026-02` deixando `2026-01` aberto, o sistema ainda permite criar/confirmar lançamentos em `2026-01`. `2026-02` mantém o snapshot congelado (`closing_balance=0`), enquanto `2026-03` calcula `opening_balance` somando `2026-01`, quebrando a invariante `saldo_final(Fev) == saldo_inicial(Mar)`. Também permite fechar meses futuros.
- **Comportamento ideal:** Bloquear qualquer escrita em meses anteriores ou iguais ao último mês fechado (`(year, month) <= max_closed`) e impedir fechamento de mês futuro.
- **Possível solução:** Alterar `_ensure_period_not_closed()` para verificar existência de `MonthlyClosing` em `(year > d.year) OR (year == d.year AND month >= d.month)` e validar `close_month()` contra a data corrente.

---

#### `[BUG-06]` IDOR intra-tenant por `Idempotency-Key` compartilhada em `POST /api/v1/finance/contributions`
- **O que foi testado:** US-08 / CT-02 — `test_bug06_shared_idempotency_key_idor` (`XFAIL`).
- **Arquivos e linhas:**
  - [service.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/service.py#L120-L124)
  - [repository.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/repository.py#L114-L128)
- **Erro encontrado:** A chave de idempotência é buscada apenas por `(tenant_id, idempotency_key)`. Se o Membro B enviar a mesma `Idempotency-Key` usada pelo Membro A (ou pelo WhatsApp `wa:...`), a API devolve o `ContributionResponse` completo do Membro A (valor, categoria, descrição, anexos).
- **Comportamento ideal:** Escopar a idempotência por `(tenant_id, created_by_user_id, member_user_id, idempotency_key)` ou retornar `409 IDEMPOTENCY_KEY_CONFLICT`.
- **Possível solução:** Checar `existing.created_by_user_id == user.id and existing.member_user_id == user.id` e resolver categoria via `get_category_by_id_any_status()`.

---

#### `[BUG-07]` Conta recorrente permite dupla baixa no mesmo mês, baixa de conta inativa e bypass de mês fechado
- **O que foi testado:** US-20 / CT-04 — `test_bug07_recurring_bill_double_pay_and_inactive_pay` (`XFAIL`).
- **Arquivos e linhas:**
  - [service.py (governance)](file:///c:/proj/semear-srv/app/modules/governance/service.py#L195-L256)
- **Erro encontrado:** `pay_recurring_bill()` não verifica se `(last_paid_year, last_paid_month) == (payload.year, payload.month)`, não bloqueia conta com `is_active=False`, não exige que `payload.competence_date` pertença a `(payload.year, payload.month)` e realiza 2 commits separados.
- **Comportamento ideal:** Impedir pagamento duplicado no mesmo período (`409`), impedir pagamento de conta inativa (`409`), validar compatibilidade entre `competence_date` e `(year, month)`, e comitar em transação única.
- **Possível solução:** Adicionar essas três travas antes de criar a saída e tornar o fluxo atômico (`commit=False`).

---

#### `[BUG-08]` Conciliação bancária permite vincular 1 transação a múltiplas linhas e `ignore` deixa contadores inconsistentes
- **O que foi testado:** US-22 / CT-04 — `test_bug08_bank_reconciliation_duplicate_tx_and_stale_ignore` (`XFAIL`).
- **Arquivos e linhas:**
  - [service.py (governance)](file:///c:/proj/semear-srv/app/modules/governance/service.py#L547-L650)
- **Erro encontrado:** `reconcile_statement_line()` não bloqueia linha já `RECONCILED`/`IGNORED`, permite vincular o mesmo `transaction_id` a várias linhas do extrato, não valida sinal (`>0` = `INCOME`, `<0` = `EXPENSE`), permite conciliar `PENDING` com `confirm_pending=False`, e `ignore_statement_line()` permite ignorar linha já `RECONCILED` sem zerar `matched_transaction_id` nem recalcular `imp.matched_lines`.
- **Comportamento ideal:** Vínculo 1:1 entre transação e linha, transições de estado estritas, coerência de sinal/kind e contadores sempre consistentes.
- **Possível solução:** Validar estado da linha, unicidade de `matched_transaction_id` em linhas `RECONCILED`, compatibilidade `amount`/`kind` e bloquear `ignore` em linhas já `RECONCILED`.

---

#### `[BUG-09]` `review-batch` com `mode="SELECTED"` e sem `transaction_ids` aprova TODAS as pendências da igreja
- **O que foi testado:** US-12 / CT-04 — `test_bug09_batch_approve_selected_without_ids_approves_all` (`XFAIL`).
- **Arquivos e linhas:**
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L590-L596)
  - [repository.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/repository.py#L332-L352)
- **Erro encontrado:** Quando `{"mode": "SELECTED"}` é enviado omitindo `transaction_ids`, `transaction_ids` é `None` e `list_pending_inflows_for_batch()` entra no ramo `else` sem filtro de IDs, confirmando todas as entradas pendentes em aberto da igreja.
- **Comportamento ideal:** `mode="SELECTED"` deve exigir lista `transaction_ids` não vazia (`422`/`400`), e `mode="FILTERED"` deve também aceitar `congregation` e `category_id`.
- **Possível solução:** Adicionar `@model_validator` em `BatchApproveInflowsRequest` exigindo `bool(transaction_ids)` quando `mode == "SELECTED"`.

---

#### `[BUG-10]` Repasse de Dízimo dos Dízimos ignora flag desabilitada e limite apurado; cálculo depende do nome editável da categoria
- **O que foi testado:** US-15 / US-18 / CT-04 — `test_bug10_tithe_transfer_bypasses_disabled_flag` (`XFAIL`).
- **Arquivos e linhas:**
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L64-L68)
  - [admin_service.py (tithe_transfer)](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L957-L968)
- **Erro encontrado:**
  1. Ao passar `amount` explícito no `POST /balance-sheet/tithe-transfer`, o serviço não verifica `tithe_of_tithes_enabled` nem se `amount <= remaining_amount`, permitindo múltiplos repasses acima do devido ou com a função desativada.
  2. O valor já repassado é identificado por comparação de string do nome (`_is_tithe_transfer_category`), então renomear `"Dízimo dos Dízimos"` em `/admin/categorias` zera o repasse histórico exibido.
- **Comportamento ideal:** Bloquear repasse se desabilitado ou acima do saldo a repassar, e identificar a categoria por flag/código imutável no banco.
- **Possível solução:** Validar `enabled` e `transfer_amount <= remaining_amount`, além de proteger ou marcar `is_system` / `is_tithe_transfer_category` no model `Category`.

---

#### `[BUG-11]` `POST /api/v1/tenants/register` retorna `500` em cor hex inválida e em CNPJ duplicado
- **O que foi testado:** US-01 / CT-01 — `test_bug11_register_church_invalid_hex_returns_422` (`XFAIL`) + inspeção `tenants/schemas.py`.
- **Arquivos e linhas:**
  - [schemas.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/schemas.py#L55-L58)
  - [service.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/service.py#L114-L136)
  - [models.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/models.py#L25)
- **Erro encontrado:** A validação de `primary_color`/`secondary_color`/`accent_color` ocorre dentro do serviço instanciando `TenantThemeSchema(...)`, gerando `pydantic.ValidationError` não tratada (`500`). Além disso, `cnpj` único no banco sem checagem prévia e sem normalizar `""` para `None` causa `IntegrityError` (`500`).
- **Comportamento ideal:** Retornar `422` para cores/URLs inválidas no schema de entrada e `409 CHURCH_CNPJ_EXISTS` para CNPJ duplicado.
- **Possível solução:** Mover validadores hex/URL para `RegisterChurchRequest`, normalizar `cnpj or None` e validar duplicidade antes do `INSERT`.

---

#### `[BUG-12]` Registro público de igrejas sem autenticação, domínio marcado como `VERIFIED` e vínculo forçado de terceiros
- **O que foi testado:** US-01 / CT-02 (Inspeção direta de `tenants/router.py` e `tenants/service.py`).
- **Arquivos e linhas:**
  - [router.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/router.py#L46-L73)
  - [service.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/service.py#L91-L208)
- **Erro encontrado:** `POST /api/v1/tenants/register` é público sem autenticação, marca imediatamente qualquer `custom_domain` como `VERIFIED` sem prova DNS e vincula qualquer usuário existente pelo `initial_admin_email` como ADM do novo tenant sem consentimento.
- **Comportamento ideal:** Exigir sessão/verificação para criação de tenant e prova DNS para `VERIFIED` em produção.
- **Possível solução:** Autenticar o criador (Google OAuth / token de plataforma) e exigir fluxo `PENDING_DNS` → `VERIFIED` em produção.

---

#### `[BUG-13]` Vazamento de mídias pendentes entre igrejas ao usar `"trocar igreja"` no WhatsApp Bot
- **O que foi testado:** US-23 / US-24 / CT-03 (Inspeção direta de `whatsapp_bot/engine.py` e `repository.py`).
- **Arquivos e linhas:**
  - [engine.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/engine.py#L312-L318)
  - [repository.py (whatsapp_bot)](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/repository.py#L114-L130)
- **Erro encontrado:** `list_queued_media(session.id)` e `get_pending_media(media_id)` não filtram por `tenant_id`. Ao enviar comprovante na Igreja A e trocar para Igreja B, o rascunho da Igreja B consome e anexa o comprovante pendente da Igreja A.
- **Comportamento ideal:** Mídias e rascunhos devem ser estritamente isolados por `tenant_id`.
- **Possível solução:** Filtrar `list_queued_media`/`get_pending_media` por `tenant_id` e descartar rascunhos pendentes ao alternar de tenant.

---

#### `[BUG-14]` ADM da Igreja A pode sobrescrever `User.phone` global afetando a Igreja B
- **O que foi testado:** US-16 / CT-03 (Inspeção direta de `finance/admin_service.py` e `identity/models.py`).
- **Arquivos e linhas:**
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L1348-L1359)
  - [models.py (identity)](file:///c:/proj/semear-srv/app/modules/identity/models.py#L26)
- **Erro encontrado:** `PATCH /api/v1/finance/admin/members/{user_id}` altera `member_user.phone` na tabela global `users`. Um ADM da Igreja A pode apagar ou alterar o telefone de um usuário que também é membro/ADM na Igreja B, quebrando bot/notificações dele na Igreja B.
- **Comportamento ideal:** Alterações feitas por um ADM de uma igreja não devem afetar atributos globais do usuário em outros tenants.
- **Possível solução:** Armazenar override de telefone por tenant em `TenantMembership` ou impedir alteração do telefone global quando houver múltiplos vínculos ativos.

---

#### `[CTR-01]` Frontend engole todos os erros `422` de validação Pydantic (`detail: Array`) mostrando mensagem genérica
- **O que foi testado:** US-01 / US-03 / US-05 / CT-01 — **Reproduzido ao vivo no navegador** em `/cadastrar-igreja` (`state="S"`), `/onboarding` (`phone="123"`) e `/admin/configuracoes` (`tithe_of_tithes_rate=""`).
- **Arquivos e linhas:**
  - [client.ts](file:///c:/proj/semear-fed/src/shared/api/client.ts#L23-L30)
  - [client.ts (parse)](file:///c:/proj/semear-fed/src/shared/api/client.ts#L99-L111)
  - [RegisterChurchPage.tsx](file:///c:/proj/semear-fed/src/features/churches/pages/RegisterChurchPage.tsx#L152-L242)
  - [OnboardingPage.tsx](file:///c:/proj/semear-fed/src/features/auth/pages/OnboardingPage.tsx#L101-L109)
  - [LoginPage.tsx](file:///c:/proj/semear-fed/src/features/auth/pages/LoginPage.tsx#L204-L211)
- **Erro encontrado:** O backend retorna `422` no formato FastAPI `{"detail": [{"loc": [...], "msg": "..."}]}`, mas `client.ts:105` só verifica `typeof payload.detail === "string"`. Na tela, o usuário vê apenas `"Erro na requisição (422)."` sem saber qual campo errou (agravado pela falta de `minLength` nos inputs HTML).
- **Comportamento ideal:** Exibir mensagem clara indicando o campo e o motivo da validação.
- **Possível solução:** Tratar `Array.isArray(payload.detail)` em `client.ts` (formatando mensagens por campo) ou padronizar `RequestValidationError` no backend em `core/exceptions.py`, além de adicionar `minLength` nos inputs equivalentes.

---

#### `[CTR-02]` Balancete filtrado por filial: botão de repasse exibe valor da filial mas envia total da igreja; CSV e trava de fechamento ignoram filtro
- **O que foi testado:** US-17 / US-18 / CT-01 — `test_bug20_balance_sheet_export_ignores_congregation` (`XFAIL`) + auditoria de `AdminBalanceSheetPage.tsx`.
- **Arquivos e linhas:**
  - [AdminBalanceSheetPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminBalanceSheetPage.tsx#L73-L81)
  - [AdminBalanceSheetPage.tsx (botão/trava)](file:///c:/proj/semear-fed/src/features/admin/pages/AdminBalanceSheetPage.tsx#L240-L375)
  - [api.ts (admin)](file:///c:/proj/semear-fed/src/features/admin/api.ts#L367-L410)
  - [router.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/router.py#L634-L684)
- **Erro encontrado:**
  1. Ao selecionar uma congregação, o botão mostra o valor calculado da filial (`Lançar Repasse (R$ X)`), mas envia `POST /tithe-transfer` sem `amount` e sem `congregation`, fazendo o backend lançar o repasse **consolidado de toda a igreja**.
  2. `GET /finance/admin/balance-sheet/export` ignora o filtro `congregation` (confirmado em `test_bug20`).
  3. O botão `"Fechar Balancete"` só checa `pending_income_count` da filial selecionada, causando `409` se houver pendências em outras filiais.
- **Comportamento ideal:** Repasse e exportação CSV coerentes com o filtro ativo e alerta claro de pendências globais antes do fechamento mensal.
- **Possível solução:** Suportar `?congregation=` na exportação CSV e exibir repasse/fechamento sempre claramente rotulados como consolidados (ou passar `amount` + `congregation` explicitamente).

---

#### `[CTR-03]` Downloads de anexos e exportações CSV ignoram `apiFetch` (sem refresh 401, sem parse de erro e sem `catch`)
- **O que foi testado:** US-10 / US-14 / US-17 / US-19 / US-28 / CT-01 (Inspeção direta).
- **Arquivos e linhas:**
  - [api.ts (member)](file:///c:/proj/semear-fed/src/features/member/api.ts#L162-L180)
  - [api.ts (admin)](file:///c:/proj/semear-fed/src/features/admin/api.ts#L383-L403)
  - [MemberDashboardPage.tsx](file:///c:/proj/semear-fed/src/features/member/pages/MemberDashboardPage.tsx#L349)
  - [AdminAuditPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminAuditPage.tsx#L65)
- **Erro encontrado:** `openAttachmentInNewTab` e `downloadCsv` usam `fetch()` puro. Se o cookie de acesso (30 min) expirar, o clique falha em 401 sem tentar `/auth/refresh`, descarta `{error: {message}}` e gera *unhandled promise rejection* sem feedback visual em 7 páginas.
- **Comportamento ideal:** Reutilizar a lógica de refresh automático e exibir erro amigável se o download falhar.
- **Possível solução:** Criar helper `apiFetchBlob()` em `client.ts` compartilhando o retry `401 -> refresh` e capturar erros nas UIs chamadoras.

---

#### `[CTR-04]` Limpar `"Alíquota (%)"` em `/admin/configuracoes` dispara `HTTP 422` ao salvar
- **O que foi testado:** US-03 / CT-01 — **Reproduzido ao vivo no navegador** em `/admin/configuracoes`.
- **Arquivos e linhas:**
  - [AdminSettingsPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminSettingsPage.tsx#L113-L124)
  - [schemas.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/schemas.py#L110)
- **Erro encontrado:** Quando `#tithe-rate` fica vazio (`""`), `handleBrandingSubmit` envia `tithe_of_tithes_rate: ""` no JSON para `PATCH /api/v1/tenants/me/branding`. O backend rejeita com `422 decimal_parsing` e o banner exibe `"Erro na requisição (422)."`.
- **Comportamento ideal:** Campo vazio não deve quebrar o envio (ou exigir campo válido via `required`/validação local quando habilitado).
- **Possível solução:** Omitir `tithe_of_tithes_rate` quando `titheRate.trim() === ""` (se desabilitado) ou marcar `required={titheEnabled}` quando ativo.

---

### MÉDIO

#### `[BUG-15]` Valores `> 9.999.999.999,99` / `Infinity` / não quantizados sem trava monetária padronizada
- **O que foi testado:** US-08 / US-13 / CT-04 — `test_bug12_excessive_amount_returns_422` (`XFAIL`). *(Nota: `NaN` já retorna `422` pelo Pydantic V2, porém `999999999999.00` e `Infinity` passam pela validação da aplicação.)*
- **Arquivos e linhas:**
  - [router.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/router.py#L113)
  - [service.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/service.py#L126)
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L413)
- **Erro encontrado:** Parâmetros `Form()` não limitam `le=Decimal("9999999999.99")`, `allow_inf_nan=False` nem quantizam para 2 casas decimais, estourando `Numeric(12, 2)` no Postgres ou gravando precisão indevida no SQLite.
- **Comportamento ideal:** Todos os inputs financeiros devem aceitar apenas finitos entre `0.01` e `9999999999.99` com 2 casas.
- **Possível solução:** Criar helper `validate_money_amount(amount)` em `finance` e aplicá-lo nos schemas `Form` e Pydantic.

---

#### `[BUG-16]` `AI_ENABLED=False` é ignorado pelos endpoints da API de IA (risco de custo externo indevido)
- **O que foi testado:** US-09 / CT-02 — `test_bug13_ai_disabled_still_calls_external_llm` (`XFAIL`).
- **Arquivos e linhas:**
  - [extractors.py](file:///c:/proj/semear-srv/app/modules/ai/extractors.py#L492-L546)
- **Erro encontrado:** Mesmo com `AI_ENABLED=False`, se `AI_PROVIDER` for `openai`/`claude`/`gemini` e `AI_API_KEY` existir no ambiente, `POST /api/v1/ai/extract-receipt` ainda dispara chamadas pagas à API externa.
- **Comportamento ideal:** Quando `AI_ENABLED=False`, nenhum provedor pago externo deve ser acionado (usando apenas `HeuristicReceiptExtractor` ou retornando fallback local).
- **Possível solução:** Adicionar `if not settings.AI_ENABLED: return HeuristicReceiptExtractor()` no início de `get_receipt_extractor()`.

---

#### `[BUG-17]` Wildcard `category_name="%"` causa `500` em Integrações; API Keys de igreja desativada seguem ativas; sem variação do 9º dígito
- **O que foi testado:** US-26 / CT-02 / CT-04 — `test_bug14_integrations_wildcard_category_and_inactive_tenant` (`XFAIL`).
- **Arquivos e linhas:**
  - [router.py (integrations)](file:///c:/proj/semear-srv/app/modules/integrations/router.py#L153-L161)
  - [service.py (integrations)](file:///c:/proj/semear-srv/app/modules/integrations/service.py#L153-L227)
- **Erro encontrado:**
  1. `Category.name.ilike(category_name)` seguido de `scalar_one_or_none()` explode com `MultipleResultsFound` (`500`) se `category_name="%"`.
  2. `authenticate_api_key()` não verifica `Tenant.is_active == True`.
  3. `lookup_member_by_phone()` não usa `brazil_phone_candidates()`, falhando com `404` quando há diferença de 9º dígito.
- **Comportamento ideal:** Match exato *case-insensitive*, rejeição de tenants inativos (`401`/`403`) e busca telefônica com `brazil_phone_candidates()`.
- **Possível solução:** Usar `func.lower(Category.name) == category_name.strip().lower()`, dar join em `Tenant.is_active.is_(True)` e usar `brazil_phone_candidates()`.

---

#### `[BUG-18]` Ex-ADM rebaixado mantém download de notas fiscais de saída da igreja via `created_by_user_id`
- **O que foi testado:** US-10 / US-14 / CT-02 — `test_bug15_demoted_admin_retains_expense_invoice_access` (`XFAIL`).
- **Arquivos e linhas:**
  - [service.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/service.py#L318-L326)
- **Erro encontrado:** A checagem `tx.member_user_id == user.id or tx.created_by_user_id == user.id` permite que um ex-ADM rebaixado a `MEMBER` continue baixando notas de `EXPENSE` e comprovantes de terceiros que ele criou quando era ADM.
- **Comportamento ideal:** Um `MEMBER` só deve baixar anexos de suas próprias contribuições (`tx.kind == INCOME and tx.member_user_id == user.id`).
- **Possível solução:** Restringir `is_owner` para `tx.kind == TransactionKind.INCOME and tx.member_user_id == user.id`.

---

#### `[BUG-19]` Normalização de telefone aceita `"----------"` como `None` no onboarding e corrompe números internacionais `+1...`
- **O que foi testado:** US-05 / CT-04 — `test_bug16_phone_normalization_bypass_and_mangling` (`XFAIL`).
- **Arquivos e linhas:**
  - [deps.py](file:///c:/proj/semear-srv/app/core/deps.py#L21-L31)
  - [service.py (identity)](file:///c:/proj/semear-srv/app/modules/identity/service.py#L204)
- **Erro encontrado:** `OnboardingRequest.phone` exige `min_length=10`, mas `"----------"` passa no Pydantic e vira `None` em `normalize_phone_e164()`, concluindo o onboarding sem telefone. Além disso, `+14155552671` (11 dígitos) é reescrito para `+5514155552671`.
- **Comportamento ideal:** Rejeitar telefones sem dígitos suficientes (`400 INVALID_PHONE`) e preservar DDI explícito iniciado por `+`.
- **Possível solução:** Verificar `raw.strip().startswith("+")` antes de prefixar `+55`, validar `10 <= len(digits) <= 15` e exigir `normalized is not None` no onboarding.

---

#### `[BUG-20]` CSV Formula Injection em todas as exportações CSV
- **O que foi testado:** US-17 / US-19 / US-28 / CT-02 — `test_bug17_csv_formula_injection_in_exports` (`XFAIL`).
- **Arquivos e linhas:**
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L1024-L1208)
  - [service.py (audit)](file:///c:/proj/semear-srv/app/modules/audit/service.py#L102-L119)
- **Erro encontrado:** Campos de texto (nome da igreja, categoria, ator, JSON de auditoria) iniciados por `=`, `+`, `-`, `@` são escritos diretamente no CSV (inclusive dentro de aspas `;"=cmd|..."`), permitindo execução de fórmulas ao abrir em Excel/LibreOffice.
- **Comportamento ideal:** Neutralizar células textuais iniciadas por caracteres de fórmula com prefixo `'`.
- **Possível solução:** Aplicar helper `_csv_safe(value)` em todas as colunas textuais dos exportadores CSV.

---

#### `[BUG-21]` Bot WhatsApp `[↩️ Desfazer]` corrompe transações `CONFIRMED`/`REVERSED` para `REJECTED`
- **O que foi testado:** US-24 / CT-04 — `test_bug18_whatsapp_undo_corrupts_confirmed_to_rejected` (`XFAIL`).
- **Arquivos e linhas:**
  - [engine.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/engine.py#L452-L506)
- **Erro encontrado:** Desfazer uma saída/entrada já `CONFIRMED` pelo bot marca `tx.status = REJECTED` em vez de `REVERSED`, e uma transação já `REVERSED` na web pode ser re-desfeita pelo bot virando `REJECTED`.
- **Comportamento ideal:** `PENDING` → `REJECTED`; `CONFIRMED` → `REVERSED`; já `REJECTED`/`REVERSED` → bloquear duplo desfazimento.
- **Possível solução:** Atualizar `engine.py:464-488` para diferenciar `CONFIRMED` vs `PENDING` e checar `(REJECTED, REVERSED)`.

---

#### `[BUG-22]` Login permite usuário/vínculo desativado (`is_active=False`) e sobrescreve `google_sub` sem checar estado `pending:`
- **O que foi testado:** US-04 / CT-02 — `test_bug19_inactive_membership_login_allowed` (`XFAIL`).
- **Arquivos e linhas:**
  - [service.py (identity)](file:///c:/proj/semear-srv/app/modules/identity/service.py#L122-L165)
- **Erro encontrado:** `authenticate_with_google_profile()` não valida `user.is_active` nem `membership.is_active` antes de emitir tokens JWT, além de sobrescrever `user.google_sub` mesmo quando não é `"pending:..."`.
- **Comportamento ideal:** Bloquear login de usuário ou vínculo inativo (`403`) e proteger alteração indevida de `google_sub`.
- **Possível solução:** Validar `user.is_active` e `membership.is_active` antes de gerar tokens, e restringir rebinding de `google_sub` a registros `pending:`.

---

#### `[BUG-23]` Upload e storage: `STORAGE_BACKEND=s3` ignorado nos módulos, path traversal em diretórios irmãos, leitura ilimitada em RAM e `Content-Disposition` sem sanitização
- **O que foi testado:** US-08 / US-10 / US-22 / CT-02 (Inspeção de `storage/local.py`, `finance`, `governance` e `whatsapp_bot`).
- **Arquivos e linhas:**
  - [local.py](file:///c:/proj/semear-srv/app/core/storage/local.py#L15-L20)
  - [service.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/service.py#L43-L45)
  - [repository.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/repository.py#L31-L54)
  - [router.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/router.py#L227-L231)
  - [service.py (governance)](file:///c:/proj/semear-srv/app/modules/governance/service.py#L412)
- **Erro encontrado:** `finance` e `whatsapp_bot` instanciam `LocalStorageProvider` diretamente em vez de `get_storage_provider()`; `LocalStorageProvider._safe_path()` usa `startswith` em vez de `is_relative_to()`; uploads leem tudo em memória sem limite prévio (especialmente `/reconciliation/import`, sem limite de tamanho); `validate_receipt_file()` não checa magic bytes e `Content-Disposition` não sanitiza aspas/newlines nem envia `X-Content-Type-Options: nosniff`.
- **Comportamento ideal:** Uso unificado de `get_storage_provider()`, `is_relative_to`, leitura limitada em streaming, checagem de magic bytes e cabeçalhos seguros no download.
- **Possível solução:** Adicionar `download()` em `StorageProvider`, usar `is_relative_to()` e criar `read_upload_bounded()` + sanitização de `filename`.

---

#### `[BUG-24]` Meta media download com interpolação sem regex/allowlist, token enviado para URL externa, comparação não constante e erro de evento único derruba lote do webhook
- **O que foi testado:** US-25 / CT-02 (Inspeção direta de `whatsapp_bot/meta_client.py` e `router.py`).
- **Arquivos e linhas:**
  - [meta_client.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/meta_client.py#L140-L159)
  - [router.py (whatsapp_bot)](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/router.py#L69-L105)
- **Erro encontrado:** `media_id` não validado por regex é interpolado em URL da Graph API; `Authorization: Bearer` é enviado para `info["url"]` sem validar domínio Meta; `verify_webhook_endpoint` usa `==`; `receive_webhook_endpoint` propaga `DomainException` de 1 mensagem causando retry infinito pela Meta.
- **Comportamento ideal:** Validar `media_id`, restringir download a domínios confiáveis da Meta, usar `hmac.compare_digest` e isolar exceções por evento no webhook.
- **Possível solução:** Validar `media_id` com `^[A-Za-z0-9_-]+$`, checar host em `download_meta_media`, usar `compare_digest` e envolver o loop de eventos em `try/except`.

---

#### `[BUG-25]` Logout não revoga sessão no servidor e endpoints protegidos aceitam usuário sem onboarding completo
- **O que foi testado:** US-04 / US-05 / CT-02 (Inspeção direta de `identity/router.py` e `core/deps.py`).
- **Arquivos e linhas:**
  - [router.py (identity)](file:///c:/proj/semear-srv/app/modules/identity/router.py#L175-L184)
  - [deps.py](file:///c:/proj/semear-srv/app/core/deps.py#L89-L108)
- **Erro encontrado:** `/auth/logout` apenas limpa cookies (tokens JWT continuam válidos até expirar); além disso, `get_current_membership()` não verifica `onboarding_completed`, permitindo chamar `/contributions`, `/tickets` e `/ai/extract-receipt` antes do onboarding.
- **Comportamento ideal:** Logout deve invalidar refresh/sessão no servidor (`token_version`) e endpoints de negócio devem exigir `onboarding_completed == True`.
- **Possível solução:** Adicionar `token_version` em `User` (incrementado no logout) e dependência `require_onboarded_membership`.

---

#### `[BUG-26]` Condição de corrida (TOCTOU) no rebaixamento simultâneo do último ADM
- **O que foi testado:** US-16 / CT-04 (Inspeção direta de `finance/admin_service.py`).
- **Arquivos e linhas:**
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L1368-L1380)
- **Erro encontrado:** Em igreja com 2 ADMs, duas requisições simultâneas `PATCH /admin/members/{id}` podem ler `admin_count == 2` ao mesmo tempo e rebaixar ambos, deixando a igreja sem nenhum ADM ativo.
- **Comportamento ideal:** Serializar alteração de papel de `CHURCH_ADMIN` garantindo ao menos 1 ADM restante.
- **Possível solução:** Aplicar `SELECT ... FOR UPDATE` nos vínculos `CHURCH_ADMIN` ativos (em Postgres) antes da contagem.

---

#### `[CTR-06]` Concorrência de refresh `401` e chamada anônima extra de refresh em `client.ts`
- **O que foi testado:** US-04 / CT-01 (Observado no código de `client.ts` e confirmado nos logs `GET /auth/me 401` ao carregar `/` anonimamente).
- **Arquivos e linhas:**
  - [client.ts](file:///c:/proj/semear-fed/src/shared/api/client.ts#L46-L92)
  - [AuthContext.tsx](file:///c:/proj/semear-fed/src/shared/auth/AuthContext.tsx#L53)
- **Erro encontrado:** Sem trava *single-flight*, múltiplas queries expiradas disparam múltiplos `/auth/refresh` paralelos; `tryRefreshSession` não trata erro de rede (`TypeError`); toda visita anônima a `/` dispara um `/auth/refresh` extra após `/auth/me` retornar 401. *(Não há loop infinito.)*
- **Comportamento ideal:** Compartilhar uma única promise de refresh em andamento e evitar refresh desnecessário quando `skipRefresh` se aplicar.
- **Possível solução:** Implementar lock de promise compartilhada (`refreshInFlight`) e `try/catch` em `tryRefreshSession`.

---

#### `[CTR-07]` Exportação CSV da Auditoria ignora filtro `search` ativo e select omite 3 entidades logadas pelo backend
- **O que foi testado:** US-28 / CT-01 — Inspeção direta de `AdminAuditPage.tsx` e `audit/router.py`.
- **Arquivos e linhas:**
  - [AdminAuditPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminAuditPage.tsx#L62-L100)
  - [router.py (audit)](file:///c:/proj/semear-srv/app/modules/audit/router.py#L42-L66)
- **Erro encontrado:** `"Exportar CSV"` exporta sem enviar `search`, e o dropdown `"Filtrar entidade"` omite `"BankStatementLine"`, `"IntegrationApiKey"` e `"Tenant"` (todos gerados pelo backend e visíveis na listagem de `/admin/auditoria`).
- **Comportamento ideal:** CSV deve respeitar todos os filtros ativos da tela e o dropdown deve listar todas as entidades auditadas.
- **Possível solução:** Suportar `?search=` em `GET /api/v1/audit/logs/export`, passar `debouncedSearch` na exportação e incluir as 3 entidades faltantes no `<select>`.

---

#### `[CTR-08]` 4 páginas ficam presas em `"Carregando..."` / `"Gerando..."` infinito quando a query retorna erro (`4xx`/`5xx`)
- **O que foi testado:** US-11 / US-16 / US-17 / US-19 / CT-05 — **Reproduzido ao vivo no navegador** em `/membro/recibo-anual?memberId=00000000-0000-0000-0000-000000000000` (HTTP 404).
- **Arquivos e linhas:**
  - [MemberAnnualReceiptPage.tsx](file:///c:/proj/semear-fed/src/features/member/pages/MemberAnnualReceiptPage.tsx#L74-L78)
  - [AdminMembersPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminMembersPage.tsx#L219-L222)
  - [AdminBalanceSheetPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminBalanceSheetPage.tsx#L166-L170)
  - [AdminAnnualBalanceSheetPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminAnnualBalanceSheetPage.tsx#L82-L86)
  - Evidência visual: [final_step_67.png](file:///C:/Users/yasmi/.gemini/antigravity/brain/4c09e993-d8e5-47fb-891b-7446009d9369/browser_evidence/245bb7c9-b23c-4ce8-a865-acdbfe3a3a73/final_step_67.png)
- **Erro encontrado:** As 4 páginas usam `if (isLoading || !data)` sem tratar `isError`/`error`. Quando ocorre `404`/`403`/`500`, `isLoading` vira `false`, mas `data` continua `undefined`, prendendo a tela em carregamento infinito sem mensagem de erro.
- **Comportamento ideal:** Exibir card de erro legível com botão de tentar novamente ou voltar.
- **Possível solução:** Destruturar `isError, error` de `useQuery` e renderizar estado de erro antes da checagem `!data`.

---

#### `[CTR-09]` Erros de mutação silenciados em `/admin/configuracoes` (API Keys) e `/admin/governanca` (Ignorar linha)
- **O que foi testado:** US-22 / US-26 / CT-05 (Inspeção direta).
- **Arquivos e linhas:**
  - [AdminSettingsPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminSettingsPage.tsx#L87-L101)
  - [AdminGovernancePage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminGovernancePage.tsx#L222-L227)
- **Erro encontrado:** `createKeyMutation.error`, `revokeKeyMutation.error` e `ignoreMutation.error` nunca são exibidos no JSX caso a requisição falhe.
- **Comportamento ideal:** Toda falha de ação iniciada pelo usuário deve exibir alerta visível com o motivo.
- **Possível solução:** Incluir esses `.error` nos blocos de alerta de erro de cada página.

---

#### `[CTR-10]` Sincronização de query param `?id=` ignorada em `/admin/membros`
- **O que foi testado:** US-16 / CT-05 (Inspeção direta).
- **Arquivos e linhas:**
  - [AdminMembersPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminMembersPage.tsx#L53-L55)
- **Erro encontrado:** `selectedUserId` só lê `searchParams.get("id")` na montagem inicial via `useState(...)`; navegar pelo histórico do browser entre `?id=A` e `?id=B` não atualiza o membro selecionado.
- **Comportamento ideal:** Manter estado sincronizado com a URL.
- **Possível solução:** Sincronizar via `useEffect` ao alterar `searchParams`.

---

#### `[CTR-11]` Cache residual de React Query ao sair (`logout`), trocar de igreja ou alterar permissão (e clique em notificação de promoção ADM)
- **O que foi testado:** US-02 / US-04 / US-06 / US-16 / US-27 / CT-05 (Inspeção direta).
- **Arquivos e linhas:**
  - [AuthContext.tsx](file:///c:/proj/semear-fed/src/shared/auth/AuthContext.tsx#L70-L73)
  - [LoginPage.tsx](file:///c:/proj/semear-fed/src/features/auth/pages/LoginPage.tsx#L60-L64)
  - [AdminMembersPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminMembersPage.tsx#L97-L103)
  - [NotificationBell.tsx](file:///c:/proj/semear-fed/src/shared/ui/NotificationBell.tsx#L43-L51)
  - [AdminDashboardPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminDashboardPage.tsx#L63)
- **Erro encontrado:** `logout()` não executa `queryClient.clear()`, mantendo caches de outra igreja/usuário na memória; se um membro tiver seu ticket ADM aprovado e clicar na notificação `"Você agora é ADM"` (`link_path="/admin"`) antes de expirar o `staleTime` de 60s de `["auth-session"]`, `/admin` lê `role === "MEMBER"` em cache e o expulsa de volta para `/membro`.
- **Comportamento ideal:** `logout()` deve limpar todo o cache; troca de papel/clique em notificação de aprovação ADM deve invalidar `["auth-session"]` antes de navegar.
- **Possível solução:** Chamar `queryClient.clear()` no `logout()`, invalidar todas as queries ao trocar domínio, e invalidar `["auth-session"]` no clique em notificações `ADMIN_TICKET_REVIEWED`.

---

### BAIXO

#### `[BUG-29]` Inconsistências de filtro de congregação e snapshot de mês fechado entre relatórios e evolução
- **O que foi testado:** US-17 / US-19 / CT-04 (Inspeção direta).
- **Arquivos e linhas:**
  - [router.py (finance)](file:///c:/proj/semear-srv/app/modules/finance/router.py#L661-L741)
  - [admin_service.py](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L807-L830)
  - [admin_service.py (evolution)](file:///c:/proj/semear-srv/app/modules/finance/admin_service.py#L1211-L1259)
- **Erro encontrado:** Apenas `/balance-sheet` aceita `?congregation=`, enquanto `/export`, `/annual`, `/annual/export` e `/evolution` não aceitam; em mês fechado filtrado por filial, `get_balance_sheet()` usa `tenant.tithe_of_tithes_rate` atual em vez de `closing.tithe_of_tithes_rate_snapshot`; `get_church_evolution()` não lê `MonthlyClosing`.
- **Comportamento ideal:** Filtro e uso de snapshot uniformes em todos os relatórios e exportações.
- **Possível solução:** Padronizar `?congregation=` e priorizar `closing.tithe_of_tithes_rate_snapshot` quando houver fechamento.

---

#### `[BUG-30]` Esquemas `http/https` não exigidos em `logo_url`/`favicon_url`
- **O que foi testado:** US-01 / US-03 / CT-02 (Inspeção de `tenants/schemas.py`).
- **Arquivos e linhas:**
  - [schemas.py (tenants)](file:///c:/proj/semear-srv/app/modules/tenants/schemas.py#L11-L12)
- **Erro encontrado:** `logo_url` e `favicon_url` aceitam qualquer string (inclusive `javascript:` ou `data:`), sem restrição de protocolo `http://`/`https://`.
- **Comportamento ideal:** Aceitar apenas URLs `http://` ou `https://` válidas (ou vazio/`None`).
- **Possível solução:** Adicionar `@field_validator` validando esquema `http`/`https` em `TenantThemeSchema`, `RegisterChurchRequest` e `UpdateBrandingRequest`.

---

#### `[BUG-31]` Ação `cat:` de despesa acessível a não-ADM no bot e mutações de governança sem `AuditLog`
- **O que foi testado:** US-20 / US-22 / US-24 / US-28 (Inspeção direta).
- **Arquivos e linhas:**
  - [engine.py](file:///c:/proj/semear-srv/app/modules/whatsapp_bot/engine.py#L833-L865)
  - [service.py (governance)](file:///c:/proj/semear-srv/app/modules/governance/service.py#L157-L192)
- **Erro encontrado:** Membro comum enviando `action_id="cat:{id_saida}"` entra no fluxo de saída até falhar na confirmação; `update_recurring_bill()` e `ignore_statement_line()` não gravam `AuditLog`.
- **Comportamento ideal:** Bloquear categorias `EXPENSE` no `cat:` para não-ADM e auditar 100% das alterações de governança.
- **Possível solução:** Filtrar `all_cats_by_id` por permissão em `engine.py` e chamar `record_audit_log()` nos dois serviços de governança.

---

#### `[BUG-32]` Aprovação de ticket ADM pode promover vínculo desativado (`is_active=False`)
- **O que foi testado:** US-06 / CT-02 (Inspeção direta).
- **Arquivos e linhas:**
  - [service.py (tickets)](file:///c:/proj/semear-srv/app/modules/tickets/service.py#L161-L170)
- **Erro encontrado:** `review_admin_ticket()` não verifica `TenantMembership.is_active == True` ao aprovar um ticket antigo de usuário já desligado da igreja.
- **Comportamento ideal:** Recusar aprovação de ticket para vínculo inativo (`409`).
- **Possível solução:** Validar `membership is not None and membership.is_active` antes de promover.

---

#### `[CTR-12]` Pequenas omissões de tipagem TypeScript, filtro `REVERSED`, `Idempotency-Key` e guard `is_first_access`
- **O que foi testado:** CT-01 / CT-05 (Auditoria de `features/*/api.ts` e rotas).
- **Arquivos e linhas:**
  - [api.ts (admin)](file:///c:/proj/semear-fed/src/features/admin/api.ts#L447-L460) (`updateChurchBranding` sem tipo de retorno explícito → `Promise<unknown>`)
  - [api.ts (member)](file:///c:/proj/semear-fed/src/features/member/api.ts#L91-L151) (`ReceiptExtractionResponse` omite `model`; `createContribution` não envia header `Idempotency-Key`)
  - [api.ts (churches)](file:///c:/proj/semear-fed/src/features/churches/api.ts#L17-L24) (`RegisterChurchResponse` omite `theme`)
  - [MemberDashboardPage.tsx](file:///c:/proj/semear-fed/src/features/member/pages/MemberDashboardPage.tsx#L280-L290) (filtro de status no `<select>` omite opção `REVERSED`, embora o backend suporte)
  - Rotas `/admin/*` (ex.: [AdminDashboardPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminDashboardPage.tsx#L61-L63)): não checam `is_first_access` (afeta apenas ADM promovido manualmente antes de completar onboarding).
  - Endpoints sem tela/consumidor no frontend (informacional): `PATCH /api/v1/governance/recurring-bills/{bill_id}` (sem edição/desativação na UI) e `GET /api/v1/ai/status` (sem indicador na UI).

---

#### `[UI-01]` Select `"Categoria"` em `/admin/saidas` renderiza visualmente vazio no carregamento inicial
- **O que foi testado:** US-14 / CT-05 — Observado na varredura E2E em `/admin/saidas`.
- **Arquivos e linhas:**
  - [AdminOutflowsPage.tsx](file:///c:/proj/semear-fed/src/features/admin/pages/AdminOutflowsPage.tsx#L71-L75)
  - [AdminOutflowsPage.tsx (select)](file:///c:/proj/semear-fed/src/features/admin/pages/AdminOutflowsPage.tsx#L188-L198)
- **Erro encontrado:** `categoryId` inicia como `""` antes do `useEffect` preencher a primeira categoria, fazendo o `<select>` aparecer visualmente em branco na renderização inicial.
- **Comportamento ideal:** Pré-selecionar imediatamente a primeira categoria ativa assim que `categories` carregar, sem flash em branco.
- **Possível solução:** Derivar `const effectiveCategoryId = categoryId || categories?.[0]?.category_id || ""` diretamente na renderização.

---

## 4. Contratos e Invariantes Verificados como Limpos (100% Alinhados)

1. **Rotas, verbos HTTP e prefixo `/api/v1/`**: Todas as **62 rotas consumidas** pelo frontend correspondem exatamente aos endpoints do FastAPI, sem erros de *trailing slash* nem verbos incorretos.
2. **Nomes de campos `FormData` e uploads**: 100% alinhados entre React e FastAPI (`/finance/contributions`, `/finance/admin/inflows`, `/finance/admin/outflows`, `/ai/extract-receipt`, `/governance/reconciliation/import`, `/whatsapp/simulator/message` e `/reset`).
3. **Precisão `Decimal` no Frontend**: **Zero bugs de `.toFixed()` em string ou concatenação numérica** — todos os valores monetários chegam como `string` e são convertidos com `Number(...)` ou `formatBRL(...)`.
4. **Enums sincronizados**: `TransactionKind`, `TransactionStatus`, `PaymentMethod`, `AttachmentType`, `TicketStatus`, `TenantRole`, `AVAILABLE_SCOPES`, `period_status`, `alert_level` e `ReconciliationStatus` 100% idênticos nos dois lados.
5. **Rotas React e RBAC na UI**: Todas as **18 rotas** de [routes.tsx](file:///c:/proj/semear-fed/src/features/routes.tsx) funcionam sem rotas mortas; `MEMBER` é bloqueado em todas as 12 rotas `/admin/*`, enquanto `CHURCH_ADMIN` navega livremente entre visão ADM e portal do membro.
6. **Testes automatizados verdes existentes**: Toda a suíte funcional das Fases 1–4 e Ondas 1–4 (**19 testes**) continua passando integralmente.

---

## 5. Plano Priorizado de Correção (Roadmap Pós-Auditoria)

- **P0 — Segurança & IA Real (Imediato):**
  1. Corrigir `[AI-01]` (`OpenAIVisionExtractor` incompatível com `temperature=0` em `gpt-6-luna`) + `[BUG-16]` (`AI_ENABLED=False`).
  2. Corrigir `[BUG-01]` (webhook WhatsApp *fail-closed*), `[BUG-02]` (simulador restrito ao tenant + unicidade de telefone), `[BUG-03]` (binding de `tenant_id` em JWT + refresh) e `[BUG-03B]` (guard de `JWT_SECRET_KEY` em produção).
- **P1 — Integridade Contábil & Travas Financeiras:**
  3. Corrigir `[BUG-04]` (mês fechado para contribuições), `[BUG-05]` (cadeia de fechamentos anteriores), `[BUG-06]` (IDOR `Idempotency-Key`), `[BUG-07]` (dupla baixa em contas recorrentes), `[BUG-08]` (conciliação bancária 1:1 e `ignore`), `[BUG-09]` (`review-batch` `SELECTED`), `[BUG-10]` (trava de Dízimo dos Dízimos) e `[CTR-02]` (repasse/exportação/fechamento em filiais).
- **P2 — Contratos de Erro & Experiência do Usuário no Frontend:**
  4. Corrigir `[CTR-01]` (exibir mensagens de campo em erros `422` + `minLength` nos formulários), `[CTR-04]` (`#tithe-rate` vazio em `/admin/configuracoes`), `[CTR-03]` (downloads via helper com refresh 401), `[CTR-08]` (estados de erro em vez de loading infinito), `[CTR-11]` (limpeza de cache no logout/troca/aprovação ADM), `[BUG-11]`, `[BUG-15]` a `[BUG-26]`.
- **P3 — Consistência & Polimento:**
  5. Corrigir `[BUG-29]` a `[BUG-32]`, `[CTR-06]`, `[CTR-07]`, `[CTR-09]`, `[CTR-10]`, `[CTR-12]` e `[UI-01]`.
  6. A cada correção no backend, os testes `@pytest.mark.xfail(strict=True)` em [test_qa_audit_contracts_and_bugs.py](file:///c:/proj/semear-srv/tests/test_qa_audit_contracts_and_bugs.py) devem ser convertidos em asserções normais `PASSED` até zerar os `XFAIL`.
