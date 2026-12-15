# ShellSafe

**IoT early-warning system for harmful algal blooms in coastal waters.**

ShellSafe watches coastal water near shellfish areas. An ESP32 T-Call A7670 sensor
node measures temperature, pH, turbidity, ORP and electrical conductivity (EC),
reports its GPS position, and sends every reading to Firebase. A Flask web
dashboard shows the readings live, scores the harmful-algal-bloom risk, predicts
blooms with a Random Forest model, keeps an audit trail, and notifies users in
real time. When readings pass safe limits the device itself texts an SMS alert
to the coastal authorities on its recipient list.

- **Hosted system:** https://shellsafecapstone.vercel.app
- **Version:** see [`VERSION`](VERSION) (currently 1.1.0)

---

## Contents

1. [Features and modules](#features-and-modules)
2. [User roles](#user-roles)
3. [Technologies](#technologies)
4. [System requirements](#system-requirements)
5. [Installation and configuration](#installation-and-configuration)
6. [Environment variables](#environment-variables)
7. [Database setup](#database-setup)
8. [Running locally](#running-locally)
9. [Deployment](#deployment)
10. [Firmware and machine-learning model](#firmware-and-machine-learning-model)
11. [Project structure](#project-structure)
12. [Development team](#development-team)

---

## Features and modules

### Required capstone features

| Feature | What ShellSafe does | Where it lives |
| --- | --- | --- |
| Real-time notifications | New notifications and the unread badge appear without reloading, over Server-Sent Events with a polling fallback. Users can open the bell, mark items read or unread, or mark all read. | `app/notification_service.py`, `app/main/routes.py` (`/api/notifications…`, `/api/sensor-stream`), `app/static/js/live.js` |
| Scheduled background checks | `/api/cron/check-alerts` raises bloom-risk and battery alerts (and their notifications) even when nobody has the dashboard open. A GitHub Actions schedule calls it every 10 minutes. | `app/live_alert_sync.py`, `.github/workflows/alert-check.yml` |
| Email verification | New accounts are created unverified and receive a branded verification link (expires after `EMAIL_VERIFICATION_HOURS`, default 24 h). Unverified accounts cannot sign in. Users can request a new link from their profile. | `app/auth/routes.py` (`/auth/verify-email/<token>`, `/auth/resend-verification`) |
| Administrator-created accounts | The administrator adds an account; ShellSafe generates a secure temporary password, emails it, and forces a password change at first sign-in. Main pages stay locked until the change is made. The temporary password expires after `TEMP_PASSWORD_HOURS` (default 24 h). | `app/main/routes.py` (`/admin/accounts`), `app/security_service.py` |
| Forgot / reset password | Users request a branded reset link by email. The link expires after `PASSWORD_RESET_HOURS` (default 1 h), works only once, and the new password must meet the password rules and differ from previous ones. | `app/auth/routes.py` (`/auth/forgot-password`, `/auth/reset-password/<token>`) |
| Branded email templates | Verification, temporary-password, account-created and reset emails use the ShellSafe logo, name and colours in a responsive layout. | `app/templates/email/`, `app/email_service.py` |
| Activity logs and audit trail | Sign-ins, sign-outs, failed sign-ins, account changes, password events, alert actions, report actions and settings changes are recorded with user, role, action, module, description, date/time and status. Only administrators can view them; they can be searched and filtered by activity, module, role, status, user and date. Relevant log events also create notifications. Direct database writes are denied by `firestore.rules`. | `app/security_service.py` (`log_activity`), `/admin/activity-logs`, `firestore.rules` |

### ShellSafe modules

| Module | Description |
| --- | --- |
| Overview (live dashboard) | Live readings from node SH-001, bloom-risk score and level, Random Forest prediction, calculated salinity, one trend chart per probe, recent alerts. Shows when a probe is unplugged or the device is offline instead of showing stale data. |
| Alerts | Automatic alerts when a probe crosses its threshold. Tabs for All, Unread, Bloom risk and System; mark read/unread, mark all read, delete, clear read. |
| Recently deleted | Deleted alerts can be restored or removed permanently. |
| Data history | Table and charts of stored readings with 15-minute, 1-hour and all-records ranges. |
| Prediction model | Compares Decision Tree, Support Vector Machine and Random Forest (accuracy, bloom catch rate, confusion matrices). Random Forest is the live model. |
| Device | Node status: probes, connection, power and performance, GPS location. |
| Reports | Generates water-quality reports for a chosen period (key findings, per-probe statistics, bloom risk by hour, alerts by source); save as PDF; deleted reports can be restored. |
| User accounts | Create authority accounts, issue a new temporary password, deactivate or reactivate accounts. |
| SMS recipients | Up to four phone numbers that receive device SMS alerts; queue a test SMS. |
| Calibration | Calibrate the pH, EC and turbidity probes from the dashboard, or reset calibration. |
| Thresholds | Normal, warning and alert limits for every probe. |
| Firmware | Flash new ESP32 firmware over USB from Chrome or Edge (Web Serial). |
| Account profile | Email, role, verification and password status; change password. |
| Public site | Landing, Features and About pages. |

## User roles

| Role | Access |
| --- | --- |
| **Administrator** | Everything: all monitoring pages, settings (user accounts, activity logs, SMS recipients, calibration, thresholds, firmware). |
| **Authority** | Live overview and alerts. Settings pages refuse access with "You don't have permission to access this page." |

Both roles sign in on the same page; the stored role decides which dashboard opens.

## Technologies

- **Backend:** Python 3.12, Flask 3, Flask-Login, Flask-WTF (CSRF), Werkzeug password hashing
- **Database:** Firebase Cloud Firestore (users, alerts, reports, notifications, activity logs) and Firebase Realtime Database (live device snapshot), via `firebase-admin`
- **Frontend:** Jinja templates, Bootstrap 5, Chart.js, Leaflet, Server-Sent Events
- **Email:** SMTP (for example Gmail with an App Password)
- **Machine learning:** scikit-learn (Decision Tree, SVM, Random Forest); see [`ml/`](ml/)
- **Hardware / firmware:** LilyGO ESP32 T-Call A7670 (cellular modem + GPS), DS18B20 temperature probe, PH-4502C pH module, analog turbidity module, DFRobot Gravity ORP (SEN0165) and EC (K=10) sensors; Arduino C++ ([`shellsafev2.ino`](shellsafev2.ino))
- **Hosting:** Vercel (Python serverless); GitHub Actions for the scheduled alert check

## System requirements

**To use the hosted system:** any current Chrome, Edge, Firefox or Safari on a computer or phone, and an internet connection. Flashing firmware needs Chrome or Edge on a computer with a USB port.

**To run it locally:**
- Windows, macOS or Linux
- Python 3.12 or newer, Git
- A Firebase project with Cloud Firestore and Realtime Database enabled, and a service-account key
- An SMTP account for outgoing email (optional for local testing; email features need it)

## Installation and configuration

```bash
git clone https://github.com/cabillopretty/ShellSafe-Capstone.git
cd ShellSafe-Capstone
python -m venv venv
# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

Then fill in `.env` (next section) and put your Firebase service-account file in
the project root as `serviceAccountKey.json`. Both files are ignored by Git;
never commit them.

## Environment variables

All settings are listed, with comments, in [`.env.example`](.env.example).

| Variable | Required | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | Yes on Vercel | Signs Flask sessions. Use a long random value. |
| `FIREBASE_DATABASE_URL` | Yes | Realtime Database URL, e.g. `https://<project>-default-rtdb.firebaseio.com/` |
| `FIREBASE_CREDENTIALS_JSON` | Hosted | Full service-account JSON on one line (Vercel). |
| `FIREBASE_KEY_PATH` | Local | Path to `serviceAccountKey.json` (default `./serviceAccountKey.json`). |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `AUTHORITY_EMAIL`, `AUTHORITY_PASSWORD` | First run | Used once by `flask create-users` to create the first accounts. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS`, `SMTP_USE_SSL` | For email | Outgoing mail for verification, temporary passwords and password reset. |
| `EMAIL_VERIFICATION_HOURS`, `PASSWORD_RESET_HOURS`, `TEMP_PASSWORD_HOURS` | No | Link and temporary-password lifetimes (defaults 24, 1, 24). |
| `CRON_SECRET` | Hosted | Protects `/api/cron/check-alerts`; the scheduler sends it as a Bearer token. |

The firmware has its own template, [`secrets.h.example`](secrets.h.example), for Wi-Fi and Firebase settings.

## Database setup

1. In the [Firebase console](https://console.firebase.google.com) create a project, then enable **Cloud Firestore** and **Realtime Database**.
2. Under *Project settings → Service accounts*, generate a private key and save it as `serviceAccountKey.json` (or paste it into `FIREBASE_CREDENTIALS_JSON`).
3. Deploy the security rules in [`firestore.rules`](firestore.rules). They deny all direct client access; the web app uses the Admin SDK on the server.
4. Create the first accounts and sample data:
   ```bash
   flask --app run.py create-users    # admin + authority from the ADMIN_* / AUTHORITY_* variables
   flask --app run.py init-db         # optional: initial records
   flask --app run.py create-alerts   # optional: sample alerts
   ```

Firestore collections are created automatically on first write: `users`,
`security_tokens`, `alerts`, `notifications`, `activity_logs`, `reports`,
`devices`, `sensor_readings`, `bloom_risk_analysis`. The device writes its live
snapshot to Realtime Database at `/device_data`.

## Running locally

```bash
python run.py
```

Open http://127.0.0.1:5000 and sign in with an account created above. More
detail is in [`QUICK_START.md`](QUICK_START.md).

## Deployment

The hosted system runs on Vercel. Import the GitHub repository in Vercel, add
the environment variables above, and deploy. For the scheduled alert check, add
the repository secrets `SHELLSAFE_URL` and `CRON_SECRET` (*Settings → Secrets
and variables → Actions*). Full steps and serverless limits are in
[`VERCEL_DEPLOYMENT.md`](VERCEL_DEPLOYMENT.md).

## Firmware and machine-learning model

- **Firmware:** [`shellsafev2.ino`](shellsafev2.ino) reads the five probes and GPS, uploads to Firebase, and sends SMS alerts through the A7670 modem. Build a flashable `.bin` with `python build_firmware.py`, then flash it from the dashboard's Firmware page.
- **Model:** [`ml/README.md`](ml/README.md) explains the datasets and how `ml/train.py` trains and compares the three models. The trained models are in `app/ml_models/`.

## Project structure

```
app/
  auth/            sign-in, verification, password reset and change
  main/            dashboards, alerts, reports, settings, APIs
  templates/       pages and branded email templates
  static/          CSS, JavaScript (live updates), images
  *_service.py     Firestore, notifications, email, risk, ML, reports
ml/                model training scripts and reports
shellsafev2.ino    ESP32 firmware
firestore.rules    database security rules
run.py / index.py  local and Vercel entry points
```

## Development team

| Name | GitHub |
| --- | --- |
| Mikyla Erica Cabillo | [@cabillopretty](https://github.com/cabillopretty) |
| Roel Descartin | — |
| KongSkull12 | [@KongSkull12](https://github.com/KongSkull12) |
