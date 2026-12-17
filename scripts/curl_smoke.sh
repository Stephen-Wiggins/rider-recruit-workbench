#!/usr/bin/env bash
set -euo pipefail

API_BASE="${API_BASE:-http://127.0.0.1:8000}"
WEB_BASE="${WEB_BASE:-http://127.0.0.1:8080}"

echo "1) Healthz check (PostgreSQL + Valkey)"
curl -sf "$API_BASE/healthz" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['status']=='ok', d; print('healthz:', d)"

echo "2) Staff JWT login"
TOKEN=$(curl -sf -X POST "$API_BASE/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"username":"recruiter_zhang","password":"Demo@2026"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")
test -n "$TOKEN"

echo "3) Import 100 synthetic CSV leads (80 unique + 20 duplicates)"
curl -sf -X POST "$API_BASE/api/v1/leads/import" \
  -H "Authorization: Bearer $TOKEN" \
  -F "rule_mode=auto" \
  -F "file=@docs/fixtures/leads_100_synthetic.csv" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['total_rows']==100 and d['imported_count']==80 and d['duplicate_count']==20, d; print('AC1 CSV import OK:', d['assigned_breakdown'])"

echo "4) Verify masked phone default & detokenize requires reason"
FIRST_JSON=$(curl -sf "$API_BASE/api/v1/candidates?limit=1" -H "Authorization: Bearer $TOKEN")
PHONE_TOKEN=$(echo "$FIRST_JSON" | python3 -c "import sys,json; c=json.load(sys.stdin)['items'][0]; assert '****' in c['phone_masked'], c; print(c['phone_token'])")
CAND_ID=$(echo "$FIRST_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['items'][0]['id'])")

BAD_DETOK=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$API_BASE/api/v1/vault/detokenize" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"token\":\"$PHONE_TOKEN\",\"reason\":\"\"}")
test "$BAD_DETOK" = "422"

curl -sf -X POST "$API_BASE/api/v1/vault/detokenize" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"token\":\"$PHONE_TOKEN\",\"reason\":\"电话通知面试时间\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d['value'])==11 and d['audit_id'], d; print('AC5 detokenize audited OK:', d['audit_id'])"

echo "5) Verify reject without reason blocked (422)"
BAD_REJ=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$API_BASE/api/v1/candidates/$CAND_ID/status" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"target_status":"rejected","reason":""}')
test "$BAD_REJ" = "422"

echo "6) Dispatch outbox to HMAC demo-receiver"
curl -sf -X POST "$API_BASE/api/v1/outbox/dispatch?ignore_schedule=true" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['delivered']>=1 and d['failed']==0, d; print('AC4 outbox dispatch OK:', d)"

echo "7) Check AntD frontend HTML served via Nginx"
curl -sf "$WEB_BASE/" | grep -q "骑手招聘工作台"

echo "ALL LIVE CURL SMOKE CHECKS PASSED!"
