# Immagine del backend, la stessa sul PC, nella CI e sul server: il deploy continuo la ricostruisce da qui quando
# cambiano questo file, .dockerignore o requirements*. Contiene Python, i pacchetti di sistema e l'ambiente
# Python (venv) dell'app: il codice NON e' nell'immagine, compose lo monta in sola lettura su /app.
# Qui si decide solo cosa c'e' nell'immagine: i vincoli di sicurezza (sola lettura, utente 10001, niente
# capability, limiti di CPU e RAM) li impone il compose del server, qualunque cosa dica questo file.
#   PYTHON        immagine Python con la sua impronta: la cambia l'aggiornamento automatico del sabato (ci-comune,
#                 guida §13), il primo sabato del mese anche alla versione di Python piu' recente. Non a mano.
#   PACCHETTI_DEBIAN  impronta dei pacchetti Debian dell'ultima immagine provata dalla CI: la cambia
#                 l'aggiornamento del sabato quando Debian pubblica correzioni, cosi' il server ricostruisce
#                 l'immagine (con la cache terrebbe i pacchetti vecchi). Non a mano.
#   APT_PACKAGES  pacchetti Debian aggiuntivi: osm2pgsql e osmium-tool per importare lo stradario OSM in PostGIS
#                 (segnalazioni/importa_osm.py)
#   PREPARE       comando eseguito dopo l'installazione (es. scaricare modelli che altrimenti l'app scaricherebbe
#                 al primo avvio: il container gira in sola lettura)
# apt-get upgrade: le correzioni di Debian uscite dopo l'immagine Python.
# Dipendenze: prima requirements.lock (tutte le librerie con le versioni esatte e le impronte: con
# --require-hashes pip installa esattamente i file provati dalla CI; lo rifa' ogni sabato l'aggiornamento
# automatico da requirements.txt), poi requirements.txt: una libreria aggiunta li' entra subito
# (ultima versione) e un minimo alzato a mano (correzione urgente, guida §9) sostituisce la versione del lock; il
# sabato dopo finiscono nel lock. pip check ferma la build se le versioni sono incompatibili.
# requirements.txt solo con pacchetti binari (--only-binary, dal 15/12/2026): una libreria che il lock non ha
# non arriva mai da un pacchetto sorgente, che eseguirebbe codice durante la build.
# Prima di aggiungere una libreria con parti compilate controlla su PyPI che esista per la Python dell'immagine e
# manylinux aarch64: nell'immagine non c'e' il compilatore (e l'aggiornamento cerca solo pacchetti binari).
# Gira come utente non privilegiato "app" (uid/gid 10001), lo stesso che impone il server.
ARG PYTHON=python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
FROM ${PYTHON}

ARG APT_PACKAGES="osm2pgsql osmium-tool"
ARG PREPARE=""
ARG PACCHETTI_DEBIAN=aa88477e0d60f589

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata ${APT_PACKAGES} \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin app

COPY requirements.txt requirements.lock /tmp/req/
RUN python -m venv /opt/venv \
 && pip install --require-hashes -r /tmp/req/requirements.lock \
 && pip install --only-binary :all: -r /tmp/req/requirements.txt \
 && pip check \
 && rm -rf /tmp/req \
 && if [ -n "$PREPARE" ]; then sh -c "$PREPARE"; fi

WORKDIR /app
USER app
