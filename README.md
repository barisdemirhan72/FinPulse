<p align="center"><img src="app/static/logo.png" width="96" alt="FinPulse logo"></p>

# FinPulse

**Smart investment and analysis tool** · an end-to-end data pipeline and web app for 16 financial assets
(BIST stocks and indices, S&P 500, FX, gold, silver, Brent, Bitcoin). *Not investment advice.*

*Türkçe: 16 finansal varlığın verisini her gün toplayan, temizleyen, tahmin üreten ve web arayüzünde sunan uçtan uca veri hattı. Yatırım tavsiyesi değildir.*

## Features
- Daily pipeline: ingest → quality checks → technical indicators → predictions → anomaly detection
- Logistic Regression, LightGBM and a Keras MLP, always compared with simple baselines
- Forward (live) test: predictions are stored first and scored when the real outcome arrives
- Portfolio lab (historical ranges), chat assistant, CSV export

## What the results say (walk-forward backtest)
- Next-day **direction** is close to a coin flip and does not beat the majority baseline.
- **Sharp-move** risk and **volatility level** carry a real signal; for volatility a simple persistence rule is about as good at hard decisions.

## Architecture
| | Local | Cloud demo |
|---|---|---|
| Database | PostgreSQL (Docker) | Neon |
| Scheduler | Apache Airflow | GitHub Actions |
| Web | Flask | Flask + gunicorn on Render (Docker) |

## Run locally (Windows PowerShell)
```powershell
copy .env.example .env      # then edit the passwords
docker compose up -d postgres airflow
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-app.txt
python -m src.ingest --backfill
python -m src.quality
python -m src.features
python -m src.train
python -m src.train_v2
python -m src.predict
python app/server.py        # http://127.0.0.1:8000
```
Weekly and volatility models: `python -m src.train_v2 --horizon 5` and `python -m src.train_v2 --vol`.

## Secrets
`.env` is ignored by Git. Never commit API keys or passwords.
