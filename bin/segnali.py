#!/usr/bin/env python3
"""Segnali della strategia WMA 40/60 + RSI 14 sulle watchlist del conto eToro, in sola lettura.

La regola ( strategia-wma-crossover-40-60.pine, v5.0 del 28/10/2024 ):
- entrata: la WMA 40 incrocia sopra la WMA 60 e, entro 5 barre dall'incrocio, l'RSI 14 e' >= 50;
- uscita: la WMA 40 incrocia sotto la WMA 60, oppure l'RSI 14 resta sopra 75 per piu' di 5 barre
  consecutive dall'apertura della posizione.

Candele giornaliere da `execute-read` ( solo rotte GET ), liste da `get-my-watchlists`, posizioni
da `get-my-positions-and-orders`. La candela del giorno UTC in corso e' incompleta e si scarta.
Il risultato e' meccanico: non e' una raccomandazione.

Le uscite si dividono in due: le nuove, scattate dopo l'ultima barra del giro precedente ( di un altro
giorno ), e le posizioni gia' oltre un'uscita piu' vecchia. Il punto del giro sta in `--stato`; al
primo giro, o con `--dal`, conta come nuova solo l'uscita scattata da quella data ( o sull'ultima barra ).

    segnali.py [--conto real|demo] [--watchlist NOME ...] [--report FILE] [--cache DIR] [--dal AAAA-MM-GG]
"""
import argparse
import datetime as dt
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import etoro_mcp  # noqa: E402

WMA_VELOCE = 40
WMA_LENTA = 60
RSI_PERIODO = 14
RSI_SOGLIA_ENTRATA = 50.0
BARRE_MAX_DOPO_CROSSOVER = 5   # finestra di 6 barre: dalla 0 alla 5 incluse
RSI_SOGLIA_USCITA = 75.0
RSI_BARRE_USCITA = 5           # l'uscita scatta alla sesta barra consecutiva sopra soglia
CANDELE = 150
PAUSA = 1.0                    # secondi fra due chiamate: la quota e' di 60 al minuto
RIGA_FISSA = "*Risultato meccanico delle regole di Fabio, non una raccomandazione.*"


# ------------------------------------------------------------ indicatori, come Pine

def wma(valori, periodo):
    """ta.wma: pesi 1..periodo, il piu' recente pesa di piu'."""
    if len(valori) < periodo:
        return None
    pesi = range(1, periodo + 1)
    return sum(v * p for v, p in zip(valori[-periodo:], pesi)) / sum(pesi)


def serie_wma(valori, periodo):
    return [wma(valori[:i + 1], periodo) for i in range(len(valori))]


def serie_rsi(valori, periodo=RSI_PERIODO):
    """ta.rsi: RSI di Wilder, media esponenziale con alpha = 1/periodo."""
    out = [None] * len(valori)
    if len(valori) <= periodo:
        return out
    g = [max(valori[i] - valori[i - 1], 0.0) for i in range(1, len(valori))]
    p = [max(valori[i - 1] - valori[i], 0.0) for i in range(1, len(valori))]
    mg, mp = sum(g[:periodo]) / periodo, sum(p[:periodo]) / periodo
    out[periodo] = 100.0 if mp == 0 else 100 - 100 / (1 + mg / mp)
    for i in range(periodo, len(g)):
        mg = (mg * (periodo - 1) + g[i]) / periodo
        mp = (mp * (periodo - 1) + p[i]) / periodo
        out[i + 1] = 100.0 if mp == 0 else 100 - 100 / (1 + mg / mp)
    return out


def valuta(serie, aperta_dal=None):
    """Applica la regola a una serie di candele, dalla piu' vecchia. None se i dati non bastano.

    Con `aperta_dal` ( AAAA-MM-GG ) cerca anche le uscite scattate da quel giorno in poi: il primo
    incrocio sotto e la sesta barra consecutiva con RSI sopra 75, barra per barra.
    """
    chiusure = [c["close"] for c in serie]
    if len(chiusure) < WMA_LENTA + BARRE_MAX_DOPO_CROSSOVER + 2:
        return None
    veloce, lenta, rsi = serie_wma(chiusure, WMA_VELOCE), serie_wma(chiusure, WMA_LENTA), serie_rsi(chiusure)
    data = [c["fromDate"][:10] for c in serie]

    barre_dal_cross, data_cross = None, None
    rsi_alto, uscita_cross, uscita_rsi = 0, None, None
    for i in range(1, len(chiusure)):
        if None in (veloce[i], lenta[i], veloce[i - 1], lenta[i - 1]):
            continue
        if veloce[i - 1] <= lenta[i - 1] and veloce[i] > lenta[i]:
            barre_dal_cross, data_cross = 0, data[i]
        elif barre_dal_cross is not None:
            barre_dal_cross += 1
            if barre_dal_cross > BARRE_MAX_DOPO_CROSSOVER:
                barre_dal_cross, data_cross = None, None
        if aperta_dal is None or data[i] < aperta_dal:
            continue
        # da qui in poi la posizione e' aperta: si cercano le uscite, la prima che scatta
        if uscita_cross is None and veloce[i - 1] >= lenta[i - 1] and veloce[i] < lenta[i]:
            uscita_cross = data[i]
        rsi_alto = rsi_alto + 1 if rsi[i] is not None and rsi[i] > RSI_SOGLIA_USCITA else 0
        if uscita_rsi is None and rsi_alto > RSI_BARRE_USCITA:
            uscita_rsi = data[i]

    u = len(chiusure) - 1
    if None in (veloce[u], lenta[u], rsi[u]):
        return None
    return {
        "data": data[u], "chiusura": chiusure[u], "wma_veloce": veloce[u], "wma_lenta": lenta[u],
        "rsi": rsi[u], "barre_dal_cross": barre_dal_cross, "data_cross": data_cross,
        "entrata": barre_dal_cross is not None and rsi[u] >= RSI_SOGLIA_ENTRATA,
        "in_finestra": barre_dal_cross is not None and rsi[u] < RSI_SOGLIA_ENTRATA,
        "uscita_crossunder": uscita_cross, "uscita_rsi": uscita_rsi, "barre_rsi_alto": rsi_alto,
    }


# ------------------------------------------------------------ lettura dal conto

def candele(instrument_id, cache):
    """Candele giornaliere chiuse, dalla piu' vecchia. Cache per strumento e giorno UTC."""
    oggi = dt.datetime.now(dt.timezone.utc).date().isoformat()
    f = cache / f"{instrument_id}-{oggi}.json"
    if f.is_file():
        return json.loads(f.read_text()), False
    d = etoro_mcp.chiama("execute-read", {
        "path": f"/api/v1/market-data/instruments/{instrument_id}/history/candles/desc/OneDay/{CANDELE + 1}"})
    corpo = d.get("body", d)
    if isinstance(corpo, str):
        corpo = json.loads(corpo)
    gruppi = corpo.get("candles") or []
    serie = gruppi[0].get("candles", []) if gruppi else []
    serie = sorted((c for c in serie if c["fromDate"][:10] < oggi), key=lambda c: c["fromDate"])
    cache.mkdir(parents=True, exist_ok=True)
    for vecchio in cache.glob(f"{instrument_id}-*.json"):
        vecchio.unlink()
    f.write_text(json.dumps(serie))
    return serie, True


def watchlist(nomi):
    """Strumenti delle watchlist: per nome, oppure tutte le Static che contengono strumenti."""
    d = etoro_mcp.chiama("get-my-watchlists", {})
    liste = (d.get("watchlists") or {}).get("watchlists") or []
    scelte = [w for w in liste if w["name"] in nomi] if nomi else \
        [w for w in liste if w.get("watchlistType") == "Static"]
    if nomi:
        mancanti = set(nomi) - {w["name"] for w in scelte}
        if mancanti:
            raise SystemExit(f"watchlist non trovate: {', '.join(sorted(mancanti))}")
    strumenti = {}
    for w in scelte:
        if (w.get("totalItems") or 0) > len(w.get("items") or []):
            print(f"⚠ {w['name']}: lette {len(w['items'])} voci su {w['totalItems']}", file=sys.stderr)
        for it in w.get("items") or []:
            if it.get("itemType") != "Instrument":
                continue
            m = it.get("market") or {}
            strumenti.setdefault(int(it["itemId"]), {
                "simbolo": m.get("symbolName"), "nome": m.get("displayName"), "liste": []})
            strumenti[int(it["itemId"])]["liste"].append(w["name"])
    return strumenti


def posizioni(conto):
    """Posizioni dirette in acquisto, per strumento: la data della prima apertura."""
    d = etoro_mcp.chiama("get-my-positions-and-orders",
                         {"account": conto, "scope": "all", "detail": "full", "includeOrders": False})
    if not d.get("page", {}).get("complete", False):
        raise SystemExit("lettura delle posizioni incompleta: il server ha paginato")
    per = {}
    for p in (d.get("direct") or {}).get("positions", []):
        if str(p.get("direction", "")).lower() not in ("buy", "long"):
            continue
        m = p.get("market") or {}
        i = int(m.get("instrumentId"))
        quando = (p.get("openTime") or "")[:10]
        r = per.setdefault(i, {"simbolo": m.get("symbol"), "nome": m.get("name"), "aperta_dal": quando})
        r["aperta_dal"] = min(r["aperta_dal"], quando)
    return per


# ------------------------------------------------------------ report

def fmt(v):
    if v is None:
        return "-"
    return f"{v:,.{2 if abs(v) >= 1 else 4}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def prima_uscita(e):
    return min(filter(None, [e["uscita_crossunder"], e["uscita_rsi"]]), default=None)


def soglia_nuove(stato_file, oggi):
    """Ritorna ( soglia, stato da salvare ): nuova e' l'uscita con data > soglia."""
    stato = json.loads(stato_file.read_text()) if stato_file.exists() else {}
    if stato.get("giorno") == oggi:          # secondo giro dello stesso giorno: stessa soglia
        precedente = stato.get("precedente")
    else:
        precedente = stato.get("ultima_barra")
    return precedente, {"giorno": oggi, "precedente": precedente}


def motivo(v):
    return "; ".join(filter(None, [
        v["e"]["uscita_crossunder"] and f"WMA 40 sotto la 60 il {v['e']['uscita_crossunder']}",
        v["e"]["uscita_rsi"] and f"RSI sopra 75 per 6 barre, scattata il {v['e']['uscita_rsi']}"]))


def report(conto, esiti, saltati, quando, e_nuova, spiega_soglia):
    righe = [f"# Segnali WMA 40/60 + RSI 14 — {quando}", "",
             f"Conto **trading--{conto}**. Candele giornaliere chiuse; ultima barra = giorno prima di oggi UTC.",
             "", RIGA_FISSA, ""]

    def tabella(titolo, voci, colonne):
        righe.append(f"## {titolo} ( {len(voci)} )")
        righe.append("")
        if not voci:
            righe.extend(["nessuna", ""])
            return
        righe.append("| " + " | ".join(c for c, _ in colonne) + " |")
        righe.append("|" + "---|" * len(colonne))
        for v in voci:
            righe.append("| " + " | ".join(str(f(v)) for _, f in colonne) + " |")
        righe.append("")

    base = [("simbolo", lambda v: v["simbolo"]), ("nome", lambda v: v["nome"]),
            ("ultima barra", lambda v: v["e"]["data"]), ("chiusura", lambda v: fmt(v["e"]["chiusura"])),
            ("RSI", lambda v: fmt(v["e"]["rsi"]))]
    aperte = [v for v in esiti if v.get("aperta_dal")]
    uscite = [v for v in aperte if prima_uscita(v["e"])]
    nuove = [v for v in uscite if e_nuova(v)]
    righe.extend([f"Uscite nuove: {spiega_soglia}.", ""])
    tabella("Uscite secondo la regola, nuove", nuove, base + [
        ("aperta dal", lambda v: v["aperta_dal"]), ("motivo", motivo)])
    entrate = [v for v in esiti if v["e"]["entrata"]]
    tabella("Entrate secondo la regola", entrate, base + [
        ("incrocio", lambda v: f"{v['e']['data_cross']} ( barra {v['e']['barre_dal_cross']} di 5 )"),
        ("già in portafoglio", lambda v: "sì" if v.get("aperta_dal") else "no"),
        ("liste", lambda v: ", ".join(v.get("liste", [])))])
    finestra = [v for v in esiti if v["e"]["in_finestra"]]
    tabella("In finestra ( incrocio fatto, RSI sotto 50 )", finestra, base + [
        ("incrocio", lambda v: f"{v['e']['data_cross']} ( barra {v['e']['barre_dal_cross']} di 5 )")])
    vecchie = sorted((v for v in uscite if v not in nuove), key=lambda v: prima_uscita(v["e"]))
    righe.append(f"## Posizioni già oltre un'uscita precedente ( {len(vecchie)} )")
    righe.append("")
    righe.extend([f"- {v['simbolo']} ( aperta dal {v['aperta_dal']} ): {motivo(v)}" for v in vecchie] or ["nessuna"])
    righe.append("")
    tabella("Posizioni aperte senza uscita", [v for v in aperte if v not in uscite], base + [
        ("aperta dal", lambda v: v["aperta_dal"]),
        ("barre RSI > 75", lambda v: v["e"]["barre_rsi_alto"])])
    if saltati:
        righe += [f"## Saltati ( {len(saltati)} )", ""] + [f"- {s}" for s in saltati] + [""]
    righe += [RIGA_FISSA, ""]
    return "\n".join(righe)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--conto", choices=["real", "demo"], default="real")
    ap.add_argument("--watchlist", action="append", default=[], help="nome di una watchlist, ripetibile")
    ap.add_argument("--report", type=pathlib.Path, help="scrive qui il report in markdown")
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path.home() / ".cache" / "trading-assistito" / "candele")
    ap.add_argument("--stato", type=pathlib.Path,
                    default=pathlib.Path.home() / ".local" / "state" / "trading-assistito",
                    help="cartella dove si ricorda l'ultima barra del giro precedente")
    ap.add_argument("--dal", help="AAAA-MM-GG: conta come nuova ogni uscita da questa data, invece che dal giro prima")
    ap.add_argument("--limite", type=int, help="solo i primi N strumenti ( per le prove )")
    a = ap.parse_args()

    print(f"conto trading--{a.conto}, sola lettura", file=sys.stderr)
    strumenti = watchlist(a.watchlist)
    aperte = posizioni(a.conto)
    for i, p in aperte.items():
        s = strumenti.setdefault(i, {"simbolo": p["simbolo"], "nome": p["nome"], "liste": []})
        s["aperta_dal"] = p["aperta_dal"]
    ids = list(strumenti)[:a.limite] if a.limite else list(strumenti)
    print(f"{len(ids)} strumenti, {len(aperte)} in portafoglio", file=sys.stderr)

    esiti, saltati = [], []
    for n, i in enumerate(ids, 1):
        s = strumenti[i]
        try:
            serie, dalla_rete = candele(i, a.cache)
        except SystemExit as e:
            saltati.append(f"{s['simbolo']} ( {i} ): {e}")
            dalla_rete = True
            serie = None
        if serie is not None:
            e = valuta(serie, s.get("aperta_dal"))
            if e is None:
                saltati.append(f"{s['simbolo']} ( {i} ): candele insufficienti ( {len(serie)} )")
            else:
                esiti.append({**s, "id": i, "e": e})
        if n % 20 == 0:
            print(f"  {n}/{len(ids)}", file=sys.stderr)
        if dalla_rete:
            time.sleep(PAUSA)

    oggi = dt.date.today().isoformat()
    stato_file = a.stato / f"segnali-{a.conto}.json"
    precedente, stato = soglia_nuove(stato_file, oggi)
    ultima = max((v["e"]["data"] for v in esiti), default=None)
    if a.dal:
        spiega, e_nuova = f"scattate dal {a.dal}", lambda v: prima_uscita(v["e"]) >= a.dal
    elif precedente:
        spiega, e_nuova = f"scattate dopo il {precedente}, ultima barra del giro prima", \
            lambda v: prima_uscita(v["e"]) > precedente
    else:
        spiega, e_nuova = "primo giro, solo quelle scattate sull'ultima barra", \
            lambda v: prima_uscita(v["e"]) >= v["e"]["data"]
    testo = report(a.conto, esiti, saltati, oggi, e_nuova, spiega)
    if not a.limite and ultima:              # un giro di prova non sposta il punto
        a.stato.mkdir(parents=True, exist_ok=True)
        stato_file.write_text(json.dumps({**stato, "ultima_barra": ultima}))
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_text(testo)
        print(f"report in {a.report}", file=sys.stderr)
    print(testo)


if __name__ == "__main__":
    main()
