# archivio

Questa cartella contiene una copia del codice dei progetti precedenti, confluiti in trading-assistito
il 26/12/2026.

⚠ **Si legge, non si lancia**: alcuni script chiamano l'API di eToro con le chiavi, ed
`etoro-trading-bot` apre e chiude posizioni.

Dalla copia sono stati tolti i dati personali: report, watchlist, trader osservati e istruzioni
locali. Al posto degli ID ci sono dei segnaposto.

- `etoro-claude/` — legge e scrive i segnali di una strategia WMA 40/60 con filtro RSI, sulle
  candele dell'API eToro, e c'è lo stesso script in Pine per TradingView. Non sono stati copiati
  la cache, `__pycache__/`, `.claude/` e le immagini di riferimento.
- `mypersonaltrader/` — la prima versione di un registro personale delle posizioni ( 2023 ),
  senza la cartella `.git`. `my-personal-trader/mypersonaltrader.py` è l'unica copia della
  versione del 28/08/2023 ( md5 `5f1d807a72afd05073d8ad1ba36b9b50` ).
- `python-trading/` — la versione successiva dello stesso registro, presa dall'unico clone valido
  del repo `my-personal-trader`. Non sono stati copiati il venv e quattro catture PostScript da
  11,4 MB finite nel repo per errore. `requirements.txt` è la fotografia del venv del 2024, non un
  elenco di dipendenze ( md5 `a1af29db641852ef7d139f476846a500` ).
- `etoro-trading-bot/` — un bot che opera sul conto ( commit 3084b26 ). Non sono stati copiati
  `secret/`, `venv/`, `data/` e `log/`.

La cronologia git dei due repo vecchi è conservata nei bundle, fuori da questo repo.
