#!/usr/bin/env bash
# Intended for the existing Catalog PR container job, after its build and before its EXIT cleanup.
set -euo pipefail
umask 077
image=${1:?runner-local image ID required}
fixture=${2:?absolute path to runner-built fixture framework-dependent DLL required}
[[ "${CI:-}" == true ]]
case "${GITHUB_EVENT_NAME:-}" in
 pull_request) ;;
 push) [[ "${GITHUB_REF:-}" == refs/heads/main && "${GITHUB_SHA:-}" == "${SOURCE_HEAD:-}" ]] ;;
 *) printf 'Unsupported Catalog CI event\n' >&2; exit 1 ;;
esac
[[ "${SOURCE_HEAD:-}" =~ ^[0-9a-f]{40}$ && "$(git rev-parse HEAD)" == "$SOURCE_HEAD" ]]
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ && "$fixture" == /* && -f "$fixture" ]]
[[ "$(docker image inspect --format '{{.Id}}' "$image")" == "$image" ]]
[[ "$(docker image inspect --format '{{.Config.User}}' "$image")" =~ ^[1-9][0-9]*$ ]]
[[ "$(docker image inspect --format '{{json .Config.Entrypoint}}' "$image")" == '["dotnet","Legacy.Maliev.CatalogService.Api.dll"]' ]]
[[ "$(docker image inspect --format '{{json .Config.Cmd}}' "$image")" =~ ^(null|\[\])$ ]]
script="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
jobdir="$(mktemp -d)"
prefix="catalog-smoke-$(python3 -c 'import secrets;print(secrets.token_hex(8))')"
cleanup() {
 local case
 for case in healthy drift; do
   docker rm -fv "$prefix-$case-api" "$prefix-$case-db" >/dev/null 2>&1 || true
   docker network rm "$prefix-$case" >/dev/null 2>&1 || true
 done
 rm -rf -- "$jobdir"
}
trap cleanup EXIT

# Use one exact postgres image ID for both fresh databases. No image is pushed.
docker pull postgres:18.1-bookworm >/dev/null
pg_image="$(docker image inspect --format '{{.Id}}' postgres:18.1-bookworm)"
[[ "$pg_image" =~ ^sha256:[a-f0-9]{64}$ ]]
command -v openssl >/dev/null
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$jobdir/jwt-private.pem" 2>"$jobdir/openssl.log"
openssl pkey -in "$jobdir/jwt-private.pem" -pubout -out "$jobdir/jwt-public.pem"
rm "$jobdir/jwt-private.pem"
jwt_public="$(base64 -w0 < "$jobdir/jwt-public.pem")"
admin_pw="$(openssl rand -hex 32)"
reader_pw="$(openssl rand -hex 32)"
export CATALOG_SMOKE_READER_PASSWORD="$reader_pw"
cat >"$jobdir/pg.env" <<EOF
POSTGRES_DB=catalog_smoke
POSTGRES_USER=catalog_smoke_admin
POSTGRES_PASSWORD=$admin_pw
EOF
conn="Host=catalog-db;Port=5432;Database=catalog_smoke;Username=catalog_smoke_reader;Pooling=false"
cat >"$jobdir/api.env" <<EOF
ASPNETCORE_ENVIRONMENT=Production
DOTNET_ENVIRONMENT=Production
MALIEV_OBSERVABILITY_READ_ONLY_STARTUP=true
InstantQuotationCatalog__ReconciliationEnabled=true
ConnectionStrings__CatalogDbContext=$conn
ConnectionStrings__CountryDbContext=$conn
ConnectionStrings__CurrencyDbContext=$conn
Cache__RedisEnabled=false
CORS__AllowedOrigins__0=https://example.test
Jwt__PublicKey=$jwt_public
Jwt__Issuer=catalog-readonly-fixture
Jwt__Audience=catalog-readonly-fixture
OTEL_EXPORTER_OTLP_ENDPOINT=
EOF

run_case() {
 local case="$1" db="$prefix-$1-db" api="$prefix-$1-api" net="$prefix-$1"
 local ready=0 addr
 docker network create --internal "$net" >"$jobdir/$case.network"
 [[ "$(docker network inspect --format '{{.Internal}}' "$net")" == true ]]
 docker run --detach --name "$db" --network "$net" --network-alias catalog-db \
   --env-file "$jobdir/pg.env" "$pg_image" >"$jobdir/$case.db"
 for ((i=0;i<60;i++)); do
   if docker exec "$db" pg_isready -h 127.0.0.1 -p 5432 -d catalog_smoke -U catalog_smoke_admin >/dev/null 2>&1; then ready=1; break; fi
   sleep 1
 done
 [[ "$ready" == 1 ]]
 # Import exactly the pre-start synthetic baseline, on an independent database server.
 # The dump is neither logged nor uploaded; pg_dump/pg_restore use the same pinned local Postgres image.
 if [[ "$case" == drift ]]; then
   [[ -s "$jobdir/fixture.dump" ]]
   docker exec -i "$db" pg_restore -U catalog_smoke_admin -d catalog_smoke \
     --no-owner --no-privileges --single-transaction --exit-on-error \
     <"$jobdir/fixture.dump" >"$jobdir/$case.restore" 2>&1
 fi
 # The seed executable runs in its own container with only the isolated DB network.
 # The server image does not contain the fixture; the bind is read-only.
 PGPASSWORD="$admin_pw" CATALOG_SMOKE_ADMIN_CONNECTION="Host=catalog-db;Port=5432;Database=catalog_smoke;Username=catalog_smoke_admin;Pooling=false" \
 docker run --rm --network "$net" --cap-drop ALL --security-opt no-new-privileges \
   --mount "type=bind,src=$(dirname "$fixture"),dst=/fixture,readonly" \
   --env CATALOG_SMOKE_ADMIN_CONNECTION --env PGPASSWORD --entrypoint dotnet "$image" \
   "/fixture/$(basename "$fixture")" "$case" >"$jobdir/$case.seed" 2>&1
 if [[ "$case" == healthy ]]; then
   docker exec "$db" pg_dump -U catalog_smoke_admin -d catalog_smoke \
     --format=custom --no-owner --no-privileges >"$jobdir/fixture.dump" 2>"$jobdir/$case.dump-error"
   [[ -s "$jobdir/fixture.dump" ]]
 fi
 docker exec -i -e CATALOG_SMOKE_READER_PASSWORD "$db" \
   psql -XqAt -U catalog_smoke_admin -d catalog_smoke -v ON_ERROR_STOP=1 \
   <"$script/setup_reader.sql" >"$jobdir/$case.reader-setup" 2>&1
 pg_reader() {
   PGPASSWORD="$reader_pw" docker exec -i -e PGPASSWORD "$db" \
     psql -XqAt -h 127.0.0.1 -U catalog_smoke_reader -d catalog_smoke -v ON_ERROR_STOP=1
 }
 pg_reader <"$script/verify_reader.sql" >"$jobdir/$case.reader-verify" 2>&1
 pg_reader <"$script/capture_fixture.sql" >"$jobdir/$case.before" 2>"$jobdir/$case.before.error"
 # No port publication, no command or entrypoint overrides. Start the exact Dockerfile image.
 PGPASSWORD="$reader_pw" docker create --name "$api" --network "$net" --cap-drop ALL --security-opt no-new-privileges \
   --env-file "$jobdir/api.env" --env PGPASSWORD "$image" >"$jobdir/$case.api"
 [[ "$(docker inspect --format '{{.Image}}' "$api")" == "$image" ]]
 docker start "$api" >/dev/null
 if [[ "$case" == healthy ]]; then
   ready=0
   for ((i=0;i<40;i++)); do
     addr="$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$api")"
     if [[ "$addr" =~ ^[0-9.]+$ ]] && \
        [[ "$(curl --noproxy '*' --max-time 1 -s -o /dev/null -w '%{http_code}' "http://$addr:8080/catalog/liveness")" == 200 ]] && \
        [[ "$(curl --noproxy '*' --max-time 1 -s -o /dev/null -w '%{http_code}' "http://$addr:8080/catalog/readiness")" == 200 ]]; then ready=1; break; fi
     sleep 1
   done
   [[ "$ready" == 1 ]]
   [[ "$(docker exec "$api" id -u)" =~ ^[1-9][0-9]*$ ]]
 else
   PYTHONPATH="$script" python3 "$script/drift_observer.py" "$api" "$image"
   docker logs "$api" >"$jobdir/drift.stdout" 2>"$jobdir/drift.stderr"
   PYTHONPATH="$script" python3 - "$jobdir" <<'PY'
import sys
from pathlib import Path
from startup_failure_probe import observe
p=Path(sys.argv[1])
if observe(1, (p/"drift.stdout").read_text(), (p/"drift.stderr").read_text(),
           "Synthetic private fixture sentinel") != "sanitized_failure_observed":
    raise SystemExit("Catalog negative-control sanitized failure not proven")
PY
 fi
 pg_reader <"$script/capture_fixture.sql" >"$jobdir/$case.after" 2>"$jobdir/$case.after.error"
 printf "Catalog %s startup gates reached fixture comparison\n" "$case"
}
run_case healthy
run_case drift
PYTHONPATH="$script" python3 - "$jobdir" <<'PY'
import json, sys
from pathlib import Path
from fixture_snapshot import fixture_digests
p=Path(sys.argv[1])
paths=("healthy.before","healthy.after","drift.before","drift.after")
print(json.dumps(fixture_digests(*(json.loads((p/f).read_text()) for f in paths)), sort_keys=True))
PY
