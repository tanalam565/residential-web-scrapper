# Residential Web Scraper Apify Actor

An Apify Actor that collects apartment availability and pricing data from the
property URLs in `site_urls.py`. It uses Selenium/Chrome to render JavaScript
heavy leasing websites, runs the Engrain/SightMap and normal-layout crawlers,
groups the results by Adara property, and publishes normalized rows to the
Actor's default Apify Dataset.

The Actor is designed for scheduled production runs. Apify Residential Proxy
is the recommended proxy configuration because the scraper visits a large
number of US property websites and many of them use bot protection.

## What the Actor does

Each run:

1. Reads the Actor input.
2. Restores scraper state from the Actor Key-Value Store.
3. Configures either an explicit proxy list or Apify Proxy sessions.
4. Runs `engrain_harvester.py` and `unit_crawler.py` through `bulk_executor.py`.
5. Streams newly scraped units into the default Dataset while the run is in
   progress.
6. Saves scraper state back to the Key-Value Store.
7. Optionally uploads a deduplicated CSV to the configured Yotta endpoint.

The project does not expose a custom HTTP server. The Dataset and Apify's
standard Actor run API are the service interface.

## Requirements

- An Apify account with permission to run Actors and use Residential Proxy.
- An Apify Actor built from this repository.
- A schedule configured in the Apify Console, or a client that starts runs
  through the Apify API.
- Residential Proxy capacity appropriate for the configured worker count.
- Optional: a CapSolver account if a site requires Turnstile solving.
- Optional: Yotta API URL and subscription secret if Yotta delivery is needed.

The Docker image is based on `apify/actor-python-selenium:3.13`. It provides
Python, Google Chrome, ChromeDriver, and the virtual display required by the
scrapers. Python dependencies are pinned in `requirements.txt`.

## Deploy the Actor

### Using the Apify Console

1. Create an Actor in Apify.
2. Connect the Git repository or upload the project source.
3. Use the repository `Dockerfile` as the build configuration.
4. Build the Actor.
5. Open the Actor's **Input** tab and add the input fields described below.
6. Run a small test with one or two workers before enabling a schedule.
7. Review the run log and Dataset output.

The Dockerfile starts the Actor with:

```text
python3 main.py
```

### Using the Apify CLI or API

Build and deploy the Actor using the normal Apify Actor workflow for the
repository. The image must be rebuilt after changes to Python files or
`requirements.txt`.

Do not commit `proxy_list.txt`, API keys, SMTP passwords, scraper history, or
other runtime state. Proxy credentials should be supplied through Actor input
or Apify Proxy environment variables.

## Actor input

The following JSON can be used as a starting point:

```json
{
  "workers": 10,
  "headless": false,
  "groupOnly": false,
  "apifyProxyGroup": "RESIDENTIAL",
  "proxyRetryOnly": false,
  "capsolverApiKey": "",
  "notifyEmailTo": "",
  "smtpUser": "",
  "smtpPass": "",
  "notifyWebhookUrl": "",
  "yottaApiUrl": "",
  "yottaSecretKey": ""
}
```

### Input fields

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `workers` | integer | `10` | Number of scraper workers. Increase only after confirming proxy capacity and memory usage. |
| `headless` | boolean | `false` | Runs Chrome headless when true. The Apify Selenium image provides a virtual display, so the default is also suitable for production. |
| `groupOnly` | boolean | `false` | Regroups existing local result files without running the scrapers. Mainly useful for debugging. |
| `proxyList` | string | unset | Explicit proxy definitions. If present, this takes precedence over Apify Proxy. See the proxy section. |
| `apifyProxyGroup` | string | `RESIDENTIAL` | Apify Proxy group. Common values are `RESIDENTIAL`, `DATACENTER`, or `NONE`. |
| `proxyRetryOnly` | boolean | `false` | Uses direct egress for the first pass and applies the supplied proxy list only to retry passes. Useful for reducing proxy usage, but less reliable for blocked sites. |
| `capsolverApiKey` | string | unset | Optional CapSolver key for Turnstile challenges. |
| `notifyEmailTo` | string | unset | Optional notification recipient consumed by the existing alerting code. |
| `smtpUser` | string | unset | SMTP username for email notifications. |
| `smtpPass` | string | unset | SMTP password for email notifications. Store as a secret. |
| `notifyWebhookUrl` | string | unset | Optional notification webhook URL. |
| `yottaApiUrl` | string | unset | Yotta upload endpoint. Upload is enabled only when this and `yottaSecretKey` are both set. |
| `yottaSecretKey` | string | unset | Yotta subscription secret. Store as a secret. |

Use empty strings or omit optional fields when they are not required. Do not
use schema placeholder text as a real Yotta URL; the upload code requires an
actual endpoint value.

## Apify Residential Proxy

With no `proxyList` input, the Actor automatically creates one Apify Proxy
entry per worker when `APIFY_PROXY_PASSWORD` is available. For the default
`RESIDENTIAL` group, sessions use US exits and sticky session names:

```text
groups-RESIDENTIAL,country-US,session-worker0
groups-RESIDENTIAL,country-US,session-worker1
groups-RESIDENTIAL,country-US,session-worker2
```

The generated upstream endpoint is equivalent to:

```text
http://<proxy-username>:<APIFY_PROXY_PASSWORD>@proxy.apify.com:8000
```

Each worker gets a stable session identity so requests from that worker keep a
sticky IP where supported. The scraper's `proxy_handler.py` starts a local
tunnel for Chrome and injects proxy authentication, so Chrome itself does not
need to handle proxy credentials.

### Recommended Residential configuration

```json
{
  "workers": 10,
  "apifyProxyGroup": "RESIDENTIAL",
  "proxyRetryOnly": false,
  "headless": false
}
```

Set the proxy password through the Actor/Apify Proxy integration. Do not put
the password in the JSON input or source code. Residential usage is metered;
choose a worker count that matches the available proxy capacity and target
site response times.

### Explicit proxy list

If a third-party residential provider is used, pass `proxyList` as a string.
The parser accepts one entry per line, a comma-separated list, or a JSON-like
array. Supported forms include:

```text
https://username:password@gate.example.com:10001
https://username:password@gate.example.com:10002
```

or:

```text
host.example.com:10001:username:password
```

Lines beginning with `#` are ignored. The implementation generates the
provider session behavior expected by the supplied endpoint configuration; do
not add a session ID unless the provider specifically requires one.

## Scheduling automatic runs

1. Open the Actor in the Apify Console.
2. Create a schedule under **Schedules**.
3. Select the desired timezone and cron expression.
4. Set the Actor input on the schedule, including `workers` and
   `apifyProxyGroup`.
5. Configure a timeout and memory size appropriate for a full scrape.
6. Run the schedule once manually and verify row counts before relying on it.

A scheduled run gets a new run ID. The Actor uses the run ID in its progress
checkpoint so a new scheduled run is treated as new work, while a platform
migration that restarts the same run can skip phases that already completed.

Avoid overlapping schedules unless duplicate data is acceptable. A second run
can visit the same properties while the first run is still using proxy
bandwidth and writing to storage.

## API usage

The default Dataset is the API output. After a run finishes, use the Apify API
or the Dataset tab in the Console to read items or download CSV/JSON.

### Start a run with the Apify API

Replace `ACTOR_ID`, `TOKEN`, and the input values with your own values:

```bash
curl -X POST \
  "https://api.apify.com/v2/acts/ACTOR_ID/runs?token=TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "workers": 10,
    "headless": false,
    "apifyProxyGroup": "RESIDENTIAL"
  }'
```

The response contains the run and default Dataset identifiers. Keep the API
token private and prefer an environment variable in scripts.

### Read Dataset items

```bash
curl "https://api.apify.com/v2/datasets/DATASET_ID/items?clean=true&format=json&token=TOKEN"
```

For CSV output:

```bash
curl "https://api.apify.com/v2/datasets/DATASET_ID/items?clean=true&format=csv&token=TOKEN" \
  -o apartments.csv
```

### Poll a run

```bash
curl "https://api.apify.com/v2/actor-runs/RUN_ID?token=TOKEN"
```

Use the run status to distinguish `SUCCEEDED`, `FAILED`, `ABORTED`, and
`TIMED-OUT`. Rows may already exist in the Dataset after a partial failure
because the Actor streams them during execution.

## Dataset schema

Each output item uses these fields:

| Field | Description |
| --- | --- |
| `apt_number` | Apartment or unit identifier. |
| `unit_model_combined` | Combined floorplan/model label. |
| `beds` | Bedroom count or source value. |
| `baths` | Bathroom count or source value. |
| `sqft` | Square footage. |
| `rent` | Advertised rent. |
| `available_date` | Availability date. |
| `special_promotion` | Promotion or concession text. |
| `property_name` | Source property's display name. |
| `source_url` | URL scraped for the unit. |
| `scraped_at` | Scrape timestamp. |
| `adara_property` | Matching Adara property name from `asset_mapper.py`. |

The Actor deduplicates rows for the optional Yotta upload using
`apt_number`, `unit_model_combined`, and `source_url`, keeping the latest
`scraped_at`. Dataset rows themselves can contain duplicates after a restart;
this is intentional so incremental progress is not lost.

## Persistent storage and restarts

Apify containers are ephemeral. The Actor persists these files in the default
Key-Value Store between scheduled runs:

- `failure_history.json`
- `normal_failure_history.json`
- `url_model_cache.json`

During a run, progress checkpoints are also stored in `run_progress.json`.
Incremental unit rows are pushed to the Dataset from
`incremental_units.jsonl` while the scraper is running. This protects rows
already collected if the container is migrated or the process exits later.

Diagnostic screenshots are uploaded to the Key-Value Store with keys beginning
with `diag-`. They can be viewed from the run's **Storage** tab.

## Yotta delivery

Yotta delivery is optional. Set both fields:

```json
{
  "yottaApiUrl": "https://example.yotta.endpoint/upload",
  "yottaSecretKey": "<secret>"
}
```

The Actor builds the upload CSV from the run's Dataset, not only from the
container's local combined CSV. This preserves Engrain rows across an Apify
migration. The upload filename follows the expected
`dataset_adara-competitor-apartment-scraper_<timestamp>.csv` pattern.

Yotta failures are logged as warnings and do not fail the scrape because the
Dataset remains the primary successful output. A successful upload is
checkpointed so a same-run migration does not upload the same batch twice.

## Local development

The production entrypoint depends on Apify Actor storage and environment
variables, so local execution is best used for debugging individual crawler
components. Install dependencies with:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Chrome/ChromeDriver and a display are required for Selenium execution. To run
the wrapper locally, provide the required Apify environment and storage
configuration through the Apify local Actor workflow rather than committing
runtime state files.

For a local pipeline invocation, the underlying executor supports:

```bash
python3 bulk_executor.py --workers 2
python3 bulk_executor.py --workers 2 --headless
python3 bulk_executor.py --group-only
```

The normal source-of-truth for URLs and property groups is `site_urls.py`; the
matching Adara names and output mapping are maintained in `asset_mapper.py`.

## Troubleshooting

### No proxy is being used

Check that the Actor has Apify Proxy enabled and that
`APIFY_PROXY_PASSWORD` is available to the run. Also check that
`apifyProxyGroup` is not set to `NONE`. The log should say that proxy sessions
were generated. If an explicit `proxyList` is supplied, it overrides Apify
Proxy.

### Many sites return empty results or challenge pages

Use Residential Proxy with US exits, reduce concurrency, and inspect the run
logs and `diag-*` screenshots. If the site uses Turnstile, configure
`capsolverApiKey`. A single proxy IP or direct egress is much more likely to be
blocked across the full URL list.

### The run has partial Dataset data

This is expected after a worker or platform failure because rows are streamed
during the run. Check the run status and logs, then inspect the Dataset before
retrying. A same-run migration uses progress checkpoints to avoid repeating
completed phases.

### Yotta did not receive a file

Confirm that both `yottaApiUrl` and `yottaSecretKey` contain real values. Check
the run log for the HTTP status or upload exception. Yotta delivery is
non-fatal, so the run can succeed while the upload is rejected.

### The Actor times out or runs out of memory

Lower `workers`, increase Actor memory and timeout, and avoid overlapping
schedules. Browser-based scraping is resource-intensive, especially when many
property sites load large JavaScript applications.

## Project layout

| File | Purpose |
| --- | --- |
| `main.py` | Apify Actor entrypoint, storage, Dataset streaming, and Yotta upload. |
| `bulk_executor.py` | Runs both crawler phases and produces grouped CSV output. |
| `engrain_harvester.py` | Engrain/SightMap and related interactive-map crawler. |
| `unit_crawler.py` | Normal-layout apartment availability crawler. |
| `proxy_handler.py` | Proxy parsing, worker assignment, local Chrome tunnel, and session renewal. |
| `site_urls.py` | Scrape URL lists. |
| `asset_mapper.py` | Property mapping used to add `adara_property`. |
| `crawler_helpers.py` | Selenium/Chrome setup and browser helpers. |
| `Dockerfile` | Apify Selenium image and production command. |
| `requirements.txt` | Pinned Python dependencies. |

## Security and operating notes

- Treat Apify API tokens, proxy passwords, CapSolver keys, SMTP credentials,
  webhook URLs, and Yotta secrets as secrets.
- Do not put credentials in `site_urls.py`, `proxy_handler.py`, Git, or Docker
  image layers.
- Scrape only sites and data that you are authorized to access, and respect
  applicable terms, privacy requirements, and rate limits.
- Review proxy and Apify usage costs before increasing `workers` or schedule
  frequency.