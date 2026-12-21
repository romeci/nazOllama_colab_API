#!/bin/bash
cd "$(dirname "$0")"
set -a; [ -f .env ] && source .env; set +a

if ! curl -s -o /dev/null http://127.0.0.1:8099/api/status; then
  nohup venv/bin/python app.py > dashboard.log 2>&1 &
fi
open http://127.0.0.1:8099
