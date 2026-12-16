#!/bin/sh
# Container entrypoint: optionally apply DB migrations, then start Gunicorn.
# Set RUN_MIGRATIONS=true on hosts without a pre-deploy hook (e.g. Render free).
set -e

if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  echo "==> Applying database migrations (alembic upgrade head)..."
  alembic upgrade head
  echo "==> Migrations applied."
fi

exec gunicorn -c gunicorn.conf.py main:app
