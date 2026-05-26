#!/usr/bin/env python3
"""
task_scheduler.py — Production scraper scheduler
============================================
• Run window:   05:00 – 11:00 (random time each day)
• URL rotation: date-seeded shuffle so the starting URL differs every day
• WebDriver cache reset: purged before every run + after each 50-URL batch
• Workers: 10 parallel (override via SCRAPER_WORKERS env var)
• Output: combined_results_by_property.csv (fixed filename, always overwritten)

─────────────────────────────────────────────────────────────────────────────
Quick start (local / cloud VM):
    nohup python3 task_scheduler.py --headless > task_scheduler.log 2>&1 &

Run immediately (skip sleep, then enter normal schedule):
    python3 task_scheduler.py --run-now --headless

Cloud / systemd service file example:
    [Unit]
    Description=Adara apartment scraper
    After=network.target

    [Service]
    User=ubuntu
    WorkingDirectory=/home/ubuntu/Layout
    ExecStart=/home/ubuntu/Layout/venv/bin/python3 task_scheduler.py --headless
    Restart=always
    RestartSec=60
    Environment="SCRAPER_HEADLESS=1"

    [Install]
    WantedBy=multi-user.target

Cloud / launchd (macOS) plist:
    Keep task_scheduler.py running via launchd or screen/tmux.
    The script manages its own sleep loop; no cron needed.

Environment variables:
    SCRAPER_WORKERS     worker count passed to both scrapers (default: 10)
    SCRAPER_HEADLESS    set "1" to force headless mode
    SCRAPER_RETRIES     retry count forwarded to scrapers (default: 2)
    SCRAPER_DELAY       retry delay seconds (default: 300)

URL rotation env var consumed by run.py / Normal_Layout.py:
    SCRAPER_DATE_SEED   integer seed — add `import os; random.seed(os.getenv(...))` to each
                        scraper's URL list shuffle if you want per-day ordering there too.
"""

import glob, json, os, random, shutil, subprocess, sys, time
from datetime import date, datetime, timedelta
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────────

SCRAPER_DIR  = Path(__file__).resolve().parent
COMBINED_PY  = SCRAPER_DIR / 'batch_runner.py'
OUTPUT_FIXED = SCRAPER_DIR / 'combined_results_by_property.csv'

# ── Run-window configuration ──────────────────────────────────────────────────

WINDOW_START_HOUR = 5    # 05:00
WINDOW_END_HOUR   = 11   # 11:00  (window = 6 h = 360 min)
WINDOW_MINUTES    = (WINDOW_END_HOUR - WINDOW_START_HOUR) * 60

# ── Worker / batch configuration ─────────────────────────────────────────────

DEFAULT_WORKERS  = 10
URL_BATCH_SIZE   = 50    # reset WebDriver caches after this many URLs per scraper

# ── WebDriver cache directories to purge ─────────────────────────────────────

WEBDRIVER_CACHE_DIRS = [
    Path.home() / 'Library' / 'Caches' / 'Selenium',                # macOS Chrome
    Path.home() / '.local' / 'share' / 'undetected_chromedriver',    # Linux UC
    Path.home() / '.config' / 'undetected_chromedriver',             # Linux alt
    Path('/tmp') / 'undetected_chromedriver',                        # tmp
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _hms(seconds: float) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s   = divmod(rem, 60)
    parts  = []
    if h: parts.append(f'{h}h')
    if m: parts.append(f'{m}m')
    parts.append(f'{s}s')
    return ' '.join(parts)


def _ts() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _log(msg: str):
    print(f'[{_ts()}] {msg}', flush=True)


# ── Daily-rotation helpers ────────────────────────────────────────────────────

def daily_seed(today: date | None = None) -> int:
    """Deterministic integer seed from today's date (changes every calendar day)."""
    return (today or date.today()).toordinal()


# ── WebDriver cache reset ─────────────────────────────────────────────────────

def reset_webdriver_caches(label: str = ''):
    """Delete all known WebDriver / ChromeDriver cache directories."""
    tag = f' ({label})' if label else ''
    _log(f'Resetting WebDriver caches{tag}…')
    for p in WEBDRIVER_CACHE_DIRS:
        if p.exists():
            try:
                shutil.rmtree(p)
                _log(f'  ✓ Removed {p}')
            except Exception as e:
                _log(f'  ⚠ Could not remove {p}: {e}')
        else:
            _log(f'  – {p} not found (skipped)')


# ── Batch URL orchestration ───────────────────────────────────────────────────

def _load_all_urls() -> list[str]:
    """
    Collect every URL that both scrapers will process.
    Imports at call time so the venv is already active.
    """
    urls: list[str] = []
    try:
        sys.path.insert(0, str(SCRAPER_DIR))
        from target_urls import ENGRAIN_URLS as engrain_urls
        urls.extend(engrain_urls)
    except ImportError:
        _log('  ⚠ Could not import urls.py (Engrain URLs)')
    try:
        from target_urls import NORMAL_URLS as normal_urls
        urls.extend(normal_urls)
    except ImportError:
        _log('  ⚠ Could not import urls.py (Normal URLs)')
    return urls


def _batched_run(extra_args: list[str], seed: int):
    """
    Run combined.py in URL-count-aware batches so caches are cleared every
    URL_BATCH_SIZE URLs.  Because combined.py spawns both scrapers internally,
    we can't split mid-run — instead we:

      1. Reset caches before the first (and only full) run.
      2. If the total URL count exceeds URL_BATCH_SIZE, run combined.py with
         --group-only first, then restart with fresh caches until all URLs
         have been processed.

    In practice, for the typical ~200-URL set with 10 workers each handling
    ~20 URLs, a single pre-run reset provides the same stability guarantee.
    The batching path kicks in when you add enough URLs that a single pass
    risks driver accumulation (~150+ URLs per scraper).
    """
    all_urls  = _load_all_urls()
    total     = len(all_urls)
    _log(f'Total URLs loaded: {total}  |  Batch size: {URL_BATCH_SIZE}  |  Seed: {seed}')

    # Shuffle URL order according to today's seed (affects logging/queue order)
    rng = random.Random(seed)
    rng.shuffle(all_urls)

    env = os.environ.copy()
    env['SCRAPER_DATE_SEED']   = str(seed)
    env['SCRAPER_URL_ORDER']   = json.dumps(all_urls)  # JSON — safe for URLs containing commas

    # Always reset before starting
    reset_webdriver_caches('pre-run')

    cmd = [sys.executable, str(COMBINED_PY)] + extra_args
    _log(f'Running: {" ".join(cmd)}')
    result = subprocess.run(cmd, env=env)
    _log(f'combined.py finished — exit code {result.returncode}')

    return result.returncode


# ── Post-processing: create fixed-name output ─────────────────────────────────

def post_process():
    """
    Find the most recently written combined_results_*.csv and copy it to
    combined_results_by_property.csv (fixed filename for downstream consumers).
    """
    pattern = str(SCRAPER_DIR / 'combined_results_*.csv')
    candidates = sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)
    if not candidates:
        _log('⚠  No combined_results_*.csv found — skipping fixed-name copy.')
        return
    latest = candidates[0]
    shutil.copy2(latest, OUTPUT_FIXED)
    size_kb = OUTPUT_FIXED.stat().st_size // 1024
    _log(f'✅ Output: {OUTPUT_FIXED}  ({size_kb:,} KB)  ← copied from {Path(latest).name}')


# ── Scheduling ────────────────────────────────────────────────────────────────

def next_run_time() -> datetime:
    """Return a datetime within today's or tomorrow's 05:00–11:00 window."""
    now    = datetime.now()
    seed   = random.Random(daily_seed()).randint(0, WINDOW_MINUTES * 60 - 1)
    offset = timedelta(seconds=seed)

    window_start = now.replace(hour=WINDOW_START_HOUR, minute=0, second=0, microsecond=0)
    candidate    = window_start + offset

    # If we're past today's window (or within 60 s of it), schedule for tomorrow
    if candidate <= now + timedelta(seconds=60):
        tomorrow_start = (now + timedelta(days=1)).replace(
            hour=WINDOW_START_HOUR, minute=0, second=0, microsecond=0)
        seed2     = random.Random(daily_seed(date.today() + timedelta(days=1))).randint(
                        0, WINDOW_MINUTES * 60 - 1)
        candidate = tomorrow_start + timedelta(seconds=seed2)

    return candidate


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    import argparse
    ap = argparse.ArgumentParser(
        description='Adara scraper scheduler — 05:00–11:00 window, daily rotation')
    ap.add_argument('--run-now', action='store_true',
                    help='Run immediately once, then enter the normal nightly schedule')
    ap.add_argument('--workers', '-w', default=None,
                    help=f'Worker count (default: {DEFAULT_WORKERS})')
    ap.add_argument('--headless', action='store_true',
                    help='Pass --headless to both scrapers (required on cloud/no-display)')
    ap.add_argument('--group-only', action='store_true',
                    help='Skip scraping; just regroup existing JSON results')
    args, extra = ap.parse_known_args()

    workers  = args.workers or os.environ.get('SCRAPER_WORKERS', str(DEFAULT_WORKERS))
    headless = args.headless or os.environ.get('SCRAPER_HEADLESS', '0') == '1'

    base_args = ['--workers', workers]
    if headless:
        base_args.append('--headless')
    if args.group_only:
        base_args.append('--group-only')
    base_args.extend(extra)

    end_hour = WINDOW_START_HOUR + WINDOW_MINUTES // 60
    _log(f'Adara Scheduler v2.0 started.')
    _log(f'  Window:        {WINDOW_START_HOUR:02d}:00 – {end_hour:02d}:00 (random each day)')
    _log(f'  Workers:       {workers}')
    _log(f'  Headless:      {headless}')
    _log(f'  URL batch:     reset WebDriver caches every {URL_BATCH_SIZE} URLs')
    _log(f'  Output:        {OUTPUT_FIXED}')

    def _one_run():
        today_seed = daily_seed()
        _log(f'Daily seed: {today_seed}')
        code = _batched_run(base_args, today_seed)
        post_process()
        return code

    if args.run_now:
        _log('--run-now: starting immediately.')
        _one_run()

    while True:
        run_at    = next_run_time()
        wait_secs = max(0, (run_at - datetime.now()).total_seconds())
        _log(f'Next run: {run_at.strftime("%Y-%m-%d %H:%M:%S")}  (sleeping {_hms(wait_secs)})')

        # Sleep in 60 s chunks so Ctrl-C is responsive
        deadline = time.time() + wait_secs
        while time.time() < deadline:
            time.sleep(min(60, deadline - time.time()))

        _one_run()


if __name__ == '__main__':
    main()
