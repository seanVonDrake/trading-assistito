#!/bin/bash

# attivazione ambiente virtuale
source bin/activate

# librerie
sudo apt-get install python3-pandas
pip install yfinance yfinance_cache

# inizializzazione database
./mpt-db.py init
