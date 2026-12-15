# Deploy ShellSafe to Vercel

Vercel runs this Flask app as a Python Function. Firestore and Realtime Database
remain the persistent data stores; do not depend on local files or background
threads for persistence or continuous work.

## 1. Keep credentials out of Git

- Never commit `serviceAccountKey.json` or the firmware's `secrets.h`.
- The firmware now includes `secrets.h`. Copy `secrets.h.example` to `secrets.h`,
  replace its placeholders with your Wi-Fi, newly rotated Firebase token, and
  alert phone number, then upload the sketch to your board.
- Credentials that were previously present in the firmware should be rotated
  before you publish or reconnect the device.

## 2. Configure Firebase

In Firebase, enable Firestore and Realtime Database, and create a service
account with only the permissions the app needs. In **Vercel → Project →
Settings → Environment Variables**, set:

| Variable | Value |
| --- | --- |
| `SECRET_KEY` | A new, random value used to sign Flask sessions |
| `FIREBASE_CREDENTIALS_JSON` | The complete JSON contents of the Firebase service account key |
| `FIREBASE_DATABASE_URL` | Your Firebase Realtime Database URL |

For email (verification links, temporary passwords, password reset) and the
scheduled alert check, also set:

| Variable | Value |
| --- | --- |
| `SMTP_HOST`, `SMTP_PORT` | e.g. `smtp.gmail.com`, `587` |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Mail account and its App Password (Gmail: Google Account → Security → App passwords) |
| `SMTP_FROM` | Sender, e.g. `ShellSafe <you@gmail.com>` |
| `CRON_SECRET` | A long random value; protects `/api/cron/check-alerts` |

Without the SMTP variables, account and password emails are not sent and the
admin sees a warning saying so.

Add these variables to Production and Preview only as appropriate. Do not put
the service-account JSON in GitHub, source files, or a public Vercel variable.
If the Firebase key was ever exposed, revoke it and create a replacement before
deploying.

To generate a session key locally, run:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## 3. Deploy from GitHub

1. Push the project to a GitHub repository without local secrets.
2. In Vercel, choose **Add New → Project** and import that repository.
3. Keep the project root at the repository root. Vercel detects the Flask app
   from the root `index.py` entrypoint and installs `requirements.txt`.
4. Add the environment variables above and deploy.
5. Visit the deployment URL and verify login, dashboards, Firestore reads, and
   live sensor data.

## Runtime limitations

- The sensor sampler is disabled on Vercel because Functions cannot provide a
  durable always-running worker. Live values are read when requests arrive.
- Vercel Functions are short-lived and may be reused inconsistently. Any
  in-memory sensor history/cache is temporary; use Firebase for durable history.
- Alerts on Vercel are raised two ways instead of by the sampler:
  - while anyone is signed in, each live-data poll also runs the alert check;
  - when nobody is watching, the **Scheduled alert check** GitHub Action
    (`.github/workflows/alert-check.yml`) calls `/api/cron/check-alerts` every
    10 minutes. In the GitHub repo, add the Actions secrets `SHELLSAFE_URL`
    (your deployment URL, no trailing slash) and `CRON_SECRET` (same value as
    in Vercel). Vercel's own Cron also works on paid plans; Hobby only allows
    one run per day.
  Alert cooldowns are stored in Firestore (`meta/alert_cooldowns`), so these
  callers never create the same alert twice.
- Real-time notifications use Server-Sent Events locally and fall back to
  polling `/api/notifications` every 8 seconds on Vercel. Either way they
  appear without a page refresh.

## Initial user accounts

Create initial users from a trusted local environment with Firebase credentials
configured. Set `FLASK_APP` to `index.py`, and set `ADMIN_EMAIL`,
`ADMIN_PASSWORD`, `AUTHORITY_EMAIL`, and `AUTHORITY_PASSWORD` to unique, strong
values before running:

```powershell
$env:FLASK_APP = "index.py"
python -m flask create-users
```

The command does not change passwords on accounts that already exist. If you
previously initialized the documented demo accounts, change those passwords in
the existing accounts before making the deployment public.
