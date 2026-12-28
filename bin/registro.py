#!/usr/bin/env python3
"""Registro locale delle posizioni di un conto eToro, in SQLite. Solo lettura sul conto.

    registro.py aggiorna  [--conto real|demo]   legge il conto, salva la foto e aggiorna il registro
    registro.py confronta [--conto real|demo]   legge il conto e dice cosa e' cambiato, senza scrivere
    registro.py mostra    [--conto real|demo]   il registro com'e', raggruppato per strumento

Il database: --db, oppure $TRADING_ASSISTITO_DB, oppure ./dati/registro.sqlite.

Tre tabelle:
- letture   — una riga per lettura del conto: quando, totali;
- foto      — le posizioni come erano a ogni lettura ( storico completo, non si riscrive );
- posizioni — il registro: una riga per positionId, con quando e' stata vista la prima e
              l'ultima volta, e quando e' sparita dal conto ( chiusa ).
"""
import argparse
import datetime
import os
import pathlib
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import etoro_mcp  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS letture (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL, conto TEXT NOT NULL, valuta TEXT,
    totale NUMERIC, disponibile NUMERIC, investito NUMERIC, pnl NUMERIC,
    posizioni INTEGER, request_id TEXT
);
CREATE TABLE IF NOT EXISTS foto (
    lettura_id INTEGER NOT NULL REFERENCES letture(id),
    position_id INTEGER NOT NULL, instrument_id INTEGER, simbolo TEXT, nome TEXT,
    direzione TEXT, leva NUMERIC, aperta_il TEXT, prezzo_apertura NUMERIC, prezzo NUMERIC,
    unita NUMERIC, investito NUMERIC, pnl NUMERIC, stop_loss NUMERIC, take_profit NUMERIC,
    mirror_id INTEGER,
    PRIMARY KEY (lettura_id, position_id)
);
CREATE TABLE IF NOT EXISTS posizioni (
    position_id INTEGER PRIMARY KEY, conto TEXT NOT NULL,
    instrument_id INTEGER, simbolo TEXT, nome TEXT, direzione TEXT, leva NUMERIC,
    aperta_il TEXT, prezzo_apertura NUMERIC, unita NUMERIC, investito NUMERIC, mirror_id INTEGER,
    vista_prima TEXT NOT NULL, vista_ultima TEXT NOT NULL, sparita_il TEXT
);
"""

CAMPI = ("instrument_id", "simbolo", "nome", "direzione", "leva", "aperta_il",
         "prezzo_apertura", "unita", "investito", "mirror_id")


def percorso_db(arg):
    p = arg or os.environ.get("TRADING_ASSISTITO_DB") or "dati/registro.sqlite"
    p = pathlib.Path(p).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def apri(arg):
    db = sqlite3.connect(percorso_db(arg))
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def riga(p, mirror_id=None):
    m = p.get("market") or {}
    return {
        "position_id": p["positionId"], "instrument_id": m.get("instrumentId"),
        "simbolo": m.get("symbol"), "nome": m.get("name"), "direzione": p.get("direction"),
        "leva": p.get("leverage"), "aperta_il": p.get("openTime"), "prezzo_apertura": p.get("openRate"),
        "prezzo": p.get("currentRate"), "unita": p.get("units"), "investito": p.get("invested"),
        "pnl": p.get("pnl"), "stop_loss": p.get("stopLossRate"), "take_profit": p.get("takeProfitRate"),
        "mirror_id": mirror_id,
    }


def leggi_conto(conto):
    """Tutte le posizioni del conto in una chiamata, dirette e copiate, piu' i totali."""
    d = etoro_mcp.chiama("get-my-positions-and-orders",
                         {"account": conto, "scope": "all", "detail": "full", "includeOrders": False})
    if not d.get("page", {}).get("complete", False):
        raise SystemExit("lettura incompleta: il server ha paginato, non salvo una foto a meta'")
    righe = [riga(p) for p in (d.get("direct") or {}).get("positions", [])]
    for m in d.get("mirrors") or []:
        righe += [riga(p, m.get("mirrorId")) for p in m.get("positions", [])]
    s = etoro_mcp.chiama("get-my-portfolio-summary",
                         {"account": conto, "limit": 0, "includeOrders": False,
                          "includeCopiedTraders": False, "includeLogos": False})
    t = s.get("totals", {})
    testa = {"quando": d.get("timestamp"), "conto": conto, "valuta": d.get("accountCurrency"),
             "totale": t.get("totalValue"), "disponibile": t.get("availableCash"),
             "investito": t.get("usedMargin"), "pnl": t.get("unrealizedPnl"),
             "posizioni": len(righe), "request_id": d.get("xRequestId")}
    return testa, righe


def differenze(db, conto, righe):
    reg = {r["position_id"]: r for r in db.execute(
        "SELECT * FROM posizioni WHERE conto=? AND sparita_il IS NULL", (conto,))}
    ora = {r["position_id"]: r for r in righe}
    nuove = [ora[i] for i in ora if i not in reg]
    sparite = [reg[i] for i in reg if i not in ora]
    cambiate = []
    for i in ora.keys() & reg.keys():
        for c in ("unita", "investito"):
            a, b = reg[i][c], ora[i][c]
            if a is not None and b is not None and abs(float(a) - float(b)) > 1e-9:
                cambiate.append((ora[i], c, a, b))
    return reg, nuove, sparite, cambiate


def stampa_differenze(conto, testa, reg, nuove, sparite, cambiate):
    print(f"conto {conto} ( trading--{conto} ), lettura {testa['quando']}")
    print(f"  sul conto {testa['posizioni']} posizioni, nel registro {len(reg)} aperte")
    if not reg:
        print("  registro vuoto per questo conto: la prima lettura lo riempie")
        return
    if not (nuove or sparite or cambiate):
        print("  nessuna differenza: il registro coincide col conto")
    for r in nuove:
        print(f"  + nuova     {r['simbolo']:<10} id {r['position_id']}  aperta {r['aperta_il']}"
              f"  investito {r['investito']}  unita {r['unita']}")
    for r in sparite:
        print(f"  - sparita   {r['simbolo']:<10} id {r['position_id']}  aperta {r['aperta_il']}"
              f"  investito {r['investito']}  ( chiusa, o non piu' visibile )")
    for r, c, a, b in cambiate:
        print(f"  ~ cambiata  {r['simbolo']:<10} id {r['position_id']}  {c}: {a} -> {b}")


def cmd_confronta(a):
    db = apri(a.db)
    testa, righe = leggi_conto(a.conto)
    stampa_differenze(a.conto, testa, *differenze(db, a.conto, righe))


def cmd_aggiorna(a):
    db = apri(a.db)
    testa, righe = leggi_conto(a.conto)
    reg, nuove, sparite, cambiate = differenze(db, a.conto, righe)
    stampa_differenze(a.conto, testa, reg, nuove, sparite, cambiate)
    quando = testa["quando"] or datetime.datetime.now(datetime.timezone.utc).isoformat()
    with db:
        cur = db.execute(
            "INSERT INTO letture (quando, conto, valuta, totale, disponibile, investito, pnl, posizioni,"
            " request_id) VALUES (:quando, :conto, :valuta, :totale, :disponibile, :investito, :pnl,"
            " :posizioni, :request_id)", testa)
        lid = cur.lastrowid
        for r in righe:
            db.execute(
                "INSERT INTO foto VALUES (:lid, :position_id, :instrument_id, :simbolo, :nome, :direzione,"
                " :leva, :aperta_il, :prezzo_apertura, :prezzo, :unita, :investito, :pnl, :stop_loss,"
                " :take_profit, :mirror_id)", {"lid": lid, **r})
            valori = {c: r[c] for c in CAMPI}
            if r["position_id"] in reg:
                db.execute("UPDATE posizioni SET " + ", ".join(f"{c}=:{c}" for c in CAMPI) +
                           ", vista_ultima=:q WHERE position_id=:pid",
                           {**valori, "q": quando, "pid": r["position_id"]})
            else:
                db.execute("INSERT OR REPLACE INTO posizioni (position_id, conto, " + ", ".join(CAMPI) +
                           ", vista_prima, vista_ultima, sparita_il) VALUES (:pid, :conto, " +
                           ", ".join(f":{c}" for c in CAMPI) + ", :q, :q, NULL)",
                           {**valori, "pid": r["position_id"], "conto": a.conto, "q": quando})
        for r in sparite:
            db.execute("UPDATE posizioni SET sparita_il=? WHERE position_id=?", (quando, r["position_id"]))
    print(f"  salvata la lettura {lid} in {percorso_db(a.db)}")


def cmd_mostra(a):
    db = apri(a.db)
    l = db.execute("SELECT * FROM letture WHERE conto=? ORDER BY id DESC LIMIT 1", (a.conto,)).fetchone()
    if not l:
        print(f"conto {a.conto}: registro vuoto")
        return
    print(f"conto {a.conto} ( trading--{a.conto} ), ultima lettura {l['quando']}, valuta {l['valuta']}")
    print(f"  totale {l['totale']}  disponibile {l['disponibile']}  investito {l['investito']}  pnl {l['pnl']}")
    q = ("SELECT simbolo, COUNT(*) n, SUM(unita) unita, SUM(investito) investito, MIN(aperta_il) prima"
         " FROM posizioni WHERE conto=? AND sparita_il IS NULL GROUP BY simbolo ORDER BY investito DESC")
    for r in db.execute(q, (a.conto,)):
        print(f"  {r['simbolo']:<10} {r['n']:>3} pos.  investito {r['investito']:>10.2f}"
              f"  unita {r['unita']:.6g}  dal {r['prima'][:10]}")
    c = db.execute("SELECT COUNT(*) FROM posizioni WHERE conto=? AND sparita_il IS NOT NULL",
                   (a.conto,)).fetchone()[0]
    print(f"  chiuse registrate: {c}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comando", choices=("aggiorna", "confronta", "mostra"))
    ap.add_argument("--conto", choices=("real", "demo"), default="real")
    ap.add_argument("--db")
    a = ap.parse_args()
    {"aggiorna": cmd_aggiorna, "confronta": cmd_confronta, "mostra": cmd_mostra}[a.comando](a)


if __name__ == "__main__":
    main()
