#!/bin/bash
cd "$(dirname "$0")"
if [ ! -d venv ]; then
  python3 -m venv venv
  venv/bin/pip install -r requirements.txt
fi
echo "Abrindo http://localhost:8099"
open http://localhost:8099
venv/bin/python app.py
