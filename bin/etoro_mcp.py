"""Client minimo, in sola lettura, del server MCP pubblico di eToro ( JSON-RPC su HTTP ).

Chiama solo gli strumenti di lettura elencati in LETTURA: gli altri vengono rifiutati qui,
prima di partire. La chiave utente si legge da ETORO_USER_KEY o da ~/.config/etoro/user-key.
"""
import json
import os
import pathlib
import urllib.request

URL = "https://mcp.public-api.etoro.com"
# identificativo pubblico dell'applicazione, dai docs di eToro: non e' un segreto
API_KEY = "sdgdskldFPLGfjHn1421dgnlxdGTbngdflg6290bRjslfihsjhSDsdgGHH25hjf"
LETTURA = {
    "get-my-profile-and-scopes",
    "get-my-portfolio-summary",
    "get-my-positions-and-orders",
    "get-my-balances",
    "get-my-trading-history",
    "get-my-watchlists",
    "execute-read",  # solo rotte GET, lo garantisce il server
}


def chiave_utente():
    k = os.environ.get("ETORO_USER_KEY", "").strip()
    if k:
        return k
    f = pathlib.Path.home() / ".config" / "etoro" / "user-key"
    if f.is_file():
        return f.read_text().strip()
    raise SystemExit("manca la chiave: ETORO_USER_KEY o ~/.config/etoro/user-key")


def chiama(strumento, argomenti=None):
    if strumento not in LETTURA:
        raise SystemExit(f"rifiutato: {strumento} non e' uno strumento di lettura")
    corpo = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": strumento, "arguments": argomenti or {}}}).encode()
    req = urllib.request.Request(URL, data=corpo, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "x-user-key": chiave_utente(),
        "x-api-key": API_KEY,
        # Cloudflare rifiuta lo user-agent di default di urllib ( errore 1010 )
        "User-Agent": "trading-assistito/0.1",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        testo = r.read().decode()
    # la risposta arriva come evento SSE ( "data: {...}" ) oppure come JSON semplice
    righe = [l[5:].strip() for l in testo.splitlines() if l.startswith("data:")]
    msg = json.loads(righe[-1] if righe else testo)
    if "error" in msg:
        raise SystemExit(f"errore MCP: {msg['error']}")
    dati = json.loads(msg["result"]["content"][0]["text"])
    if dati.get("error") or dati.get("statusCode") not in (200, None):
        raise SystemExit(f"errore da eToro ( {dati.get('statusCode')} ): {dati.get('error')}")
    return dati
