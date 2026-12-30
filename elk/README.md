# ELK learning lab

Learn Elasticsearch, Logstash and Kibana (plus Filebeat) on this project's real logs.
It runs on your PC with Docker Desktop. It is not deployed to AWS: Elasticsearch needs
about 2 GB of RAM and the free t3.micro has 1 GB.

```
API container -> Filebeat -> Logstash -> Elasticsearch -> Kibana
                (collects)   (cleans)    (stores)         (shows)
```

The API writes one JSON object per log line (`src/pushkal_agent/service/logs.py`),
with a `request_id` that ties together every line of one request.

| Step | You learn | Where |
|---|---|---|
| 1 | Documents, indices, `text` vs `keyword`, the REST API | Kibana Dev Tools |
| 2 | Shipping container logs with Docker autodiscover | `filebeat.yml` |
| 3 | Parsing (grok), timestamps, dropping noise, hashing user ids | `logstash/api.conf` |
| 4 | Discover, KQL, Lens, dashboards | Kibana |
| 5 | Index templates, rollover, ILM retention (7 days) | Dev Tools, below |
| 6 | HTTPS with a private CA, service users, least-privilege roles | `setup.sh` |
| 7 | What changes in production, and what it costs on AWS | — |

## Run it

```powershell
Copy-Item elk\.env.example elk\.env        # then set your own passwords in elk\.env
docker compose -f elk/docker-compose.elk.yml up -d

# The app, with the offline fake model (uses no model quota):
docker compose -f docker-compose.yml -f elk/app.override.yml up -d --build db api
```

- Kibana: http://localhost:5601 (user `elastic`, password from `elk\.env`)
- Elasticsearch: https://localhost:9200. Copy the CA certificate out once, then:
  ```powershell
  docker compose -f elk/docker-compose.elk.yml cp elasticsearch:/usr/share/elasticsearch/config/certs/ca/ca.crt elk/ca.crt
  curl.exe --cacert elk\ca.crt --ssl-no-revoke -u elastic https://localhost:9200
  ```

Start-up order: `certs` (makes the certificates) -> `elasticsearch` -> `setup`
(sets the kibana_system password and creates the write-only `logstash_writer` user)
-> `kibana`, `logstash` -> `filebeat`. Logs land in the data stream `logs-pushkal.api-lab`.

## Retention (step 5)

Run once in Kibana Dev Tools: a policy that rolls over daily and deletes after 7 days,
and a template that applies it (and 0 replicas, as there is one node).

```
PUT _ilm/policy/pushkal-logs
{ "policy": { "phases": {
    "hot":    { "actions": { "rollover": { "max_age": "1d", "max_primary_shard_size": "1gb" } } },
    "delete": { "min_age": "7d", "actions": { "delete": {} } } } } }

PUT _index_template/logs-pushkal.api
{ "index_patterns": ["logs-pushkal.api-*"], "data_stream": {}, "priority": 200,
  "composed_of": ["logs@mappings", "logs@settings", "ecs@mappings"],
  "template": {
    "settings": { "index.lifecycle.name": "pushkal-logs", "index.number_of_replicas": 0 },
    "mappings": { "properties": {
      "http": { "properties": { "response": { "properties": { "status_code": { "type": "short" } } } } },
      "user": { "properties": { "hash": { "type": "keyword" } } } } } } }
```

## Stop

`docker compose -f elk/docker-compose.elk.yml down` keeps the data; add `-v` to delete it
(including the certificates, so the next start makes new ones).
