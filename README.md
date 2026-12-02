# Intelligent Driver Monitoring and Fleet Safety Management System

A full-stack, multi-tenant **Driver Monitoring and Fleet Safety Management System (DMS)** combining on-device computer vision, deep learning drowsiness prediction, phone distraction detection, facial biometric authentication, Arduino MQ-3 alcohol interlock hardware integration, and a React fleet operations portal.

> **Privacy Notice:** Driver facial embeddings (`face_embedding`) are biometric data stored in `data/drivers.db` (or PostgreSQL in production). Keep database files and `.env` secrets out of version control and protect them according to applicable privacy regulations.

---

## Key Features

### 1. Driver Biometric Authentication & Cab Portal
- **Multi-Frame Facial Registration** — Captures 5–15 frames via webcam or browser (`POST /auth/register`), extracts 512-dimensional **InsightFace (ArcFace / `buffalo_l`)** embeddings, averages them for pose robustness, and checks for duplicate facial biometrics or license numbers within the fleet tenant.
- **Real-Time Driver Authentication** — Matches live camera frames against enrolled fleet drivers (`POST /auth/authenticate`) using configurable cosine similarity (`RECOGNITION_THRESHOLD = 0.50`) and temporal confirmation, returning the driver's assigned vehicle and a cryptographic `session_token`.
- **Dedicated Driver Cab Portal** — Isolated driver-facing UI (`/driver`, `/driver/register`, `/driver/auth`, `/driver/monitoring`) independent of the Owner Portal sidebar.
- **CLI Utilities** — Standalone OpenCV terminal tools (`scripts/register_driver.py`, `scripts/authenticate_driver.py`) for local registration and verification.

### 2. Real-Time Multi-Modal Drowsiness Detection (`WS /ws/monitor/{session_id}`)
Processes live camera frames at up to **15 FPS** (`DMS_MONITORING_FPS`) through an integrated computer-vision and deep-learning pipeline (`app/api/monitoring_ws.py`):
- **Facial Mesh Tracking** — 478-point **MediaPipe `FaceLandmarker`** extraction (`app/drowsiness/face_mesh.py`).
- **Ocular & Oral Geometry** — Frame-by-frame **EAR** (Eye Aspect Ratio), **MAR** (Mouth Aspect Ratio), blink rate, and rolling 60-second **PERCLOS** (`app/drowsiness/ear_mar.py`, `app/drowsiness/perclos.py`).
- **3D Head Pose & Iris Gaze** — OpenCV `solvePnP` pitch/yaw/roll estimation (`app/drowsiness/head_pose.py`) and normalized vertical/horizontal iris gaze tracking (`app/distraction/gaze.py`).
- **Time-Based Sustained Event Detectors** — Duration-gated detection for **microsleeps** (`>= 1.5s`), **yawns** (`>= 1.5s`), and downward **head nods** (`>= 1.0s`, pitch `< -15°`) (`app/drowsiness/event_detectors.py`).
- **Eye Sleepiness CNN (ONNX)** — Real-time 32×32 left/right eye crop classification via `models/eye_cnn/eye_sleepiness.onnx` running on **ONNX Runtime** (`training/eye_cnn/`).
- **Predictive FatigueLSTM Fusion Engine** — Temporal sequence model (`models/fatigue_lstm_weights.pt`, PyTorch) aggregating 5-second feature windows across 24 timesteps to output current **KSS (Karolinska Sleepiness Scale, 1–9)** and future critical risk probability (`p_critical_soon`), with automatic rule-based KSS fallback (`app/drowsiness/fusion_engine.py`).
- **Infrared / Night Support & Debug Overlays** — Optional IR grayscale/CLAHE adaptation and live landmark + eye-crop debug telemetry.

### 3. In-Cabin Phone Distraction Detection
- **SSDLite320-MobileNetV3 Object Detection** — Pretrained COCO detector (`app/distraction/phone_detector.py`) identifying `cell phone` (COCO label 77) and cabin objects at configurable frame intervals with CLAHE preprocessing for low-light/IR feeds.
- **Posture & Gaze-Confirmed Logic** — `PhoneDistractionDetector` (`app/distraction/distraction_detector.py`) confirms visual distraction only when the trip is active, eyes are open (separating distraction from drowsiness), a phone is detected, and downward head pitch/iris gaze persists past `DISTRACTION_MIN_DURATION_SECONDS` (`2.0s` default) with grace-period and cooldown guards.
- **Audio & Evidence Response** — Triggers non-blocking audio warnings (`app/distraction/audio.py`) and generates distraction evidence screenshots.

### 4. 3-Tier Alert Escalation & Composite Evidence Capture
- **Escalation Tiers** (`app/drowsiness/alert_manager.py`):
  - **Level 1 — Nudge:** Early PERCLOS elevation, mild closure (`1.5–1.8s`), or sustained yawning.
  - **Level 2 — Warning:** Moderate fatigue (KSS `6–7`), sustained head nod, frequent yawning, or confirmed phone distraction.
  - **Level 3 — Critical:** Prolonged microsleep (`>= 2.5s`), multi-signal convergence (eye closure + head nod/yawn), or repeated microsleeps with high PERCLOS/KSS (`>= 7.5`).
- **Composite JPEG Evidence Generator** (`app/drowsiness/evidence.py`) — Automatically renders a 3-column forensic JPEG (`data/evidence/evidence_d{driver_id}_s{session_id}_...jpg`) embedding the annotated camera frame, bounding box, EAR/MAR/PERCLOS, head pitch, KSS score, trigger reason, and driver/vehicle metadata.
- **Driver Safety Score** — Automatically recomputes each driver's 0–100 safety score (`MonitoringRepository.recalculate_safety_rating`) weighted by nudge (`-1`), warning (`-3`), and critical (`-8`) incidents.

### 5. MQ-3 Alcohol Sensor Integration & Vehicle Lockout Interlock
- **Arduino Nano Firmware** (`arduino/mq3_sensor/mq3_sensor.ino`) — Samples MQ-3 analog (`A0`) and digital (`D2`) pins every `250 ms` over `9600` baud serial (`Analog: <val> | Digital: <0|1>`).
- **Non-Blocking Serial State Machine** (`app/hardware/alcohol_sensor.py`) — Thread-safe `MQ3SerialReader` managing `WARMING_UP`, `CALIBRATING` (clean-air baseline), `NORMAL`, `POTENTIAL_ALCOHOL_DETECTED`, `SENSOR_DISCONNECTED`, and `SENSOR_FAULT` states with persistence counts, hysteresis, and an optional simulation mode (`DMS_MQ3_SIMULATION`).
- **Safety Interlock Enforcement** — Enforces backend HTTP `423 Locked` on trip start (`POST /sessions`, `POST /auth/authenticate`) and resume (`POST /sessions/{id}/resume`) while locked out:
  - Driver alarm acknowledgement (`POST /api/alcohol/acknowledge`) silences the buzzer/UI alarm **without** clearing the lockout.
  - Authorized fleet owner resolution (`POST /api/alcohol/resolve`) requires owner authentication and an audit reason.
  - Dual evidence capture (`_alcohol_raw.jpg` + `_alcohol_warning.jpg`) at lockout trigger (`generate_alcohol_lockout_evidence`).
  - *Note: Prototype safety interlock using an MQ-3 vapor sensor, not a certified evidentiary breathalyzer.*

### 6. Multi-Tenant Fleet Owner Portal (React + Vite + Tailwind + Recharts)
Protected by **Argon2id** password hashing and **HS256 JWT + HttpOnly cookies** (`/owner/login`, `/owner/register`), strictly isolating all fleet data per `owner_id`:
- **Overview Dashboard (`/`, `/dashboard`)** — Live KPI cards, active/paused trip table, 7-day drowsiness trend chart, and recent alerts.
- **Drivers Directory & Dossier (`/drivers`, `/drivers/:id`)** — Searchable driver roster with live duty status (`ON_ROUTE`, `PAUSED`, `OFF_DUTY`), assigned vehicle, driving hours, safety scores, profile editing, and per-driver incident history.
- **Vehicle Management (`/vehicles`)** — Fleet vehicle CRUD and driver-to-vehicle assignment lifecycle.
- **Live Surveillance (`/live-monitoring`)** — Independent owner-side real-time metrics polling (`/sessions/live/all`, `/sessions/{id}/live`), live risk gauges, alcohol lockout controls, and owner trip stop/clear actions.
- **Incidents & Alerts Console (`/incidents`, `/alerts`)** — Chronological, filterable incident table with modal evidence inspection, raw vs. warning image view for alcohol events, and evidence deletion.
- **Trip Logs (`/trips`)** — Complete history across `RUNNING`, `PAUSED`, `COMPLETED`, and `INTERRUPTED` sessions with total, paused, and active driving durations.
- **Analytics (`/analytics`)** — Fleet safety score distribution donut chart, infractions by driver bar chart, and multi-tier trend curves.
- **Simulation Lab (`/simulation`)** — Interactive developer/QA suite (`WS /ws/simulate/{session_id}`) with 9 selectable test scenarios (`NORMAL`, `ACTIVE BLINKING`, `YAWNING`, `DROWSY`, `SLEEPY`, `CRITICAL DROWSINESS`, `RECOVERY`, `FUTURE_SENSORS` IR/Alcohol).
- **System Settings (`/settings`)** — Configuration summary and `/system/health` subsystem diagnostic view.

### 7. Trip Pause/Resume & Cloud-Ready Configuration
- **Persistent Trip Pause/Resume** — `POST /sessions/{id}/pause` and `POST /sessions/{id}/resume` persist `PAUSED` state, accumulate `total_paused_seconds`, survive page navigation/refreshes across portals, and enforce a 12-second WebSocket disconnect grace period before marking stale trips `INTERRUPTED`.
- **Dual Database Support** — Transparent SQLite (with WAL mode and idempotent migrations) for local development and PostgreSQL (`psycopg 3` + dialect wrapper + `alembic.ini`) for production (`app/database/connection.py`).
- **Role-Based Runtime Modes (`DMS_ROLE`)** (`app/config/settings.py`):
  - `standalone` *(default)*: All-in-one local backend with webcam AI models and MQ-3 serial reader.
  - `edge`: In-cabin local AI + sensor configuration mode.
  - `cloud`: Lightweight cloud gateway skipping heavy AI warmup and serial hardware initialization, with `/system/health` reporting intentional cloud-disabled services and production `COOKIE_SAMESITE=none` / `COOKIE_SECURE=true` validation.
- **Netlify SPA Routing** — Includes `frontend/public/_redirects` (`/* /index.html 200`) and environment-driven API/WS URLs (`VITE_API_BASE_URL`).

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend API** | Python 3.11+, FastAPI, Uvicorn, WebSockets (`wsproto`), Pydantic |
| **Computer Vision & AI** | InsightFace (`RetinaFace` + `ArcFace` 512-d), MediaPipe (`FaceLandmarker`), OpenCV, ONNX Runtime, PyTorch, Torchvision (`SSDLite320-MobileNetV3`) |
| **Hardware & Audio** | Arduino Nano (`mq3_sensor.ino`), PySerial (`MQ3SerialReader`), Windows/Cross-platform audio cues |
| **Frontend** | React 18, Vite 5, React Router v6, Tailwind CSS, Recharts, Axios, Lucide Icons |
| **Auth & Security** | PyJWT (HS256), Argon2id (`argon2-cffi`), HttpOnly/SameSite Cookies, Multi-tenant `owner_id` scoping |
| **Database** | SQLite (WAL mode) & PostgreSQL (`psycopg 3`, `SQLAlchemy`, `Alembic`) |
| **Testing** | `pytest`, `pytest-asyncio`, Node built-in test runner (`node --test`) |

---

## Project Structure

```text
driver monitoring/
├── app/
│   ├── api/
│   │   ├── main.py                  # FastAPI app, lifespan, CORS, health & static mounts
│   │   ├── owner_auth.py            # Owner register/login/logout/me/operators
│   │   ├── auth.py                  # Driver facial registration & authentication
│   │   ├── monitoring.py            # Session lifecycle (create, active, pause, resume, end, live)
│   │   ├── monitoring_ws.py         # Real-time 15 FPS WS monitoring & AI pipeline orchestration
│   │   ├── incidents.py             # Incident retrieval, evidence streaming & deletion
│   │   ├── trips.py                 # Session-to-trip logs & duration accounting
│   │   ├── alerts.py                # Owner alert console feed
│   │   ├── analytics_api.py         # Fleet KPIs, distributions & 7-day trends
│   │   ├── drivers.py               # Driver CRUD & safety metrics summary
│   │   ├── vehicles.py              # Vehicle CRUD & driver-vehicle assignments
│   │   ├── alcohol.py               # MQ-3 sensor status, alarm acknowledge & owner resolve
│   │   ├── simulation_ws.py         # Simulation WebSocket endpoint (/ws/simulate/{id})
│   │   ├── simulation_scenarios.py  # Scenario telemetry presets
│   │   └── dependencies.py          # JWT / Cookie / Bearer auth dependencies
│   ├── camera/capture.py            # OpenCV WebcamCapture context manager
│   ├── config/settings.py           # Centralized config, DMS_ROLE, cookie & threshold settings
│   ├── database/
│   │   ├── connection.py            # SQLite & PostgreSQL connection wrapper + schema migrations
│   │   ├── owner_repository.py      # Owner auth & Argon2id password handling
│   │   ├── driver_repository.py     # Driver CRUD & ArcFace embedding serialization
│   │   ├── vehicle_repository.py    # Vehicles & assignment history
│   │   └── monitoring_repository.py # Sessions, pause timers, incidents & safety ratings
│   ├── distraction/                 # SSDLite phone detector, gaze estimation, sustained logic & audio
│   ├── drowsiness/                  # FaceMesh, EAR/MAR, PERCLOS, HeadPose, Eye CNN, FatigueLSTM, Evidence
│   ├── face_recognition/            # InsightFace detector & cosine comparator
│   └── hardware/alcohol_sensor.py   # Non-blocking Arduino MQ-3 serial reader & lockout manager
├── arduino/mq3_sensor/
│   └── mq3_sensor.ino               # Arduino Nano sketch for MQ-3 alcohol vapor sensor
├── frontend/
│   ├── public/_redirects            # Netlify SPA routing rule
│   └── src/
│       ├── pages/                   # Dashboard, Drivers, Vehicles, Live Surveillance, Incidents, Trips, Analytics, Simulation, Settings, Driver Cab Portal, Owner Auth
│       ├── components/              # Layout, Auth guards, Charts, Tables, Telemetry cards, ErrorBoundary
│       ├── context/AuthContext.jsx  # Owner auth session context
│       ├── services/                # Axios API clients
│       └── utils/                   # Formatters, constants & Web Audio soundManager
├── models/                          # Model weights (face_landmarker.task, fatigue_lstm_weights.pt, eye_cnn/, buffalo_l)
├── scripts/                         # CLI registration/auth, DB inspection & E2E verification scripts
├── training/eye_cnn/                # MRL Eye Dataset prep, PyTorch CNN training, evaluation & ONNX export
├── tests/                           # Backend unit, regression, API & PostgreSQL integration tests
├── .env.example                     # Environment configuration template
├── alembic.ini                      # Alembic migration configuration
└── requirements.txt                 # Python dependencies
```

---

## Setup & Running Locally

### Prerequisites
- **Python 3.11+**
- **Node.js 18+** & **npm**
- Built-in or USB **webcam**
- *(Optional)* **Arduino Nano + MQ-3 Alcohol Sensor** flashed with [`arduino/mq3_sensor/mq3_sensor.ino`](arduino/mq3_sensor/mq3_sensor.ino)

### 1. Backend Setup

```bash
# Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS / Linux

# Install Python dependencies
pip install -r requirements.txt

# Optional: copy environment template and customize
copy .env.example .env        # Windows
# cp .env.example .env        # macOS / Linux

# Start the FastAPI server
uvicorn app.api.main:app --reload
```

On first startup, InsightFace will cache the `buffalo_l` model pack in `models/` (~300 MB) and `init_db()` will initialize `data/drivers.db`. Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### 2. Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** in your browser:
- **Owner Portal:** `/owner/register` or `/owner/login` -> Fleet Dashboard (`/`).
- **Driver Cab Portal:** Click **Driver Cab Portal** in the sidebar or navigate to `/driver`.

---

## CLI Scripts & Eye CNN Training

### CLI Face Recognition Tools
```bash
python scripts/register_driver.py       # Capture 10 webcam frames & enroll driver
python scripts/authenticate_driver.py   # Live webcam face matching preview
```

### Training & Exporting the Eye Sleepiness CNN
Located in [`training/eye_cnn/`](training/eye_cnn/README.md):
- `prepare_mrl_dataset.py` — Dataset preparation
- `train_eye_cnn.py` — PyTorch CNN training (`eye_sleepiness.pt`)
- `evaluate_eye_cnn.py` — Model accuracy & loss evaluation
- `export_onnx.py` — Export trained PyTorch model to `models/eye_cnn/eye_sleepiness.onnx`

---

## Configuration & Environment Variables

See [`.env.example`](.env.example) and [`app/config/settings.py`](app/config/settings.py) for the complete list of configurable parameters:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `ENVIRONMENT` / `DMS_ENVIRONMENT` | `development` | `development`, `production`, or `test` |
| `DMS_ROLE` | `standalone` | `standalone` (full local), `edge` (local AI + sensor), or `cloud` (gateway without local AI/hardware) |
| `DATABASE_URL` | `sqlite:///data/drivers.db` | SQLite path or `postgresql+psycopg://...` URI |
| `JWT_SECRET` | Dev fallback *(required in prod)* | Secret key for HS256 JWT tokens |
| `COOKIE_SECURE` / `COOKIE_SAMESITE` | `false` / `lax` *(prod: `true` / `none`)* | Session cookie security attributes |
| `CORS_ORIGINS` | Localhost dev origins | Comma-separated allowed frontend origins |
| `DMS_CAMERA_INDEX` | `0` | OpenCV camera index |
| `DMS_MONITORING_FPS` | `15` | Target live monitoring frame rate |
| `DMS_RECOGNITION_THRESHOLD` | `0.50` | Minimum cosine similarity for driver facial match |
| `DMS_MQ3_PORT` / `DMS_MQ3_BAUD` | `COM7` / `9600` | Arduino serial port and baud rate |
| `DMS_MQ3_THRESHOLD` / `DMS_MQ3_SIMULATION` | `200` / `false` | Alcohol lockout analog threshold and simulation toggle |
| `VITE_API_BASE_URL` | Dynamic origin `:8000` | Frontend API base URL override for Vite builds |

---

## Testing

### Backend Test Suite (`pytest`)
```bash
python -m pytest tests/ -v
```
Includes unit, API, WebSocket, regression, and database tests covering:
- Driver facial matching & database repositories (`test_database.py`, `test_comparator.py`)
- Drowsiness & distraction engines (`test_drowsiness_engine.py`, `test_eye_cnn.py`, `test_distraction_detection.py`)
- Auth, monitoring, alerts, vehicles & simulation WebSockets (`test_owner_auth.py`, `test_api_auth.py`, `test_api_monitoring.py`, `test_api_alerts_notifications.py`, `test_api_vehicles.py`, `test_simulation_ws.py`)
- Evidence lifecycle, trip pause/resume, tenant isolation & lockout regressions (`test_evidence_lifecycle.py`, `test_alcohol_evidence_lifecycle.py`, `test_trip_pause_resume.py`, `test_owner_portal_navigation_pause.py`, `test_isolation_and_lockout_regression.py`)
- MQ-3 serial reader & lockout enforcement (`test_mq3_serial_reader.py`, `test_mq3_lockout.py`)
- Cloud readiness & PostgreSQL integration (`test_phase1_cloud_readiness.py`, `test_postgresql_integration.py`)

### Frontend Tests & Production Build
```bash
cd frontend
npm test          # Runs Node tests (src/utils/soundManager.test.js)
npm run build     # Builds production bundle into frontend/dist/
```

---

## Security & Privacy

- **Local-First Biometrics** — Facial embeddings are stored as raw 512-d `float32` vectors (`BLOB`/`BYTEA`), cannot be reconstructed into face images, and stay in the local database.
- **Multi-Tenant Isolation** — Owners authenticate via Argon2id passwords and HttpOnly JWT cookies; all queries, sessions, vehicles, and evidence files are strictly scoped by `owner_id`.
- **Parameterized SQL & Safe Error Handling** — All SQLite and PostgreSQL queries use parameterized placeholders, and global exception handlers return generic `500` responses in production without leaking stack traces.
- **Git-Ignored Secrets & Data** — Databases (`*.db`), evidence captures, model weights, and `.env` files are excluded from version control.
