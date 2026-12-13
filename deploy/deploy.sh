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
param() { grep "^$1=" app.env.new | cut -d= -f2- || true; }
SITE_ADDRESS="${PUBLIC_IP//./-}.sslip.io"
GOOGLE_CLIENT_ID=$(param GOOGLE_CLIENT_ID)
GOOGLE_CLIENT_SECRET=$(param GOOGLE_CLIENT_SECRET)
required="MODEL API_TOKENS"
if [ -n "$GOOGLE_CLIENT_ID" ]; then required+=" GOOGLE_CLIENT_SECRET ALLOWED_USERS"; else required+=" UI_PASSWORD"; fi
for name in $required; do
  grep -q "^$name=" app.env.new || { echo "missing SSM parameter $PREFIX/$name" >&2; exit 1; }
done

# 2. Who can open the UI
UI_USER=$(param UI_USER)
UI_PASSWORD=$(param UI_PASSWORD)
[ -s .cookie_secret ] || openssl rand -hex 32 > .cookie_secret
if [ -n "$GOOGLE_CLIENT_ID" ]; then
  # Google sign-in (OIDC) inside the app; ALLOWED_USERS decides who gets in.
  # The password prompt in front of the UI is switched off.
  : > auth.caddy
  cat > streamlit-secrets.toml <<TOML
[auth]
redirect_uri = "https://$SITE_ADDRESS/oauth2callback"
cookie_secret = "$(cat .cookie_secret)"

[auth.google]
client_id = "$GOOGLE_CLIENT_ID"
client_secret = "$GOOGLE_CLIENT_SECRET"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
TOML
else
  # Shared password in front of the UI: Caddy wants a bcrypt hash
  HASH=$(docker run --rm caddy:2-alpine caddy hash-password --plaintext "$UI_PASSWORD")
  printf 'basic_auth {\n\t%s %s\n}\n' "${UI_USER:-admin}" "$HASH" > auth.caddy
  : > streamlit-secrets.toml
fi
chown 1000:1000 streamlit-secrets.toml && chmod 400 streamlit-secrets.toml   # the app user only
# the app gets neither the UI password nor the OAuth client secret as env vars
grep -vE '^(UI_USER|UI_PASSWORD|GOOGLE_CLIENT_ID|GOOGLE_CLIENT_SECRET)=' app.env.new > app.env
rm -f app.env.new

# 3. Postgres password and object-store keys: made once on this server,
#    kept across deploys, never leave it
[ -s .pgpass ] || openssl rand -hex 24 > .pgpass
[ -s .s3keys ] || printf '%s %s\n' "$(openssl rand -hex 10)" "$(openssl rand -hex 24)" > .s3keys
read -r S3_ACCESS_KEY S3_SECRET_KEY < .s3keys
# SeaweedFS identities: one key pair for the app, rclone and backups. Readable
# by the container; the store itself is only reachable on the compose network.
printf '{"identities":[{"name":"app","credentials":[{"accessKey":"%s","secretKey":"%s"}],"actions":["Admin","Read","List","Tagging","Write"]}]}\n' \
  "$S3_ACCESS_KEY" "$S3_SECRET_KEY" > s3.json
chmod 644 s3.json

cat > .env <<ENV
IMAGE=$IMAGE
SITE_ADDRESS=$SITE_ADDRESS
POSTGRES_PASSWORD=$(cat .pgpass)
S3_ACCESS_KEY=$S3_ACCESS_KEY
S3_SECRET_KEY=$S3_SECRET_KEY
ENV

# Nightly Postgres backup to the object store (02:15 UTC), 7 days kept
cat > /etc/cron.d/pushkal-backup <<CRON
15 2 * * * root /bin/bash $(pwd)/backup.sh >> /var/log/pushkal-backup.log 2>&1
CRON
chmod 644 /etc/cron.d/pushkal-backup

# 4. Start the new version; keep only images in use
docker compose -f docker-compose.prod.yml pull --quiet
docker compose -f docker-compose.prod.yml up -d --remove-orphans

# Caddy reads its config once, and its single-file mounts keep pointing at
# the old files after git checkout replaces them. Recreate it (certificates
# are kept in the caddy_data volume) when the Caddyfile or UI login changed.
caddy_sum=$( { sha256sum Caddyfile; printf '%s:%s:%s' "${UI_USER:-admin}" "$UI_PASSWORD" "$GOOGLE_CLIENT_ID" | sha256sum; } | sha256sum | cut -d' ' -f1)
if [ "$caddy_sum" != "$(cat .caddy.sum 2>/dev/null)" ]; then
  docker compose -f docker-compose.prod.yml up -d --force-recreate --no-deps caddy
  echo "$caddy_sum" > .caddy.sum
fi

# 5. Wait for the API to report healthy
for _ in $(seq 1 36); do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose -f docker-compose.prod.yml ps -q api)")
  if [ "$status" = healthy ]; then
    # Only now drop images no container uses: every deploy pulls a ~1.3 GB
    # image and the 20 GB disk fills in a day of deploys otherwise. Older
    # versions stay in GHCR for a rollback.
    docker image prune -af >/dev/null
    df -h / | awk 'NR==2 {print "disk used: " $5}'
    echo "deployed $IMAGE"; exit 0
  fi
  sleep 5
done
docker compose -f docker-compose.prod.yml logs --tail 50 api >&2
echo "API did not become healthy" >&2
exit 1
