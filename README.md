# Adara Apartment Scraper

Automated apartment availability and pricing scraper for 80+ Adara competitor properties.
Extracts unit numbers, floor plans, rent, beds/baths, sqft, availability dates, and promotions.
Outputs a combined CSV grouped by Adara property.

---

## Table of Contents

1. [System Requirements](#1-system-requirements)
2. [Installation](#2-installation)
3. [Project Files](#3-project-files)
4. [Running the Scrapers](#4-running-the-scrapers)
5. [Proxy Setup](#5-proxy-setup)
6. [Scheduler](#6-scheduler)
7. [Output Files](#7-output-files)
8. [Adding / Changing Properties](#8-adding--changing-properties)
9. [Failure Tracking and Email Alerts](#9-failure-tracking-and-email-alerts)
10. [Cloud / Docker Deployment](#10-cloud--docker-deployment)
11. [Troubleshooting](#11-troubleshooting)
12. [Quick Reference](#12-quick-reference)

---

## 1. System Requirements

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.10 or newer | 3.13 tested and confirmed working |
| Google Chrome | 115 or newer | Must be installed system-wide |
| macOS / Linux | any recent | Windows works but is untested |
| RAM | 4 GB minimum | ~500 MB per parallel worker |
| Disk | 1 GB free | Chrome profile cache + output files |

---

## 2. Installation

```bash
# Clone the repo
git clone https://github.com/AkhiChalasani/adara-scraper.git
cd adara-scraper

# Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate        # macOS / Linux
# venv\Scripts\activate         # Windows

# Install dependencies
pip install --upgrade pip
pip install seleniumbase pandas requests

# macOS Apple Silicon only — run once after install and after any seleniumbase upgrade
codesign --force --sign - \
  venv/lib/python3.*/site-packages/seleniumbase/drivers/chromedriver
```

---

## 3. Project Files

| File | Purpose |
|---|---|
| `bulk_executor.py` | **Main entry point.** Runs both scrapers and produces the combined output CSV. |
| `engrain_harvester.py` | Engrain / SightMap scraper — properties using the interactive map widget. |
| `unit_crawler.py` | Normal layout scraper — all other property website types (M3–M17). |
| `job_scheduler.py` | Production scheduler — runs `bulk_executor.py` daily at a random time 5AM–11AM. |
| `crawler_helpers.py` | Shared utilities: `make_driver()`, `dismiss()`, `js_click()`, regex patterns, data helpers. |
| `proxy_handler.py` | ProxyPool — load-balanced proxy rotation via local TCP tunnel. |
| `site_urls.py` | URL list and display names for all scrapers (Engrain + Normal). |
| `asset_mapper.py` | Maps competitor property URLs to Adara community names for grouping output. |
| `proxy_list.txt` | Proxy credentials — one `http://user:pass@host:port` per line (Decodo/Smartproxy). |
| `downloaded_files/disable_csp/` | Chrome MV3 extension that strips CSP headers — loaded automatically by `make_driver()`. |
| `normal_failure_history.json` | Per-URL consecutive failure counts for `unit_crawler.py`. |
| `failure_history.json` | Per-URL consecutive failure counts for `engrain_harvester.py`. |
| `url_model_cache.json` | Cached model-detection results to skip page inspection on repeat runs. |
| `proxy_stats.json` | Auto-generated — persists per-proxy bandwidth usage across runs. |

### Scraping model reference

`unit_crawler.py` auto-detects which model to use per URL:

| Model | Platform | Detection signal |
|---|---|---|
| M3 | G5 / Floor-Plans-Plus SPA | `#/` in URL |
| M4 | Generic multi-page | `/floorplans` + JS hrefs |
| M5 | Entrata | `/floorplans` + real hrefs + unit table |
| M6 | Vue.js SPA | `/models` path |
| M7 | G5 (fp-card) | `div.fp-card` in DOM |
| M8 | RRAC / Repli360 | `app.repli360.com` script |
| M9 | MAA portal | `maac.com` domain |
| M10 | apts247 API | `window.api_key` in JS |
| M11 | Venterra Living | `venterraliving.com` domain |
| M12 | MyResman | `myresman.com` domain |
| M13 | livebh.com | `livebh.com` domain |
| M14 | RealPage iframe widget | `#k=\d+` in URL |
| M15 | FloorPlansV3 | `villasatwaterchase.com` |
| M17 | Cortland | `cortland.com` domain |

---

## 4. Running the Scrapers

### Run both scrapers and produce combined output (recommended)

```bash
source venv/bin/activate
python3 bulk_executor.py
```

### Common flags

```bash
python3 bulk_executor.py --workers 4          # explicit worker count
python3 bulk_executor.py --headless           # headless Chrome (required on servers)
python3 bulk_executor.py --group-only         # regroup existing results without re-scraping
```

### Run a single scraper directly

```bash
# Engrain / SightMap scraper only
python3 engrain_harvester.py

# Normal layout scraper — all URLs
python3 unit_crawler.py --all

# Single URL (auto-detects model)
python3 unit_crawler.py https://example.com/floorplans

# Force a specific model
python3 unit_crawler.py https://example.com/floorplans --model 5

# Run all URLs for a specific model
python3 unit_crawler.py --model3-all
python3 unit_crawler.py --model14-all

# Load URLs from a file
python3 unit_crawler.py --file urls.txt

# Control parallelism
python3 unit_crawler.py --all --workers 4 --headless
```

---

## 5. Proxy Setup

Each parallel worker gets its own dedicated proxy session so no two workers share an IP.

### proxy_list.txt (primary — Decodo / Smartproxy)

`proxy_list.txt` is already included in the repo. Format: one endpoint per line:

```
http://username:password@us.decodo.com:10001
http://username:password@us.decodo.com:10002
...
```

The scraper assigns session `wid % len(proxies)` to each worker — a deterministic 1:1 mapping.
A local TCP tunnel (`ProxyTunnel`) injects the `Proxy-Authorization` header so Chrome needs no credentials configured.

### Check bandwidth usage

```bash
python3 -c "
from proxy_handler import ProxyPool
p = ProxyPool()
p.report()
"
```

---

## 6. Scheduler

`job_scheduler.py` runs as a persistent background process. Each day it picks a random
time within the **5:00 AM – 11:00 AM** window, runs `bulk_executor.py`, then sleeps until
the next day's window.

### Start the scheduler

```bash
# Foreground — good for testing
python3 job_scheduler.py

# Run immediately now, then enter normal daily schedule
python3 job_scheduler.py --run-now

# Background / detached (production)
nohup python3 job_scheduler.py --headless > scheduler.log 2>&1 &

# Watch live log
tail -f scheduler.log
```

### Environment variable overrides

| Variable | Default | Description |
|---|---|---|
| `SCRAPER_WORKERS` | `10` | Workers passed to both scrapers |
| `SCRAPER_HEADLESS` | `0` | Set to `1` to force headless mode |
| `SCRAPER_RETRIES` | `2` | Retry count per URL |
| `SCRAPER_DELAY` | `300` | Retry delay in seconds |

```bash
export SCRAPER_HEADLESS=1
export SCRAPER_WORKERS=10
nohup python3 job_scheduler.py > scheduler.log 2>&1 &
```

### systemd service (Linux cloud servers)

Create `/etc/systemd/system/adara-scraper.service`:

```ini
[Unit]
Description=Adara Apartment Scraper
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/adara-scraper
ExecStart=/home/ubuntu/adara-scraper/venv/bin/python3 job_scheduler.py
Restart=on-failure
RestartSec=30
Environment=SCRAPER_HEADLESS=1
Environment=SCRAPER_WORKERS=10
Environment=PYTHONUNBUFFERED=1
StandardOutput=append:/home/ubuntu/adara-scraper/scheduler.log
StandardError=append:/home/ubuntu/adara-scraper/scheduler.log

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable adara-scraper
sudo systemctl start adara-scraper
sudo systemctl status adara-scraper
```

---

## 7. Output Files

### Primary output

| File | Description |
|---|---|
| `combined_results_<timestamp>.csv` | All units from both scrapers, grouped by Adara property. |
| `property_reports/` | Per-Adara-property CSVs (one file per property per run). |

### Intermediate files

| File | Description |
|---|---|
| `engrain_results_latest.json` | Latest Engrain scraper results. |
| `normal_results_latest.json` | Latest normal layout scraper results. |
| `proxy_stats.json` | Cumulative proxy bandwidth usage. |

### CSV columns

| Column | Description |
|---|---|
| `apt_number` | Unit number (e.g. `1204`, `A-205`) |
| `unit_model_combined` | `apt_number` + `model_number` combined string |
| `beds` | Bedroom count |
| `baths` | Bathroom count |
| `sqft` | Square footage |
| `rent` | Monthly rent (e.g. `$1,450`) |
| `available_date` | Move-in date in `MM/DD/YYYY` format |
| `special_promotion` | Promo text or specials found on the page |
| `property_name` | Competitor property display name |
| `source_url` | URL that was scraped |
| `scraped_at` | ISO 8601 timestamp |
| `adara_property` | Adara community this competitor belongs to |

---

## 8. Adding / Changing Properties

### Add a new Engrain / SightMap property

1. Open `site_urls.py` and add the URL to `ENGRAIN_URLS`.
2. Add a display name to `ENGRAIN_NAMES`:

```python
ENGRAIN_URLS = [
    ...
    "https://yournewproperty.com/floor-plans/",
]

ENGRAIN_NAMES = {
    ...
    "yournewproperty.com": "Your Property Name",
}
```

3. Add a mapping in `asset_mapper.py` under the relevant Adara property:

```python
COMP_MAP = {
    "Adara Property Name": [
        ...
        ("Your Property Name", "https://yournewproperty.com/floor-plans/"),
    ],
}
```

### Add a new Normal Layout property

Same process, but add to `NORMAL_URLS` and `NORMAL_NAMES` in `site_urls.py`.

### Add a new scraping model

1. Add `_scrape_modelN()` in `unit_crawler.py`.
2. Update `detect_model()` and `extract()` in `unit_crawler.py`.
3. Add CLI flag (`--modelN-all`) to the argument parser.
4. Test: `python3 unit_crawler.py <url> --model N`

### Update an existing URL

Open `site_urls.py` and update the URL. Also update the matching entry in `asset_mapper.py` and `rival_analyzer.py`.

---

## 9. Failure Tracking and Email Alerts

Both scrapers track per-URL consecutive failure days in `failure_history.json` and `normal_failure_history.json`.

### How it works

1. After each run, each URL is marked succeeded or failed for that calendar day.
2. The consecutive failure count increments once per calendar day.
3. At **3 or more consecutive failure days**, an email/webhook alert fires.
4. Once alerted, no repeat alert fires until the URL succeeds then fails again.

### Setting up email alerts

```bash
export NOTIFY_EMAIL_TO="you@example.com"
export SMTP_USER="sender@gmail.com"
export SMTP_PASS="your_gmail_app_password"
# Optional — defaults shown:
export SMTP_HOST="smtp.gmail.com"
export SMTP_PORT="587"
```

For Gmail, `SMTP_PASS` must be an **App Password** (Google Account → Security → App Passwords).

### Setting up webhook alerts (Slack / Discord)

```bash
export NOTIFY_WEBHOOK_URL="https://hooks.slack.com/services/XXX/YYY/ZZZ"
```

### Manually reset a URL's failure count

```bash
python3 -c "
import json
h = json.load(open('normal_failure_history.json'))
h.pop('https://example.com/floorplans', None)
json.dump(h, open('normal_failure_history.json', 'w'), indent=2)
print('Done')
"
```

---

## 10. Cloud / Docker Deployment

### Chrome flags applied automatically by `make_driver()`

| Flag | Why |
|---|---|
| `--no-sandbox` | Required when running as root in a container |
| `--disable-gpu` | No GPU in headless mode |
| `--disable-dev-shm-usage` | Prevents Chrome OOM in Docker |

### Dockerfile

```dockerfile
FROM python:3.13-slim

RUN apt-get update && apt-get install -y wget gnupg \
    && wget -q -O - https://dl.google.com/linux/linux_signing_key.pub | apt-key add - \
    && echo "deb [arch=amd64] http://dl.google.com/linux/chrome/deb/ stable main" \
       > /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update && apt-get install -y google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . .

RUN pip install --no-cache-dir seleniumbase pandas requests

ENV PYTHONUNBUFFERED=1
CMD ["python3", "job_scheduler.py", "--headless"]
```

```bash
docker build -t adara-scraper .
docker run -e SCRAPER_HEADLESS=1 -e SCRAPER_WORKERS=10 adara-scraper
```

---

## 11. Troubleshooting

### ChromeDriver hangs on macOS Apple Silicon

Run once after every `seleniumbase` upgrade:

```bash
codesign --force --sign - \
  venv/lib/python3.*/site-packages/seleniumbase/drivers/chromedriver
```

### Chrome / ChromeDriver version mismatch

```bash
seleniumbase install chromedriver
```

### ModuleNotFoundError: No module named 'seleniumbase'

Virtual environment is not active:

```bash
source venv/bin/activate
```

### 0 units extracted for a URL

1. Open the URL in Chrome manually and confirm it loads.
2. Check the `method` field in `normal_results_latest.json` or `engrain_results_latest.json`.
3. The scraper retries automatically (default 2 retries, 5-minute delay).
4. Check `normal_failure_history.json` for the consecutive fail count.

### Script crashes immediately on a Linux server

Always use `--headless`. If Chrome still fails, install missing system libraries:

```bash
apt-get install -y libglib2.0-0 libnss3 libatk1.0-0 libatk-bridge2.0-0 \
                   libcups2 libdrm2 libxcomposite1 libxdamage1 libxrandr2 \
                   libgbm1 libxkbcommon0 libasound2
```

---

## 12. Quick Reference

```bash
# ── Setup ─────────────────────────────────────────────────────────────────────
python3 -m venv venv && source venv/bin/activate
pip install seleniumbase pandas requests
# macOS Apple Silicon only:
codesign --force --sign - venv/lib/python3.*/site-packages/seleniumbase/drivers/chromedriver

# ── Daily scrape (both scrapers + combined output) ────────────────────────────
python3 bulk_executor.py                         # all URLs, interactive worker prompt
python3 bulk_executor.py --workers 10            # explicit worker count
python3 bulk_executor.py --workers 10 --headless # headless (cloud)
python3 bulk_executor.py --group-only            # regroup existing results, no scraping

# ── Individual scrapers ───────────────────────────────────────────────────────
python3 engrain_harvester.py                     # Engrain scraper only
python3 unit_crawler.py --all                    # Normal layout — all URLs
python3 unit_crawler.py <url>                    # Single URL
python3 unit_crawler.py <url> --model 5          # Force model 5
python3 unit_crawler.py --model14-all            # All RealPage URLs

# ── Scheduler (production) ────────────────────────────────────────────────────
python3 job_scheduler.py --run-now --headless    # run now + enter daily schedule
nohup python3 job_scheduler.py --headless > scheduler.log 2>&1 &
tail -f scheduler.log

# ── Proxy check ───────────────────────────────────────────────────────────────
python3 -c "from proxy_handler import ProxyPool; p=ProxyPool(); p.report()"
```
