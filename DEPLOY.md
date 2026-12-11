# Guia de Deploy — 100% Free Tier (MVP Semear)

Este guia mostra como publicar o **Semear** em produção com **custo zero**, usando padrões abertos (Docker, PostgreSQL e API S3) para escalar depois sem reescrever código.

---

## 1. Banco de Dados PostgreSQL (Grátis — Neon ou Supabase)

### Opção A: Neon (Recomendado)
1. Crie uma conta gratuita em [neon.tech](https://neon.tech) e crie o projeto `semear`.
2. Copie a **Connection String** e ajuste o prefixo para SQLAlchemy + Psycopg 3:
   ```text
   postgresql+psycopg://USUARIO:SENHA@HOST/neondb?sslmode=require
   ```

### Opção B: Supabase Free
1. Crie um projeto gratuito em [supabase.com](https://supabase.com).
2. Em **Project Settings → Database**, copie a URI do Session Pooler com prefixo `postgresql+psycopg://`.

---

## 2. Storage de Comprovantes (Grátis — Cloudflare R2 ou Supabase Storage)

- **Cloudflare R2 (10 GB grátis + 0 taxa de egress)** ou **Supabase Storage S3 (1 GB grátis)**.
- Crie um bucket privado (ex.: `semear-receipts`) e gere as chaves S3 (`Access Key ID` + `Secret Access Key` + `Endpoint URL`).
- *(Para ativar `STORAGE_BACKEND=s3` em produção, adicione `boto3` ao `requirements.txt`.)*

---

## 3. Backend (`semear-srv`) — Render Free (Docker)

1. Acesse [render.com](https://render.com) → **New → Web Service** → conecte o repositório `semear-srv`.
2. Escolha **Runtime: Docker** (usa o `Dockerfile` da raiz automaticamente, que já roda `alembic upgrade head` antes de subir o Uvicorn!).
3. Selecione o plano **Free**.
4. Configure as **Environment Variables**:
   - `APP_ENV=production`
   - `DEBUG=false`
   - `DATABASE_URL=postgresql+psycopg://...`
   - `JWT_SECRET_KEY=<string-aleatoria-com-mais-de-32-caracteres>`
   - `GOOGLE_CLIENT_ID=<seu-client-id.apps.googleusercontent.com>`
   - `CORS_ORIGINS=https://seu-frontend.pages.dev,https://financeiro.suaigreja.org.br`
   - `STORAGE_BACKEND=s3` *(+ `S3_ENDPOINT_URL`, `S3_BUCKET_NAME`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION=auto`)*

---

## 4. Frontend (`semear-fed`) — Cloudflare Pages Free

1. Acesse [dash.cloudflare.com](https://dash.cloudflare.com) → **Workers & Pages → Create → Pages → Connect to Git** (`semear-fed`).
2. Configurações de build:
   - **Build command**: `npm run build`
   - **Build output directory**: `dist`
3. Variáveis de ambiente:
   - `VITE_API_BASE_URL=https://sua-api-semear.onrender.com`
   - `VITE_GOOGLE_CLIENT_ID=<seu-client-id.apps.googleusercontent.com>`
4. **Domínios Customizados (White-Label)**:
   - Em **Custom domains** no Cloudflare Pages, adicione o domínio de cada igreja (ex.: `financeiro.suaigreja.org.br`) — o SSL é gerado automaticamente e gratuitamente!
   - Adicione também o mesmo domínio em `CORS_ORIGINS` no backend e em **Origens JavaScript autorizadas** no Google Auth Platform.

---

## 5. Conectar Agentes de IA ou Bot de WhatsApp (n8n / Evolution API)

1. Acesse `/admin/configuracoes` como `CHURCH_ADMIN` e gere uma **API Key** (`smr_live_...`).
2. Exemplo de consulta de membro por telefone:
   ```bash
   curl -H "X-API-Key: smr_live_SEU_TOKEN" \
     "https://sua-api-semear.onrender.com/api/v1/integrations/members/by-phone?phone=11999998888"
   ```
3. Exemplo de lançamento via WhatsApp com idempotência:
   ```bash
   curl -X POST \
     -H "X-API-Key: smr_live_SEU_TOKEN" \
     -H "Idempotency-Key: wamid.UNICO_DA_MENSAGEM" \
     -F "member_phone=11999998888" \
     -F "category_name=Dízimo" \
     -F "amount=250.00" \
     -F "competence_date=2026-12-10" \
     -F "receipt=@comprovante.jpg" \
     "https://sua-api-semear.onrender.com/api/v1/integrations/whatsapp/contributions"
   ```
