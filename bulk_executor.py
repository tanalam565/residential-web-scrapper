#!/usr/bin/env python3
"""
batch_runner.py — Run both scrapers and produce combined per-Adara-property output.

Runs engrain_collector.py then apartment_scraper.py, then groups all units by
Adara community using property_mapper.py and writes:
  • property_reports/<Property>_<timestamp>.csv  — one file per Adara community
  • combined_results_<timestamp>.csv             — all communities in one file

Usage:
    python batch_runner.py                    # scrape all, then group
    python batch_runner.py --group-only       # regroup existing results, skip scraping
    python batch_runner.py --workers 4        # passed to both scrapers
    python batch_runner.py --headless         # headless Chrome
"""

import subprocess, json, os, sys, re, argparse, time, glob, shutil
from datetime import datetime

import pandas as pd

from asset_mapper import COMP_MAP

SCRAPER_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(SCRAPER_DIR, 'data')   # each run gets data/<date_time>/
ENGRAIN_JSON = os.path.join(SCRAPER_DIR, 'engrain_results_latest.json')
NORMAL_JSON  = os.path.join(SCRAPER_DIR, 'normal_results_latest.json')

# Written to disk the instant each phase finishes. main.py polls for these
# (and mirrors them into the Actor's Key-Value Store) so that if an Apify
# platform migration kills this process mid-run, a restarted main.py can tell
# whether engrain_harvester.py already completed — and its units were already
# incrementally pushed to the dataset — before restarting, instead of
# blindly re-running it and pushing a full duplicate batch of rows.
ENGRAIN_MARKER     = os.path.join(SCRAPER_DIR, 'phase_engrain_complete.marker')
UNITCRAWLER_MARKER = os.path.join(SCRAPER_DIR, 'phase_unitcrawler_complete.marker')


def _latest_json(prefix: str) -> str:
    """Return the most recently written timestamped JSON for a scraper."""
    pattern = os.path.join(SCRAPER_DIR, f'{prefix}_*.json')
    files = [f for f in glob.glob(pattern)
             if not f.endswith('_latest.json') and not f.endswith('_stats.json')]
    if not files:
        return os.path.join(SCRAPER_DIR, f'{prefix}_results_latest.json')
    return max(files, key=os.path.getmtime)

OUTPUT_COLS = [
    'apt_number', 'unit_model_combined', 'beds', 'baths', 'sqft',
    'rent', 'available_date', 'special_promotion',
    'property_name', 'source_url', 'scraped_at', 'adara_property',
]


# ── Build URL → Adara community reverse map ───────────────────────────────────

def _build_url_map():
    url_to_adara = {}
    for adara_prop, comps in COMP_MAP.items():
        for _comp_name, url in comps:
            if url:
                url_to_adara[url.rstrip('/')] = adara_prop
    return url_to_adara


def _norm(url):
    """Strip trailing slash, lowercase, remove www/protocol prefix."""
    u = url.rstrip('/').lower()
    for prefix in ('https://www.', 'http://www.', 'https://', 'http://'):
        if u.startswith(prefix):
            u = u[len(prefix):]
            break
    return u


def _base(url):
    """Strip query string and hash fragment."""
    return url.split('?')[0].split('#')[0].rstrip('/')


def _match_adara(source_url, url_map):
    src = _norm(source_url)
    src_base = _base(src)
    for comp_url, adara in url_map.items():
        if src == _norm(comp_url):
            return adara
    for comp_url, adara in url_map.items():
        cn = _norm(comp_url)
        if src.startswith(cn) or cn.startswith(src):
            return adara
    for comp_url, adara in url_map.items():
        if src_base == _base(_norm(comp_url)):
            return adara
    return None


# ── Run a scraper subprocess ──────────────────────────────────────────────────

def _run_scraper(script_name, extra_args) -> tuple[int, str | None]:
    """Run a scraper subprocess. Returns (exit_code, path_to_output_json)."""
    script   = os.path.join(SCRAPER_DIR, script_name)
    all_flag = [] if script_name == 'engrain_harvester.py' else ['--all']
    cmd      = [sys.executable, script] + all_flag + extra_args
    ts       = datetime.now().strftime('%H:%M:%S')
    print(f'\n{"=" * 60}', flush=True)
    print(f'[{ts}] Starting {script_name}', flush=True)
    print(f'  Command: {" ".join(cmd)}', flush=True)

    t_start = time.time()
    result  = subprocess.run(cmd)
    ts2     = datetime.now().strftime('%H:%M:%S')
    print(f'[{ts2}] {script_name} finished — exit code {result.returncode}', flush=True)

    # Find the JSON this run just wrote (must be newer than t_start)
    prefix  = 'engrain_units' if 'engrain' in script_name else 'normal_layout_units'
    pattern = os.path.join(SCRAPER_DIR, f'{prefix}_*.json')
    fresh   = [f for f in glob.glob(pattern)
               if os.path.getmtime(f) >= t_start and not f.endswith('_latest.json')]
    output  = max(fresh, key=os.path.getmtime) if fresh else None
    if output:
        print(f'  → Fresh output: {os.path.basename(output)}', flush=True)
    else:
        print(f'  ⚠️  No fresh JSON found — will fall back to *_latest.json', flush=True)

    return result.returncode, output


# ── Load units from a JSON results file ──────────────────────────────────────

def _load_units(path):
    if not os.path.exists(path):
        print(f'  ⚠️  Not found: {path}', flush=True)
        return []
    try:
        with open(path) as f:
            data = json.load(f)
        if not data:
            print(f'  ⚠️  Empty: {os.path.basename(path)}', flush=True)
            return []
        # engrain_collector format: [{url, units:[...]}, ...]
        # apartment_scraper format: flat list of unit dicts
        if isinstance(data[0], dict) and 'units' in data[0]:
            units = [u for r in data for u in r.get('units', [])]
        else:
            units = data
        print(f'  📂 Loaded {len(units)} units from {os.path.basename(path)}', flush=True)
        return units
    except Exception as e:
        print(f'  ❌ Failed to load {path}: {e}', flush=True)
        return []


# ── Group units by Adara community and save CSVs ─────────────────────────────

def group_results(engrain_json: str = None, normal_json: str = None):
    engrain_json = engrain_json or ENGRAIN_JSON
    normal_json  = normal_json  or NORMAL_JSON
    all_units = _load_units(engrain_json) + _load_units(normal_json)
    if not all_units:
        print('\n⚠️  No units found in either results file.', flush=True)
        return {}

    url_map = _build_url_map()
    grouped = {}

    for unit in all_units:
        adara = _match_adara(unit.get('source_url', ''), url_map)
        if adara:
            grouped.setdefault(adara, []).append(unit)

    unmatched = len(all_units) - sum(len(v) for v in grouped.values())
    if unmatched:
        print(f'\n  ℹ️  {unmatched} units had no Adara community match — unmatched URLs:', flush=True)
        from collections import Counter
        unmatched_counts = Counter(
            unit.get('source_url', 'unknown')
            for unit in all_units
            if _match_adara(unit.get('source_url', ''), url_map) is None
        )
        for url, count in sorted(unmatched_counts.items(), key=lambda x: -x[1]):
            print(f'    {count:>4} units  {url}', flush=True)

    # One folder per run: data/2026-07-15_11-30-05/ holds every CSV from this run
    now     = datetime.now()
    ts      = now.strftime('%Y%m%d_%H%M%S')
    run_dir = os.path.join(DATA_DIR, now.strftime('%Y-%m-%d_%H-%M-%S'))
    os.makedirs(run_dir, exist_ok=True)

    print(f'\n📊 Saving {len(grouped)} community reports to {run_dir}/', flush=True)

    for adara_prop in sorted(COMP_MAP.keys()):
        units = grouped.get(adara_prop)
        if not units:
            print(f'  ─  {adara_prop}: 0 units', flush=True)
            continue

        safe = re.sub(r'[^\w\s-]', '', adara_prop).strip().replace(' ', '_')
        out_csv = os.path.join(run_dir, f'{safe}_{ts}.csv')

        df = pd.DataFrame(units)
        cols = [c for c in OUTPUT_COLS if c in df.columns]
        df[cols].to_csv(out_csv, index=False)
        print(f'  ✅ {adara_prop}: {len(units):3d} units → {os.path.basename(out_csv)}', flush=True)

    # Combined CSV — all matched units with adara_property column
    rows = []
    for adara_prop, units in grouped.items():
        for u in units:
            row = dict(u)
            row['adara_property'] = adara_prop
            rows.append(row)
    if rows:
        combined_csv = os.path.join(run_dir, f'combined_results_{ts}.csv')
        df_all = pd.DataFrame(rows)
        cols = [c for c in OUTPUT_COLS if c in df_all.columns]
        df_all[cols].to_csv(combined_csv, index=False)
        print(f'\n  📋 Combined: {len(rows)} units → {os.path.basename(combined_csv)}', flush=True)

    return grouped


# ── Inter-phase cleanup ──────────────────────────────────────────────────────

def _cleanup_chrome():
    """Reclaim RAM/tmp between scraper phases WITHOUT disturbing the shared
    Xvfb display or SeleniumBase's patched UC driver.

    IMPORTANT: the whole Actor runs under ONE Xvfb display started by
    `xvfb-run` at the top level, and both scrapers share it. Earlier this
    function also killed `uc_driver` and wiped `/tmp/xvfb*` + `/tmp/.X*-lock`,
    which tore the display out from under phase 2 — every make_driver in
    unit_crawler then died instantly with 'Runtime.evaluate wasn't found'.
    So: skip process-killing entirely (phase 1 quits its own drivers) and
    clear only Chrome profile temp dirs. Leave Xvfb, its lock, and the UC
    driver alone."""
    print('\n🧹 Cleaning up Chrome processes and temp profiles before next phase...',
          flush=True)
    # Do NOT pkill between phases. Phase 1 (engrain_harvester) already quits
    # its own drivers in worker()'s finally block, so there are no orphaned
    # Chrome processes to reap here. A blanket `pkill -f chrome` is dangerous
    # on this image: it can match the Xvfb-launched browser and SeleniumBase's
    # patched uc_driver, and killing either breaks phase 2's make_driver with
    # 'Runtime.evaluate wasn't found'. We only clear stale Chrome profile temp
    # dirs to reclaim disk — never touching Xvfb (/tmp/.X*-lock, /tmp/xvfb*)
    # or the uc_driver cache.
    time.sleep(3)
    # Only Chrome's own profile/cache temp dirs. NOTHING matching xvfb / .X*-lock.
    patterns = ['/tmp/.com.google.Chrome*', '/tmp/.org.chromium.Chromium*',
                '/tmp/chrome_*', '/tmp/tmp*downloaded_files']
    removed = 0
    for pat in patterns:
        for path in glob.glob(pat):
            try:
                shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) \
                    else os.remove(path)
                removed += 1
            except Exception:
                pass
    time.sleep(7)
    print(f'   Done — cleared {removed} stale Chrome temp entries '
          f'(left Xvfb + UC driver intact).',
          flush=True)


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description='Run all scrapers and produce combined per-Adara-community output')
    ap.add_argument('--group-only', action='store_true',
                    help='Skip scraping; regroup results from existing JSON files')
    ap.add_argument('--workers', '-w', default='auto',
                    help='Worker count passed to both scrapers (default: auto)')
    ap.add_argument('--headless', action='store_true',
                    help='Run Chrome headless (required on cloud / no-display environments)')
    ap.add_argument('--skip-engrain', action='store_true',
                    help='Skip engrain_harvester.py entirely and go straight to '
                         'unit_crawler.py. Used by main.py when resuming after a '
                         'migration restart where engrain already completed (and its '
                         'rows were already pushed to the dataset) before the restart.')
    args = ap.parse_args()

    extra = []
    if args.workers != 'auto':
        extra += ['--workers', args.workers]
    if args.headless:
        extra.append('--headless')

    t0 = time.time()
    engrain_out = normal_out = None

    if not args.group_only:
        if args.skip_engrain:
            print('\n⏭  --skip-engrain set: engrain_harvester.py already completed '
                  '(and its units were already pushed to the dataset) before a prior '
                  'restart. Skipping it and going straight to unit_crawler.py.',
                  flush=True)
            ec1 = 0
        else:
            # Fresh phase-1 attempt — clear any stale marker from a previous
            # container before running, so a crash partway through phase 1 can't
            # be mistaken for a completed phase.
            for marker in (ENGRAIN_MARKER, UNITCRAWLER_MARKER):
                try:
                    os.remove(marker)
                except FileNotFoundError:
                    pass
            ec1, engrain_out = _run_scraper('engrain_harvester.py', extra)
            # Marker means "this phase's units are already in the dataset" —
            # only true on a clean exit. The 2026-07-16 ImportError run proved
            # the unconditional version wrong: both scrapers exited 1 with
            # zero units, yet got checkpointed as complete, so a migration
            # restart would have skipped everything and produced nothing.
            if ec1 == 0:
                try:
                    with open(ENGRAIN_MARKER, 'w') as f:
                        f.write(datetime.now().isoformat())
                except OSError as e:
                    print(f'  ⚠️  Could not write engrain completion marker: {e}', flush=True)
            else:
                print(f'  ⚠️  engrain_harvester.py exited {ec1} — NOT marking '
                      f'phase complete (a restart should re-run it).', flush=True)
            _cleanup_chrome()  # reclaim RAM/tmp so unit_crawler gets a clean slate

        ec2, normal_out = _run_scraper('unit_crawler.py', extra)
        if ec2 == 0:
            try:
                with open(UNITCRAWLER_MARKER, 'w') as f:
                    f.write(datetime.now().isoformat())
            except OSError as e:
                print(f'  ⚠️  Could not write unit_crawler completion marker: {e}', flush=True)
        else:
            print(f'  ⚠️  unit_crawler.py exited {ec2} — NOT marking phase '
                  f'complete (a restart should re-run it).', flush=True)

        if ec1 != 0 and ec2 != 0:
            print('\n❌ Both scrapers failed — skipping grouping to preserve last good output.',
                  flush=True)
            sys.exit(1)

    group_results(engrain_json=engrain_out, normal_json=normal_out)

    if not args.group_only:
        elapsed = (time.time() - t0) / 60
        print(f'⏱  Total wall time: {elapsed:.1f} min', flush=True)


if __name__ == '__main__':
    main()