"""
utils.py — Driver factory, utility functions, regex constants, and data extraction helpers.
Shared by scraper_engrain.py and scraper_normal.py.
"""

import re
import time
from datetime import datetime, timedelta

from seleniumbase import Driver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

DEBUG = True

# ── REGEX (shared across all models) ─────────────────────────────────────────
RE_APT = re.compile(
    r'(?:APT|Apt|Apartment)\s*[:#]?\s*((?:[A-Za-z]{1,2}-?)?\d[\d\w-]*)'
    r'|#\s*((?:[A-Za-z]{1,2}-?)?\d[\d\w-]*)'
    r'|\bUNIT\s+([\w-]{2,})',
    re.I)
RE_BEDS   = re.compile(r'(\d+)\s*(?:Bed(?:room)?s?|Bd|BR)\b', re.I)
RE_BATH   = re.compile(r'(\d+\.?\d*)\s*(?:Bath(?:room)?s?|Ba)\b', re.I)
RE_SQFT   = re.compile(r'([\d,]+)\s*(?:sq\.?\s*ft|Sq\.?\s*Ft|SF)\b', re.I)
RE_PRICE  = re.compile(r'\$([\d,]+(?:\.\d{2})?)', re.I)
RE_DATE_EXPLICIT = re.compile(
    r'\b(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b'
    r'|\b(\d{1,2}/\d{1,2})\b'
    r'|Available(?:\s+on)?\s+((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+\d+\w*)'
    r'|\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+\d+,?\s*\d{2,4})', re.I)
RE_DATE = re.compile(
    r'Available\s+(?:Now|Immediately|in\s+\d+\s+days?|on\s+[\w]+\s+\d+\w*|[\w]+\s+\d+\w*)'
    r'|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+\d+\w*'
    r'|\bNow\b',
    re.I)
RE_PROMO = re.compile(
    r'(?:'
    r'\d+\s*(?:month|week|day)s?\s*(?:free|off|rent|credit)'
    r'|(?:one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:month|week)s?\s*free'
    r'|\bfree\b.{0,40}(?:month|week|rent|fee|move|look)'
    r'|waived?\b.{0,30}(?:fee|admin|application|app\b)'
    r'|(?:fee|admin|application\s+fee).{0,15}waived'
    r'|look\s*(?:&|and)\s*lease'
    r'|\$\s*[\d,]+\s*(?:off|credit|gift|bonus|saving|when\s+you)'
    r'|save\s+up\s+to\s+\$\s*[\d,]+'
    r'|save\s+\$\s*[\d,]+'
    r'|up\s+to\s+\$\s*[\d,]+\s*(?:off|savings?|back)'
    r'|\$\s*[\d,]+\s*(?:move-in\s+special|move\s+in\s+special)'
    r'|\$\s*[\d,]+\s*(?:off|savings?)\s*(?:on|when|if|your)?'
    r'|special\s+offer|limited\s+time|move.in\s+special'
    r'|no\s+(?:application|admin|deposit)\s+fee'
    r'|(?:month|week)\s+free\b'
    r'|free\s+(?:month|week|rent)'
    r'|reduced\s+(?:rent|rate|price)'
    r'|concession|incentive'
    r'|\$\s*[\d,]+\s+to\s+(?:apply|move)'
    r'|move.{0,10}(?:for|at)\s+\$\s*[\d,]+'
    r'|\d+\s*weeks?\s*(?:move.{0,10})?\s*(?:in\s+)?credit'
    r'|\$\s*[\d,]+\s+on\s+(?:your\s+)?(?:first|1st|second|2nd|third|3rd)\s+(?:full\s+)?month'
    r'|(?:spring|summer|fall|winter)\s+(?:special|saving|deal|offer)'
    r')',
    re.I)
RE_ADDRESS = re.compile(r',\s*[A-Z]{2}\s+\d{5}', re.I)

_PROMO_LEADING_NOISE = re.compile(
    r'^(?:skip\s+to\s+(?:main\s+)?content|[×✕]\s*|\*\s*required\s+field|'
    r'close\s+(?:home\s+)?|\bx\b\s+|___+\s*|#info-svg\{[^}]*\}\s*|'
    r'sorry!?\s*nothing\s+matches\s+those\s+filters\.?\s*)\s*',
    re.I
)
_PROMO_TRAILING_NOISE = re.compile(
    # After sentence boundary — cut from CTA word to end
    r'(?<=[.!?])\s+(?:Menu\b|Apply\s+Now\b|Schedule\s+(?:a\s+)?Tour\b|'
    r'View\s+(?:All\s+)?Floor\s+Plans?\b|Floor\s+Plans?\b|'
    r'Spacious\s+\d|\d+\s*(?:Bed|Bath)|'
    r'Contact\s+Us\b|Show\s+Me\b|Click\s+Here\b|Learn\s+More\b).*$'
    # Unconditional — always trailing noise, cut from here to end
    r'|\s*(?:No\s+Thanks|Got\s+It|Show\s+Me|'
    r'Launch\s+Custom\s+Nudge\s+modal|'
    r'Powered\s+by\s+RentCafe|WEBSITE\s+DESIGN\s+BY|'
    r'Cookies?\s+Button|Smoke\s+Free\s+Community|'
    r'Managed\s+by\b|FOLLOW\s+US\b|'
    r'APPLY\s+NOW|SCHEDULE\s+A?\s*TOUR|Menu\s+APPLY|Menu\s+SCHEDULE|'
    r'Menu\b\s+[A-Z]{2}|'
    r'Apply\s*Now\s*No\s*Thanks|'
    r'Name:\s*\*\s*Email:\s*\*|'
    r'Select\s+Language\b|'
    r'\.[\w#][\w#.,>\s-]*\{[^{}]*\}|'
    r'VIEW\s+FLOOR\s+PLANS?\b|BOOK\s+A\s+TOUR\b|'
    r'\(\d{3}\)\s*\d{3}[.\-\s]\d{4}|\d{3}[.\-\s]\d{3}[.\-\s]\d{4}'
    r').*$',
    re.I
)

_PROMO_JUNK = re.compile(
    r'widgetid|widgetId|"configs"\s*:'
    r'|we.re committed to transparency'
    r'|pricing shown includes base rent'
    r'|base rent and.*fees'
    r'|lease cost calculator'
    r'|this calculator is designed'
    r'|calculator.*move.in cost'
    r'|console\.log\('
    r'|\.cls-\d+\s*\{'
    # HTML / JavaScript / CSS code leaking into text
    r'|<[a-z][a-z0-9]*[\s>/]'
    r'|function\s+\w+\s*\('
    r'|addEventListener\s*\(|getElementById\b|querySelector\b'
    r'|localStorage\b|sessionStorage\b'
    r'|var\s*\(--|\.style\.\w+\s*='
    r'|viewBox\s*=|srcset\s*='
    r'|window\.setTimeout\b|setInterval\b'
    r'|toggleBanner\b|stickyHeader\b|initializeDesktopBanner\b'
    r'|highContrastOn\b'
    r'|[A-Za-z0-9+/]{50,}'    # base64 / long token strings
    r'|#om-[a-z0-9-]+'        # OptinMonster element IDs
    r'|\.om-[a-z]'            # OptinMonster CSS classes
    ,
    re.I
)


# ── LOGGING ───────────────────────────────────────────────────────────────────
def dbg(wid, msg):
    if DEBUG:
        print(f"[{datetime.now().strftime('%H:%M:%S')}][W{wid}]{msg}", flush=True)


# ── DRIVER ────────────────────────────────────────────────────────────────────
# Resources blocked via CDP Network.setBlockedURLs on every driver instance.
# Patterns use glob-style wildcards (*). Applied to all frames including iframes.
# Only blocks things that are never needed for DOM scraping:
#   media files, font files, analytics/tracking, chat widgets, social pixels,
#   PDF floor plans, third-party CDN CSS (e.g. Bootstrap, Font Awesome).
_CDP_BLOCKED_URLS = [
    # ── Media / documents ──────────────────────────────────────────────────────
    "*.mp4", "*.webm", "*.ogg", "*.avi", "*.mov", "*.wmv", "*.m4v",
    "*.mp3", "*.aac", "*.wav", "*.flac", "*.m4a",
    "*.pdf",
    # ── 3D model / geometry files (Engrain SightMap building renders) ──────────
    "*.glb", "*.gltf", "*.bin",
    # ── SVG files (SightMap floor plan maps, icon sprites) ─────────────────────
    "*.svg",
    # ── Fonts (belt-and-suspenders with --disable-remote-fonts flag) ───────────
    "*.woff", "*.woff2", "*.ttf", "*.eot", "*.otf",
    # ── Google analytics / ads / tag manager ───────────────────────────────────
    "*google-analytics.com*",
    "*googletagmanager.com*",
    "*googlesyndication.com*",
    "*doubleclick.net*",
    "*google-adservices.com*",
    "*googleadservices.com*",
    "*fonts.googleapis.com*",           # Google Fonts CSS (files blocked by Chrome flag)
    # ── Meta / Facebook ────────────────────────────────────────────────────────
    "*connect.facebook.net*",
    "*facebook.com/tr*",
    # ── Microsoft / Bing ───────────────────────────────────────────────────────
    "*clarity.ms*",
    "*bat.bing.com*",
    # ── Session recording / heatmaps ───────────────────────────────────────────
    "*hotjar.com*",
    "*fullstory.com*",
    "*logrocket.com*",
    "*mouseflow.com*",
    "*crazyegg.com*",
    "*luckyorange.com*",
    "*smartlook.com*",
    # ── Live chat / support widgets ────────────────────────────────────────────
    "*intercom.io*",
    "*intercomcdn.com*",
    "*widget.intercom.io*",
    "*crisp.chat*",
    "*client.crisp.chat*",
    "*drift.com*",
    "*driftt.com*",
    "*livechatinc.com*",
    "*freshchat.com*",
    "*wchat.freshchat.com*",
    "*zopim.com*",
    "*tawk.to*",
    "*widget.tawk.to*",
    # ── Marketing / CRM ────────────────────────────────────────────────────────
    "*marketo.net*",
    "*pardot.com*",
    "*hsforms.com*",
    "*hs-scripts.com*",
    "*hs-analytics.net*",
    # ── Analytics platforms ────────────────────────────────────────────────────
    "*segment.com/analytics*",
    "*cdn.segment.com*",
    "*mixpanel.com*",
    "*amplitude.com*",
    "*heap.io*",
    "*heapanalytics.com*",
    # ── Social / ad retargeting ────────────────────────────────────────────────
    "*platform.twitter.com*",
    "*syndication.twitter.com*",
    "*linkedin.com/insight*",
    "*snap.licdn.com*",
    "*static.ads-twitter.com*",
    "*ads.tiktok.com*",
    "*analytics.tiktok.com*",
    "*adroll.com*",
    "*quantserve.com*",
    "*scorecardresearch.com*",
    # ── Error tracking (no UI impact) ──────────────────────────────────────────
    "*sentry.io*",
    "*browser.sentry-cdn.com*",
    "*bugsnag.com*",
    "*rollbar.com*",
    # ── Icon font CDNs ─────────────────────────────────────────────────────────
    "*use.fontawesome.com*",
    "*kit.fontawesome.com*",
    "*use.typekit.net*",
    "*fast.fonts.net*",
    # ── Stylesheets (not needed for DOM scraping) ──────────────────────────────
    "*.css",
    # ── AI leasing / chat widgets ──────────────────────────────────────────────
    "*eliseai.com*",
    "*meetelise.com*",
    "*kukun.com*",
    # ── Call tracking ─────────────────────────────────────────────────────────
    "*callrail.com*",
    # ── Marketing / session analytics ─────────────────────────────────────────
    "*jonahdigital.com*",
    "*posthog.com*",
    "*cdn.cookielaw.org*",
    "*optanon.com*",
    "*cookiepro.com*",
    # ── CRM / scheduling widgets ───────────────────────────────────────────────
    "*knockcrm.com*",
    "*leasehawk.com*",
    "*rentsync.com*",
    # ── Video stream formats ───────────────────────────────────────────────────
    "*.m3u8",
    "*.ts",
    # ── RealPage ad network only (not API paths) ──────────────────────────────
    "*rlpnetwork.com*",
    # ── Review / survey widgets ────────────────────────────────────────────────
    "*revyoos.com*",
    "*satisfacts.com*",
    "*apartmentratings.com/widget*",
    # ── Scheduling / chat widgets ──────────────────────────────────────────────
    "*calendly.com/assets*",
    "*tidio.com*",
    "*podium.com/widget*",
    "*appointlet.com*",
    # ── A/B testing / survey platforms ────────────────────────────────────────
    "*optimizely.com*",
    "*qualtrics.com*",
    "*survicate.com*",
    # ── Video / virtual tour players ──────────────────────────────────────────
    "*matterport.com*",
    "*cdn.jwplayer.com*",
    # ── Leasing / tour chatbots (not in original list) ────────────────────────
    "*talkfurther.com*",
    "*funnelleasing.com*",
    "*knck.io*",               # Knock CRM short domain (knockcrm.com already blocked)
    "*beans.ai*",
    # ── Accessibility overlay widgets ─────────────────────────────────────────
    "*audioeye.com*",
    "*userway.org*",
    "*acsbapp.com*",
    # ── Cookie consent (additional vendors) ───────────────────────────────────
    "*osano.com*",
    # ── Marketing automation / image optimizers ────────────────────────────────
    "*hy.ly*",
    "*theconversioncloud.com*",
    "*shortpixel.ai*",
    "*powerstarsbuilding.com*",
    "*canva.com*",
    # ── Application monitoring / error tracking ────────────────────────────────
    "*newrelic.com*",
    "*nr-data.net*",
    # ── Ad exchange ───────────────────────────────────────────────────────────
    "*adsrvr.org*",
    # ── Video players / hosting ────────────────────────────────────────────────
    "*fast.wistia.com*",
    "*fast.wistia.net*",
    "*embedwistia-a.akamaihd.net*",
    "*player.vimeo.com*",
    "*f.vimeocdn.com*",
    "*www.youtube.com/embed*",
    # ── Live chat (additional vendors) ────────────────────────────────────────
    "*static.zdassets.com*",            # Zendesk widget
    "*ekr.zdassets.com*",
    "*cdn.olark.com*",
    "*v2.zopim.com*",                   # Zendesk legacy
    "*widget.freshworks.com*",
    # ── Reputation / review widgets ────────────────────────────────────────────
    "*reviews.birdeye.com*",
    "*widget.reputation.com*",
    "*widget.guestsuites.com*",
]


def make_driver(headless=False, proxy_port=None):
    """SINGLE shared driver factory for BOTH scrapers (engrain_harvester and
    unit_crawler). engrain_harvester imports this instead of defining its own.

    This body is the construction that was PROVEN to work on Chrome 150 in
    production (engrain phase: 77/83 full run, 3/3 test). An earlier divergent
    copy in this file added `page_load_strategy='eager'` and an immediate
    `execute_script("return 1")` right after Driver() — under UC mode that
    combination triggered 'Runtime.evaluate wasn't found' and killed the entire
    unit_crawler phase (0/175) while engrain, using the version below, worked
    fine. The two copies had silently drifted; consolidating to one prevents
    that whole class of bug. Keep the two scrapers on THIS one function."""
    import platform
    is_linux = platform.system() == 'Linux'
    extra = (
        '--disable-dev-shm-usage,'
        '--disable-extensions,'
        '--no-first-run,'
        '--disable-background-networking,'
        '--disable-default-apps,'
        '--mute-audio,'
        '--disable-sync,'
        '--disable-translate,'
        '--disable-background-timer-throttling,'
        '--disable-renderer-backgrounding,'
        '--disable-backgrounding-occluded-windows,'
        '--disable-remote-fonts,'
        '--disable-webgl,'
        '--disk-cache-size=67108864,'
        '--media-cache-size=1,'
        '--disable-component-update,'
        '--disable-breakpad,'
        '--disable-domain-reliability,'
        '--disable-speculative-preconnect,'
        '--metrics-recording-only,'
        '--disable-back-forward-cache,'
        '--safebrowsing-disable-auto-update,'
        '--disable-component-extensions-with-background-pages,'
        '--blink-settings=imagesEnabled=false,'
        '--disable-features=PrefetchPrivacyChanges,Prerender2,SpeculationRulesPrefetchFuture,SpeculationRulesPrefetchProxy'
    )
    if proxy_port:
        extra += f',--proxy-server=127.0.0.1:{proxy_port}'
    last_err = None
    for attempt in range(3):
        d = None
        try:
            d = Driver(
                uc=True, headless2=headless, disable_csp=True,
                no_sandbox=is_linux,
                disable_gpu=headless,
                chromium_arg=extra,
            )
            # NOTE: deliberately NO page_load_strategy='eager' and NO immediate
            # execute_script() here — both broke UC mode on Chrome 150. The CDP
            # block below is wrapped in try/except so a hiccup there is non-fatal.
            try:
                d.execute_cdp_cmd("Network.enable", {})
                d.execute_cdp_cmd("Network.setBlockedURLs", {"urls": _CDP_BLOCKED_URLS})
                d.execute_cdp_cmd("Network.setCacheDisabled", {"cacheDisabled": False})
                d.execute_cdp_cmd("Network.setBypassServiceWorker", {"bypass": True})
                d.execute_cdp_cmd("Network.setExtraHTTPHeaders",
                                  {"headers": {"Accept-Encoding": "br, zstd, gzip"}})
                d.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": (
                    "(function(){"
                    "var o=new MutationObserver(function(m){"
                    "m.forEach(function(x){"
                    "x.addedNodes.forEach(function(n){"
                    "if(n.tagName==='LINK'&&"
                    "(n.rel==='prefetch'||n.rel==='prerender'||"
                    "(n.rel==='preload'&&n.getAttribute('as')==='fetch')))"
                    "n.remove();})});});"
                    "o.observe(document.documentElement,{childList:true,subtree:true});"
                    "})()"
                )})
            except Exception:
                pass
            if not headless:
                try: d.maximize_window()
                except Exception: pass
            d.set_window_size(1920, 1080)
            d.set_page_load_timeout(45)
            return d
        except Exception as e:
            last_err = e
            # Tear down a half-initialized driver so a failed attempt doesn't
            # leak a Chrome/chromedriver process.
            try:
                if d is not None:
                    d.quit()
            except Exception:
                pass
            if attempt == 2:
                raise
            time.sleep(3 if attempt == 0 else 8)


# ── DOM HELPERS ───────────────────────────────────────────────────────────────
def dismiss(driver):
    # Single JS pass: one IPC call instead of 10 separate XPath DOM traversals.
    # JS .click() bypasses visibility checks — handles fixed/sticky overlays too.
    # Strip trailing punctuation before matching so "Got it!" matches "got it".
    try:
        driver.execute_script("""
            var kws = ['accept all cookies','i accept all cookies','accept cookies',
                       'i accept','close','got it','dismiss','no thanks','accept',
                       'accept notice'];
            var els = document.querySelectorAll('button,a,[role="button"]');
            for (var i = 0; i < els.length; i++) {
                var t = (els[i].innerText || els[i].textContent || '')
                            .trim().toLowerCase().replace(/\\s+/g,' ')
                            .replace(/[!.,;:?]+$/, '');
                if (kws.indexOf(t) !== -1) { els[i].click(); break; }
            }
            // Bootstrap modals: click any visible [data-dismiss="modal"] button
            var dm = document.querySelectorAll('[data-dismiss="modal"],[data-bs-dismiss="modal"]');
            for (var j = 0; j < dm.length; j++) {
                var s = dm[j];
                if (s.offsetParent !== null) { s.click(); break; }
            }
        """)
    except Exception:
        pass
    try:
        driver.find_element(By.TAG_NAME, 'body').send_keys(Keys.ESCAPE)
    except Exception:
        pass


def js_click(driver, el):
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
    time.sleep(0.2)
    driver.execute_script("arguments[0].click();", el)


def safe_text(el):
    try:
        return (el.get_attribute('textContent') or el.text or '').strip()
    except:
        return ''


def wait_for_page_load(driver, timeout=15):
    start = time.time()
    while time.time() - start < timeout:
        state = driver.execute_script("return document.readyState;")
        if state == 'complete':
            return True
        time.sleep(0.5)
    return False


def _get_transfer_bytes(driver):
    try:
        # Use encodedBodySize as fallback for cross-origin resources where
        # transferSize is redacted to 0 by CORS Timing-Allow-Origin restrictions.
        return driver.execute_script("""
            var total = 0;
            var nav = performance.getEntriesByType('navigation');
            if (nav.length) {
                var n = nav[0];
                total += n.transferSize || n.encodedBodySize || n.decodedBodySize || 0;
            }
            performance.getEntriesByType('resource').forEach(function(r) {
                total += r.transferSize || r.encodedBodySize || r.decodedBodySize || 0;
            });
            return total;
        """) or 0
    except Exception:
        return 0


def _fmt_bytes(n):
    if n >= 1_073_741_824:
        return f"{n / 1_073_741_824:.2f} GB"
    if n >= 1_048_576:
        return f"{n / 1_048_576:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def scroll_to_bottom(driver, pause=0.5):
    # document.body can be null mid-navigation or on error/empty documents
    # (seen live on risefossilcreek.com's Model 4 fallback) — guard every read
    # so a bad moment degrades to "no scroll" instead of crashing the strategy.
    _H = "return document.body ? document.body.scrollHeight : 0;"
    _SCROLL = "if (document.body) window.scrollTo(0, document.body.scrollHeight);"
    last_height = driver.execute_script(_H)
    for _ in range(20):
        driver.execute_script(_SCROLL)
        time.sleep(pause)
        new_height = driver.execute_script(_H)
        if new_height == last_height:
            break
        last_height = new_height
    time.sleep(0.3)


# ── DATA EXTRACTION ───────────────────────────────────────────────────────────
def get_rent(text):
    m = re.search(r'\$([\d,]+(?:\.\d{2})?)\s*(?:Base\s*Rent|/\s*mo)', text, re.I)
    if m:
        v = float(m.group(1).replace(',', ''))
        if 300 <= v <= 15000:
            return f"${int(v):,}"
    m = re.search(r'(?:Starting\s+at|Base\s+Rent|Rent)\s*:?\s*\$\s*([\d,]+(?:\.\d{2})?)', text, re.I)
    if m:
        v = float(m.group(1).replace(',', ''))
        if 300 <= v <= 15000:
            return f"${int(v):,}"
    m = re.search(r'\$([\d,]+(?:\.\d{2})?)\*?\s*[-\u2013\u2014]\s*\*?\$([\d,]+)', text)
    if m:
        lo = float(m.group(1).replace(',', ''))
        hi = float(m.group(2).replace(',', ''))
        v = min(lo, hi)
        if 300 <= v <= 15000:
            return f"${int(v):,}"
    for m in RE_PRICE.finditer(text):
        v = float(m.group(1).replace(',', ''))
        pre_snip = text[max(0, m.start() - 40):m.start()]
        if 300 <= v <= 15000 and not re.search(
                r'deposit|admin fee|app(?:lication)?\s*fee|call\s+for|please\s+call',
                pre_snip, re.I):
            return f"${int(v):,}"
    return ''


def get_date(text):
    text = str(text or '').strip()
    if not text:
        return ''
    today = datetime.now()
    current_year = today.year
    clean_text = re.sub(r'(\d)(st|nd|rd|th)\b', r'\1', text, flags=re.I)
    clean_text = re.sub(r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.', r'\1', clean_text, flags=re.I)
    clean_compact = re.sub(r'[^a-z]+', '', clean_text.lower())

    m_days = re.search(r'available\s+in\s+(\d+)\s+days?', clean_text, re.I)
    if m_days:
        return (today + timedelta(days=int(m_days.group(1)))).strftime('%m/%d/%Y')

    if (re.search(r'\bavailable\b', clean_text, re.I)
            and not re.search(r'\b(?:not|no)\s+available\b', clean_text, re.I)
            and not re.search(r'\b(?:check|view|see|browse)\s+availab', clean_text, re.I)
            and not RE_DATE_EXPLICIT.search(clean_text)):
        return today.strftime('%m/%d/%Y')

    if re.search(
        r'\bAvailable\s+Now\b|\bAvailable\s+Immediately\b'
        r'|\bImmediately\s+Available\b|\bMove\s*-?\s*in\s+(?:Today|Now)\b'
        r'|\bReady\s+Now\b|\bVacant\b',
        clean_text, re.I
    ):
        if not RE_DATE_EXPLICIT.search(clean_text):
            return today.strftime('%m/%d/%Y')

    if clean_compact in {'now', 'availablenow', 'available', 'immediate', 'immediately',
                         'availableimmediately', 'readynow', 'movinnow',
                         'moveintoday', 'vacant'}:
        return today.strftime('%m/%d/%Y')

    raw = ''
    m_iso = re.search(r'\b(\d{4}[-/]\d{1,2}[-/]\d{1,2})\b', clean_text)
    if m_iso:
        raw = m_iso.group(1).strip()
    m = RE_DATE_EXPLICIT.search(clean_text)
    if m and not raw:
        raw = (m.group(1) or m.group(2) or m.group(3) or m.group(4) or '').strip()
    if not raw:
        m = re.search(r'Date\s+Available[:\s]+(\d{1,2}/\d{1,2}/\d{2,4})', clean_text, re.I)
        if m:
            raw = m.group(1).strip()
    if not raw:
        m = RE_DATE.search(clean_text)
        raw = m.group(0).strip() if m else ''
    if not raw:
        return ''

    parsed = None
    for fmt in ('%m/%d/%Y', '%m-%d-%Y', '%m/%d/%y', '%m-%d-%y'):
        try:
            parsed = datetime.strptime(raw, fmt)
            break
        except:
            pass
    if not parsed:
        for fmt in ('%Y-%m-%d', '%Y/%m/%d'):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except:
                pass
    if not parsed:
        m2 = re.match(r'^(\d{1,2})[/-](\d{1,2})$', raw)
        if m2:
            month, day = int(m2.group(1)), int(m2.group(2))
            if 1 <= month <= 12 and 1 <= day <= 31:
                try:
                    parsed = datetime(current_year, month, day)
                    if parsed.date() < today.date():
                        parsed = datetime(current_year + 1, month, day)
                except:
                    pass
    if not parsed:
        month_map = {'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
                     'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12}
        m3 = re.search(
            r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+(\d{1,2}),?\s*(\d{4})?',
            raw, re.I)
        if m3:
            month = month_map[m3.group(1)[:3].lower()]
            day = int(m3.group(2))
            year = int(m3.group(3)) if m3.group(3) else current_year
            try:
                parsed = datetime(year, month, day)
                if not m3.group(3) and parsed.date() < today.date():
                    parsed = datetime(current_year + 1, month, day)
            except:
                pass
    if not parsed:
        long_months = {'january': 1, 'february': 2, 'march': 3, 'april': 4, 'may': 5,
                       'june': 6, 'july': 7, 'august': 8, 'september': 9, 'october': 10,
                       'november': 11, 'december': 12}
        m4 = re.search(
            r'(January|February|March|April|May|June|July|August|'
            r'September|October|November|December)\s+(\d{1,2}),?\s*(\d{4})?',
            clean_text, re.I)
        if m4:
            month = long_months[m4.group(1).lower()]
            day = int(m4.group(2))
            year = int(m4.group(3)) if m4.group(3) else current_year
            try:
                parsed = datetime(year, month, day)
                if not m4.group(3) and parsed.date() < today.date():
                    parsed = datetime(current_year + 1, month, day)
            except:
                pass
    if not parsed:
        return raw
    return parsed.strftime('%m/%d/%Y')


def _enrich_model(model, *parts):
    model = re.sub(r'\s+', ' ', str(model or '')).strip()
    source_text = ' '.join(str(p or '') for p in ((model,) + parts))
    source_text = re.sub(r'[_/,+()-]+', ' ', source_text.lower())
    source_text = re.sub(r'\s+', ' ', source_text).strip()
    existing = f" {model.lower()} "
    additions = []

    def add(label, patterns):
        nonlocal existing
        if any(re.search(pattern, source_text) for pattern in patterns) and f" {label.lower()} " not in existing:
            additions.append(label)
            existing += f"{label.lower()} "

    add('Garage', [r'\bgarage\b', r'\bgar\b', r'\battached garage\b', r'\bdetached garage\b',
                   r'\bdirect access.*garage\b', r'\b2[- ]car garage\b'])
    add('Renovated', [r'\brenovated\b', r'\brenovation\b', r'\bupdated\b',
                      r'\bupgraded?\b', r'\bnewly renovated\b'])
    add('TownHome', [r'\btownhome\b', r'\btownhouse\b'])
    add('Loft', [r'\bloft\b'])
    add('View', [r'\bview\b'])

    return re.sub(r'\s+', ' ', f"{model} {' '.join(additions)}".strip())


def _marker_flags(model, *parts):
    text = ' '.join(str(p or '') for p in ((model,) + parts))
    normalized = re.sub(r'[_/,+()-]+', ' ', text.lower())
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    return {
        'garage': '✓' if re.search(r'\bgarage\b|\bgar\b|\b2[- ]car garage\b|\bdirect access.*garage\b', normalized) else '',
        'renovated': '✓' if re.search(r'\brenovated?\b|\brenovation\b|\bupdated\b|\bupgraded?\b', normalized) else '',
        'townhome': '✓' if re.search(r'\btownhome\b|\btownhouse\b', normalized) else '',
    }


_RE_VALID_APT_TOKEN = re.compile(
    r'^#?[A-Za-z]{0,3}\d{1,5}[A-Za-z]{0,3}(?:[-_]\d{1,5}[A-Za-z]?)?$')


def _repair_malformed_apt(apt, model, rent):
    """Repair apt_number values that captured a text block instead of a unit
    number — price lines ("Prices Starting at $1,118 Details"), expanded
    lease-term pricing panels ("Unit Term Pricing - 1208\\n8 Month $1,106..."),
    or unit numbers with button labels glued on ("1525\\nView Unit Tour").
    Verified against the 2026-08-18 production dataset: 143 rows across the
    RentVision/RRAC site families had one of these shapes.

    Strictly conditional: a value only counts as malformed if it contains a
    newline or '$', or is longer than 24 chars — no legitimate unit number in
    5,546 production rows trips any of those, so clean rows pass untouched.

    Returns (apt, rent): rent is backfilled from the blob when the row had
    none (the blob is where the price was trapped). When no unit number
    exists anywhere in the text, the row is a floorplan-level card — apt
    becomes "<model> (plan)", the same convention Model 14 already uses."""
    apt = str(apt or '').strip()
    if not apt or not ('\n' in apt or '$' in apt or len(apt) > 24):
        return apt, rent
    original = apt
    if not rent:
        rent = get_rent(original)
    m = re.search(r'Unit\s+Term\s+Pricing\s*[-–]\s*#?\s*'
                  r'([A-Za-z]{0,3}\d{1,5}[A-Za-z]{0,3})', original, re.I)
    if m:
        return m.group(1), rent
    first = original.split('\n')[0].strip().lstrip('#').strip()
    if _RE_VALID_APT_TOKEN.match(first):
        return first, rent
    model = str(model or '').strip()
    if model and '\n' not in model and '$' not in model and len(model) <= 40:
        return f"{model} (plan)", rent
    return original, rent


def make_row(d, prop, floor, url):
    d = dict(d)

    # ── apt_number: repair blob captures before any other processing ─────────
    _apt_fixed, _rent_fixed = _repair_malformed_apt(
        d.get('apt_number', ''), d.get('model_number', ''), d.get('rent', ''))
    d['apt_number'] = _apt_fixed
    if _rent_fixed and not d.get('rent'):
        d['rent'] = _rent_fixed

    # ── apt_number ────────────────────────────────────────────────────────────
    apt = re.sub(r'^(?:APT|Apt|apt|#|Apartment\s*#?:?\s*|Unit\s*#?:?\s*)\s*', '', str(d.get('apt_number', ''))).strip().lstrip('#').strip()
    if re.match(r'^\d+[xX]\d+$', apt):  # plan code like "1x1", "2x2" — not a unit number
        apt = ''

    # ── model_number ──────────────────────────────────────────────────────────
    raw_model = str(d.get('model_number', ''))
    raw_model = re.sub(r'(?i)\bONLY\s+\d+\s+LEFT\b.*', '', raw_model).strip()  # promo text
    raw_model = re.sub(r'\s+View\s+\d+.*$', '', raw_model, flags=re.I).strip()  # "View 6 Apartments" button
    raw_model = re.sub(r'(?:^|\s+)Specials\b.*', '', raw_model, flags=re.I).strip()   # "Specials" promo suffix
    # Strip embedded stat lines: "N Beds N Baths NNN Sq.Ft [Renovated] [View...]"
    # appended to plan name (e.g. "A1 1 Bed 1 Bath 579 Sq.Ft View" → "A1").
    # Preserve Renovated/Garage/Townhome keywords from the stripped tail.
    _sm = re.search(r'\s+\d+\s*Beds?\s+\d[\d.]*\s*Baths?\s+[\d,]+\s*Sq\.?\s*Ft\.?(.*?)$',
                    raw_model, re.I | re.DOTALL)
    if _sm:
        _tail = _sm.group(1).strip()
        _extra = ' '.join(re.findall(r'\b(?:Renovated?|Garage|Townhome?)\b', _tail, re.I))
        raw_model = raw_model[:_sm.start()].strip()
        if _extra:
            raw_model = (raw_model + ' ' + _extra).strip()
    model = _enrich_model(raw_model, apt, d.get('raw_amenities', ''))

    # ── baths: normalize .0 suffix, clear non-standard decimals ──────────────
    baths = str(d.get('baths', ''))
    if baths:
        try:
            bv = float(baths)
            if bv == int(bv):
                baths = str(int(bv))          # "1.0" → "1"
            elif (bv * 2) != int(bv * 2):     # not a 0.5 multiple (e.g. 1.25) — bad match
                baths = ''
        except ValueError:
            pass
    d['baths'] = baths

    # ── beds: studio detection ────────────────────────────────────────────────
    beds = str(d.get('beds', ''))
    if not beds and re.search(r'\bstudio\b', (raw_model + ' ' + str(d.get('raw_amenities', ''))).lower()):
        beds = '0'
    d['beds'] = beds

    # ── sqft: extract from trailing number in plan name (e.g. "1 Bedroom, 1 Bath 800") ──
    sqft_val = str(d.get('sqft', '')).strip()
    if not sqft_val:
        _sq_m = re.search(r'\b(\d{3,4})\s*$', raw_model.strip())
        if _sq_m:
            v = int(_sq_m.group(1))
            if 200 <= v <= 5000:
                sqft_val = str(v)
        d['sqft'] = sqft_val

    d['apt_number'] = apt
    d['model_number'] = model
    d['available_date'] = get_date(d.get('available_date', '')) or datetime.now().strftime('%m/%d/%Y')
    d['unit_model_combined'] = f"{apt} {model}".strip() if (apt or model) else ''
    d.update(_marker_flags(model, apt, d.get('raw_amenities', ''), d.get('unit_model_combined', '')))
    return {
        **d,
        'property_name': prop,
        'floor': floor,
        'source_url': url,
        'scraped_at': datetime.now().isoformat(),
    }


def scrape_promotions(driver):
    promos, seen = [], set()

    def add_promo(txt):
        txt = ' '.join(str(txt or '').split()).strip()
        if not txt or len(txt) <= 10:
            return
        if _PROMO_JUNK.search(txt):
            return
        for seg in txt.split('|'):
            seg = seg.strip()
            if not seg:
                continue
            seg = _PROMO_LEADING_NOISE.sub('', seg).strip()
            seg = _PROMO_TRAILING_NOISE.sub('', seg).strip()
            # Deduplicate repeated sentences within the segment
            parts = re.split(r'(?<=[.!?])\s+', seg)
            seen_parts: list[str] = []
            for part in parts:
                if part.lower() not in [p.lower() for p in seen_parts]:
                    seen_parts.append(part)
            seg = ' '.join(seen_parts).strip()
            if len(seg) <= 10:
                continue
            if RE_PROMO.search(seg):
                key = seg.lower()[:80]
                if key not in seen:
                    seen.add(key)
                    promos.append(seg)

    for sel in ["[class*='promo']", "[class*='banner']", "[class*='offer']",
                "[class*='special']", "[class*='announcement']", "[class*='alert']",
                "[class*='ribbon']", "[class*='incentive']", "header", "[role='banner']",
                "[class*='hero']", "[class*='marquee']", "[class*='callout']",
                "[class*='move-in']", "[class*='movein']",
                "[class*='notice']", "[class*='notification']", "[class*='spotlight']",
                "[class*='deal']", "[class*='savings']", "[class*='discount']",
                "[class*='top-bar']", "[class*='topbar']", "[class*='site-header']",
                "[class*='leasing']", "[class*='concession']", "[class*='campaign']"]:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, sel):
                if el.is_displayed():
                    add_promo(safe_text(el))
        except:
            pass

    try:
        hidden_txt = driver.execute_script("""
            var sels = [
                '[class*="mc-property-specials"]',
                '[class*="property-specials"]',
                '[class*="specials-widget"]',
                '[class*="specials-ready"]'
            ];
            for (var s of sels) {
                var el = document.querySelector(s);
                if (el) return (el.innerText || el.textContent || '').trim();
            }
            return '';
        """)
        if hidden_txt:
            add_promo(hidden_txt)
    except:
        pass

    if not promos:
        try:
            specials_btn = None
            for btn_sel in ['.specials-text', '[class*="specials-text"]',
                            'span.special-tab-text', 'span.reveal-btn-label',
                            '[class*="reveal-btn"]']:
                els = driver.find_elements(By.CSS_SELECTOR, btn_sel)
                if els and els[0].is_displayed():
                    specials_btn = els[0]
                    break
            if specials_btn:
                js_click(driver, specials_btn)
                time.sleep(0.8)
                for modal_sel in ['[class*="featured-content-pop-out"]',
                                  '[class*="featured-content-pop-out-aside"]',
                                  '[class*="specials-modal"]', '[role="dialog"]']:
                    modal_els = driver.find_elements(By.CSS_SELECTOR, modal_sel)
                    if modal_els and modal_els[0].is_displayed():
                        add_promo(safe_text(modal_els[0]))
                        break
                for close_sel in ['[class*="modal"] [class*="close"]',
                                  '[role="dialog"] button', '[aria-label="Close"]']:
                    cls = driver.find_elements(By.CSS_SELECTOR, close_sel)
                    if cls and cls[0].is_displayed():
                        try:
                            js_click(driver, cls[0])
                        except:
                            pass
                        break
        except:
            pass

    try:
        lines = [' '.join(ln.split()).strip()
                 for ln in driver.find_element(By.TAG_NAME, 'body').text.split('\n')]
        for i, line in enumerate(lines):
            add_promo(line)
            if i + 1 < len(lines):
                add_promo((line + ' ' + lines[i + 1]).strip())
    except:
        pass
    # Keep only non-redundant promos: discard any that are substrings of a longer one
    unique: list[str] = []
    for p in sorted(promos, key=len, reverse=True):
        if not any(p.lower() in q.lower() for q in unique):
            unique.append(p)
    return ' | '.join(unique[:5]) if unique else ''