# Postgres per il PC e la CI, costruito come il Postgres condiviso del server: postgres:19 ufficiale + PostGIS
# dal repository PGDG (gia' configurato nell'immagine). Vale su x86 (PC) e ARM64 (CI, server).
# Postgres 19 dal 13/12/2026, come il server: sul PC il database parte vuoto (lo stradario si reimporta con
# "docker compose run --rm importa"); quello della 18 resta nel volume, in /var/lib/postgresql/18.
FROM postgres:19
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-19-postgis-3 \
 && rm -rf /var/lib/apt/lists/*
