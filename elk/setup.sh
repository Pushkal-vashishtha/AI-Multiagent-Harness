#!/bin/bash
# Step 6: one-off setup jobs, run before the stack starts.
#   setup.sh certs  (before Elasticsearch) makes a private certificate
#                   authority (CA) and a certificate for Elasticsearch, so
#                   every connection to it uses HTTPS.
#   setup.sh users  (once Elasticsearch is up) gives the built-in
#                   kibana_system user its password and creates a role and
#                   user for Logstash that may only write logs.
# Safe to run again: each part skips or repeats itself harmlessly.
set -euo pipefail
cd /usr/share/elasticsearch
CERTS=config/certs

if [ "${1:-}" = "certs" ]; then

if [ ! -f $CERTS/ca/ca.crt ]; then
  echo "Creating the certificate authority"
  bin/elasticsearch-certutil ca --silent --pem --out $CERTS/ca.zip
  unzip -q $CERTS/ca.zip -d $CERTS
fi

if [ ! -f $CERTS/elasticsearch/elasticsearch.crt ]; then
  echo "Creating the Elasticsearch certificate"
  # The certificate is valid for the names clients use to reach Elasticsearch:
  # "elasticsearch" inside Docker, "localhost" from your PC.
  cat > $CERTS/instances.yml <<'EOF'
instances:
  - name: elasticsearch
    dns: [elasticsearch, localhost]
    ip: [127.0.0.1]
EOF
  bin/elasticsearch-certutil cert --silent --pem --out $CERTS/certs.zip \
    --in $CERTS/instances.yml --ca-cert $CERTS/ca/ca.crt --ca-key $CERTS/ca/ca.key
  unzip -q $CERTS/certs.zip -d $CERTS
fi

# Owner root, group root (gid 0). The Elastic images run as uid 1000 in group 0,
# so they can read the files but not change them. Nobody else can read the keys.
chown -R root:root $CERTS
find $CERTS -type d -exec chmod 750 {} \;
find $CERTS -type f -exec chmod 640 {} \;
# The CA's private key signs certificates: no service needs it, so only root may read it.
chmod 600 $CERTS/ca/ca.key
echo "Certificates ready"
exit 0
fi

ES="https://elasticsearch:9200"
CURL=(curl -s --cacert $CERTS/ca/ca.crt -u "elastic:${ELASTIC_PASSWORD}" -H "Content-Type: application/json")

echo "Setting the kibana_system password"
"${CURL[@]}" -X POST "$ES/_security/user/kibana_system/_password" \
  -d "{\"password\":\"${KIBANA_PASSWORD}\"}" | grep -q '^{}$'

echo "Creating the logstash_writer role and user"
# Least privilege: write new log events to logs-pushkal.api-* and nothing else.
"${CURL[@]}" -X PUT "$ES/_security/role/logstash_writer" -d '{
  "cluster": ["monitor"],
  "indices": [{
    "names": ["logs-pushkal.api-*"],
    "privileges": ["create_doc", "auto_configure", "view_index_metadata"]
  }]
}' | grep -q '"created"'
"${CURL[@]}" -X PUT "$ES/_security/user/logstash_writer" \
  -d "{\"password\":\"${LOGSTASH_WRITER_PASSWORD}\",\"roles\":[\"logstash_writer\"]}" | grep -q '"created"'

echo "Setup done"
