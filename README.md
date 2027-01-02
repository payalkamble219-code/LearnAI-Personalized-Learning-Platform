# 🎓 LearnAI - AI-Powered Personalized Learning Platform

[![Streamlit](https://img.shields.io/badge/Streamlit-1.61.1-FF4B4B.svg)](https://streamlit.io/)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB.svg)](https://python.org)
[![SQLite](https://img.shields.io/badge/Database-SQLite_WAL-003B57.svg)](https://sqlite.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)]()

LearnAI is an adaptive, state-of-the-art educational platform designed to tailor curriculum paths, provide continuous AI tutoring, diagnose technical weak areas, and gamify the student learning experience in Artificial Intelligence, Machine Learning, and Data Science.

## Public application

The public Streamlit URL is not available until a hosting deployment is created
and verified. Do not substitute a local or disposable database URL as the
production application URL.

---

## 🌟 Key Features

### 1. 🎯 Adaptive Curriculum & Interactive Sandbox
- **6 Learning Tracks with 30 seeded lessons**:
  - *Foundations of Python for AI* (5 lessons, environments, data structures, NumPy, Pandas, OOP)
  - *Machine Learning Algorithms & Optimization* (5 lessons, optimization, supervised learning, trees, PCA, evaluation)
  - *Deep Learning & Neural Network Architectures* (5 lessons, tensors, backpropagation, CNNs, transformers, regularization)
  - *Generative AI & Large Language Models* (5 lessons, prompt engineering, embeddings, RAG, fine-tuning, agents)
  - *Computer Vision & Deep Visual Recognition* (5 lessons, image representations, CNNs, detection, segmentation, diffusion)
  - *Production MLOps & Model Deployment* (5 lessons, FastAPI, Docker, MLflow, ONNX, drift monitoring)
- **Code Playground**: Students can edit and run Python examples in lesson expanders. Execution runs in an isolated subprocess with static AST screening, an audit-hook sandbox (file/network/subprocess/ctypes access blocked), environment scrubbing, and a 10-second timeout. See "Code Execution Security" below for residual limitations.
- **Lesson Study Notes & Videos**: Every seeded lesson includes topic-specific study notes, learning objectives, and a YouTube video link. Verified videos are embedded; lessons without a verifiable direct video use a focused YouTube search link.
- **Granular Progress Tracking**: Modules can be marked as complete, instantly calculating percentage completion and awarding XP points.

### 2. 🤖 24/7 Adaptive AI Tutor
- Multi-mode explanations: *Practical Code & Implementation*, *Intuitive & Conceptual*, or *Mathematical & Rigorous*.
- Pre-configured prompt chips for common AI questions (Self-Attention, Gradient Descent, NumPy, Overfitting).
- Formats answers with LaTeX mathematical equations, analogies, and copyable syntax-highlighted code.
- **Persistent Chat History**: All conversations are stored in SQLite (`chat_history`) per student.

### 3. 🧠 Smart Diagnostic Quizzes
- Four difficulty levels across Python, Machine Learning, Deep Learning, and Generative AI; each track/level has ten multiple-choice questions.
- Progress is isolated per student and track; a score of at least 9/10 unlocks the next level, and the same level remains available for practice.
- Real-time scoring, XP/streak rewards, saved level-aware history, explanations, and track-specific Expert Mastery.
- **Automated Diagnostic Engine**: Pinpoints weak areas and auto-generates high/medium priority study recommendations.
- **Parent Quiz Updates**: Sends the linked parent's registered email a quiz name, score, and brief progress message after a new quiz submission when SMTP is configured.
- **Parent Lesson Updates**: Sends the linked parent's registered email the lesson title, course progress, and completion time after a newly saved lesson completion when SMTP is configured.

### 4. 📈 Interactive Analytics & Progress
- High-contrast Plotly bar charts tracking track completion percentages across enrolled courses.
- Longitudinal assessment score trends over time.
- Actionable AI curriculum intervention feed with direct links to review materials.

### 5. 🔐 Enterprise Authentication & Account Management
- Secure authentication using PBKDF2-SHA256 password hashing (600k iterations, per-user salt) with transparent upgrade of legacy SHA-256/plaintext hashes on successful login.
- Email verification with 6-digit OTP dispatch (featuring graceful offline/demo fallback mode).
- **Forgot Password Workflow**: Reset passwords securely using email verification codes.
- **Password Updates**: Students can change their security password directly in settings.
- **Official Transcript Export**: 1-click download of a verified text transcript (.txt) detailing enrollment stats, quiz scores, and streak data.

---

## 🛠️ Architecture & Project Structure

```
AI_Personalized_Learning_Platform/
├── app.py                     # Streamlit navigation router & DB table initialization
├── learning_platform.db       # Local SQLite database (WAL mode enabled; gitignored)
├── requirements.txt           # Python dependencies
├── README.md                  # Comprehensive system documentation
├── database/
│   ├── data.py                # Schema migrations, course and lesson-resource seeding, auth, progress tracking
│   └── lesson_content.py      # Central lesson objectives, study notes, and verified video metadata
├── utils/
│   ├── email_otp.py           # OTP and quiz-progress SMTP email helpers
│   ├── ui_theme.py            # High-end light design system & Google Fonts
│   └── __init__.py
├── views/
│   ├── home.py                # Platform landing page & features showcase
│   ├── login.py               # Student sign-in & password reset workflow
│   ├── register.py            # Multi-step student registration with OTP verification
│   ├── otp_verification.py    # Legacy entry point; redirects to registration OTP step
│   ├── dashboard.py           # Student workspace, stats, active tracks & AI insights
│   ├── courses.py             # Course catalog & interactive lesson content
│   ├── ai_tutor.py            # Conversational AI assistant with persistent history
│   ├── assessments.py         # Automated quizzes & weak-area diagnostics
│   ├── analytics.py           # Plotly analytics & targeted intervention feed
│   ├── assignments_gamification.py  # Student assignment list, submissions & XP
│   ├── teacher_portal.py      # Teacher courses, topics, quizzes & assignments
│   ├── parent_portal.py       # Guardian progress view & notifications
│   ├── admin_portal.py        # Administrator management console
│   └── profile.py             # Profile settings, badges, transcript download & sign out
└── legacy_pages/              # Archived legacy files
```

Lesson objectives, notes, and YouTube metadata are centrally maintained in `database/lesson_content.py` and upserted into the `lesson_resources` table in the existing SQLite database, linked to each course and module. This project currently uses SQLite (`learning_platform.db`) rather than MySQL. The database currently seeds six courses and five modules per course; lesson resources are linked to each course and module rather than relying on database row IDs.

Guardian registration must be authorized from the signed-in student's session. Student credentials alone do not authenticate a guardian. Quiz and lesson notifications are sent only to guardian email addresses linked to that student; email delivery failures do not undo saved learning progress.

The Gemini client validates response structure, handles empty output, retries supported fallback models after quota/network failures, and logs only status categories and exception types rather than API keys or provider error bodies. Configure `LEARNAI_GEMINI_API_KEY` through local `.env` or Streamlit secrets, never source code.

The existing SQLite data layer includes additive migrations for the academic programs MCA, MBA, BCA, BBA, BCom, BA, and BSc (not MCom), learner profiles, teacher program permissions, teacher-owned courses, chapters, topics, learning resources, topic quizzes/attempts, topic progress, publication state, and topic-specific assignments. Academic session and semester are separate values. Existing students without a profile remain unassigned; legacy courses remain published and retain their existing module/resource flow. New teacher courses start as drafts, and AI-generated content is never published automatically.

Teacher course and student-data operations are scoped to the signed-in teacher, their academic-program permissions, and any course-specific grants made by the administrator. The separate Admin Portal uses one operator-configured email and a PBKDF2-SHA256 password hash; there is no public Admin registration and no admin account is inserted into the student or teacher tables. Administrators can manage course chapters, topics, topic resources, and quizzes, review assignment submissions and issued certificates, and update legacy lesson resources. Chapters and topics are archived rather than deleted; quiz questions cannot be replaced after student attempts exist. Unused courses are the only ones that can be permanently deleted. Course access grants use a separate additive `teacher_course_permissions` table and do not automatically assign legacy courses to teachers.

---

## 🚀 Getting Started

### 1. Prerequisites
- Python 3.10+ (Python 3.11 recommended)

### 2. Installation
Create and activate a virtual environment, then install dependencies:
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Configuration
Copy the example environment file and fill in only the values you need:
```bash
cp .env.example .env
```
- `LEARNAI_GEMINI_API_KEY` — required for AI features (exam generation, tutor, remedial content). Without it those features fall back or report unavailable.
- `SMTP_EMAIL` / `SMTP_APP_PASSWORD` — optional; email notifications are queued and skipped when unset.
- `LEARNAI_DB_PATH` — optional absolute path to the SQLite file (default: `learning_platform.db` in the project root).
- `LEARNAI_ADMIN_EMAIL` / `LEARNAI_ADMIN_PASSWORD_HASH`, `LEARNAI_DEMO_*` — optional account bootstrap (see below).

**Never commit `.env` or any file containing real keys/passwords.**

### 4. Running the Platform
Start the Streamlit application:
```bash
python -m streamlit run app.py
```
Open your browser at: `http://localhost:8501`

By default, the project uses `learning_platform.db` in the project root. For isolated tests or a deployment-specific path, set `LEARNAI_DB_PATH` to an absolute path before starting Streamlit. The application initializes its schema and may run additive migrations and seed routines on startup. Back up the database, test changes on a separate copy, and obtain approval before a first startup against any existing production database. Do not put database files containing user data in a public Git repository.

> **Fresh database note:** a brand-new clone starts with an **empty** SQLite database — the schema is created automatically, but there are **no courses, chapters, topics, quizzes, exam papers, or student accounts** until they are created through the Admin/Teacher portals or imported. All learning content in this project lives inside the (git-ignored) database file, not in the repository.

**Streamlit Community Cloud data limitation:** its local filesystem is not a durable database volume. A SQLite file written in the app directory may be lost or reset on rebuild/restart, and multiple replicas do not share it. The app can be smoke-tested there, but do not use Community Cloud as the production host for this live SQLite dataset unless you have an independently approved, persistent SQLite volume and verified backup/restore process. This project has not been deployed.

### 5. Demo Accounts
The Student, Parent, and Teacher demo login buttons remain available. To enable them, configure the corresponding `LEARNAI_DEMO_*_EMAIL` and `LEARNAI_DEMO_*_PASSWORD` settings in your environment or Streamlit secrets. When configured, LearnAI creates the demo student and linked parent/teacher accounts in the local database. Never use a personal account as a demo account.

### Code Execution Security
Student Python code runs via `utils/code_runner.py` in a child interpreter (`python -I`, scrubbed environment, temporary working directory, 10-second timeout). Before execution, the source is screened by AST for banned imports/attributes (e.g. `os`, `sys`, `subprocess`, `socket`, `ctypes`, `importlib`, `pathlib`, `builtins`), and at runtime an audit hook denies `open`, `os.*`, `subprocess`, `sys.*`, `socket`, `ctypes`, `importlib` and related calls. On Linux, RLIMIT_CPU/AS/FSIZE/NPROC limits are applied when available. This is defense-in-depth, **not** a hardened security boundary: determined code may still find interpreter-level escapes. Do not run untrusted code on a shared/production host without an additional OS-level sandbox (container, seccomp, or separate runner service).

The playground prefers a project-local `.venv` interpreter for local Windows
development. On hosted POSIX environments it uses the host runtime
`sys.executable` as a child interpreter, with a scrubbed environment and
temporary working directory. The child process is prohibited from reading
outside its sandbox or the project/application root.

---

## ⚙️ Environment Variables and Streamlit Secrets

Copy `.env.example` to `.env` for local development and set the needed values there (or supply the same top-level names in `.streamlit/secrets.toml` for Streamlit deployment). Do not commit either secrets file.

For Streamlit Community Cloud, add secrets in **App settings → Secrets** using TOML syntax, for example:

```toml
LEARNAI_ADMIN_EMAIL = "admin@example.com"
LEARNAI_ADMIN_PASSWORD_HASH = "<PBKDF2 hash generated locally>"
LEARNAI_GEMINI_API_KEY = "<Gemini API key>"
LEARNAI_DB_BACKEND = "postgres"
DATABASE_URL = "postgresql://..."
LEARNAI_SESSION_SECRET = "<at-least-32-random-characters>"
LEARNAI_PG_POOL_MIN = "1"
LEARNAI_PG_POOL_MAX = "5"
LEARNAI_PG_CONNECT_TIMEOUT = "10"
SMTP_EMAIL = "<sender address>"
SMTP_APP_PASSWORD = "<mail provider app password>"
```

Only configure mail secrets if guardian and account-verification emails are intended to be delivered. Do not put private values in README, source code, issue reports, or Git history.

The optional `LEARNAI_DB_PATH` setting selects the SQLite path. On a local Windows machine, set it for one PowerShell session like this:

```powershell
$env:LEARNAI_DB_PATH = (Join-Path $PWD "learning_platform.db")
python -m streamlit run app.py
```

Configure the single administrator account using `LEARNAI_ADMIN_EMAIL` and `LEARNAI_ADMIN_PASSWORD_HASH`. Generate the password hash interactively from the project root (the password itself is not printed):
```bash
python -c "import getpass; from database.data import hash_admin_password; print(hash_admin_password(getpass.getpass('Admin password: ')))"
```
Store the returned hash and the administrator email in environment variables or Streamlit secrets. Do not put an unhashed admin password in source code or commit `.env`/`secrets.toml`. Admin sessions expire after 8 hours, with a 30-minute inactivity timeout.

To configure Gemini and SMTP email delivery, set:
```bash
LEARNAI_GEMINI_API_KEY=
SMTP_EMAIL=
SMTP_APP_PASSWORD=
```

## PostgreSQL test configuration

PostgreSQL integration tests require an explicitly configured disposable test
database. They do not accept `DATABASE_URL` for live prototype tests, and URLs
whose database name is `neondb`, `production`, `prod`, or `learnai_prod` are
refused by the test safety guard.

Set one or both of the dedicated test variables only for a throwaway database:

```bash
LEARNAI_PG_TEST_URL=postgresql://user:password@host/disposable_database
LEARNAI_TEST_DATABASE_URL=postgresql://user:password@host/disposable_database
```

Do not use the live application database or a production Neon database for
tests. Keep credentials in environment variables or Streamlit secrets, never
in source code.

### Disposable Neon branch setup

Create a separate Neon branch and a database whose name is clearly non-production,
for example `learnai_test` or `learnai_p3_test`. Supply only that branch URL:

```bash
set LEARNAI_PG_TEST_URL=postgresql://USER:PASSWORD@HOST/learnai_test
set LEARNAI_DB_BACKEND=postgres
python scripts/verify_pg_schema.py
python -m unittest tests.test_pg_backend tests.test_pg_integration tests.test_pg_workflows tests.test_maintenance_pg
```

Apply the checked-in DDL to the disposable branch before running integration
tests. Do not apply `pg_schema.sql` to `neondb`, `production`, `prod`, or
`learnai_prod`. The migration script refuses these names in disposable mode:

```bash
set MIGRATION_TARGET_URL=postgresql://USER:PASSWORD@HOST/learnai_test
python scripts/migrate_sqlite_to_pg.py --verify --target-dsn "%MIGRATION_TARGET_URL%" --require-disposable
python scripts/migrate_sqlite_to_pg.py --execute --target-dsn "%MIGRATION_TARGET_URL%" --require-disposable
```

Email verification continues to work in local/demo mode without SMTP settings; the generated verification code is shown in the app.

---

## 📄 License
MIT License • Created for the LearnAI Platform © 2026.

## 🌐 Live Demo

[🚀 Open LearnAI – Live Application](https://learnai-payal.streamlit.app/)

LearnAI is accessible on desktop, laptop, tablet and mobile devices.

**Features:**
- AI Personalized Learning
- Interactive Courses and Quizzes
- Remedial Learning
- AI Tutor Assistant
- Student Progress Analytics
