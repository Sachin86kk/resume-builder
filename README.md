# ResumeForge
Free launch edition of an ATS-oriented resume builder.

## Features
- 500 deterministic template variants (10 section/layout families × 10 palettes × 5 typography presets). These are design combinations, not 500 individually hand-designed layouts.
- Email/password customer registration and login, separate admin role, hashed passwords, CSRF checks and basic login throttling.
- Live preview, searchable/paginated gallery, job description keyword overlap, save immutable snapshots, edit, re-download text-based PDFs, delete versions.
- Admin user and resume metadata, optional consent-based content review, template creation and publishing/hiding.
- No payment, paid AI API, or OTP dependency.

## Run locally
Python 3.11+ recommended.
```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
Visit http://localhost:8000. Register a customer from the homepage.

## Admin setup and production deployment
Set ADMIN_EMAIL and ADMIN_PASSWORD (at least 12 characters) securely in the environment **before first boot**. Never commit credentials. Admin is created once, not overwritten by subsequent startup. Existing customer accounts are not automatically elevated. Choose an unused admin email.
For HTTPS hosting set COOKIE_SECURE=1 and a strong SECRET_KEY. Configure DATA_DIR to a persistent mounted volume, e.g. /data. SQLite must persist across deploys; do not run multiple replicas against independent storage. Start gunicorn using the Procfile; health endpoint /health. For Railway, mount a volume at /data and set DATA_DIR=/data. Hosting may incur usage charges.
## Render + Neon (free launch)
Use a dedicated Neon database. Create a Render Blueprint from this repo using render.yaml. Fill DATABASE_URL with the Neon connection string, ADMIN_EMAIL and ADMIN_PASSWORD (12+ characters) in Render, not GitHub. Render generates SECRET_KEY. The app requires PostgreSQL in this deployment and creates the schema and 500 template variants on startup. The /health endpoint checks the database. Local development still supports SQLite; existing SQLite data is not automatically migrated.

Production hardening still needed: email ownership verification and password recovery, backups, abuse controls, security review, privacy policy and retention policy, accessibility and cross-browser tests, ATS parser interoperability tests, and migration to Postgres for multi-replica scaling. No guaranteed hiring result. Preview is approximate; actual PDF may paginate differently. PDF uses standard Latin-oriented fonts; multilingual rendering needs additional fonts. Admin review consent is opt-in; metadata includes titles and account emails. Do not use this MVP for sensitive data until security and privacy review.

## Future payment phase
Keep the launch free. Add plans, entitlements, payment gateway webhook verification and invoices in a separate phase; no payment integration is currently present.
