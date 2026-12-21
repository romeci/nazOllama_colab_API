#!/bin/bash
cd "$(dirname "$0")"

curl -s -X POST http://127.0.0.1:8099/api/stop > /dev/null
PID=$(lsof -ti tcp:8099 2>/dev/null)
if [ -n "$PID" ]; then
  kill $PID
fi
