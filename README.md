# trading-assistito

Strumenti per leggere un conto eToro attraverso la sua API pubblica: saldi, posizioni, storico. Si
tiene un registro locale delle posizioni reali, si applicano le regole di una strategia e se ne
riporta l'esito. L'esito è il risultato meccanico delle regole e non è una raccomandazione
d'investimento.

**Il codice nuovo di questo repo legge e basta**: non apre né chiude posizioni, e non muove denaro.

## Configurazione

Ognuno se la fa da sé. Nel repo non ci sono chiavi, ID personali né dati del conto.

1. **Chiavi API eToro**: si generano nelle impostazioni dell'account eToro, e serve un account
   verificato. Vanno fuori dal repo, in `~/.config/etoro/`:

       mkdir -p ~/.config/etoro && chmod 700 ~/.config/etoro
       # un file per chiave, poi:
       chmod 600 ~/.config/etoro/*

   In alternativa si possono passare con le variabili d'ambiente lette dagli script.
2. **Watchlist**: gli script di segnale leggono due watchlist eToro. I loro ID si mettono al posto
   dei segnaposto `ID-DELLA-TUA-WATCHLIST-...`.
3. **Dati**: il registro SQLite, la cache e i report restano fuori dal repo. `dati/`, `cache/` e
   `*.sqlite` sono già esclusi da `.gitignore`.

## Struttura

- `bin/` — `etoro_mcp.py` ( client MCP in sola lettura ), `segnali.py` ( strategia WMA 40/60 + RSI 14 sulle watchlist del conto e sulle posizioni aperte: entrate e uscite secondo la regola, report in markdown con `--report` ) e `registro.py` ( registro SQLite delle posizioni: `aggiorna`, `confronta`, `mostra` ). Il database sta dove dice `--db` o `$TRADING_ASSISTITO_DB`, se no in `./dati/registro.sqlite`.
- `archivio/` — il codice dei progetti da cui questo nasce. ⚠ **Si legge, non si lancia**: alcuni
  script chiamano l'API con le chiavi, e `etoro-trading-bot` apre e chiude posizioni. Il dettaglio
  è in `archivio/LEGGIMI.md`.

## Licenza

GPL-3.0, vedi `LICENSE`.
