#!/usr/bin/env python3
"""
main.py — Apify Actor entrypoint.

Wraps the existing bulk_executor.py pipeline (engrain_harvester.py + unit_crawler.py)
for Apify, without modifying any of the scraping logic itself:

  1. Reads Actor input (worker count, headless flag, proxy list, API keys, alert config).
  2. Restores failure_history.json / normal_failure_history.json / url_model_cache.json
     from the Actor's Key-Value Store, since Apify containers are ephemeral and these
     files need to persist across scheduled daily runs.
  3. Writes proxy_list.txt and any alerting env vars to the paths/vars the existing
     code already expects — no changes needed to proxy_handler.py or the alert code.
  4. Runs bulk_executor.py exactly as job_scheduler.py already did, as a subprocess.
  5. Reads the resulting combined_results_*.csv and pushes each row to the Actor's
     default Dataset.
  6. Saves the updated state JSON files back to the Key-Value Store for next time.
"""
import asyncio
import csv
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import requests
from apify import Actor

from bulk_executor import _build_url_map, _match_adara, OUTPUT_COLS

SCRAPER_DIR = Path(__file__).resolve().parent
INCREMENTAL_FILE = SCRAPER_DIR / 'incremental_units.jsonl'

# Mirrors the markers bulk_executor.py writes when each phase finishes — see
# that file for why. main.py polls for these on disk and, the moment it sees
# one appear, immediately mirrors it into the KV store (not waiting for the
# run to finish), so the fact survives a migration even if the migration
# happens seconds later.
ENGRAIN_MARKER     = SCRAPER_DIR / 'phase_engrain_complete.marker'
UNITCRAWLER_MARKER = SCRAPER_DIR / 'phase_unitcrawler_complete.marker'
PROGRESS_KEY = 'run_progress.json'

# Files that need to survive across runs (each Apify run gets a fresh container).
STATE_FILES = [
    'failure_history.json',
    'normal_failure_history.json',
    'url_model_cache.json',
]


async def _push_new_lines(offset: int, url_map: dict) -> tuple[int, int]:
    """Read whatever's been appended to incremental_units.jsonl since `offset`,
    push it to the dataset, and return (new_offset, rows_pushed)."""
    if not INCREMENTAL_FILE.exists():
        return offset, 0
    with open(INCREMENTAL_FILE, 'r', encoding='utf-8') as f:
        f.seek(offset)
        new_lines = f.readlines()
        new_offset = f.tell()
    batch = []
    for line in new_lines:
        line = line.strip()
        if not line:
            continue
        try:
            unit = json.loads(line)
        except json.JSONDecodeError:
            continue
        adara = _match_adara(unit.get('source_url', ''), url_map)
        if adara:
            unit['adara_property'] = adara
        batch.append({c: unit.get(c, '') for c in OUTPUT_COLS})
    if batch:
        await Actor.push_data(batch)
    return new_offset, len(batch)


async def _checkpoint_phase_progress(run_id: str, seen: dict) -> None:
    """Check for phase-completion marker files bulk_executor.py may have just
    written, and the moment one appears, persist that fact to the KV store
    right away — under this run's ID — instead of waiting for the run to end.
    This is what lets a restarted main.py (after a mid-run migration) know
    engrain_harvester.py already ran and its units are already in the
    dataset, so it can skip re-scraping and re-pushing them.

    `seen` is a small dict the caller keeps across calls so we only write to
    the KV store once per phase, not on every 20s poll."""
    if not seen.get('engrain') and ENGRAIN_MARKER.exists():
        seen['engrain'] = True
        await Actor.set_value(PROGRESS_KEY, json.dumps({
            'run_id': run_id, 'engrain_done': True, 'unit_crawler_done': seen.get('unit_crawler', False),
        }))
        Actor.log.info('engrain_harvester.py phase complete — checkpointed to the '
                       'Key-Value Store so a migration restart won\'t redo it.')
    if not seen.get('unit_crawler') and UNITCRAWLER_MARKER.exists():
        seen['unit_crawler'] = True
        await Actor.set_value(PROGRESS_KEY, json.dumps({
            'run_id': run_id, 'engrain_done': True, 'unit_crawler_done': True,
        }))
        Actor.log.info('unit_crawler.py phase complete — checkpointed to the Key-Value Store.')


async def _tail_while_running(proc: subprocess.Popen, url_map: dict, run_id: str) -> int:
    """Poll incremental_units.jsonl every 20s while bulk_executor.py runs,
    pushing newly-scraped units to the dataset as they land on disk. This is
    the fix for the mid-run-crash problem: whatever made it into the JSONL
    before a crash is already safely in the dataset, not lost with it.

    Also polls for phase-completion markers each cycle (see
    _checkpoint_phase_progress) so a migration restart can skip whatever
    already finished instead of re-scraping and duplicating it."""
    offset, total = 0, 0
    seen: dict = {}
    while proc.poll() is None:
        await asyncio.sleep(20)
        offset, n = await _push_new_lines(offset, url_map)
        total += n
        if n:
            Actor.log.info(f'Incrementally pushed {n} rows ({total} total so far).')
        await _checkpoint_phase_progress(run_id, seen)
    # Final drain — catch any lines written in the moments right before exit
    offset, n = await _push_new_lines(offset, url_map)
    total += n
    if n:
        Actor.log.info(f'Incrementally pushed {n} more rows on final drain ({total} total).')
    await _checkpoint_phase_progress(run_id, seen)
    return total


def _find_latest_combined_csv() -> Path | None:
    """Locate the most recent combined_results_*.csv written by bulk_executor.py
    this run. Checked in two locations because older builds wrote to the repo
    root instead of data/<run>/."""
    combined_csvs = sorted(SCRAPER_DIR.glob('data/*/combined_results_*.csv'),
                           key=lambda p: p.stat().st_mtime)
    if not combined_csvs:  # fallback: older builds wrote to the root
        combined_csvs = sorted(SCRAPER_DIR.glob('combined_results_*.csv'))
    return combined_csvs[-1] if combined_csvs else None


async def _build_yotta_csv_from_dataset() -> Path | None:
    """Export this run's default Dataset to a local CSV for the Yotta upload.

    WHY the dataset and not combined_results_*.csv: the dataset is the one
    store that survives an Apify mid-run migration. Run 0A2fkKm8G2ccq0FCY
    (2026-08-11) proved the old way wrong: a migration wiped the container
    disk after engrain_harvester.py finished, so the restarted run rebuilt
    combined_results_*.csv from unit_crawler.py output only (3469 rows) and
    uploaded that to Yotta — while the dataset correctly held all 8601 rows
    (engrain rows pushed incrementally pre-migration + unit_crawler rows
    post-migration). Building the upload file from the dataset guarantees
    Yotta always receives exactly what the run actually scraped.

    Rows are written with the same OUTPUT_COLS header/order as the combined
    CSV, so the file Yotta receives is format-identical to before.

    Deduplicated by (apt_number, unit_model_combined, source_url), keeping
    the latest scraped_at. Restart re-scrapes of the same unit carry
    identical values for all three fields, so they collapse; units that
    legitimately share a number but differ by floorplan survive (e.g.
    irtliving.com reuses unit numbers across buildings — '101 CRETE' and
    '101 CARIBBEAN' are different physical apartments; a coarser key was
    found dropping 10 real units on 2026-08-19). Restart background: the
    actor restarting mid-run (migration/OOM) re-runs unit_crawler from the
    top and re-pushes re-scraped rows — run 2026-08-19 03:00's predecessor
    restarted ~8 times and accumulated 16,269 rows for ~5,540 units.

    Returns the CSV path, or None if the dataset has no rows (caller falls
    back to the local combined CSV, preserving the old behavior for e.g.
    --group-only debug runs where nothing was pushed)."""
    dataset = await Actor.open_dataset()
    out_path = SCRAPER_DIR / 'yotta_upload_from_dataset.csv'
    latest = {}   # (apt_number, source_url) -> row dict, latest scraped_at wins
    order = []
    n_seen = 0
    async for item in dataset.iterate_items():
        n_seen += 1
        key = (str(item.get('apt_number', '')),
               str(item.get('unit_model_combined', '')),
               str(item.get('source_url', '')))
        if key not in latest:
            order.append(key)
            latest[key] = item
        elif str(item.get('scraped_at', '')) >= str(latest[key].get('scraped_at', '')):
            latest[key] = item
    if n_seen == 0:
        return None
    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLS, extrasaction='ignore')
        writer.writeheader()
        for key in order:
            writer.writerow({c: latest[key].get(c, '') for c in OUTPUT_COLS})
    if len(latest) < n_seen:
        Actor.log.warning(
            f'Dataset contains {n_seen} rows for {len(latest)} unique units — '
            f'{n_seen - len(latest)} exact-duplicate rows were collapsed for '
            f'the Yotta upload (latest scrape kept). A large number usually '
            f'means mid-run restarts — check the run for migration/OOM events.')
    Actor.log.info(f'Built the Yotta upload CSV from this run\'s dataset: '
                   f'{len(latest)} unique rows (from {n_seen} dataset rows).')
    return out_path


def _yotta_upload_filename() -> str:
    """Build a filename matching Yotta's expected pattern, e.g.:
        dataset_adara-competitor-apartment-scraper_2026-08-04_11-08-52-969.csv
    This is purely the name presented in the multipart upload — it does not
    rename the actual combined_results_*.csv on disk. Timestamp is generated
    fresh at upload time (i.e. reflects when the upload happens, not when the
    scrape started)."""
    now = datetime.now()
    return (f"dataset_adara-competitor-apartment-scraper_"
            f"{now:%Y-%m-%d_%H-%M-%S}-{now.microsecond // 1000:03d}.csv")


def _upload_csv_to_yotta(csv_path: Path, api_url: str, secret_key: str) -> bool:
    """POST the CSV to the Yotta Real UploadMarketSurveyUnits endpoint
    as multipart/form-data, matching the provided curl example exactly:

        curl -X 'POST' '<api_url>' \\
          -H 'accept: text/plain' \\
          -H 'Yotta-Subscription-Secret-Key: <secret_key>' \\
          -H 'Content-Type: multipart/form-data' \\
          -F 'file=@dataset_adara-competitor-apartment-scraper_<ts>.csv;type=text/csv'

    The uploaded filename is generated to match Yotta's expected naming
    pattern (see _yotta_upload_filename) rather than using the real
    combined_results_*.csv name on disk — the file *content* is unchanged,
    only the name presented in the multipart field differs.

    Non-fatal by design: a Yotta-side outage or auth error is logged as a
    warning and does not fail the run — the scrape and dataset push already
    succeeded independently of this step.

    Returns True only on a 2xx response, so the caller can checkpoint the
    upload as done for this run (and a migration restart won't re-upload).
    """
    upload_name = _yotta_upload_filename()
    Actor.log.info(f'Uploading {csv_path.name} to Yotta Real as {upload_name!r} '
                   f'({api_url})...')
    try:
        with open(csv_path, 'rb') as f:
            resp = requests.post(
                api_url,
                headers={
                    'accept': 'text/plain',
                    'Yotta-Subscription-Secret-Key': secret_key,
                    # Deliberately NOT setting 'Content-Type' here. `requests`
                    # generates 'multipart/form-data; boundary=...' itself when
                    # `files=` is used below. The curl example's bare
                    # 'multipart/form-data' header (no boundary) only works
                    # because curl's -F flag adds its own boundary under the
                    # hood too — setting it explicitly here without a boundary
                    # would override that and break server-side parsing.
                },
                files={'file': (upload_name, f, 'text/csv')},
                timeout=110,  # Apify webhook/HTTP calls should return well under 2 min
            )
        if 200 <= resp.status_code < 300:
            Actor.log.info(
                f'Yotta upload succeeded ({resp.status_code}): '
                f'{resp.text[:200]!r}'
            )
            return True
        else:
            Actor.log.warning(
                f'Yotta upload returned {resp.status_code} (not fatal to this '
                f'run): {resp.text[:300]!r}'
            )
    except Exception as e:
        Actor.log.warning(f'Yotta upload failed (not fatal to this run): {e}')
    return False


async def main() -> None:
    async with Actor:
        # ── 0. Fresh start: clear any incremental file left by a previous run ─────
        if INCREMENTAL_FILE.exists():
            INCREMENTAL_FILE.unlink()
            Actor.log.info('Cleared stale incremental_units.jsonl from a previous run.')

        actor_input = await Actor.get_input() or {}

        workers    = str(actor_input.get('workers', 10))
        headless   = actor_input.get('headless', False)
        group_only = actor_input.get('groupOnly', False)

        proxy_list        = actor_input.get('proxyList')
        apify_proxy_group = actor_input.get('apifyProxyGroup', 'RESIDENTIAL')
        proxy_retry_only  = actor_input.get('proxyRetryOnly', False)
        capsolver_api_key = actor_input.get('capsolverApiKey')
        notify_email_to   = actor_input.get('notifyEmailTo')
        smtp_user         = actor_input.get('smtpUser')
        smtp_pass         = actor_input.get('smtpPass')
        notify_webhook    = actor_input.get('notifyWebhookUrl')
        yotta_api_url     = actor_input.get('yottaApiUrl')
        yotta_secret_key  = actor_input.get('yottaSecretKey')

        # ── 1. Restore persisted state from the Key-Value Store ───────────────────
        for fname in STATE_FILES:
            value = await Actor.get_value(fname)
            if value:
                (SCRAPER_DIR / fname).write_text(value, encoding='utf-8')
                Actor.log.info(f'Restored {fname} from the Key-Value Store '
                               f'({len(value)} chars).')
            else:
                Actor.log.info(f'No prior {fname} in the Key-Value Store — '
                                f'starting fresh.')

        # ── 1b. Determine this run's ID and check for a migration-restart ─────────
        # Apify keeps the same run ID across a mid-run migration (new container,
        # same run) but gives a genuinely new scheduled run a new ID. We use that
        # to tell the two apart: only skip engrain_harvester.py if the checkpoint
        # in the KV store was written by *this exact run*.
        env = Actor.get_env()
        run_id = (getattr(env, 'actor_run_id', None)
                  or os.environ.get('APIFY_ACTOR_RUN_ID', 'unknown'))

        skip_engrain = False
        already_complete = False
        yotta_already_done = False
        progress_raw = await Actor.get_value(PROGRESS_KEY)
        if progress_raw:
            try:
                progress = json.loads(progress_raw)
            except json.JSONDecodeError:
                progress = {}
            if progress.get('run_id') == run_id:
                if progress.get('engrain_done'):
                    skip_engrain = True
                    Actor.log.info(
                        f'Detected a restart of this same run ({run_id}) — '
                        f'engrain_harvester.py already completed and its units were '
                        f'already pushed to the dataset before the restart (most likely '
                        f'an Apify platform migration). Skipping it this time to avoid '
                        f'pushing duplicate rows.'
                    )
                if progress.get('unit_crawler_done'):
                    already_complete = True
                    Actor.log.info(
                        f'unit_crawler.py had also already completed before the '
                        f'restart — this run scraped everything and pushed it '
                        f'already. Skipping bulk_executor.py entirely this time.'
                    )
                if progress.get('yotta_done'):
                    yotta_already_done = True
                    Actor.log.info(
                        'The Yotta upload had also already succeeded before the '
                        'restart — skipping it this time to avoid sending Yotta '
                        'a duplicate copy of this run\'s rows.'
                    )
        if not skip_engrain:
            # Either a genuinely new run, or no checkpoint yet — (re)initialize
            # the checkpoint under this run's ID so _checkpoint_phase_progress
            # has a clean base to update as phases complete.
            await Actor.set_value(PROGRESS_KEY, json.dumps({
                'run_id': run_id, 'engrain_done': False, 'unit_crawler_done': False,
            }))

        # ── 2. Write secrets to the paths/env vars the existing code expects ──────
        # Proxy priority: explicit proxyList input (e.g. Decodo) → Apify Proxy
        # (auto-available inside every Actor run via APIFY_PROXY_PASSWORD) → none.
        # Apify Proxy sessions are controlled via the username: each distinct
        # "session-<name>" keeps a sticky IP, matching the one-worker-one-IP
        # design proxy_handler.py already implements.
        # Hybrid mode: when proxyRetryOnly is on, the proxy list is written to
        # proxy_list_retry.txt (a standby file). Pass 1 of each scraper then runs
        # with direct egress; the retry passes set PROXY_RETRY_ACTIVE=1, which
        # makes ProxyPool pick up the standby list — so only sites that failed
        # direct get routed through the (metered) proxy.
        proxy_target = 'proxy_list_retry.txt' if proxy_retry_only else 'proxy_list.txt'

        if proxy_list:
            (SCRAPER_DIR / proxy_target).write_text(proxy_list, encoding='utf-8')
            Actor.log.info(f'Wrote {proxy_target} from the proxyList input.')
        else:
            apify_pw = os.environ.get('APIFY_PROXY_PASSWORD', '')
            if apify_proxy_group.upper() == 'NONE':
                Actor.log.info('apifyProxyGroup=NONE — running with no proxy (direct container egress).')
            elif apify_pw:
                # Username format per Apify Proxy docs: named groups use
                # "groups-<NAME>,session-<id>"; the shared datacenter pool
                # uses "auto" (optionally with a session). Residential is pinned
                # to US exits — these are US apartment sites, and foreign IPs
                # are slower and more likely to be challenged.
                if apify_proxy_group.upper() == 'DATACENTER':
                    user_fmt = 'session-worker{i}'
                elif apify_proxy_group.upper() == 'RESIDENTIAL':
                    user_fmt = f'groups-RESIDENTIAL,country-US,session-worker{{i}}'
                else:
                    user_fmt = f'groups-{apify_proxy_group},session-worker{{i}}'
                lines = [
                    f'http://{user_fmt.format(i=i)}:{apify_pw}@proxy.apify.com:8000'
                    for i in range(int(workers))
                ]
                (SCRAPER_DIR / proxy_target).write_text('\n'.join(lines) + '\n',
                                                        encoding='utf-8')
                Actor.log.info(f'Generated {proxy_target} with {len(lines)} Apify '
                               f'{apify_proxy_group} proxy sessions '
                               f'(one sticky session per worker'
                               f'{", retry passes only" if proxy_retry_only else ""}).')
            else:
                Actor.log.warning('No proxyList input and no APIFY_PROXY_PASSWORD — '
                                   'bulk_executor.py will run without a proxy pool. '
                                   'At 180+ sites per run this will likely trigger '
                                   'blocks; strongly recommended to configure one.')

        if capsolver_api_key:
            os.environ['CAPSOLVER_API_KEY'] = capsolver_api_key
        if notify_email_to:
            os.environ['NOTIFY_EMAIL_TO'] = notify_email_to
        if smtp_user:
            os.environ['SMTP_USER'] = smtp_user
        if smtp_pass:
            os.environ['SMTP_PASS'] = smtp_pass
        if notify_webhook:
            os.environ['NOTIFY_WEBHOOK_URL'] = notify_webhook

        # ── 3. Run the existing pipeline exactly as job_scheduler.py did ──────────
        if already_complete:
            # Both phases finished (and their rows were pushed) before this
            # container was replaced — nothing left to do this run.
            total_pushed = 1  # non-zero: skip the fallback CSV push in step 4 below
        else:
            cmd = [sys.executable, str(SCRAPER_DIR / 'bulk_executor.py')]
            if group_only:
                cmd.append('--group-only')
            else:
                cmd += ['--workers', workers]
            if headless:
                cmd.append('--headless')
            else:
                Actor.log.info('Running headed Chrome under Xvfb (virtual display) — '
                               'recommended on Apify; the base image provides the display.')
            if skip_engrain and not group_only:
                cmd.append('--skip-engrain')

            Actor.log.info(f'Running: {" ".join(cmd)}')
            proc = subprocess.Popen(cmd, cwd=str(SCRAPER_DIR))
            url_map = _build_url_map()
            total_pushed = await _tail_while_running(proc, url_map, run_id)
            returncode = proc.returncode
            if returncode != 0:
                Actor.log.warning(
                    f'bulk_executor.py exited with code {returncode} — '
                    f'{total_pushed} row(s) were already pushed incrementally '
                    f'before that, so they are not lost.'
                )

        # ── 4. Push whatever wasn't already pushed incrementally ──────────────────
        # Locate the combined CSV once — used by the fallback dataset push below,
        # and as the last-resort source for the Yotta upload (step 4b) if the
        # dataset export there comes back empty.
        latest_csv = _find_latest_combined_csv() if not already_complete else None

        if total_pushed > 0:
            Actor.log.info(f'Skipping end-of-run CSV push — {total_pushed} rows '
                           f'already pushed incrementally during the run.')
        elif latest_csv:
            Actor.log.warning('No rows were pushed incrementally — falling back '
                               'to the end-of-run combined CSV push.')
            with open(latest_csv, newline='', encoding='utf-8') as f:
                rows = list(csv.DictReader(f))
            if rows:
                await Actor.push_data(rows)
                Actor.log.info(f'Pushed {len(rows)} rows from {latest_csv.name} to the dataset.')
            else:
                Actor.log.warning(f'{latest_csv.name} was empty — nothing pushed.')
        else:
            Actor.log.warning('No combined_results_*.csv found — nothing pushed. '
                               'Check the bulk_executor.py output above for errors.')

        # ── 4b. Upload this run's rows to Yotta Real ───────────────────────────────
        # The upload file is built from the run's Dataset, NOT from the local
        # combined_results_*.csv — the dataset survives Apify mid-run migrations
        # while the container disk does not. Run 0A2fkKm8G2ccq0FCY (2026-08-11)
        # hit exactly that: a migration after phase 1 wiped engrain's JSON, so
        # the rebuilt combined CSV (and Yotta) got only unit_crawler's 3469 rows
        # while the dataset correctly held all 8601. The local CSV remains only
        # as a fallback for the empty-dataset case (e.g. --group-only debugging).
        # `yotta_done` is checkpointed on success so a restart of this same run
        # can't upload a second copy.
        if not yotta_api_url and yotta_secret_key:
            Actor.log.warning('yottaSecretKey is set but yottaApiUrl is blank — '
                              'skipping the Yotta upload. Note: the schema '
                              'default shown as placeholder text in the Console '
                              'does NOT count as a real value — you must type/paste '
                              'the URL into the field yourself.')
        elif yotta_api_url and not yotta_secret_key:
            Actor.log.info('yottaApiUrl is set but yottaSecretKey is blank — '
                           'skipping the Yotta upload.')
        elif yotta_api_url and yotta_secret_key and yotta_already_done:
            Actor.log.info('Skipping the Yotta upload — it already succeeded '
                           'before this run was restarted (see above).')
        elif yotta_api_url and yotta_secret_key:
            upload_csv = await _build_yotta_csv_from_dataset()
            if upload_csv is None and latest_csv:
                Actor.log.warning('The run dataset came back empty — falling '
                                  'back to the local combined CSV for the '
                                  'Yotta upload.')
                upload_csv = latest_csv
            if upload_csv is None:
                Actor.log.warning('yottaApiUrl/yottaSecretKey are set but this '
                                  'run has no dataset rows and no combined CSV '
                                  '— skipping the Yotta upload.')
            elif _upload_csv_to_yotta(upload_csv, yotta_api_url, yotta_secret_key):
                # Record success under this run's ID the same way the phase
                # markers are recorded, so a migration in the final seconds of
                # the run can't cause the restart to re-upload a full duplicate.
                # Merge into the existing checkpoint rather than overwrite it —
                # the phase flags must keep their real values (the upload can
                # also fire after a partially failed run, where re-scraping on
                # restart is exactly what we'd want).
                try:
                    progress = json.loads(await Actor.get_value(PROGRESS_KEY) or '{}')
                except json.JSONDecodeError:
                    progress = {}
                if progress.get('run_id') != run_id:
                    progress = {'run_id': run_id}
                progress['yotta_done'] = True
                await Actor.set_value(PROGRESS_KEY, json.dumps(progress))

        # ── 5. Persist updated state back to the Key-Value Store for next run ─────
        for fname in STATE_FILES:
            fpath = SCRAPER_DIR / fname
            if fpath.exists():
                await Actor.set_value(fname, fpath.read_text(encoding='utf-8'))
                Actor.log.info(f'Saved {fname} back to the Key-Value Store.')

        # ── 6. Upload failure-diagnostic screenshots (if any) ─────────────────────
        # unit_crawler.py drops PNGs into diagnostics/ when a strategy fails in a
        # way that needs eyes on the rendered page (M14 iframe never mounts,
        # LiveBH finds 0 plans, M6 page never renders). Push them to the KV store
        # so they're one click away in the Apify console's Storage tab.
        diag_dir = SCRAPER_DIR / 'diagnostics'
        if diag_dir.is_dir():
            shots = sorted(diag_dir.glob('*.png'))[:20]
            for shot in shots:
                try:
                    key = f'diag-{shot.stem}'[:250]
                    await Actor.set_value(key, shot.read_bytes(),
                                          content_type='image/png')
                except Exception as e:
                    Actor.log.warning(f'Could not upload diagnostic {shot.name}: {e}')
            if shots:
                Actor.log.info(
                    f'Uploaded {len(shots)} diagnostic screenshot(s) to the '
                    f'Key-Value Store (keys starting with "diag-") — open the '
                    f'run\'s Storage tab to view what Chrome actually rendered '
                    f'on the failing sites.')


if __name__ == '__main__':
    asyncio.run(main())