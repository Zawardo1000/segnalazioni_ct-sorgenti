"""Sicurezza dell'app web: intestazioni su TUTTE le risposte, chiave di accesso, limiti di frequenza e di dimensione.

Questi controlli valgono anche senza nginx: dentro il server le altre app arrivano alla porta direttamente (rete
fastapi_default). nginx aggiunge HTTPS, i percorsi ammessi e il limite per IP.

La pagina carica solo file propri (Leaflet è in static/vendor) e le tessere della mappa da tile.openstreetmap.org.
Referrer-Policy: le regole d'uso delle tessere di OpenStreetMap chiedono un Referer valido, quindi si manda l'origine.
Le pagine non devono restringerla (niente <meta name="referrer" content="no-referrer">): senza Referer OSM risponde a
ogni tessera con l'immagine "403 Access blocked" (successo il 15/11/2026 su /s e /gestione). Il codice privato del link
sta nel frammento (#...), che nel Referer non va mai; verso altri siti va comunque solo l'origine.
"""

import hmac
import threading
import time
from collections import deque

from fastapi import Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CSP = (
    "default-src 'self'; img-src 'self' data: blob: https://tile.openstreetmap.org; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
COMMON = {
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"permissions-policy": b"geolocation=(self), camera=(self), microphone=()",
    b"content-security-policy": CSP.encode(),
    b"x-robots-tag": b"noindex, nofollow, noarchive",
}


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        extra = dict(COMMON)
        # API: mai in cache; pagina e file: si ricontrollano a ogni apertura (prove frequenti, niente versioni vecchie)
        extra[b"cache-control"] = b"no-store" if scope["path"].startswith("/api/") else b"no-cache"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in extra]
                message["headers"] = headers + list(extra.items())
            await send(message)

        await self.app(scope, receive, send_with_headers)


class _CorpoTroppoGrande(Exception):
    pass


class LimiteCorpoMiddleware:
    """Rifiuta con 413 i corpi delle richieste oltre max_bytes, dichiarati o letti, prima che arrivino all'app.

    eccezioni: {(metodo, percorso): limite} per le poche richieste che portano un file (l'invio della foto).
    """

    def __init__(self, app: ASGIApp, max_bytes: int, eccezioni: dict[tuple[str, str], int] | None = None):
        self.app = app
        self.max_bytes = max_bytes
        self.eccezioni = eccezioni or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        massimo = self.eccezioni.get((scope.get("method", ""), scope.get("path", "")), self.max_bytes)
        troppo = JSONResponse({"detail": "richiesta troppo grande"}, status_code=413)
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    if int(v) > massimo:
                        return await troppo(scope, receive, send)
                except ValueError:
                    return await JSONResponse({"detail": "Content-Length non valido"}, status_code=400)(
                        scope, receive, send
                    )
        letti = 0

        async def receive_limitato() -> Message:
            nonlocal letti
            msg = await receive()
            if msg["type"] == "http.request":
                letti += len(msg.get("body", b""))
                if letti > massimo:
                    raise _CorpoTroppoGrande
            return msg

        try:
            await self.app(scope, receive_limitato, send)
        except _CorpoTroppoGrande:
            await troppo(scope, receive, send)


class LimiteAlMinuto:
    """Al massimo n eventi negli ultimi 60 secondi, per tutto il servizio (un solo processo): un tetto alle richieste
    verso il database anche se il limite per IP di nginx non basta (molti IP, o chiamate dall'interno del server)."""

    def __init__(self, n: int):
        self.n = n
        self._tempi: deque[float] = deque()
        self._lock = threading.Lock()

    def consenti(self) -> bool:
        ora = time.monotonic()
        with self._lock:
            while self._tempi and ora - self._tempi[0] > 60:
                self._tempi.popleft()
            if len(self._tempi) >= self.n:
                return False
            self._tempi.append(ora)
            return True


class LimitePerChiave:
    """Al massimo n eventi negli ultimi 60 secondi per chiave (l'IP del client): uno solo non esaurisce il tetto di
    tutto il servizio (LimiteAlMinuto). Le chiavi senza eventi nell'ultimo minuto si tolgono quando se ne sono
    accumulate MAX_CHIAVI; se sono tutte attive, una chiave nuova aspetta (resta il tetto generale)."""

    MAX_CHIAVI = 10_000

    def __init__(self, n: int):
        self.n = n
        self._tempi: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def consenti(self, chiave: str) -> bool:
        ora = time.monotonic()
        with self._lock:
            tempi = self._tempi.get(chiave)
            if tempi is None:
                if len(self._tempi) >= self.MAX_CHIAVI:
                    for k in [k for k, t in self._tempi.items() if ora - t[-1] > 60]:
                        del self._tempi[k]
                    if len(self._tempi) >= self.MAX_CHIAVI:
                        return False
                tempi = self._tempi[chiave] = deque()
            while tempi and ora - tempi[0] > 60:
                tempi.popleft()
            if len(tempi) >= self.n:
                return False
            tempi.append(ora)
            return True


def ip_client(request: Request) -> str:
    """L'IP vero del client: nginx scrive sempre X-Real-IP (quello mandato dal client lo sovrascrive). Dall'interno
    del server, senza nginx, l'header lo sceglie chi chiama: il limite per IP vale poco, resta il tetto generale."""
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


def richiedi_chiave(request: Request, x_chiave: str | None = Header(default=None)) -> None:
    attesa = request.app.state.settings.chiave_accesso.get_secret_value().encode()
    if not x_chiave or not hmac.compare_digest(x_chiave.encode(), attesa):
        raise HTTPException(status_code=401, detail="chiave di accesso mancante o sbagliata")
