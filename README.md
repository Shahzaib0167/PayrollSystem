# PayrollPro

This is a Flask payroll management system prepared for Railway deployment.

## Deploy steps

1. Add environment variables in Railway (or `.env` locally):
   - `SECRET_KEY`
   - `DATABASE_URL`
   - `DEBUG=False`
   - `ANTHROPIC_API_KEY` (optional)
   - `SESSION_TIMEOUT_MINUTES=30`
   - `MAX_LOGIN_ATTEMPTS=5`
   - `LOCKOUT_MINUTES=15`
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run locally:
   ```bash
   python app.py
   ```
4. Railway will use `Procfile` and `requirements.txt` automatically.

## Notes

- Production uses `0.0.0.0` host and `PORT` environment variable.
- `.env` is excluded from source control.
- `gunicorn` is configured for the Railway web process.
