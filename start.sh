#!/bin/bash
set -e

python manage.py migrate --noinput
python manage.py collectstatic --noinput

# One-shot: set RUN_PC99_FLAT30_SETUP=1 on Railway for a single deploy, then remove it.
if [ "${RUN_PC99_FLAT30_SETUP:-}" = "1" ]; then
  python manage.py setup_pc99_flat30_marketing "${PC99_ORG_NAME:-Pest Control}" || echo "flat30 setup failed (non-fatal)"
fi

# One-shot: set ENSURE_USER_USERNAME + ENSURE_USER_PASSWORD, deploy once, then remove them.
if [ -n "${ENSURE_USER_USERNAME:-}" ] && [ -n "${ENSURE_USER_PASSWORD:-}" ]; then
  python manage.py ensure_user \
    --username "${ENSURE_USER_USERNAME}" \
    --password "${ENSURE_USER_PASSWORD}" \
    --email "${ENSURE_USER_EMAIL:-}" \
    --staff \
    --role "${ENSURE_USER_ROLE:-admin}" \
    || echo "ensure_user failed (non-fatal)"
fi

# Daphne ASGI serves HTTP + WebSocket (Channels). Gunicorn WSGI cannot handle /ws/inbox/.
exec daphne -b 0.0.0.0 -p "${PORT:-8000}" config.asgi:application
