#!/usr/bin/env bash
# Runs ON the EC2 server (GitHub Actions calls it through SSM Run Command):
#   sudo bash deploy/deploy.sh ghcr.io/<owner>/<repo>:<git sha>
# Reads app secrets from SSM Parameter Store, then (re)starts the stack.
set -euo pipefail
IMAGE="${1:?usage: deploy.sh <image>}"
PREFIX="${PARAM_PREFIX:-/pushkal-ai}"
cd "$(dirname "$0")"
umask 077                                   # every file written here is owner-only

imds() {
  local token
  token=$(curl -fsS -X PUT http://169.254.169.254/latest/api/token \
    -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
  curl -fsS -H "X-aws-ec2-metadata-token: $token" "http://169.254.169.254/latest/meta-data/$1"
}
REGION=$(imds placement/region)
PUBLIC_IP=$(imds public-ipv4)

# 1. App secrets: every parameter under $PREFIX/ becomes NAME=value
aws ssm get-parameters-by-path --region "$REGION" --path "$PREFIX/" \
  --with-decryption --query 'Parameters[].[Name,Value]' --output text |
  while IFS=$'\t' read -r name value; do
    printf '%s=%s\n' "${name##*/}" "$value"
  done > app.env.new
for required in MODEL API_TOKENS UI_PASSWORD; do
  grep -q "^$required=" app.env.new || { echo "missing SSM parameter $PREFIX/$required" >&2; exit 1; }
done

# 2. The UI password: Caddy wants a bcrypt hash, the app never sees it
UI_USER=$(grep '^UI_USER=' app.env.new | cut -d= -f2- || true)
UI_PASSWORD=$(grep '^UI_PASSWORD=' app.env.new | cut -d= -f2-)
HASH=$(docker run --rm caddy:2-alpine caddy hash-password --plaintext "$UI_PASSWORD")
printf 'basic_auth {\n\t%s %s\n}\n' "${UI_USER:-admin}" "$HASH" > auth.caddy
grep -vE '^(UI_USER|UI_PASSWORD)=' app.env.new > app.env
rm -f app.env.new

# 3. Postgres password: made once on this server, kept across deploys
[ -s .pgpass ] || openssl rand -hex 24 > .pgpass

cat > .env <<ENV
IMAGE=$IMAGE
SITE_ADDRESS=${PUBLIC_IP//./-}.sslip.io
POSTGRES_PASSWORD=$(cat .pgpass)
ENV

# 4. Start the new version; keep only images in use
docker compose -f docker-compose.prod.yml pull --quiet
docker compose -f docker-compose.prod.yml up -d --remove-orphans

# Caddy reads its config once, and its single-file mounts keep pointing at
# the old files after git checkout replaces them. Recreate it (certificates
# are kept in the caddy_data volume) when the Caddyfile or UI login changed.
caddy_sum=$( { sha256sum Caddyfile; printf '%s:%s' "${UI_USER:-admin}" "$UI_PASSWORD" | sha256sum; } | sha256sum | cut -d' ' -f1)
if [ "$caddy_sum" != "$(cat .caddy.sum 2>/dev/null)" ]; then
  docker compose -f docker-compose.prod.yml up -d --force-recreate --no-deps caddy
  echo "$caddy_sum" > .caddy.sum
fi
docker image prune -af --filter "until=72h" >/dev/null

# 5. Wait for the API to report healthy
for _ in $(seq 1 36); do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose -f docker-compose.prod.yml ps -q api)")
  [ "$status" = healthy ] && { echo "deployed $IMAGE"; exit 0; }
  sleep 5
done
docker compose -f docker-compose.prod.yml logs --tail 50 api >&2
echo "API did not become healthy" >&2
exit 1
