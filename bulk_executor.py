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

import subprocess, json, os, sys, re, argparse, time, glob
from datetime import datetime

import pandas as pd

from asset_mapper import COMP_MAP

SCRAPER_DIR  = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR   = os.path.join(SCRAPER_DIR, 'property_reports')
ENGRAIN_JSON = os.path.join(SCRAPER_DIR, 'engrain_results_latest.json')
NORMAL_JSON  = os.path.join(SCRAPER_DIR, 'normal_results_latest.json')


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

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    print(f'\n📊 Saving {len(grouped)} community reports to {OUTPUT_DIR}/', flush=True)

    for adara_prop in sorted(COMP_MAP.keys()):
        units = grouped.get(adara_prop)
        if not units:
            print(f'  ─  {adara_prop}: 0 units', flush=True)
            continue

        safe = re.sub(r'[^\w\s-]', '', adara_prop).strip().replace(' ', '_')
        out_csv = os.path.join(OUTPUT_DIR, f'{safe}_{ts}.csv')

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
        combined_csv = os.path.join(SCRAPER_DIR, f'combined_results_{ts}.csv')
        df_all = pd.DataFrame(rows)
        cols = [c for c in OUTPUT_COLS if c in df_all.columns]
        df_all[cols].to_csv(combined_csv, index=False)
        print(f'\n  📋 Combined: {len(rows)} units → {os.path.basename(combined_csv)}', flush=True)

    return grouped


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
    args = ap.parse_args()

    extra = []
    if args.workers != 'auto':
        extra += ['--workers', args.workers]
    if args.headless:
        extra.append('--headless')

    t0 = time.time()
    engrain_out = normal_out = None

    if not args.group_only:
        ec1, engrain_out = _run_scraper('engrain_harvester.py', extra)
        ec2, normal_out  = _run_scraper('unit_crawler.py', extra)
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
