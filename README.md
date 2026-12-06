# Morpheus — Intelligent Campus Knowledge & Document Management Platform
### Production-Grade Full-Stack Institutional Knowledge Platform & Evidence-First RAG Assistant

[![Python 3.12](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![Django 6.0](https://img.shields.io/badge/Django-6.0-green.svg)](https://www.djangoproject.com/)
[![React 19](https://img.shields.io/badge/React-19.0-61dafb.svg)](https://react.dev/)
[![Tailwind CSS v4](https://img.shields.io/badge/Tailwind-CSS%20v4-38bdf8.svg)](https://tailwindcss.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

---

## 1. Project Overview & Philosophy

**Morpheus** is an enterprise-grade academic knowledge and document intelligence platform. It bridges the gap between institutional policies (handbooks, examination codes, academic regulations, syllabi, fee structures) and students/faculty by delivering truthful, verified, and contextual answers through an **Evidence-First Retrieval-Augmented Generation (RAG)** architecture.

Instead of generic chatbot hallucination, Morpheus enforces strict institutional grounding:
1. **Trust & Grounding:** Answers are synthesized strictly from retrieved official documents. When evidence is insufficient, Morpheus explicitly states the absence of information rather than speculating.
2. **Transparent Citations:** Every factual claim provides clickable source citations detailing the source document, folder, page number, and matched excerpt.
3. **Folder-Based Organization:** Documents are structured into custom institutional folders (e.g., *Campus Regulations*, *Academic Curriculum*, *Department Notices*) enabling users to target queries at specific folders or across all documents.
4. **Adaptive Restyling:** Verified answers can be restyled on-the-fly into *Simple Language*, *Step-by-Step Instructions*, or *Bullet Points* without altering underlying factual claims.
5. **Continuous Gap Detection:** Unanswerable questions are automatically captured in an administrative *Knowledge Gap Monitor* to notify administrators of missing policy documentation.

---

## 2. Technology Stack

| Domain | Technology | Purpose |
| :--- | :--- | :--- |
| **Frontend Framework** | React 19 + Vite 8 | Fast, reactive Single Page Application (SPA) |
| **Styling & Theme** | Tailwind CSS v4 + Glassmorphism | Dark glassmorphic aesthetic with backdrop blur |
| **Routing & State** | React Router v7, React Context | Role-based routing, authentication, and state management |
| **Charts & Metrics** | Recharts | Administrative analytics, query volume, and accuracy metrics |
| **Icons & UI Extras** | Lucide React, React Hot Toast | Academic icons, accessible modal dialogs, real-time notifications |
| **Backend Framework** | Python 3.12 + Django 6.1 | Business logic, document ingestion, and chat processing |
| **API Architecture** | Django REST Framework 3.18+ | Versioned RESTful API endpoints (`/api/v1/`) |
| **Authentication** | Django REST SimpleJWT (HS256) | Stateless JWT access/refresh tokens, email OTP verification, RBAC |
| **API Documentation** | drf-spectacular (OpenAPI 3.0) | Interactive Swagger UI and ReDoc documentation |
| **Relational & Vector DB**| Neon PostgreSQL 18.7 + `pgvector` 0.8.7 | Serverless PostgreSQL with 384-d cosine vector similarity search |
| **Offline DB Fallback** | SQLite + NumPy | Automatic local vector fallback for offline development |
| **Embedding Model** | `sentence-transformers/all-MiniLM-L6-v2` | Fast 384-dimensional local dense semantic embeddings |
| **LLM Generation** | Google Gemini API (`gemini-3.1-flash-lite`) | Grounded natural language response generation and restyling |
| **Document Processing** | PyMuPDF (fitz), python-docx, python-pptx | Text and layout extraction from PDF, DOCX, PPTX, and TXT |
| **Email & OTP Service** | Resend HTTPS API (`mail.morpheus.weareeb.tech`) | Transactional 6-digit HMAC-SHA256 email OTP verification (SMTP fallback supported) |
| **Production Hosting** | AWS EC2 (`ap-southeast-1`, Ubuntu 24.04) + Nginx + Gunicorn + Certbot | Reverse proxy, HTTPS TLS termination, systemd service, EBS media storage |

---

## 3. System Architecture

```text
                      STUDENT / FACULTY / ADMIN
                                 │
                                 ▼
                     React 19 + Vite + Tailwind CSS
                         (Glassmorphic Client)
                                 │
                                 │ Axios (JWT Bearer Auth)
                                 ▼
                     Django REST Framework 6.0
                                 │
         ┌───────────────────────┼───────────────────────┐
         ▼                       ▼                       ▼
    accounts / audit         documents                 chat
         │                       │                       │
         │             ┌─────────┴─────────┐             │
         │             ▼                   ▼             │
         │        Folder Manager    Doc Ingestion        │
         │        (Scoped RAG)     (PDF/DOCX/PPTX)       │
         │                                 │             │
         │                         Recursive Chunker     │
         │                                 │             │
         │                        SentenceTransformer    │
         │                         (all-MiniLM-L6-v2)    │
         │                                 │             │
         │                                 ▼             │
         │                       pgvector / SQLite       │
         │                                 │             │
         └───────────────────────┬─────────┘             │
                                 ▼                       ▼
                          RAG Pipeline ◄─────────────────┘
                                 │
                 ┌───────────────┴───────────────┐
                 ▼                               ▼
        Vector Similarity               Google Gemini API
        (Filtered by Folder)           (Grounded Generation)
                 │                               │
                 └───────────────┬───────────────┘
                                 ▼
                          Grounded Response
                       + Verified Citations
```

---

## 4. Main Features

- **Evidence-First AI Chat:** Retrieves semantic chunks above a similarity threshold, prompts Gemini with strict grounding rules, and abstains when no evidence is found.
- **Folder-Based Knowledge Management:** Group documents into folders (*Academic Regulations*, *Syllabus*, *Hostel Guidelines*) and scope chat queries to specific folders or across the entire repository.
- **Citation Explorer:** Every answer includes interactive citations linking to the exact document, version, folder, page, and chunk text.
- **Answer Restyling (Simplify):** Transform answers into *Simple Language*, *Step-by-Step Actions*, or *Bullet Points* via Gemini prompt transformation.
- **Multi-Format Ingestion:** Native extraction for PDF (PyMuPDF), DOCX (python-docx), PPTX (python-pptx), and TXT/Markdown.
- **Knowledge Gap Detection:** Automatically logs queries that returned low-confidence or no-evidence answers so administrators can address missing documentation.
- **Audit Trails & Security:** Comprehensive audit logs for document uploads, deletions, permission adjustments, and user authentications.
- **Email Testing Framework:** Integrated Testmail.app client for automated testing and inspection of outbound email workflows.
- **Glassmorphic UI Design System:** Modern, dark-mode visual interface with subtle transparency, background blurs, and responsive layouts.

---

## 5. Document Upload, Extraction & RAG Pipeline

```text
1. File Upload (.pdf, .docx, .pptx, .txt)
   └── Validated for MIME type, file extension, and MAX_UPLOAD_SIZE (25MB)
2. Document Extraction Service
   ├── PDF: PyMuPDF extracts text, preserves page numbers and layout metadata
   ├── DOCX: python-docx extracts paragraphs and structural headings
   ├── PPTX: python-pptx extracts slide numbers, titles, and text boxes
   └── TXT: UTF-8 stream decoding with encoding fallback
3. Recursive Chunking Engine
   └── Dynamic window chunking (500–1000 tokens) with configurable overlap
4. Dense Embedding Generation
   └── SentenceTransformers (all-MiniLM-L6-v2) generates 384-dimensional vectors
5. Vector Persistence
   ├── Production: PostgreSQL pgvector table with HNSW / IVFFlat index
   └── Local fallback: SQLite with NumPy cosine similarity computation
6. Grounded Query Retrieval
   ├── Filters chunks by user-selected Scope (All Documents, Single Folder, or Specific File)
   ├── Cosine similarity ranking against query embedding
   ├── Gating threshold check (RAG_SIMILARITY_THRESHOLD = 0.25)
   └── Context construction and prompt injection into Google Gemini
```

---

## 6. Directory Structure

```text
d:\djangoProject\
├── backend/                        # Django REST Framework application
│   ├── accounts/                   # User authentication, roles, profile management
│   ├── analytics/                  # KPI dashboard, query trends, accuracy metrics
│   ├── audit/                      # Immutable audit logging service
│   ├── chat/                       # Conversations, messages, citations, restyling
│   ├── config/                     # Core Django settings, URLs, exceptions, WSGI
│   ├── documents/                  # Documents, Folders, chunk models, extraction services
│   ├── faqs/                       # Institutional FAQ knowledge base
│   ├── feedback/                   # User answer rating & feedback
│   ├── rag/                        # Embeddings, retrieval, prompt synthesis, Gemini client
│   ├── media/                      # Uploaded files directory (excluded from git)
│   ├── static/                     # Backend admin static assets
│   ├── templates/                  # Email and administrative HTML templates
│   ├── tests/                      # Automated regression, auth, doc, and email tests
│   │   ├── testmail_client.py      # Reusable Testmail.app integration client
│   │   └── test_email_integration.py # Email test suite
│   ├── Dockerfile                  # Production container definition
│   ├── manage.py                   # Django CLI management script
│   └── requirements.txt            # Python dependencies
├── docs/                           # Architectural specs, database schema, guides
│   ├── architecture.md
│   ├── database-design.md
│   ├── deployment-guide.md
│   └── rag-pipeline.md
├── frontend/                       # React 19 + Vite frontend
│   ├── public/                     # Static icons and assets
│   ├── src/
│   │   ├── components/             # Reusable UI components (Modals, Nav, Cards)
│   │   ├── context/                # AuthContext, ThemeContext
│   │   ├── pages/                  # Student & Admin route views
│   │   ├── services/               # Axios API client services (auth, chat, docs, folders)
│   │   ├── styles/                 # Glassmorphic CSS and Tailwind styles
│   │   ├── App.jsx                 # Routing and application entry point
│   │   └── main.jsx                # DOM mounting
│   ├── Dockerfile                  # Production Nginx container definition
│   ├── nginx.conf                  # Nginx reverse proxy configuration
│   ├── package.json                # Frontend package dependencies
│   └── vite.config.js              # Vite bundler configuration
├── docker-compose.yml              # Multi-container orchestration (DB, API, Web)
├── render.yaml                     # Render deployment blueprint (Cloudflare R2 storage)
├── render.disk.yaml                # Render deployment blueprint (Persistent disk)
├── .env.example                    # Safe environment template (no secrets)
└── .gitignore                      # Security-first exclusions
```

---

## 7. Local Development Setup

### Prerequisites
- Python 3.12+
- Node.js 20+ & npm
- PostgreSQL 16 with pgvector (Optional — automatically falls back to local SQLite)

### Backend Setup

1. **Navigate to the backend directory and activate your virtual environment:**
   ```powershell
   # Windows
   cd backend
   ..\venv\Scripts\activate

   # Linux / macOS
   cd backend
   source ../venv/bin/activate
   ```

2. **Install Python dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables:**
   Copy the example environment template to `.env` in the project root:
   ```bash
   cp ../.env.example ../.env
   ```
   *Edit `.env` to provide your `GEMINI_API_KEY`.*

4. **Apply database migrations:**
   ```bash
   python manage.py migrate
   ```

5. **(Optional) Seed Demonstration Data:**
   ```bash
   python manage.py seed_demo_data
   ```

6. **Start the development server:**
   ```bash
   python manage.py runserver 127.0.0.1:8000
   ```

### Frontend Setup

1. **Navigate to the frontend directory:**
   ```bash
   cd frontend
   ```

2. **Install dependencies:**
   ```bash
   npm install
   ```

3. **Configure Frontend Environment:**
   ```bash
   cp .env.example .env
   ```

4. **Start the Vite development server:**
   ```bash
   npm run dev
   ```

5. Access the application in your browser at `http://127.0.0.1:5173`.

---

## 8. Docker Deployment

To run the complete stack (PostgreSQL with pgvector, Django REST API, and React frontend with Nginx) in Docker:

```bash
# 1. Copy environment template
cp .env.example .env

# 2. Build and launch services
docker compose up -d --build
```

- **Frontend Client:** `http://localhost:80` (or `http://localhost:3000`)
- **Backend API:** `http://localhost:8000/api/v1/`
- **Swagger Documentation:** `http://localhost:8000/api/docs/swagger/`

---

## 9. API Endpoints Overview

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/v1/auth/register/` | Register new student account and send registration OTP |
| `POST` | `/api/v1/auth/verify-email/` | Verify registration OTP and activate account |
| `POST` | `/api/v1/auth/resend-otp/` | Resend registration OTP (60s cooldown) |
| `POST` | `/api/v1/auth/login/` | Authenticate and obtain JWT access/refresh tokens (triggers Admin MFA for `admin`) |
| `POST` | `/api/v1/auth/forgot-password/` | Anti-enumeration password reset OTP request |
| `POST` | `/api/v1/auth/reset-password/verify-otp/` | Verify password reset OTP and issue single-use `PasswordResetToken` |
| `POST` | `/api/v1/auth/reset-password/resend-otp/` | Resend password reset OTP with symmetric cooldown/hourly limits |
| `POST` | `/api/v1/auth/reset-password/` | Atomically consume reset token, update password, revoke all sessions/JWTs |
| `POST` | `/api/v1/auth/refresh/` | Refresh JWT access token |
| `GET` | `/api/v1/auth/me/` | Retrieve authenticated user profile |
| `POST` | `/api/v1/chat/ask/` | Submit question with folder/file scope; returns grounded answer & citations |
| `GET` | `/api/v1/chat/conversations/` | List student chat sessions |
| `GET` | `/api/v1/chat/conversations/{id}/` | Get full message history and citations |
| `POST` | `/api/v1/chat/messages/{id}/simplify/` | Restyle answer (Simple, Step-by-Step, Bullets) |
| `GET` | `/api/v1/documents/` | List uploaded documents with folder metadata |
| `POST` | `/api/v1/documents/upload/` | Upload document and trigger ingestion pipeline |
| `GET` | `/api/v1/documents/folders/` | List and create document management folders |
| `POST` | `/api/v1/documents/{id}/reprocess/` | Re-extract text, re-chunk, and re-embed document |
| `GET` | `/api/v1/admin/analytics/overview/` | Administrative dashboard metrics and KPIs |
| `GET` | `/api/v1/admin/analytics/knowledge-gaps/`| Unanswered query gap monitor |
| `GET` | `/api/v1/admin/audit-logs/` | Security and operational audit trail |

Interactive OpenAPI documentation is available at `/api/docs/swagger/` and `/api/docs/redoc/`.

---

## 10. Automated Testing

### Running the Test Suite
```bash
cd backend

# 1. Run all backend regression & security suites (SQLite isolated)
cd backend && DATABASE_URL="" ../.venv/bin/python manage.py test tests --verbosity=1

# 2. Run Password Reset security & concurrency suite
cd backend && DATABASE_URL="" ../.venv/bin/python manage.py test tests.test_forgot_password

# 3. Run Frontend lint, password validation / SSR suite & production build
cd frontend && npm run lint && node --test tests/forgotPassword.test.mjs && npm run build

# 4. Run Testmail live network tests (requires TESTMAIL_API_KEY and RUN_TESTMAIL_INTEGRATION=1)
RUN_TESTMAIL_INTEGRATION=1 python manage.py test tests.test_email_integration.TestmailLiveApiTests
```

---

## 11. Security Considerations

- **No Secrets in Source:** All sensitive tokens, API keys, database credentials, and signing secrets are strictly loaded through environment variables.
- **Strict Git Exclusions:** `.env`, `.env.*`, user uploads (`backend/media/`), local databases (`db.sqlite3`), vector caches, and virtual environments are explicitly excluded via `.gitignore`.
- **Stateless JWT Tokens:** Authentication utilizes short-lived JWT access tokens (default 60 mins) and refresh tokens with strict signature validation.
- **Role-Based Access Control (RBAC):** Admin endpoints (`/api/v1/admin/*`, document uploads, folder creation) require admin permissions; student access is strictly scoped.
- **Document Isolation & Privacy:** Chat transcripts, saved answers, and user profiles are isolated per user.
- **Sanitized Embeddings & Logging:** Sensitive credentials and keys are masked in application logs and test fixtures.

### Forgot Password & Email OTP Password Reset Architecture

- **Frontend Flow (`/forgot-password`)**: Linked from `/login` via **Forgot Password?**, implemented in [ForgotPasswordPage.jsx](frontend/src/pages/auth/ForgotPasswordPage.jsx) across 4 steps (Email Entry → 6-Digit OTP Verification with auto-focus, keyboard arrows/Backspace, clipboard paste, expiry & resend countdowns → New Password & Confirm with show/hide toggles, strength meter, Django-aligned checklist & mismatch feedback → Confirmation with Return to Sign In and zero auto-login). Secrets (`otp`, `reset_token`, passwords) stay strictly in React memory (`useState`) and never touch `localStorage`, `sessionStorage`, or URL parameters.
- **Database Schema (`accounts/0005_password_reset_token`)**: Reuses `EmailVerificationChallenge` (`purpose='password_reset'`) and introduces `PasswordResetToken` storing only a keyed HMAC-SHA256 digest bound to `(token_id, user_id, challenge_id)`, 10-minute expiry (`PASSWORD_RESET_TOKEN_EXPIRY_SECONDS=600`), and `consumed_at` for single-use atomic enforcement.
- **OTP & Reset Token Lifecycle**:
  1. `POST /api/v1/auth/forgot-password/`: Generates a CSPRNG 6-digit OTP (`secrets.randbelow`), stores keyed HMAC-SHA256 digest, invalidates prior unconsumed `password_reset` challenges, carries forward failed attempts inside the 30-minute lockout window, dispatches via Resend (`mail.morpheus.weareeb.tech`), and returns an identical `200 OK` generic message for registered, unregistered, inactive, unverified, and privileged accounts.
  2. `POST /api/v1/auth/reset-password/resend-otp/`: Enforces symmetric 60-second cooldown and 5-per-hour rolling limits across registered and unregistered emails via HMAC-keyed cache/emergency state.
  3. `POST /api/v1/auth/reset-password/verify-otp/`: Uses row-level `select_for_update()` locking and `hmac.compare_digest` to verify purpose-isolated `password_reset` OTPs (5-attempt lockout, 10 cumulative max attempts), consumes the OTP, and issues a short-lived single-use `reset_token` without setting JWT cookies.
  4. `POST /api/v1/auth/reset-password/`: Atomically consumes `PasswordResetToken`, enforces Django `AUTH_PASSWORD_VALIDATORS`, updates password hash + `last_password_change_at`, increments `User.token_version` and revokes all active `AuthSession` records (`revoked_reason='password_reset'`), invalidates all prior access/refresh tokens, clears cookies, records redacted `AuditLog` events, and emails a password-change confirmation without exposing secrets.
- **Administrator & Account Protection**: Inactive (`is_active=False`) and unverified (`is_email_verified=False`) accounts cannot reset passwords or alter verification/active flags. Canonical `admin` self-service email reset is blocked silently (preserving host-level `morpheus-manage recover_admin_access` and dual-factor login MFA isolation).
- **Email Configuration**: Uses `RESEND_API_KEY` (`EMAIL_PROVIDER=resend`) and `DEFAULT_FROM_EMAIL` (`Morpheus <noreply@mail.morpheus.weareeb.tech>`) configured outside Git in `/etc/morpheus/application.env`.

---

## 12. Production AWS EC2 & Neon Operations

Morpheus is deployed in production at **https://morpheus.weareeb.tech** (`ap-southeast-1`, `t3.small`, Ubuntu 24.04 LTS, `13.215.85.186`):
- **Nginx (`nginx.service`)**: Serves the compiled React/Vite SPA (`/opt/morpheus/current/frontend/dist`), enforces HTTP → HTTPS `301` redirect with Let's Encrypt TLS, blocks direct `/media/` access, and proxies `/api/` and `/static/` to Gunicorn (`127.0.0.1:8000`).
- **Application Server (`morpheus.service`)**: 1 Gunicorn sync worker running `wsgi_ec2:application` under `settings_ec2`, warming `sentence-transformers/all-MiniLM-L6-v2` offline from `/var/lib/morpheus/models` (`HF_HOME=/var/lib/morpheus/models`, `HF_HUB_OFFLINE=1`).
- **Database & Storage**: Neon PostgreSQL 18.7 (`pgvector 0.8.7`, pooled `DATABASE_URL` with `sslmode=verify-full` & `channel_binding=require`) and persistent encrypted EBS storage at `/var/lib/morpheus/media`.
- **Transactional Email**: Resend HTTPS API using verified sending domain `mail.morpheus.weareeb.tech`.

### Updating Morpheus After Local Code Changes

Use the reusable deployment script [deploy/aws/deploy.sh](deploy/aws/deploy.sh) (which orchestrates `stage-release.sh`, `stage-on-host.sh`, and `activate-release.sh` on EC2):

```bash
# 1. Validate local checkout, SSH access, EC2 state, and candidate build without restarting live service
./deploy/aws/deploy.sh --dry-run

# 2. Deploy code changes (builds frontend, stages release, verifies zero pending migrations, activates atomically, verifies HTTPS)
./deploy/aws/deploy.sh

# 3. If new Django migrations were added, review migrate --plan during dry-run, back up Neon first, then deploy with:
./deploy/aws/deploy.sh --migrate

# 4. Check current active release, staged releases, systemd status, and HTTPS health
./deploy/aws/deploy.sh --status

# 5. Roll back immediately to the previous staged release (or specify a 40-char revision hash)
./deploy/aws/deploy.sh --rollback
```

### Backups & Disaster Recovery (Neon PostgreSQL + Media)

**1. Neon PostgreSQL Backups & Point-in-Time Recovery:**
```bash
# Create an instant Neon snapshot or branch before risky migrations (from project root)
neon branches create --name pre-upgrade-$(date +%Y%m%d) --parent production

# Logical PostgreSQL backup using DATABASE_URL_UNPOOLED (store outside Git, chmod 600)
pg_dump -Fc --no-owner --no-acl -d "$DATABASE_URL_UNPOOLED" -f morpheus_neon_$(date +%Y%m%d_%H%M%S).dump

# Restore into a target Neon branch / database
pg_restore --clean --if-exists --no-owner --no-acl -d "$TARGET_DATABASE_URL_UNPOOLED" morpheus_neon_YYYYMMDD_HHMMSS.dump
```

**2. Uploaded Document Storage (`/var/lib/morpheus/media` on EC2):**
```bash
# Back up EC2 uploaded documents locally over SSM (preserving directory structure)
ssh morpheus-ssm "sudo tar -C /var/lib/morpheus/media -czf - ." > morpheus-media-$(date +%Y%m%d).tar.gz
chmod 600 morpheus-media-*.tar.gz

# Restore uploaded documents onto EC2 over SSM
ssh morpheus-ssm "sudo tar -xzf - -C /var/lib/morpheus/media && sudo chown -R morpheus:morpheus /var/lib/morpheus/media" < morpheus-media-YYYYMMDD.tar.gz
```

### Server Administration, Logs, SSL & Troubleshooting

- **Django Management Commands (`morpheus-manage`)**: Always use the production wrapper `/usr/local/sbin/morpheus-manage` on EC2 so `settings_ec2`, `/etc/morpheus/runtime.env`, `HF_HOME`, `HF_HUB_OFFLINE=1`, and `MEDIA_ROOT` are inherited automatically (works over SSM via `ssh -t morpheus-ssm` or direct SSH):
  ```bash
  ssh -t morpheus-ssm "sudo morpheus-manage changepassword admin"
  ssh morpheus-ssm "sudo morpheus-manage check"
  ssh morpheus-ssm "sudo morpheus-manage migrate --check"
  ```
- **Service Restart & Status**:
  ```bash
  sudo systemctl status morpheus nginx certbot.timer
  sudo systemctl restart morpheus
  ```
- **Logs**:
  ```bash
  sudo journalctl --namespace=morpheus -u morpheus -n 100 --no-pager
  sudo journalctl --namespace=morpheus -u morpheus -f
  sudo tail -n 100 /var/log/nginx/error.log
  ```
- **SSL Certificate Renewal**:
  ```bash
  sudo certbot certificates
  sudo certbot renew --cert-name morpheus.weareeb.tech --dry-run --no-random-sleep-on-renew
  ```
- **Common Troubleshooting**:
  - *Dynamic IP / SSH connection*: Public inbound TCP port `22` is closed on `sg-01fc3110c590a5bad` (only HTTP `80` and HTTPS `443` remain open publicly), while internal `ssh.service` stays active on EC2 for AWS SSM tunneling. Use `ssh morpheus-ssm` or `aws ssm start-session --target i-03790b9801357020b --region ap-southeast-1` (`morpheus-prod-ec2-ssm-role` / `morpheus-prod-ec2-ssm-profile` on EC2; IAM user `morpheus-deploy` with `MorpheusWorkstationSSMPolicy` and temporary `aws login --remote --region ap-southeast-1` credentials locally). `deploy.sh` and `stage-release.sh` automatically prefer SSM (`MORPHEUS_TRANSPORT=auto`) when the instance is `Online`.
  - *Node.js version for frontend builds*: `stage-release.sh` checks `node -v` inside its build subshell and automatically prepends a compatible Node.js (`>=20.19.0` or `>=22.0.0`, e.g., `~/.nvm/versions/node/v20.20.2/bin`) if an older binary appears earlier in `PATH`, without changing global `~/.local/bin/node` or other projects.
  - *`PermissionError` on HuggingFace/SentenceTransformer*: Do not invoke `manage.py` directly from `/home/ubuntu` without `runtime.env`; use `sudo morpheus-manage <command>`.
  - *Neon `pg_stat_ssl` & `pgvector` compatibility*: Neon terminates client TLS at its cloud proxy (`pgconn.ssl_in_use=True` with `sslmode=verify-full` and `channel_binding=require`), while `pg_stat_ssl` inside the compute pod reports `False`. Migration `0004_pgvector_embedding` handles `CREATE EXTENSION IF NOT EXISTS vector;` and `vector(384)` conversion on PostgreSQL while remaining a no-op on SQLite.
