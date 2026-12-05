# Deployment and Operations Guide

This guide covers deploying the G38 AI College Assistant using Docker Compose or native local execution.

---

## 1. Quick Start with Docker Compose

The simplest way to run G38 in production or development is via Docker Compose:

```bash
# 1. Clone repository & configure environment
cp .env.example .env

# Edit .env and insert your GEMINI_API_KEY
# GEMINI_API_KEY=your_gemini_api_key_here

# 2. Build and launch all 3 services
docker compose up -d --build
```

### Services Launched:
1. **`db`** (`pgvector/pgvector:pg16`): PostgreSQL 16 on port 5432 with pgvector enabled.
2. **`backend`** (Django 6 + Gunicorn): Runs migrations, seeds demo documents, and listens on port 8000.
3. **`frontend`** (Nginx + React 19): Serves client UI on port 80 (or 3000) and reverse-proxies API calls.

---

## 2. Native Local Development Setup

If running without Docker:

### Prerequisites:
- Python 3.12+
- Node.js 20+ & npm

### Backend Setup:
```bash
# 1. Create and activate virtual environment
python -m venv venv
# On Windows:
.\venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

# 2. Install dependencies
pip install -r backend/requirements.txt

# 3. Run database migrations
cd backend
python manage.py migrate

# 4. Provision the canonical administrator interactively
python manage.py ensure_canonical_admin --set-password

# 5. (Development only, DEBUG=True) Optionally seed sample synthetic documents
python manage.py seed_demo_data --allow-dev-seed

# 6. Start the backend development server
python manage.py runserver 127.0.0.1:8000
```

### Frontend Setup:
```bash
cd frontend
npm install
npm run dev
```

Visit `http://localhost:5173` in your browser.

---

## 3. Authentication & Administrative Access

- **Canonical Administrator (`admin`):** Provisioned via `python manage.py ensure_canonical_admin --set-password` (interactive hidden entry). Every administrator login enforces a fresh 6-digit email OTP verification challenge at `/admin-mfa`.
- **Standard Student Accounts:** Created through public registration (`/register` + email OTP verification at `/verify-email`) with `role='student'`. Development-only seeding (`seed_demo_data --allow-dev-seed`) is strictly disabled in production (`DEBUG=False`).
