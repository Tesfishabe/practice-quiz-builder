#!/usr/bin/env bash
# Runs every check from "To Verify Your Deployment" against the running system and
# writes a Markdown report to results/verify-<timestamp>.md.
# Run ON THE EC2 HOST from the repo folder (it restarts the web container):
#     bash scripts/verify.sh
# Optional: BASE=http://<public-ip> bash scripts/verify.sh   (default http://localhost)
set -uo pipefail
cd "$(dirname "$0")/.."

BASE="${BASE:-http://localhost}"
read -rp  "Admin username: " ADMIN_USER
read -rsp "Admin password: " ADMIN_PASS; echo
TEST_USER="student_$(date +%H%M%S)"
TEST_PASS="$(openssl rand -hex 8)"
J=results/cookies; mkdir -p "$J"; rm -f "$J"/*
OUT="results/verify-$(date +%Y%m%d-%H%M%S).md"
PASS=0; FAIL=0

row() {  # row "<check>" "<expected>" "<actual>"
  local status="FAIL"; [[ "$3" == $2 ]] && status="PASS"
  [[ $status == PASS ]] && PASS=$((PASS+1)) || FAIL=$((FAIL+1))
  printf '| %s | %s | %s | **%s** |\n' "$1" "$2" "$3" "$status" | tee -a "$OUT"
}
portcheck() { local o; o=$(docker compose port "$1" "$2" 2>/dev/null); [[ -z "$o" || "$o" == ":0" ]] && echo none || echo "$o"; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
users_count() { docker compose exec -T db psql -U quizbuilder -d quizbuilder -tAc "SELECT count(*) FROM users"; }

{
  echo "# Deployment verification ($(date -u '+%Y-%m-%d %H:%M UTC'))"
  echo
  echo "Target: \`$BASE\` · test user: \`$TEST_USER\` · model: \`$(grep ^MODEL_NAME .env | cut -d= -f2)\`"
  echo
  echo "| Check | Expected | Actual | Result |"
  echo "|---|---|---|---|"
} > "$OUT"

# 1. Admin signs in and creates a regular account
row "Admin login" "302" "$(code -c $J/admin -X POST --data-urlencode "username=$ADMIN_USER" --data-urlencode "password=$ADMIN_PASS" $BASE/login)"
row "Admin creates regular user" "302" "$(code -b $J/admin -c $J/admin -X POST -d "username=$TEST_USER&password=$TEST_PASS" $BASE/admin/users)"

# 2. Separate session: regular user signs in
row "Regular user login (separate cookie jar = separate browser session)" "302" "$(code -c $J/user -X POST -d "username=$TEST_USER&password=$TEST_PASS" $BASE/login)"

# 3. Generate and save a result (timed end to end through the app)
LESSON="$(cat app/sample_lesson.txt)"
HDRS=$(curl -s -o /dev/null -D - -w 'TOTAL_TIME=%{time_total}\n' -b $J/user -c $J/user --max-time 400 \
  -X POST --data-urlencode "title=Transactions practice" --data-urlencode "lesson=$LESSON" \
  -d num_questions=5 $BASE/generate)
GEN_CODE=$(echo "$HDRS" | head -1 | awk '{print $2}')
QUIZ_PATH=$(echo "$HDRS" | grep -i '^location:' | tr -d '\r' | awk '{print $2}' | sed 's|^https\?://[^/]*||')
GEN_TIME=$(echo "$HDRS" | grep TOTAL_TIME | cut -d= -f2)
row "Regular user generates + saves quiz (browser-to-app round trip ${GEN_TIME}s)" "302" "$GEN_CODE"
row "Saved quiz is readable by its owner ($QUIZ_PATH)" "200" "$(code -b $J/user $BASE$QUIZ_PATH)"
row "Admin cannot read another user's quiz (ownership check)" "404" "$(code -b $J/admin $BASE$QUIZ_PATH)"

# 4. Log out; new input now requires login (also with the old token replayed)
cp $J/user $J/user_before_logout
row "Regular user logout" "302" "$(code -b $J/user -c $J/user -X POST $BASE/logout)"
row "Generate after logout (no session)" "401" "$(code -b $J/user -X POST -d 'lesson=x' $BASE/generate)"
row "Generate replaying the logged-out session token" "401" "$(code -b $J/user_before_logout -X POST -d 'lesson=x' $BASE/generate)"

# 5. Restart the application, sign in again, retrieve the saved result
docker compose restart web >/dev/null 2>&1
for i in $(seq 1 30); do [[ "$(code $BASE/healthz)" == 200 ]] && break; sleep 2; done
row "App restarted (docker compose restart web) and healthy" "200" "$(code $BASE/healthz)"
row "Regular user logs in again after restart" "302" "$(code -c $J/user2 -X POST -d "username=$TEST_USER&password=$TEST_PASS" $BASE/login)"
row "Saved quiz retrieved after restart" "200" "$(code -b $J/user2 $BASE$QUIZ_PATH)"

# 6. Regular user tries to create an account: denied, nothing created
BEFORE=$(users_count)
row "Regular user POST /admin/users (create account)" "403" "$(code -b $J/user2 -X POST -d 'username=sneaky_user&password=password123' $BASE/admin/users)"
AFTER=$(users_count)
row "User count unchanged ($BEFORE before, $AFTER after)" "$BEFORE" "$AFTER"
TEST_ID=$(docker compose exec -T db psql -U quizbuilder -d quizbuilder -tAc "SELECT id FROM users WHERE username='$TEST_USER'")
row "Regular user POST /admin/users/$TEST_ID/delete (delete account)" "403" "$(code -b $J/user2 -X POST $BASE/admin/users/$TEST_ID/delete)"

# 7. Admin deletes the regular user; existing session and fresh login both fail
row "Admin deletes regular user (id $TEST_ID)" "302" "$(code -b $J/admin -X POST $BASE/admin/users/$TEST_ID/delete)"
row "Deleted user's existing session requests saved quiz (redirect to login)" "302" "$(code -b $J/user2 $BASE$QUIZ_PATH)"
row "Deleted user's existing session tries to generate" "401" "$(code -b $J/user2 -X POST -d 'lesson=x' $BASE/generate)"
row "Fresh login with deleted credentials" "401" "$(code -X POST -d "username=$TEST_USER&password=$TEST_PASS" $BASE/login)"

# 8. Backends are not published to the network
row "vLLM has no published host port" "none" "$(portcheck vllm 8000)"
row "PostgreSQL has no published host port" "none" "$(portcheck db 5432)"

{
  echo
  echo "**$PASS passed, $FAIL failed.**"
  echo
  echo "## Request trace (app log line for the model call above)"
  echo
  echo '```'
  docker compose logs web --since 30m 2>/dev/null | grep 'llm_call ' | tail -1
  echo '```'
} | tee -a "$OUT"
echo "Report written to $OUT"
