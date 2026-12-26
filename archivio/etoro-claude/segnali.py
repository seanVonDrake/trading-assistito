#!/usr/bin/env python3
"""Cerca i segnali della strategia WMA 40/60 + RSI sui titoli in watchlist.

Replica la logica di `tradingview/strategia-wma-crossover-40-60.pine` su candele
giornaliere prese dall'API di eToro, e stampa:

  - ENTRATE: titoli in watchlist (che quindi non sono in portafoglio) dove la condizione long
    e' soddisfatta oggi;
  - IN FINESTRA: crossover avvenuto da poco ma RSI ancora sotto soglia — la
    condizione puo' scattare nei prossimi giorni;
  - USCITE: titoli in portafoglio dove scatterebbe la condizione di chiusura.

Non piazza nessun ordine e non tocca il conto: legge e basta.

Serve una API key di eToro (l'OAuth di Claude Code vale solo dentro Claude Code):

    mkdir -p ~/.config/etoro && chmod 700 ~/.config/etoro
    # la chiave utente in ~/.config/etoro/user-key   (permessi 600)
    # la chiave applicazione in ~/.config/etoro/api-key  (permessi 600)

In alternativa le variabili d'ambiente ETORO_USER_KEY e ETORO_API_KEY.

Uso:
    python3 segnali.py                # tutte e due le watchlist
    python3 segnali.py --lista alta   # solo alta priorita'
    python3 segnali.py --cache-ore 6  # riusa le candele scaricate da meno di 6 ore
"""

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

BASE = "https://public-api.etoro.com/api/v1"
QUI = pathlib.Path(__file__).resolve().parent
CACHE = QUI / "cache"

# I parametri della strategia, gli stessi del Pine su TradingView.
WMA_VELOCE = 40
WMA_LENTA = 60
RSI_PERIODO = 14
RSI_SOGLIA_ENTRATA = 50.0
BARRE_MAX_DOPO_CROSSOVER = 5   # la finestra effettiva e' di 6 barre: da 0 a 5 incluse
RSI_SOGLIA_USCITA = 75.0
RSI_BARRE_USCITA = 5           # l'uscita scatta alla sesta barra sopra soglia

# Quante candele servono: WMA lenta + finestra + margine per far assestare l'RSI.
CANDELE = 150

WATCHLIST = {
    "alta": "ID-DELLA-TUA-WATCHLIST-ALTA",
    "bassa": "ID-DELLA-TUA-WATCHLIST-BASSA",
}


# ---------------------------------------------------------------- chiamate API

def _chiave(nome_file, nome_var):
    val = os.environ.get(nome_var)
    if val:
        return val.strip()
    percorso = pathlib.Path.home() / ".config" / "etoro" / nome_file
    if percorso.exists():
        return percorso.read_text().strip()
    sys.exit(
        f"Manca la chiave: né la variabile {nome_var} né il file {percorso}.\n"
        "Le chiavi si generano nelle impostazioni dell'account eToro (serve account verificato)."
    )


def chiama(percorso, query=None, tentativi=3, versione="v1"):
    """GET sull'API pubblica, con attesa e ritentativo sul 429."""
    url = BASE.replace("/api/v1", f"/api/{versione}") + percorso
    if query:
        url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(url, headers={
        "x-user-key": _chiave("user-key", "ETORO_USER_KEY"),
        "x-api-key": _chiave("api-key", "ETORO_API_KEY"),
        "x-request-id": str(uuid.uuid4()),
        "Accept": "application/json",
        # Senza uno User-Agent esplicito Cloudflare blocca quello di urllib con un 403
        # (errore 1010): non c'entrano le chiavi, e' il filtro sul browser.
        "User-Agent": "etoro-claude/1.0",
    })
    for tentativo in range(tentativi):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativo < tentativi - 1:
                attesa = int(e.headers.get("Retry-After", 60))
                print(f"  quota esaurita, aspetto {attesa}s...", file=sys.stderr)
                time.sleep(attesa)
                continue
            raise
    return None


def candele(instrument_id, cache_ore):
    """Candele giornaliere, dalla piu' vecchia alla piu' recente. Usa la cache su disco."""
    CACHE.mkdir(exist_ok=True)
    f = CACHE / f"{instrument_id}.json"
    if f.exists() and cache_ore > 0:
        eta = (time.time() - f.stat().st_mtime) / 3600
        if eta < cache_ore:
            return json.loads(f.read_text())

    d = chiama(f"/market-data/instruments/{instrument_id}/history/candles/desc/OneDay/{CANDELE}")
    gruppi = (d or {}).get("candles") or []
    if not gruppi:
        return []
    # L'API le restituisce dalla piu' recente: le rigiro.
    serie = list(reversed(gruppi[0].get("candles") or []))
    f.write_text(json.dumps(serie))
    return serie


# ------------------------------------------------------------ calcolo indicatori

def wma(valori, periodo):
    """Media mobile ponderata, come ta.wma di Pine: peso 1..periodo, il piu' recente pesa di piu'."""
    if len(valori) < periodo:
        return None
    finestra = valori[-periodo:]
    pesi = range(1, periodo + 1)
    return sum(v * p for v, p in zip(finestra, pesi)) / sum(pesi)


def serie_wma(valori, periodo):
    """La WMA calcolata su ogni barra (None finche' non ci sono abbastanza dati)."""
    return [wma(valori[:i + 1], periodo) for i in range(len(valori))]


def serie_rsi(valori, periodo=RSI_PERIODO):
    """RSI di Wilder, come ta.rsi di Pine: media esponenziale con alpha = 1/periodo."""
    out = [None] * len(valori)
    if len(valori) <= periodo:
        return out
    guadagni, perdite = [], []
    for i in range(1, len(valori)):
        delta = valori[i] - valori[i - 1]
        guadagni.append(max(delta, 0.0))
        perdite.append(max(-delta, 0.0))
    # Primo valore: media semplice sulle prime `periodo` variazioni.
    mg = sum(guadagni[:periodo]) / periodo
    mp = sum(perdite[:periodo]) / periodo
    out[periodo] = 100.0 if mp == 0 else 100 - 100 / (1 + mg / mp)
    for i in range(periodo, len(guadagni)):
        mg = (mg * (periodo - 1) + guadagni[i]) / periodo
        mp = (mp * (periodo - 1) + perdite[i]) / periodo
        out[i + 1] = 100.0 if mp == 0 else 100 - 100 / (1 + mg / mp)
    return out


def valuta(serie, aperta_dal=None):
    """Applica la strategia a una serie di candele. Restituisce None se i dati non bastano.

    `aperta_dal` (YYYY-MM-DD) e' la data di apertura della posizione: da li' parte il conteggio
    delle barre con RSI sopra la soglia di uscita, come fa il Pine dall'apertura del trade.
    Senza, il conteggio parte dall'inizio della serie.
    """
    chiusure = [c["close"] for c in serie]
    if len(chiusure) < WMA_LENTA + BARRE_MAX_DOPO_CROSSOVER + 2:
        return None

    veloce = serie_wma(chiusure, WMA_VELOCE)
    lenta = serie_wma(chiusure, WMA_LENTA)
    rsi = serie_rsi(chiusure)

    # Ricostruisco bars_since_crossover barra per barra, come fa il Pine.
    barre_dal_cross = None
    barre_rsi_alto = 0
    data_cross = None
    for i in range(1, len(chiusure)):
        if None in (veloce[i], lenta[i], veloce[i - 1], lenta[i - 1]):
            continue
        crossover = veloce[i - 1] <= lenta[i - 1] and veloce[i] > lenta[i]
        if crossover:
            barre_dal_cross = 0
            data_cross = serie[i]["fromDate"][:10]
        elif barre_dal_cross is not None:
            barre_dal_cross += 1
            if barre_dal_cross > BARRE_MAX_DOPO_CROSSOVER:
                barre_dal_cross = None
                data_cross = None
        # Conteggio delle barre consecutive con RSI sopra la soglia di uscita, dall'apertura
        # della posizione in poi (come il Pine, che conta solo mentre il trade e' aperto).
        if aperta_dal and serie[i]["fromDate"][:10] < aperta_dal:
            continue
        if rsi[i] is not None and rsi[i] > RSI_SOGLIA_USCITA:
            barre_rsi_alto += 1
        else:
            barre_rsi_alto = 0

    u = len(chiusure) - 1
    if None in (veloce[u], lenta[u], rsi[u]):
        return None

    crossunder = (veloce[u - 1] >= lenta[u - 1] and veloce[u] < lenta[u])

    return {
        "chiusura": chiusure[u],
        "data": serie[u]["fromDate"][:10],
        "wma_veloce": veloce[u],
        "wma_lenta": lenta[u],
        "rsi": rsi[u],
        "barre_dal_cross": barre_dal_cross,
        "data_cross": data_cross,
        "entrata": barre_dal_cross is not None and rsi[u] >= RSI_SOGLIA_ENTRATA,
        "in_finestra": barre_dal_cross is not None and rsi[u] < RSI_SOGLIA_ENTRATA,
        "uscita_crossunder": crossunder,
        "uscita_rsi": barre_rsi_alto > RSI_BARRE_USCITA,
        "barre_rsi_alto": barre_rsi_alto,
    }


# ------------------------------------------------------------------- il grosso

def nomi_strumenti(ids):
    """Risolve gli instrumentId in (ticker, nome esteso), 100 alla volta."""
    fuori = {}
    ids = list(ids)
    for i in range(0, len(ids), 100):
        blocco = ids[i:i + 100]
        d = chiama("/market-data/instruments",
                   {"instrumentIds": ",".join(str(x) for x in blocco)}) or {}
        for x in d.get("instrumentDisplayDatas") or []:
            fuori[x["instrumentID"]] = (x.get("symbolFull") or str(x["instrumentID"]),
                                        x.get("instrumentDisplayName") or "")
    return fuori


def raccogli(nome, watchlist_id):
    """Gli strumenti di una watchlist. La rotta non restituisce i ticker: si risolvono a parte."""
    d = chiama(f"/watchlists/{watchlist_id}")
    liste = (d or {}).get("watchlists") or []
    if not liste:
        return []
    ids = [it["itemId"] for it in liste[0].get("items") or [] if it.get("itemType") == "Instrument"]
    nomi = nomi_strumenti(ids)
    return [(i, nomi.get(i, (str(i), ""))[0]) for i in ids]


def portafoglio():
    """Strumenti in portafoglio: (instrumentId, symbol, data di apertura della posizione piu' vecchia)."""
    d = chiama("/trading/info/instrument-breakdown", versione="v2") or {}
    out = []
    for s in d.get("instruments") or []:
        aperture = [p.get("openTime", "")[:10] for p in s.get("positions") or [] if p.get("openTime")]
        out.append((s["instrumentId"], s.get("symbol") or str(s["instrumentId"]),
                    min(aperture) if aperture else None))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lista", choices=["alta", "bassa", "tutte"], default="tutte")
    ap.add_argument("--cache-ore", type=float, default=12,
                    help="riusa le candele piu' recenti di N ore (0 = scarica sempre)")
    ap.add_argument("--solo-watchlist", action="store_true",
                    help="salta il controllo delle uscite sui titoli in portafoglio")
    ap.add_argument("--report", action="store_true",
                    help="salva anche un report markdown datato in segnali/")
    args = ap.parse_args()

    nomi = ["alta", "bassa"] if args.lista == "tutte" else [args.lista]
    titoli = []
    for n in nomi:
        titoli += raccogli(n, WATCHLIST[n])
    # Un titolo puo' stare in una sola lista, ma non si sa mai.
    visti, unici = set(), []
    for iid, sym in titoli:
        if iid not in visti:
            visti.add(iid)
            unici.append((iid, sym))

    print(f"{len(unici)} titoli da controllare sulle watchlist ({', '.join(nomi)}).", file=sys.stderr)

    entrate, in_finestra, saltati = [], [], []
    for n, (iid, sym) in enumerate(unici, 1):
        try:
            serie = candele(iid, args.cache_ore)
            r = valuta(serie) if serie else None
        except Exception as e:                      # un titolo rotto non ferma il giro
            saltati.append((sym, str(e)))
            continue
        if r is None:
            saltati.append((sym, "storico insufficiente"))
            continue
        r["symbol"] = sym
        r["instrumentId"] = iid
        if r["entrata"]:
            entrate.append(r)
        elif r["in_finestra"]:
            in_finestra.append(r)
        if n % 20 == 0:
            print(f"  {n}/{len(unici)}...", file=sys.stderr)
        time.sleep(0.5)                             # 120 richieste/60s: mezzo secondo basta

    # Le uscite riguardano i titoli in portafoglio, che nelle watchlist non ci sono.
    uscite = []
    if not args.solo_watchlist:
        posizioni = portafoglio()
        print(f"{len(posizioni)} titoli in portafoglio da controllare per le uscite.", file=sys.stderr)
        for iid, sym, aperta_dal in posizioni:
            try:
                serie = candele(iid, args.cache_ore)
                r = valuta(serie, aperta_dal) if serie else None
            except Exception as e:
                saltati.append((sym, str(e)))
                continue
            if r is None:
                saltati.append((sym, "storico insufficiente"))
                continue
            if r["uscita_crossunder"] or r["uscita_rsi"]:
                r["symbol"] = sym
                r["motivo"] = ("WMA40 sotto WMA60" if r["uscita_crossunder"]
                               else f"RSI sopra {RSI_SOGLIA_USCITA:.0f} da {r['barre_rsi_alto']} sedute")
                uscite.append(r)
            time.sleep(0.5)

    righe = []
    righe.append(f"# Segnali WMA 40/60 + RSI — {datetime.now(timezone.utc):%d/%m/%Y}")
    righe.append("")
    righe.append(f"Timeframe giornaliero, {len(unici)} titoli in watchlist.")
    righe.append("")

    righe.append(f"## Entrate ({len(entrate)})")
    righe.append("")
    if entrate:
        righe.append("Crossover WMA40 sopra WMA60 nelle ultime 6 sedute e RSI gia' sopra 50.")
        righe.append("")
        for r in sorted(entrate, key=lambda x: -x["rsi"]):
            righe.append(f"- **{r['symbol']}** — crossover il {r['data_cross']} "
                         f"({r['barre_dal_cross']} sedute fa), RSI {r['rsi']:.1f}, "
                         f"chiusura {r['chiusura']:.4g}")
    else:
        righe.append("Nessuna.")
    righe.append("")

    righe.append(f"## In finestra ({len(in_finestra)})")
    righe.append("")
    if in_finestra:
        righe.append("Crossover avvenuto, RSI ancora sotto 50: puo' scattare nei prossimi giorni.")
        righe.append("")
        for r in sorted(in_finestra, key=lambda x: -x["rsi"]):
            resta = BARRE_MAX_DOPO_CROSSOVER - r["barre_dal_cross"]
            righe.append(f"- **{r['symbol']}** — crossover il {r['data_cross']}, "
                         f"RSI {r['rsi']:.1f}, restano {resta} sedute")
    else:
        righe.append("Nessuna.")
    righe.append("")

    if not args.solo_watchlist:
        righe.append(f"## Uscite ({len(uscite)})")
        righe.append("")
        if uscite:
            righe.append("Titoli in portafoglio dove la strategia chiuderebbe la posizione.")
            righe.append("")
            for r in uscite:
                righe.append(f"- **{r['symbol']}** — {r['motivo']}, chiusura {r['chiusura']:.4g}")
        else:
            righe.append("Nessuna.")
        righe.append("")

    if saltati:
        righe.append(f"## Saltati ({len(saltati)})")
        righe.append("")
        for sym, motivo in saltati:
            righe.append(f"- {sym} — {motivo}")
        righe.append("")

    testo = "\n".join(righe)
    print(testo)

    if args.report:
        d = QUI / "segnali"
        d.mkdir(exist_ok=True)
        f = d / f"{datetime.now(timezone.utc):%Y-%m-%d}.md"
        f.write_text(testo + "\n")
        print(f"\nReport in {f}", file=sys.stderr)


if __name__ == "__main__":
    main()
