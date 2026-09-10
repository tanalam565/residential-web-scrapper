#!/usr/bin/env python3
"""
apartment_scraper.py — Normal layout property scraper (Models 3–14)
=====================================================================
Scrapes all non-Engrain apartment websites. Auto-detects which model to use per URL.
Models 3–14 cover G5 SPA, Entrata, Vue.js, RealPage, MAA, Venterra, MyResman, etc.
Called by batch_runner.py and task_scheduler.py.
"""

import sys, argparse, time, random, re, json, os
from multiprocessing import Process, Queue
from urllib.parse import urlparse, urljoin
from datetime import datetime, timedelta
import pandas as pd
import requests

from seleniumbase import Driver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from site_urls import NORMAL_URLS as ALL_URLS, NORMAL_URLS as DEFAULT_URLS, NORMAL_NAMES as PROPERTY_NAMES, get_property_name
from proxy_handler import ProxyPool
from crawler_helpers import (
    DEBUG, dbg, make_driver, dismiss, js_click, safe_text,
    wait_for_page_load, scroll_to_bottom, _get_transfer_bytes, _fmt_bytes,
    get_rent, get_date, make_row, scrape_promotions,
    RE_APT, RE_BEDS, RE_BATH, RE_SQFT, RE_PRICE,
    RE_DATE_EXPLICIT, RE_DATE, RE_PROMO, RE_ADDRESS,
)



# ══════════════════════════════════════════════════════════════════════════════
# MODEL 3 SCRAPER
# ══════════════════════════════════════════════════════════════════════════════
# Pattern: /floor-plans#/ page → floor plan cards with "View All Floor Plans"
#          or "AVAILABILITY" / "VIEW X APARTMENTS" buttons →
#          clicking takes to detail page with apartment cards →
#          BACK button returns to floor plans list → repeat.

def _get_view_apt_button_elements(driver):
    """
    Return one clickable WebElement per floor plan for 'View X Apartments' buttons.

    WHY JS-FIRST (not XPath + is_displayed):
      These SPA/widget sites (G5, Floor-Plans-Plus, etc.) keep ALL floor plan
      cards in the DOM from the start but hide extra ones via display:none on an
      ancestor container.  Selenium's is_displayed() returns False for anything
      inside a display:none subtree, so XPath + is_displayed() only ever finds
      the ~4 default-visible cards.

    THIS FUNCTION:
      1. document.querySelectorAll scans the FULL DOM regardless of CSS state.
      2. Filters by text: must contain 'view' AND 'apartment'; skips tour/contact/
         call/schedule as primary-action buttons (using own-text, not textContent,
         to avoid false positives from nested phone-number spans).
      3. Force-reveals hidden ancestors (display:none → display:block !important)
         so Selenium can click the returned elements.  Survives until the next
         React re-render; this function is called again each iteration.
      4. Deduplicates by floor-plan card container (first substantial ancestor
         element).  Each plan card → exactly one button, whether real-href or
         js-only.  Real-href buttons (SPA hash routes) are preferred over js
         duplicates on the same card.

    Works for all Model 3 site variants and can be reused for any SPA that hides
    floor plan sections behind an expand toggle.
    """
    try:
        results = driver.execute_script("""
            var results = [];
            var seenCards = [];   // DOM node dedup — one entry per floor-plan card
            var seenFrags = {};   // SPA fragment dedup for real-href buttons

            var skipStarts = ['tour','schedule','contact','call','apply','waitlist','request'];

            // querySelectorAll ignores CSS display:none — finds ALL buttons in DOM
            var candidates = Array.from(
                document.querySelectorAll('a,button,div[role="button"]')
            );

            candidates.forEach(function(btn) {
                // Quick pre-filter on full textContent
                var full = (btn.textContent || '').toLowerCase();
                if (!full.includes('view') || !full.includes('apartment')) return;

                // Use own-text (direct text nodes only) to avoid nested-span false positives
                var own = Array.from(btn.childNodes)
                    .filter(function(n){ return n.nodeType === 3; })
                    .map(function(n){ return n.textContent.trim(); })
                    .join(' ').toLowerCase().trim();
                var ft = own || full.trim().substring(0, 80);

                // Skip if primary action is NOT "view apartments"
                for (var si = 0; si < skipStarts.length; si++) {
                    if (ft.startsWith(skipStarts[si])) return;
                }

                // Handle href: skip non-SPA links (contact, schedule pages have no '#')
                var href = btn.getAttribute('href') || '';
                var isJS  = !href || href.startsWith('javascript:');
                var isSPA = href && !isJS && href.includes('#');
                var isExt = href && !isJS && !href.includes('#');
                if (isExt) return;  // link goes off-SPA (e.g. /contact) — skip

                // Dedup SPA-href buttons by fragment
                var frag = isSPA ? href.split('#').pop() : '';
                if (isSPA && frag) {
                    if (seenFrags[frag]) return;
                    seenFrags[frag] = true;
                }

                // Force-reveal: walk up ancestor chain, remove display:none
                // so Selenium's click/is_displayed sees the button after this call
                var node = btn.parentElement;
                for (var ri = 0; ri < 14 && node && node !== document.body; ri++) {
                    try {
                        if (window.getComputedStyle(node).display === 'none') {
                            node.style.setProperty('display', 'block', 'important');
                        }
                    } catch(e) {}
                    node = node.parentElement;
                }

                // Find floor-plan card container = first ancestor with real height
                var card = btn.parentElement;
                for (var ci = 0; ci < 12 && card && card !== document.body; ci++) {
                    if (card.offsetHeight > 60) break;
                    card = card.parentElement;
                }
                card = card || btn.parentElement;

                // Dedup by card container
                var cardIdx = seenCards.indexOf(card);
                if (cardIdx !== -1) {
                    // Already recorded this card — upgrade to real-href if current is better
                    if (isSPA && frag) {
                        var prev = results[cardIdx];
                        var prevHref = prev ? (prev.getAttribute('href') || '') : '';
                        if (!prevHref || prevHref.startsWith('javascript:') || !prevHref.includes('#')) {
                            results[cardIdx] = btn;  // prefer SPA-href over js-only
                        }
                    }
                    return;
                }

                seenCards.push(card);
                results.push(btn);
            });

            return results;
        """)
        return results if results else []
    except Exception:
        # Fallback: XPath (no force-reveal, finds only visible buttons)
        fallback = []
        seen = set()
        uc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
        lc = 'abcdefghijklmnopqrstuvwxyz'
        for xp in [
            f"//a[contains(translate(normalize-space(.),'{uc}','{lc}'),'view') and contains(translate(normalize-space(.),'{uc}','{lc}'),'apartment')]",
            f"//button[contains(translate(normalize-space(.),'{uc}','{lc}'),'view') and contains(translate(normalize-space(.),'{uc}','{lc}'),'apartment')]",
        ]:
            try:
                for el in driver.find_elements(By.XPATH, xp):
                    if not el.is_displayed(): continue
                    t = safe_text(el).strip().lower()
                    if t not in seen:
                        seen.add(t)
                        fallback.append(el)
            except:
                pass
        return fallback


def _wait_for_stable_buttons(driver, expected_count=0, max_wait=25, wid=None):
    """
    Scroll and wait until VIEW X APARTMENTS button count stabilizes.
    Returns the final button list once count is stable for 2 consecutive checks
    or once count reaches/exceeds expected_count.
    Prevents early loop termination caused by lazy-loaded plan cards not yet rendered.
    """
    prev_count = -1
    stable_streak = 0
    deadline = time.time() + max_wait
    buttons = []
    while time.time() < deadline:
        scroll_to_bottom(driver, pause=0.5)
        buttons = _get_view_apt_button_elements(driver)
        count = len(buttons)
        if wid:
            dbg(wid, f"      _wait_for_stable_buttons: {count} buttons (prev={prev_count})")
        if count == prev_count:
            stable_streak += 1
            if stable_streak >= 2:
                break  # count has not changed for 2 consecutive checks → stable
        else:
            stable_streak = 0
        if expected_count > 0 and count >= expected_count:
            break  # reached the expected count — no need to wait further
        prev_count = count
        time.sleep(2)
    return buttons


def _try_expand_view_all(driver, wid):
    """
    Best-effort click of the VIEW ALL / SHOW ALL / COLLAPSE toggle button.
    The force-reveal in _get_view_apt_button_elements() handles hidden plans
    regardless of whether this click works, so this is optional enhancement only.
    """
    uc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    lc = 'abcdefghijklmnopqrstuvwxyz'
    for xp in [
        f"//a[contains(translate(normalize-space(.),'{uc}','{lc}'),'view all')]",
        f"//button[contains(translate(normalize-space(.),'{uc}','{lc}'),'view all')]",
        f"//*[normalize-space(translate(.,'{uc}','{lc}'))='view all']",
        f"//button[contains(translate(normalize-space(.),'{uc}','{lc}'),'show all')]",
        f"//a[contains(translate(normalize-space(.),'{uc}','{lc}'),'show all')]",
    ]:
        try:
            for el in driver.find_elements(By.XPATH, xp):
                if not el.is_displayed():
                    continue
                try:
                    rendered = driver.execute_script(
                        "return (arguments[0].innerText || '').toLowerCase().trim();", el)
                except:
                    rendered = safe_text(el).lower()
                if any(w in rendered for w in ('collapse', 'show less', 'show fewer', 'hide all')):
                    dbg(wid, f"    Floor plans already expanded: '{rendered[:40]}'")
                    continue
                try:
                    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
                    time.sleep(0.3)
                    ActionChains(driver).move_to_element(el).click().perform()
                except Exception:
                    js_click(driver, el)
                dbg(wid, f"    Clicked expand button: '{rendered[:40]}'")
                time.sleep(2)
                return True
        except:
            pass
    return False


def _is_detail_page(driver):
    """Return True if the current hash URL is a plan detail page (#/floorplans/ID/)."""
    current_hash = driver.execute_script("return window.location.hash") or ''
    return bool(re.search(r'#/floorplans/[^/]+', current_hash))


def _navigate_to_list(driver, floor_plans_list_url, wid):
    """
    Navigate to the floor plans LIST page using direct hash manipulation.
    window.location.hash = '/' fires the hashchange event that React Router
    listens to — no full page reload, components stay mounted.
    Falls back to driver.back() (browser history) if hash nav fails — avoids
    a cold driver.get() which triggers a fresh HTTP request and looks bot-like.
    """
    try:
        driver.execute_script("window.location.hash = '/'")
        time.sleep(2)
    except:
        pass

    # Verify we left the detail page
    if _is_detail_page(driver):
        dbg(wid, "    hash='/' didn't work — using driver.back() (browser history)")
        driver.back()
        time.sleep(random.uniform(2.5, 4.0))
        wait_for_page_load(driver)
        dismiss(driver)


def _scrape_model3(driver, url, prop, wid):
    """
    Model 3: SPA hash-routing sites (harperatthepark, sterlingplace, etc.)

    KEY RULES (research-backed):
    1. NEVER driver.get(hash_url) — cold-boots React, infinite spinner.
    2. NEVER store WebElement refs across navigations — they go stale.
    3. Re-find buttons FRESH each iteration (index-based, not href-based).
    4. After click: EC.url_changes() then wait for 'Apartment #' sentinel.
    5. Back navigation: window.location.hash='/' (most reliable for SPA).
    6. Detect page type via hash regex, not just domain check.
    7. Some Model 3 sites start on a detail page — navigate to list first.
    """
    dbg(wid, "  🏗️ Model 3 strategy")
    all_units = []
    seen_apts = set()
    base_url = url
    uc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    lc = 'abcdefghijklmnopqrstuvwxyz'

    # The floor plans LIST page is always base_path + '#/'
    floor_plans_list_url = base_url.split('#')[0] + '#/'
    base_domain = base_url.split('#')[0]

    # ── Initial page load ─────────────────────────────────────────────────────
    time.sleep(4)
    scroll_to_bottom(driver, pause=0.5)
    time.sleep(2)

    # Some Model 3 sites start on a detail page — navigate to list first
    if _is_detail_page(driver):
        dbg(wid, f"    Initial URL is a detail page — navigating to list: {floor_plans_list_url}")
        _navigate_to_list(driver, floor_plans_list_url, wid)
        time.sleep(3)
        scroll_to_bottom(driver, pause=0.5)
        time.sleep(2)

    view_all_clicked = _try_expand_view_all(driver, wid)
    if view_all_clicked:
        time.sleep(2)
        scroll_to_bottom(driver, pause=0.5)
        time.sleep(1)

    # ── Count how many VIEW X APARTMENTS buttons exist ────────────────────────
    # Use _wait_for_stable_buttons to handle lazy-loaded plan cards
    initial_buttons = _wait_for_stable_buttons(driver, wid=wid)
    plan_count = len(initial_buttons)
    dbg(wid, f"    Found {plan_count} VIEW X APARTMENTS buttons (after stable-wait)")

    if plan_count == 0:
        dbg(wid, "    No VIEW X APARTMENTS buttons found")
        return []

    # ── Diagnostic: dump every button found so we can see what will be clicked ─
    dbg(wid, f"    ════ FLOOR PLAN BUTTON INVENTORY ({plan_count} total) ════")
    for _i, _btn in enumerate(initial_buttons):
        _bt = safe_text(_btn).strip().replace('\n', ' ')[:70]
        _bh = (_btn.get_attribute('href') or '(no href)')[:90]
        dbg(wid, f"      [{_i}] '{_bt}'  →  {_bh}")
    dbg(wid, f"    ════ END INVENTORY ════")

    # ── Collect plan card metadata (model name, beds, baths, sqft) ────────────
    # Do this BEFORE any navigation while element references are still valid.
    plans_meta = []
    for btn in initial_buttons:
        meta = {'model': '', 'beds': '', 'baths': '', 'sqft': '', 'rent': ''}
        try:
            card = driver.execute_script("""
                let el = arguments[0];
                for (let i = 0; i < 12; i++) {
                    el = el.parentElement;
                    if (!el) break;
                    let t = el.innerText || '';
                    if ((t.includes('Bed') || t.includes('Bath') || t.includes('Sq'))
                        && el.offsetHeight > 100)
                        return el;
                }
                return arguments[0].parentElement;
            """, btn)
            card_text = safe_text(card) if card else ''
            if card:
                for h_sel in ['h2', 'h3', 'h4', '[class*="name"]', '[class*="title"]']:
                    try:
                        for h in card.find_elements(By.CSS_SELECTOR, h_sel):
                            ht = h.text.strip()
                            if ht and len(ht) <= 35 and '$' not in ht and 'view' not in ht.lower():
                                meta['model'] = ht
                                break
                    except:
                        pass
                    if meta['model']:
                        break
            if not meta['model'] and card_text:
                for line in card_text.split('\n'):
                    line = line.strip()
                    if line and len(line) <= 30 and '$' not in line and 'view' not in line.lower():
                        meta['model'] = line
                        break
            # Vue sites (e.g. Sterling Place): p.floorplan-title-meta has positional spans
            # [0]=beds, [1]=baths, [2]=sqft — extract positionally before regex fallback
            if card and not (meta['beds'] and meta['baths']):
                try:
                    meta_spans = card.find_elements(
                        By.CSS_SELECTOR,
                        'p[class*="title-meta"] span, p[class*="floorplan-title-meta"] span'
                    )
                    if len(meta_spans) >= 2:
                        for st in [s.text.strip() for s in meta_spans]:
                            b2 = RE_BEDS.search(st)
                            ba2 = RE_BATH.search(st)
                            sq2 = RE_SQFT.search(st)
                            if b2 and not meta['beds']:   meta['beds']  = b2.group(1)
                            if ba2 and not meta['baths']: meta['baths'] = ba2.group(1)
                            if sq2 and not meta['sqft']:  meta['sqft']  = sq2.group(1).replace(',', '')
                except:
                    pass
            b = RE_BEDS.search(card_text)
            ba = RE_BATH.search(card_text)
            sq = RE_SQFT.search(card_text)
            if b and not meta['beds']:   meta['beds']  = b.group(1)
            if ba and not meta['baths']: meta['baths'] = ba.group(1)
            if sq and not meta['sqft']:  meta['sqft']  = sq.group(1).replace(',', '')
            # Plan-level rent fallback (used when individual unit cards show no price)
            meta['rent'] = get_rent(card_text)
        except:
            pass
        plans_meta.append(meta)

    # ── Main loop: iterate by INDEX, re-finding buttons fresh each time ────────
    for idx in range(plan_count):
        plan_meta = plans_meta[idx] if idx < len(plans_meta) else {}
        dbg(wid, f"    ── Plan {idx+1}/{plan_count}: {plan_meta.get('model') or '?'} ──")

        try:
            # Ensure we're on the floor plans LIST page.
            # Check via hash regex: detail pages have #/floorplans/ID, list page has #/ or #
            # Also check domain. base_url.split('#')[0] comparison alone is not enough
            # because home page and floor-plans page share the same domain.
            if _is_detail_page(driver) or base_domain not in driver.current_url:
                dbg(wid, f"    Not on list page (url={driver.current_url[-60:]}) — recovering")
                _navigate_to_list(driver, floor_plans_list_url, wid)
                time.sleep(3)
                scroll_to_bottom(driver, pause=0.5)
                time.sleep(2)

            # Always try to expand floor plans at the start of each iteration.
            # After back-nav the SPA re-renders in default (collapsed) state showing
            # only ~4 plans; we must re-expand to see all floor plan cards.
            # This is safe when already expanded — _try_expand_view_all skips "Collapse" buttons.
            _try_expand_view_all(driver, wid)
            time.sleep(1)

            # Re-find ALL buttons fresh (WebElement refs stale after any navigation).
            # Use stable-wait so lazy-loaded plan cards are fully rendered before we index.
            buttons = _wait_for_stable_buttons(driver, expected_count=plan_count, wid=wid)
            dbg(wid, f"      Re-found {len(buttons)} buttons on floor plans page")

            if idx >= len(buttons):
                dbg(wid, f"      ⚠️  Expected button[{idx}] but only {len(buttons)} found — recovering")
                _navigate_to_list(driver, floor_plans_list_url, wid)
                time.sleep(3)
                _try_expand_view_all(driver, wid)
                time.sleep(2)
                buttons = _wait_for_stable_buttons(driver, expected_count=plan_count, wid=wid)
                if idx >= len(buttons):
                    dbg(wid, f"      Still only {len(buttons)} buttons after recovery — stopping")
                    break

            btn = buttons[idx]
            btn_text = safe_text(btn)
            dbg(wid, f"      Clicking: '{btn_text[:50]}'")

            # Record URL before click so we can detect navigation
            url_before = driver.current_url

            # CLICK the button — SPA router handles hash navigation in-place
            js_click(driver, btn)

            # Layer 1: wait for URL to change (confirms SPA router responded)
            try:
                WebDriverWait(driver, 10).until(EC.url_changes(url_before))
                dbg(wid, f"      URL changed → {driver.current_url[-60:]}")
            except:
                dbg(wid, "      ⚠️  URL did not change — may still be loading")

            # Layer 1b: POST-CLICK VALIDATION — confirm we landed on a floor plan detail page.
            # If the clicked button was a "Schedule Tour" or "View All" CTA linking to a
            # non-SPA page, the hash will not match #/floorplans/... and we must skip.
            if not _is_detail_page(driver):
                _landed = driver.current_url[-80:]
                dbg(wid, f"      ❌ NOT a floor plan detail page after click — landed: {_landed}")
                dbg(wid, f"         Skipping this button (text='{btn_text[:60]}')")
                # Navigate back to list and continue to next idx
                driver.execute_script("window.location.hash = '/'")
                time.sleep(2)
                if _is_detail_page(driver):
                    _navigate_to_list(driver, floor_plans_list_url, wid)
                    time.sleep(3)
                continue  # skip extraction for this idx

            # Layer 2: wait for loading spinners to disappear
            time.sleep(1)
            try:
                WebDriverWait(driver, 8).until(
                    EC.invisibility_of_element_located(
                        (By.CSS_SELECTOR,
                         "[class*='spinner'],[class*='loading'],[class*='loader']")))
            except:
                pass

            # Layer 3: wait for apartment content — "Apartment #" is the sentinel
            content_found = False
            try:
                WebDriverWait(driver, 20).until(
                    EC.presence_of_element_located((By.XPATH,
                        "//*[contains(text(),'Apartment #') or contains(text(),'Apartment#')]")))
                content_found = True
                dbg(wid, "      ✓ Content ready (Apartment # text found)")
            except:
                pass

            # Layer 4: CSS card selectors as backup (short timeout)
            if not content_found:
                for css in ["[class*='apartment-card']", "[class*='unit-card']",
                            "[class*='fp-unit']", "[class*='available-unit']",
                            "[class*='result-card']"]:
                    try:
                        WebDriverWait(driver, 4).until(
                            EC.presence_of_element_located((By.CSS_SELECTOR, css)))
                        content_found = True
                        dbg(wid, f"      ✓ Content ready (CSS: {css})")
                        break
                    except:
                        continue

            # Layer 5: wait for any "Available" or "From $" text
            if not content_found:
                try:
                    WebDriverWait(driver, 10).until(
                        EC.presence_of_element_located((By.XPATH,
                            "//*[contains(text(),'Available') or contains(text(),'From $')]")))
                    content_found = True
                    dbg(wid, "      ✓ Content ready (Available/From $ text)")
                except:
                    dbg(wid, "      ⚠️  All content waits timed out — extracting anyway")

            # Dismiss popups and scroll to load all cards
            dismiss(driver)
            scroll_to_bottom(driver, pause=0.6)
            time.sleep(2)

            units = _extract_apartment_cards_m3(driver, plan_meta, prop, url, wid)
            for u in units:
                uid = u.get('apt_number', '').lower()
                if uid and uid not in seen_apts:
                    seen_apts.add(uid)
                    all_units.append(u)
            dbg(wid, f"      → {len(units)} units extracted")

        except Exception as e:
            dbg(wid, f"      Error on plan {idx+1}: {e}")

        # ── Return to floor plans LIST page ──────────────────────────────────
        # Primary: window.location.hash='/' — fires React Router hashchange,
        # no full page reload, no new HTTP request.
        # Fallback: driver.back() via browser history — still no cold HTTP GET.
        # Never driver.get(): cold-loads React, triggers fresh HTTP hit, looks bot-like.
        try:
            driver.execute_script("window.location.hash = '/'")
            dbg(wid, "    Set hash='/' → floor plans list")

            # Validate we left the detail page
            time.sleep(2)
            if _is_detail_page(driver):
                dbg(wid, "    Hash nav failed — using driver.back() (browser history)")
                driver.back()
                time.sleep(random.uniform(2.5, 4.0))
                wait_for_page_load(driver)
                dismiss(driver)

            time.sleep(random.uniform(1.5, 2.5))
            wait_for_page_load(driver)
            # Expand floor plans if needed — handled at top of next iteration

        except Exception as e:
            dbg(wid, f"    Back nav error: {e}")

    dbg(wid, f"    Model 3 total: {len(all_units)} units across {plan_count} plans")
    return all_units


def _extract_apartment_cards_m3(driver, plan_info, prop, url, wid):
    """Extract apartment unit cards from a Model 3 detail page.
    Detail page shows: plan header "A1 | 1 Bed | 1 Bath", then side-by-side unit cards.
    Each card: Apartment #XXXX, Available Now* / date, $price*, AMENITIES: list.
    """
    units = []

    # Also try to read beds/baths from the page header (e.g. "A1 | 1 Bed | 1 Bath")
    plan_model = plan_info.get('model', '')
    plan_beds = plan_info.get('beds', '')
    plan_baths = plan_info.get('baths', '')
    plan_sqft = plan_info.get('sqft', '')

    # Model 3 canonical source: parse beds/baths directly from plan_model string.
    # plan_info beds/baths come from a DOM traversal that can return a container
    # with text from multiple plan cards — plan_model is isolated per-plan and correct.
    if plan_model:
        _b = RE_BEDS.search(plan_model)
        _ba = RE_BATH.search(plan_model)
        if _b:
            plan_beds = _b.group(1)
        elif re.search(r'\bstudio\b', plan_model, re.I):
            plan_beds = '0'
        if _ba:
            plan_baths = _ba.group(1)

    try:
        header_text = ''
        for sel in ['h1', 'h2', '[class*="header"]', '[class*="plan-header"]', '[class*="fp-header"]',
                    'p[class*="floorplan-title-meta"]', 'p[class*="title-meta"]',
                    '[class*="floorplan-title"]', 'p[class*="meta"]']:
            els = driver.find_elements(By.CSS_SELECTOR, sel)
            for el in els:
                t = safe_text(el)
                if re.search(r'\d\s*Bed|\d\s*Bath', t, re.I):
                    header_text = t
                    break
            if header_text:
                break
        if header_text:
            if not plan_model:
                m = re.match(r'^([A-Za-z]{0,3}\d[\w\-]{0,12})$', header_text.strip(), re.I)
                if m:
                    plan_model = m.group(1)
            b = RE_BEDS.search(header_text)
            ba = RE_BATH.search(header_text)
            if b and not plan_beds:
                plan_beds = b.group(1)
            if ba and not plan_baths:
                plan_baths = ba.group(1)
    except:
        pass

    # JS scan: handles sites where Bed/Bath labels are CSS ::after pseudo-elements
    # (e.g. costabella, ashmore) — innerText only returns the number, not the label.
    # Finds the smallest visible DOM element containing BOTH "Bed" AND "Bath" text.
    if not plan_beds or not plan_baths:
        try:
            _hdr = driver.execute_script("""
                var best = null, bestLen = 99999;
                var allEls = document.querySelectorAll('*');
                for (var i = 0; i < allEls.length; i++) {
                    var el = allEls[i];
                    if (el.offsetHeight === 0 || el.offsetWidth === 0) continue;
                    var t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (t.length < 5 || t.length > 250) continue;
                    if (/\\d\\s*Bed/i.test(t) && /\\d\\s*Bath/i.test(t)) {
                        if (t.length < bestLen) { best = t; bestLen = t.length; }
                    }
                }
                return best || '';
            """) or ''
            if _hdr:
                dbg(wid, f"      [js_scan] {_hdr[:80]!r}")
                _b  = RE_BEDS.search(_hdr)
                _ba = RE_BATH.search(_hdr)
                if _b  and not plan_beds:  plan_beds  = _b.group(1)
                if _ba and not plan_baths: plan_baths = _ba.group(1)
        except Exception:
            pass

    # Strategy 1: CSS card selectors
    card_selectors = [
        "[class*='apartment-card']",
        "[class*='unit-card']",
        "[class*='fp-unit']",
        "[class*='available-unit']",
        "[class*='result-card']",
        "[class*='availability-card']",
        "[class*='unit-result']",
    ]
    cards_found = []
    for sel in card_selectors:
        found = driver.find_elements(By.CSS_SELECTOR, sel)
        found = [c for c in found if c.is_displayed()]
        if found:
            cards_found = found
            break

    if cards_found:
        dbg(wid, f"      Found {len(cards_found)} unit cards via CSS")
        for card in cards_found:
            try:
                card_text = safe_text(card)
                # Apartment number: "Apartment #120" or "#120"
                apt_m = RE_APT.search(card_text)
                apt = ''
                if apt_m:
                    apt = (apt_m.group(1) if apt_m.lastindex == 1 else
                           (apt_m.group(1) or apt_m.group(2) or apt_m.group(3) or '')).strip()
                if not apt:
                    continue

                rent = get_rent(card_text) or plan_info.get('rent', '')
                avail = ''
                avail_m = re.search(
                    r'Available\s+Now\*?|Available\s+Immediately\*?'
                    r'|Date\s+Available[:\s]*([\d/]+)'
                    r'|Available\s+((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\.?\s+\d{1,2},?\s*\d{4})\*?'
                    r'|Available\s+([\w]+\s+\d+)',
                    card_text, re.I)
                if avail_m:
                    avail = avail_m.group(0)

                # Amenities
                amenities_text = ''
                for amen_sel in ["[class*='amenit']", "[class*='feature']", "ul", "li"]:
                    try:
                        for amen_el in card.find_elements(By.CSS_SELECTOR, amen_sel):
                            amenities_text += ' ' + safe_text(amen_el)
                    except:
                        pass

                units.append(make_row({
                    'apt_number': apt,
                    'model_number': plan_model,
                    'beds': plan_beds,
                    'baths': plan_baths,
                    'sqft': plan_sqft,
                    'available_date': avail,
                    'rent': rent,
                    'raw_text': card_text,
                    'raw_amenities': amenities_text,
                }, prop, 'All', url))
            except:
                continue
        if units:
            return units

    # Strategy 2: Parse body text split on "Apartment #" pattern
    body_text = ''
    try:
        body_text = driver.find_element(By.TAG_NAME, 'body').text
    except:
        return []

    blocks = re.split(r'(?=Apartment\s*#?\s*(?:[A-Za-z]{1,2}-?)?\d)', body_text, flags=re.I)
    for block in blocks:
        block = block.strip()
        if len(block) < 10:
            continue

        apt = ''
        m = re.search(r'Apartment\s*#?\s*((?:[A-Za-z]{1,2}-?)?\d[\d\w-]*)', block, re.I)
        if m:
            apt = m.group(1).strip()
        if not apt:
            continue

        rent = get_rent(block) or plan_info.get('rent', '')
        avail = ''
        avail_m = re.search(
            r'Available\s+Now\*?|Available\s+Immediately\*?'
            r'|Date\s+Available[:\s]*([\d/]+)'
            r'|Available\s+((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\.?\s+\d{1,2},?\s*\d{4})\*?'
            r'|Available\s+([\w]+\s+\d+)',
            block, re.I)
        if avail_m:
            avail = avail_m.group(0)

        # Extract amenities section
        amenities_text = ''
        amen_m = re.search(r'AMENITIES[:\s]*(.*?)(?:View More|SELECT|APPLY|$)', block, re.I | re.S)
        if amen_m:
            amenities_text = amen_m.group(1).strip()

        units.append(make_row({
            'apt_number': apt,
            'model_number': plan_model,
            'beds': plan_beds,
            'baths': plan_baths,
            'sqft': plan_sqft,
            'available_date': avail,
            'rent': rent,
            'raw_text': block[:500],
            'raw_amenities': amenities_text or block,
        }, prop, 'All', url))

    return units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 4 SCRAPER
# ══════════════════════════════════════════════════════════════════════════════
# Pattern: /floorplans page → plan cards with AVAILABILITY buttons →
#          click → /floorplans/<plan> page with apt cards (Apt#, date, price) →
#          scroll down for all units → navigate back → repeat.

# ══════════════════════════════════════════════════════════════════════════════
# MODEL 4 SCRAPER
# ══════════════════════════════════════════════════════════════════════════════
# Pattern: /floorplans listing page → plan cards with action buttons →
#   Button patterns:
#     Pattern 1: "APPLY NOW"         (Valrico Station style)
#     Pattern 2: "AVAILABILITY"      (Tall Timbers style)
#     Pattern 3: "ONLY N LEFT!"      (Island Club urgency style)
#     Pattern 4: "SEE OPTIONS"       (Villas at Rogers Ranch style)
#   Skip buttons: CONTACT US / JOIN WAITLIST / GET NOTIFIED / CALL FOR / VIDEO
#   Click → /floorplans/<plan> detail page → extract Apartment cards →
#   driver.get(floor_plans_url) back → repeat

def _find_m4_action_buttons(driver):
    """Return displayed action buttons for M4 listing page (one per plan, deduped by href).

    Includes: 'apply now', 'availability', 'see options', 'only N left'
    Excludes: 'contact us', 'join wait', 'waitlist', 'get notified',
              'call for', 'request info', 'live tour', 'video', 'schedule'

    For <a> elements: only include those whose href is a /floorplans/<slug> sub-page.
    This excludes global header Apply Now buttons that link to external leasing portals.
    """
    from urllib.parse import urlparse, unquote as _unquote
    _INCLUDE = ('apply now', 'availability', 'see options')
    _EXCLUDE = ('contact us', 'join wait', 'waitlist', 'get notified',
                'call for', 'request info', 'live tour', 'video', 'schedule')
    seen_ids, seen_hrefs, results = set(), set(), []

    def _norm_href(h):
        return _unquote(h).lower().rstrip('/')

    def _is_floorplan_href(h):
        if not h or h.startswith('javascript:'):
            return False
        path = urlparse(h).path.lower()
        return '/floorplans/' in path or '/floor-plans/' in path

    def _add(el):
        if not el.is_displayed():
            return
        eid = id(el)
        if eid in seen_ids:
            return
        t = safe_text(el).strip().lower()
        if any(ex in t for ex in _EXCLUDE):
            return
        href = el.get_attribute('href') or ''
        tag = el.tag_name.lower() if hasattr(el, 'tag_name') else ''
        if tag == 'a' and href and not _is_floorplan_href(href):
            return
        # For non-link elements: skip bare keywords that are filter labels not buttons
        if tag != 'a' and not href:
            if t in ('availability', 'apply now', 'see options'):
                return
        norm = _norm_href(href) if href else ''
        if norm and norm in seen_hrefs:
            return
        seen_ids.add(eid)
        if norm:
            seen_hrefs.add(norm)
        results.append(el)

    # XPath pass: static text patterns
    lc = 'abcdefghijklmnopqrstuvwxyz'
    uc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    for phrase in _INCLUDE:
        xp = (f"(//a | //button | //*[@role='button'])[contains("
              f"translate(normalize-space(.),'{uc}','{lc}'),'{phrase}')]")
        try:
            for el in driver.find_elements(By.XPATH, xp):
                _add(el)
        except Exception:
            pass

    # Python pass: "only N left" pattern
    for tag in ('a', 'button'):
        try:
            for el in driver.find_elements(By.TAG_NAME, tag):
                if not el.is_displayed():
                    continue
                t = safe_text(el).strip().lower()
                if re.search(r'only\s+\d+\s+left', t) and not any(ex in t for ex in _EXCLUDE):
                    _add(el)
        except Exception:
            pass

    # Fallback: sites where the plan card itself is the link (e.g. livebh.com)
    if not results:
        try:
            for el in driver.find_elements(By.TAG_NAME, 'a'):
                if not el.is_displayed():
                    continue
                h = el.get_attribute('href') or ''
                if _is_floorplan_href(h):
                    t = safe_text(el).strip().lower()
                    if not any(ex in t for ex in _EXCLUDE):
                        _add(el)
        except Exception:
            pass

    return results


def _collect_m4_plans_meta(driver, wid):
    """Collect plan metadata (model, beds, baths, sqft) per action button before any navigation."""
    buttons = _find_m4_action_buttons(driver)
    plans_meta = []
    for btn in buttons:
        meta = {'model': '', 'beds': '', 'baths': '', 'sqft': ''}
        try:
            btn_text_raw = safe_text(btn).strip()
            _m = re.search(
                r'(?:apply\s+now|availability|see\s+options|only\s+\d+\s+left)\s+for\s+(.+)',
                btn_text_raw, re.I)
            if _m:
                _candidate = _m.group(1).strip()
                _candidate = re.sub(r'\s*,\s*opens?\s+a\s+\w+.*$', '', _candidate, flags=re.I).strip()
                if _candidate and len(_candidate) <= 60:
                    meta['model'] = _candidate

            card = driver.execute_script("""
                let el = arguments[0];
                for (let i = 0; i < 12; i++) {
                    el = el.parentElement;
                    if (!el) break;
                    let t = el.innerText || '';
                    if ((t.includes('Bed') || t.includes('Bath') || t.includes('Sq'))
                        && el.offsetHeight > 150)
                        return el;
                }
                return arguments[0].parentElement?.parentElement?.parentElement;
            """, btn)
            card_text = safe_text(card) if card else ''

            if not meta['model'] and card:
                for h_sel in ['h2', 'h3', 'h4', 'h5',
                              '[class*="name"]', '[class*="title"]', '[class*="plan"]']:
                    try:
                        for h in card.find_elements(By.CSS_SELECTOR, h_sel):
                            ht = h.text.strip()
                            if (ht and len(ht) <= 60 and '$' not in ht
                                    and 'availability' not in ht.lower()
                                    and 'apply' not in ht.lower()
                                    and 'contact' not in ht.lower()):
                                meta['model'] = ht
                                break
                    except Exception:
                        pass
                    if meta['model']:
                        break

            if not meta['model'] and card_text:
                for line in card_text.split('\n'):
                    line = line.strip()
                    if (line and len(line) <= 60 and '$' not in line
                            and 'availability' not in line.lower()
                            and 'apply' not in line.lower()):
                        meta['model'] = line
                        break

            b  = RE_BEDS.search(card_text)
            ba = RE_BATH.search(card_text)
            sq = RE_SQFT.search(card_text)
            if b:  meta['beds']  = b.group(1)
            if ba: meta['baths'] = ba.group(1)
            if sq: meta['sqft']  = sq.group(1).replace(',', '')

            # Fallback: read from data-* attributes on the button itself
            # (e.g. RentCafe sites: data-floorplan-sqft="598 -616", data-floorplan-size="1")
            if not meta['sqft']:
                sqft_attr = btn.get_attribute('data-floorplan-sqft')
                if sqft_attr:
                    nums = re.findall(r'\d+', sqft_attr)
                    if nums:
                        meta['sqft'] = max(nums, key=int)
            if not meta['beds']:
                size_attr = btn.get_attribute('data-floorplan-size')
                if size_attr and size_attr.strip().isdigit():
                    meta['beds'] = size_attr.strip()

        except Exception:
            pass
        plans_meta.append(meta)
        dbg(wid, f"      [m4-meta] model={meta['model']!r} beds={meta['beds']!r} "
                 f"baths={meta['baths']!r} sqft={meta['sqft']!r}")

    return plans_meta


def _is_m4_detail_page(driver, floor_plans_url):
    """Return True when current URL is a /floorplans/<slug> detail page, not the listing."""
    try:
        from urllib.parse import urlparse
        current_path = urlparse(driver.current_url).path.rstrip('/')
        base_path    = urlparse(floor_plans_url).path.rstrip('/')
        if current_path == base_path:
            return False
        return current_path.startswith(base_path + '/') and len(current_path) > len(base_path) + 1
    except Exception:
        return False


def _scrape_model4(driver, url, prop, wid):
    """
    Model 4 sites: /floorplans listing → click action button per plan →
    detail page → extract Apartment cards → driver.get(floor_plans_url) back → repeat.

    Forward navigation: always js_click the button (visible, like M3).
    Back navigation: always driver.get(floor_plans_url) — no breadcrumb hunting, no driver.back().

    Button patterns handled:
      Pattern 1: "APPLY NOW"      (e.g. Valrico Station)
      Pattern 2: "AVAILABILITY"   (e.g. Tall Timbers)
      Pattern 3: "ONLY N LEFT!"   (e.g. Island Club)
      Pattern 4: "SEE OPTIONS"    (e.g. Villas at Rogers Ranch)
    """
    dbg(wid, "  🏗️ Model 4 strategy")
    all_units = []
    seen_apts = set()
    floor_plans_url = url.split('?')[0].rstrip('/')

    def _load_listing():
        """Load listing page, wait for full render, scroll to reveal all plan cards.
        Clicks Show More / Load More if present (e.g. livebh.com pagination)."""
        driver.get(floor_plans_url)
        wait_for_page_load(driver)
        dismiss(driver)
        scroll_to_bottom(driver, pause=0.4)
        for _ in range(5):
            try:
                lc = 'abcdefghijklmnopqrstuvwxyz'
                uc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
                more_btns = [
                    el for el in driver.find_elements(By.XPATH,
                        f"//*[self::button or self::a][contains("
                        f"translate(normalize-space(.),'{uc}','{lc}'),'show more') or contains("
                        f"translate(normalize-space(.),'{uc}','{lc}'),'load more')]")
                    if el.is_displayed()
                ]
                if not more_btns:
                    break
                js_click(driver, more_btns[0])
                time.sleep(1.5)
                scroll_to_bottom(driver, pause=0.3)
            except Exception:
                break
        time.sleep(1)

    # ── Initial page load ────────────────────────────────────────────────────
    _load_listing()

    # ── Fast path: RentVision/custom "floorplans__*" cards render all plan data
    #    (rent/sqft/beds/availability count) on the LISTING itself — no per-plan
    #    click-through needed, and the click-through detail pages don't carry it.
    #    If present, harvest them and return; skips the slow, failure-prone loop.
    try:
        _fp_cards = driver.find_elements(
            By.CSS_SELECTOR, 'article.floorplans__floorplan, div.floorplans__floorplan')
        if _fp_cards:
            _listing_units = _extract_units_model4_detail(driver, {}, prop, url, wid)
            if _listing_units:
                dbg(wid, f"    Model 4 (listing floorplans__* cards): "
                         f"{len(_listing_units)} plan-level rows — skipping click-through")
                return _listing_units
    except Exception:
        pass

    # ── Collect plan metadata ONCE before any navigation ─────────────────────
    plans_meta = _collect_m4_plans_meta(driver, wid)
    plan_count = len(plans_meta)
    dbg(wid, f"    Found {plan_count} actionable floor plans")
    if plan_count == 0:
        dbg(wid, "    No action buttons found — aborting Model 4")
        return []

    dbg(wid, f"    ════ FLOOR PLAN INVENTORY ({plan_count} total) ════")
    for _i, _pm in enumerate(plans_meta):
        dbg(wid, f"      [{_i}] {_pm.get('model','?')!r}  beds={_pm.get('beds')} "
                 f"baths={_pm.get('baths')} sqft={_pm.get('sqft')}")
    dbg(wid, f"    ════ END INVENTORY ════")

    # ── Per-plan loop ────────────────────────────────────────────────────────
    for idx in range(plan_count):
        plan_meta = plans_meta[idx]
        dbg(wid, f"    ── Plan {idx+1}/{plan_count}: {plan_meta.get('model') or '?'} ──")

        try:
            # Re-find buttons fresh each iteration — listing was reloaded so DOM is clean
            buttons = _find_m4_action_buttons(driver)
            dbg(wid, f"      Re-found {len(buttons)} action buttons")

            if idx >= len(buttons):
                dbg(wid, f"      Expected button[{idx}] but only {len(buttons)} found — skipping")
                continue

            btn = buttons[idx]
            btn_text = safe_text(btn).strip()
            dbg(wid, f"      Clicking: '{btn_text[:60]}'")

            url_before = driver.current_url
            js_click(driver, btn)
            try:
                WebDriverWait(driver, 10).until(EC.url_changes(url_before))
            except Exception:
                pass

            wait_for_page_load(driver)
            dismiss(driver)
            scroll_to_bottom(driver, pause=0.3)
            time.sleep(1)

            # JS scan: enrich beds/baths from detail page header
            if not plan_meta.get('beds') or not plan_meta.get('baths'):
                try:
                    _hdr = driver.execute_script("""
                        var best = null, bestLen = 99999;
                        var els = document.querySelectorAll('*');
                        for (var i = 0; i < els.length; i++) {
                            var el = els[i];
                            if (el.offsetHeight === 0 || el.offsetWidth === 0) continue;
                            var t = (el.innerText || '').replace(/\\s+/g,' ').trim();
                            if (t.length < 5 || t.length > 250) continue;
                            if (/\\d\\s*Bed/i.test(t) && /\\d\\s*Bath/i.test(t)
                                && t.length < bestLen) { best = t; bestLen = t.length; }
                        }
                        return best || '';
                    """) or ''
                    if _hdr:
                        dbg(wid, f"      [header_js] {_hdr[:80]!r}")
                        _hb  = RE_BEDS.search(_hdr)
                        _hba = RE_BATH.search(_hdr)
                        if _hb  and not plan_meta.get('beds'):  plan_meta['beds']  = _hb.group(1)
                        if _hba and not plan_meta.get('baths'): plan_meta['baths'] = _hba.group(1)
                except Exception:
                    pass

            units = _extract_units_model4_detail(driver, plan_meta, prop, url, wid)
            for u in units:
                uid = u.get('apt_number', '').lower()
                if uid and uid not in seen_apts:
                    seen_apts.add(uid)
                    all_units.append(u)
            dbg(wid, f"      → {len(units)} units")

        except Exception as e:
            dbg(wid, f"      Error on plan {idx+1}: {e}")

        # ── Back to listing — always reload, no breadcrumb/driver.back() ─────
        dbg(wid, f"    ← Returning to listing")
        _load_listing()

    dbg(wid, f"    Model 4 total: {len(all_units)} units across {plan_count} plans")
    return all_units


def _collect_model4_plans(driver, wid):
    """Deprecated — superseded by _collect_m4_plans_meta + _find_m4_action_buttons."""
    return _collect_m4_plans_meta(driver, wid)


def _extract_units_model4_detail(driver, plan_info, prop, url, wid):
    """Extract units from a Model 4 detail page (e.g. /floorplans/1.1a).
    Shows apartment cards: Apartment #XXXX, Date Available: M/D/YYYY or Available Now,
    Starting at: $X,XXX, APPLY NOW.
    Also handles table-style pages (e.g. townsgateapt.com) with columns:
    Apartment | Sq. Ft. | Rent | Action
    Also handles securecafe.com #availApts structure: span.fp-availApt-Num_* + span.fp-availAptPrice
    """
    units = []

    # ── floorplans__* card pass (RentVision/custom CMS, e.g. thewestoverapts,
    #    risefossilcreek) ────────────────────────────────────────────────────
    # These sites render plan cards directly on the /floorplans listing as
    # <article class="floorplans__floorplan"> with all data in attrs + child
    # spans. There is NO per-unit list on the listing — availability is a COUNT
    # ("15 Available") — so we emit ONE plan-level row per card (rent, sqft,
    # beds/baths, count). Verified against live DOM 2026-07-16. Individual unit
    # numbers live behind the RealPage widget / detail page, which is separately
    # DataDome-gated; the plan-level row is the reliable signal here.
    try:
        cards = driver.find_elements(By.CSS_SELECTOR, 'article.floorplans__floorplan, div.floorplans__floorplan')
        if cards:
            fp_units = []
            seen_fp = set()
            for card in cards:
                try:
                    # model name
                    model = ''
                    for sel in ['.floorplans__floorplan-name', '[class*="floorplan-name"]']:
                        els = card.find_elements(By.CSS_SELECTOR, sel)
                        if els:
                            model = safe_text(els[0]).strip()
                            if model:
                                break
                    # beds / baths from the "1 BED • 1 Bath" type block
                    beds = baths = ''
                    type_els = card.find_elements(By.CSS_SELECTOR, '[class*="floorplan-type"]')
                    type_txt = safe_text(type_els[0]) if type_els else ''
                    _b = RE_BEDS.search(type_txt)
                    _ba = RE_BATH.search(type_txt)
                    if _b:  beds  = _b.group(1)
                    if _ba: baths = _ba.group(1)
                    # sqft
                    sqft = ''
                    sq_els = card.find_elements(By.CSS_SELECTOR, '[class*="floorplan-sqft"]')
                    if sq_els:
                        sqm = re.search(r'([\d,]+)', safe_text(sq_els[0]))
                        if sqm:
                            sqft = sqm.group(1).replace(',', '')
                    # rent: prefer the effective/dynamic price span, then base-price attr
                    rent = ''
                    price_els = card.find_elements(By.CSS_SELECTOR, 'span[data-price]')
                    for pe in price_els:
                        cand = get_rent(safe_text(pe)) or get_rent(pe.get_attribute('data-price') or '')
                        if cand:
                            rent = cand
                            break
                    if not rent:
                        bp = card.get_attribute('data-base-price') or ''
                        if bp:
                            rent = get_rent(bp) or (f"${int(float(bp)):,}" if bp.replace('.', '').isdigit() else '')
                    # availability count → number of units available for this plan
                    avail_count = card.get_attribute('data-units-available') or ''
                    avail_txt = ''
                    at_els = card.find_elements(By.CSS_SELECTOR, '[class*="availability-text"]')
                    if at_els:
                        avail_txt = safe_text(at_els[0]).strip()

                    # Need at least a model or rent to be worth emitting
                    if not (model or rent):
                        continue
                    key = f"{model}:{sqft}".lower()
                    if key in seen_fp:
                        continue
                    seen_fp.add(key)

                    fp_units.append(make_row({
                        'apt_number':     f"{model} (plan)" if model else "plan",
                        'model_number':   model,
                        'beds':           beds  or plan_info.get('beds', ''),
                        'baths':          baths or plan_info.get('baths', ''),
                        'sqft':           sqft  or plan_info.get('sqft', ''),
                        'available_date': '',
                        'rent':           rent,
                        'raw_text':       (f"{model} | {type_txt} | {sqft} SF | "
                                           f"{avail_txt or avail_count} avail")[:300],
                        'raw_amenities':  f"units_available={avail_count}",
                    }, prop, '', url))
                except Exception:
                    continue
            if fp_units:
                dbg(wid, f"    [m4-fp-cards] {len(fp_units)} plan-level rows from floorplans__* cards")
                return fp_units
    except Exception:
        pass

    # ── SecureCafe pass (orostoneoak.securecafe.com / RentCafe hosted portals) ─
    try:
        avail_items = driver.find_elements(By.CSS_SELECTOR, 'div#availApts li div.fp-availApt-Container')
        if avail_items:
            for item in avail_items:
                try:
                    apt_spans = item.find_elements(By.CSS_SELECTOR, 'span[class^="fp-availApt-Num"]')
                    apt_num = apt_spans[0].text.strip().lstrip('#') if apt_spans else ''
                    price_spans = item.find_elements(By.CSS_SELECTOR, 'span.fp-availAptPrice')
                    rent_raw = price_spans[0].text.strip() if price_spans else ''
                    rent_val = get_rent(rent_raw)
                    avail_val = get_date(item.text) or ''
                    if apt_num and re.search(r'\d', apt_num):
                        units.append(make_row({
                            'apt_number':    apt_num,
                            'model_number':  plan_info.get('model', ''),
                            'beds':          plan_info.get('beds', ''),
                            'baths':         plan_info.get('baths', ''),
                            'sqft':          plan_info.get('sqft', ''),
                            'available_date': avail_val,
                            'rent':          rent_val,
                            'raw_text':      item.text.strip()[:300],
                            'raw_amenities': '',
                        }, prop, 'All', url))
                except Exception:
                    pass
            if units:
                return units
    except Exception:
        pass

    # ── Table-first pass ──────────────────────────────────────────────────────
    # Some sites render a simple HTML table (4 cols: apt#, sqft, rent, action).
    # Try this before body-text block parsing to avoid splitting on UI labels.
    try:
        rows = driver.find_elements(By.CSS_SELECTOR, 'table tbody tr')
        if rows:
            tbl_units = []
            for row in rows:
                tds = row.find_elements(By.TAG_NAME, 'td')
                if len(tds) < 3:
                    continue
                apt_raw  = tds[0].text.strip().lstrip('#')
                sqft_raw = tds[1].text.strip()
                rent_raw = tds[2].text.strip()
                # Require apt to look like a real unit# (contains at least one digit)
                if not apt_raw or not re.search(r'\d', apt_raw):
                    continue
                sqft_m = RE_SQFT.search(sqft_raw) or re.match(r'^(\d[\d,]*)$', sqft_raw.strip())
                sqft_val = sqft_m.group(1).replace(',', '') if sqft_m else plan_info.get('sqft', '')
                rent_val = get_rent(rent_raw)
                avail_val = ''
                if len(tds) >= 4:
                    avail_val = get_date(tds[3].text.strip()) or ''
                # Date fallback: "Available" anywhere in row text
                if not avail_val:
                    avail_val = get_date(row.text) or ''
                tbl_units.append(make_row({
                    'apt_number':    apt_raw,
                    'model_number':  plan_info.get('model', ''),
                    'beds':          plan_info.get('beds', ''),
                    'baths':         plan_info.get('baths', ''),
                    'sqft':          sqft_val,
                    'available_date': avail_val,
                    'rent':          rent_val,
                    'raw_text':      row.text.strip()[:500],
                    'raw_amenities': '',
                }, prop, 'All', url))
            if len(tbl_units) >= 1:
                return tbl_units
    except Exception:
        pass

    # ── Body-text block pass (original logic) ────────────────────────────────
    body_text = ''
    try:
        body_text = driver.find_element(By.TAG_NAME, 'body').text
    except:
        return []

    # Split on "Apartment" pattern — \w covers both digit-first (101) and letter-first (DA144201)
    blocks = re.split(r'(?=Apartment[:\s]+#?\s*\w)', body_text, flags=re.I)
    for block in blocks:
        block = block.strip()
        if len(block) < 10:
            continue

        apt = ''
        m = re.search(r'Apartment[:\s]+#?\s*(\w[\d\w-]*)', block, re.I)
        if m:
            apt = m.group(1).strip()
        # Require at least one digit — skip UI labels like "Search", "Please", "Sq"
        if not apt or not re.search(r'\d', apt):
            continue

        rent = get_rent(block)
        avail = ''
        avail_m = re.search(
            r'Date\s+Available[:\s]*([^\n]*)'
            r'|Available\s+Now|Available\s+Immediately',
            block, re.I)
        if avail_m:
            avail_raw = (avail_m.group(1) or avail_m.group(0) or '').strip()
            avail = get_date(avail_raw) if avail_raw else ''

        units.append(make_row({
            'apt_number': apt,
            'model_number': plan_info.get('model', ''),
            'beds': plan_info.get('beds', ''),
            'baths': plan_info.get('baths', ''),
            'sqft': plan_info.get('sqft', ''),
            'available_date': avail,
            'rent': rent,
            'raw_text': block[:500],
            'raw_amenities': block,
        }, prop, 'All', url))

    return units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 5 SCRAPER
# ══════════════════════════════════════════════════════════════════════════════
# Pattern: /floorplans page → click AVAILABILITY on any plan →
#          /floorplans/<plan> page with table (Apartment, Sq.Ft., Rent, Amenities)
#          + "Floor Plans" dropdown → select ALL plans → Done → single page with all data.
#
# OLE sub-variant (myOlePropertyId): button.applyButton with floorPlans= in onclick →
#          extract all plan IDs → build combined availableunits.aspx URL → scrape TR.AvailUnitRow


def _extract_ole_unit_rows(driver, prop, url, wid):
    """Extract units from OLE availableunits.aspx page.
    Page has multiple table.availableUnits — one per floor plan.
    Each table's parent contains 'Floor Plan: X BR X BA - ...' header text.
    Row structure: TR.AvailUnitRow — apt# in <th>, [sqft, rent, date, action] in <td>.
    """
    units = []
    seen = set()

    try:
        tbls = driver.find_elements(By.CSS_SELECTOR, 'table.availableUnits')
        dbg(wid, f"    OLE: found {len(tbls)} plan tables")
        if not tbls:
            return []

        for tbl in tbls:
            # Extract plan name + beds/baths from table <caption>
            # Caption: "Apartment Details and Selection for Floor Plan: 1 BR 1 BA - 1 Bedroom, 1 Bathroom"
            plan_model = ''
            plan_beds = ''
            plan_baths = ''
            try:
                cap_els = tbl.find_elements(By.CSS_SELECTOR, 'caption')
                cap_text = safe_text(cap_els[0]).strip() if cap_els else ''
                fp_m = re.search(r'Floor Plan\s*:\s*(.+)', cap_text, re.I)
                if fp_m:
                    fp_text = fp_m.group(1).strip()
                    parts = re.split(r'\s*[-–]\s*', fp_text, maxsplit=1)
                    plan_model = parts[0].strip()
                    detail = parts[1] if len(parts) > 1 else fp_text
                    b  = RE_BEDS.search(detail)
                    ba = RE_BATH.search(detail)
                    if b:  plan_beds  = b.group(1)
                    if ba: plan_baths = ba.group(1)
            except Exception:
                pass

            # Parse td column order from header row.
            # Header row: [Apartment(th), Sq.Ft.(td), Rent(td), Date Available(td), Action(td)]
            # Data rows:  apt# in th, rest in td → td[0]=sqft, td[1]=rent, td[2]=date
            # Subtract 1 from header indices to get td indices (apt column is th, not counted).
            sqft_i = avail_i = rent_i = None
            try:
                hdr_row = tbl.find_elements(By.CSS_SELECTOR, 'tr')[0]
                hdrs = [safe_text(c).strip().lower()
                        for c in hdr_row.find_elements(By.CSS_SELECTOR, 'th, td')]
                # Find the apt/unit column offset so we can compute td indices correctly
                apt_hdr_i = next(
                    (i for i, h in enumerate(hdrs) if 'apartment' in h or 'unit' in h or h == 'apt'),
                    0)
                for i, h in enumerate(hdrs):
                    td_idx = i - apt_hdr_i - 1  # shift: apt header col → subtract it
                    if td_idx < 0:
                        continue
                    if 'sq' in h or 'size' in h:
                        sqft_i = td_idx
                    elif 'rent' in h or 'price' in h:
                        rent_i = td_idx
                    elif 'avail' in h or 'date' in h or 'move' in h:
                        avail_i = td_idx
            except Exception:
                pass

            # Fallback column indices (observed default: sqft=0, rent=1, avail=2)
            if sqft_i  is None: sqft_i  = 0
            if rent_i  is None: rent_i  = 1
            if avail_i is None: avail_i = 2

            for row in tbl.find_elements(By.CSS_SELECTOR, 'tr.AvailUnitRow'):
                try:
                    th_cells = row.find_elements(By.CSS_SELECTOR, 'th')
                    td_cells = row.find_elements(By.CSS_SELECTOR, 'td')

                    apt = safe_text(th_cells[0]).strip().lstrip('#').strip() if th_cells else ''
                    if not apt or not re.search(r'\d', apt):
                        continue
                    if apt.lower() in seen:
                        continue
                    seen.add(apt.lower())

                    def cell(idx):
                        return safe_text(td_cells[idx]).strip() if idx < len(td_cells) else ''

                    sqft  = re.sub(r'[^\d]', '', cell(sqft_i))
                    rent  = get_rent(cell(rent_i))
                    avail = get_date(cell(avail_i))

                    units.append(make_row({
                        'apt_number':     apt,
                        'model_number':   plan_model,
                        'beds':           plan_beds,
                        'baths':          plan_baths,
                        'sqft':           sqft,
                        'available_date': avail,
                        'rent':           rent,
                        'raw_text':       safe_text(row),
                    }, prop, '', url))
                except Exception as e:
                    dbg(wid, f"    OLE row error: {e}")
    except Exception as e:
        dbg(wid, f"    OLE extraction error: {e}")

    return units


def _scrape_model5_ole(driver, url, prop, wid):
    """
    OLE platform (myOlePropertyId) variant of Model 5 — e.g. chasewoodapts.com.
    1. Extract all floorPlan IDs + myOlePropertyId from button.applyButton onclick attrs.
    2. Build combined availableunits.aspx URL with all plan IDs.
    3. Navigate directly — no dropdown interaction needed.
    4. Scrape TR.AvailUnitRow rows.
    """
    dbg(wid, "    OLE platform (myOlePropertyId) detected")

    btns = driver.find_elements(By.CSS_SELECTOR, 'button.applyButton')
    floor_plan_ids = []
    ole_property_id = ''

    for btn in btns:
        onclick = btn.get_attribute('onclick') or ''
        if not ole_property_id:
            m = re.search(r'myOlePropertyId=(\d+)', onclick)
            if m:
                ole_property_id = m.group(1)
        m = re.search(r'floorPlans=(\d+)', onclick)
        if m:
            fp_id = m.group(1)
            if fp_id not in floor_plan_ids:
                floor_plan_ids.append(fp_id)

    if not floor_plan_ids or not ole_property_id:
        dbg(wid, f"    ⚠️  OLE: could not extract IDs (property={ole_property_id}, plans={floor_plan_ids})")
        return []

    dbg(wid, f"    OLE: property={ole_property_id}, {len(floor_plan_ids)} plan IDs")

    from urllib.parse import urlparse
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    combined_url = (f"{base}/availableunits.aspx"
                    f"?myOlePropertyId={ole_property_id}"
                    f"&floorPlans={','.join(floor_plan_ids)}")

    dbg(wid, f"    OLE: navigating → {combined_url}")
    driver.get(combined_url)
    time.sleep(random.uniform(3.0, 4.5))
    wait_for_page_load(driver)
    dismiss(driver)
    scroll_to_bottom(driver, pause=0.4)
    time.sleep(1)

    units = _extract_ole_unit_rows(driver, prop, combined_url, wid)
    dbg(wid, f"    OLE total: {len(units)} units")
    return units


def _scrape_model5(driver, url, prop, wid):
    """
    Model 5 sites (e.g. echelon99).
    Flow:
      1. Scroll to bottom — all floor plan cards visible (no "VIEW ALL" needed).
         Cards show: plan name, beds/baths/sqft, base rent or "Call for details",
         and either "AVAILABILITY" or "CONTACT US" button.
      2. Find any card with "AVAILABILITY" (not "CONTACT US") and click it.
      3. Lands on /floorplans/<plan> page with a "Floor Plans" dropdown showing
         "1 floor plan" and a table of units for that plan.
      4. Click the "Floor Plans" dropdown → checkboxes for each plan appear.
      5. Check ALL checkboxes → click "Done".
      6. Page now shows ALL plans' unit tables in one scrollable page.
      7. Scrape each table section (plan header + rows).
    """
    dbg(wid, "  🏗️ Model 5 strategy")

    time.sleep(3)
    wait_for_page_load(driver)
    scroll_to_bottom(driver, pause=0.4)
    time.sleep(2)

    # OLE platform sub-variant: button.applyButton with floorPlans= in onclick
    try:
        ole_btns = driver.find_elements(By.CSS_SELECTOR, 'button.applyButton')
        if ole_btns and any('floorPlans=' in (b.get_attribute('onclick') or '') for b in ole_btns):
            return _scrape_model5_ole(driver, url, prop, wid)
    except Exception:
        pass

    # Step 1: Find first "AVAILABILITY" button (skip CONTACT US / CALL)
    # Log all visible links/buttons so we can diagnose if nothing is found
    clicked = False
    uc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    lc = 'abcdefghijklmnopqrstuvwxyz'
    for xp in [
        f"//a[contains(translate(normalize-space(.),'{uc}','{lc}'),'availability')]",
        f"//button[contains(translate(normalize-space(.),'{uc}','{lc}'),'availability')]",
        f"//*[contains(translate(normalize-space(.),'{uc}','{lc}'),'check availability')]",
        f"//*[contains(translate(normalize-space(.),'{uc}','{lc}'),'view availability')]",
    ]:
        for el in driver.find_elements(By.XPATH, xp):
            if not el.is_displayed():
                continue
            text = safe_text(el).lower()
            if 'contact' in text or 'call' in text:
                continue
            href = el.get_attribute('href') or ''
            if href.startswith('javascript:'):
                continue
            js_click(driver, el)
            clicked = True
            dbg(wid, f"    Clicked AVAILABILITY: '{safe_text(el)[:50]}' href={href[:60]}")
            break
        if clicked:
            break

    if not clicked:
        # Fallback: Entrata "Details" link pattern (a.secondary-action → per-plan detail pages)
        # Used by sites like riverstonesa.com where primary-action opens a contact popup
        try:
            detail_hrefs = [
                el.get_attribute('href')
                for el in driver.find_elements(By.CSS_SELECTOR, 'a.secondary-action')
                if el.is_displayed()
                and '/floorplans/' in (el.get_attribute('href') or '')
                and 'details' in safe_text(el).lower()
            ]
        except Exception:
            detail_hrefs = []

        if detail_hrefs:
            dbg(wid, f"    ℹ️  No AVAILABILITY button — trying {len(detail_hrefs)} Details links")
            all_units = []
            seen_apts = set()
            for href in detail_hrefs:
                try:
                    driver.get(href)
                    time.sleep(random.uniform(3.0, 4.5))
                    wait_for_page_load(driver)
                    dismiss(driver)
                    scroll_to_bottom(driver, pause=0.4)
                    units = _extract_model5_tables(driver, prop, url, wid)
                    dbg(wid, f"      → {len(units)} units from {href.split('/')[-2]}")
                    for u in units:
                        k = str(u.get('apt_number', '')).lower()
                        if k not in seen_apts:
                            seen_apts.add(k)
                            all_units.append(u)
                except Exception as e:
                    dbg(wid, f"      ⚠️  Detail page error: {e}")
            return all_units

        # Diagnostic dump of all visible links and buttons
        try:
            page_btns = driver.execute_script("""
                var out = [];
                document.querySelectorAll('a,button').forEach(function(el){
                    var r = el.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0) {
                        var t = (el.innerText||el.textContent||'').trim().replace(/\\s+/g,' ').substring(0,40);
                        if (t) out.push(el.tagName+': '+t);
                    }
                });
                var seen={}, uniq=[];
                out.forEach(function(x){ if(!seen[x]){seen[x]=1;uniq.push(x);} });
                return uniq.slice(0,30).join(' | ');
            """)
            dbg(wid, f"    ⚠️  No AVAILABILITY button found. Page buttons/links: {page_btns}")
        except:
            dbg(wid, "    ⚠️  No AVAILABILITY button found!")
        return []

    time.sleep(random.uniform(3.0, 5.0))
    wait_for_page_load(driver)
    dismiss(driver)
    time.sleep(1)

    # Step 2: Open "Floor Plans" dropdown and select ALL checkboxes, then Done
    _select_all_floorplans_dropdown(driver, wid)

    # Wait 5s for page to reload all plan tables after Done click
    time.sleep(5)
    wait_for_page_load(driver)

    # Scroll to bottom WITHOUT resetting to top — keeps all lazy-loaded tables rendered
    # (document.body null-guarded — same crash class as scroll_to_bottom, see crawler_helpers)
    last_h = driver.execute_script("return document.body ? document.body.scrollHeight : 0")
    for _ in range(25):
        driver.execute_script("if (document.body) window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(0.5)
        new_h = driver.execute_script("return document.body ? document.body.scrollHeight : 0")
        if new_h == last_h:
            break
        last_h = new_h
    time.sleep(1)

    # Scroll each plan section into view — triggers lazy loading on per-section sites
    try:
        sections = driver.find_elements(By.CSS_SELECTOR, '.floorplan-section')
        dbg(wid, f"    Scrolling {len(sections)} plan sections into view")
        for sec in sections:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", sec)
            time.sleep(0.4)
    except:
        pass
    time.sleep(1)

    # Step 3: Scrape all plan tables on the single page
    units = _extract_model5_tables(driver, prop, url, wid)
    dbg(wid, f"    Model 5 total: {len(units)} units")
    return units


def _select_floorplans_sidebar(driver, wid):
    """
    Select all floor plans in an always-visible sidebar filter panel.

    Used by sites like theretreatatsteeplechase.com where the Entrata filter
    panel is a permanent sidebar (no toggle button, no Done button — each
    checkbox click auto-updates the unit tables via AJAX).

    Floor plan checkboxes are identified by purely numeric IDs (Entrata plan IDs,
    e.g. id="3191884"). Bedroom/bathroom/amenity filter checkboxes use
    alphanumeric IDs (e.g. "1-beds-checkbox", "amenity-0") and are skipped.
    """
    sidebar = None
    plan_cbs = []
    for sel in [
        '#available-units-basic-filters',
        '#floorplans-filter',
        'div[id*="floorplans-filter"]',
        'div[id*="available-units"]',
    ]:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            cbs = el.find_elements(By.CSS_SELECTOR, "input[type='checkbox']")
            # Floor plan checkboxes on Entrata have purely numeric IDs (plan IDs)
            plan_cbs = [cb for cb in cbs
                        if (cb.get_attribute('id') or '').strip().isdigit()]
            if plan_cbs:
                sidebar = el
                dbg(wid, f"    Sidebar filter found: {sel} ({len(plan_cbs)} plan checkboxes)")
                break
        except:
            continue

    if not sidebar:
        dbg(wid, "    ⚠️  No sidebar filter found — scraping current plan only")
        return

    checked_count = 0
    already_checked = 0
    for cb in plan_cbs:
        try:
            # Use JS .checked property — more reliable than is_selected() in headless
            is_checked = driver.execute_script("return arguments[0].checked;", cb)
            if is_checked:
                already_checked += 1
                continue
            driver.execute_script("arguments[0].click();", cb)
            checked_count += 1
            time.sleep(0.3)  # allow AJAX to register before next click
        except:
            continue

    dbg(wid, f"    Sidebar: checked {checked_count} new + {already_checked} already = "
             f"{checked_count + already_checked} total floor plan checkboxes")

    if checked_count > 0:
        time.sleep(4)          # wait for final AJAX update
        wait_for_page_load(driver)


def _select_all_floorplans_dropdown(driver, wid):
    """
    Open the "Floor Plans" filter dropdown, check ALL plan checkboxes, click Done.

    Targets the Entrata/RentCafe platform used by all Model 5 sites.
    Confirmed selectors (navigator probe on echelon99):
      - Trigger : #floorplans-dropdown-toggle
      - Panel   : section.dropdown-menu[aria-labelledby="floorplans-dropdown-toggle"]
      - Checkboxes: input.floorplans-checkbox[name="floorplans"]
      - Done    : #floorplans-done
    """
    driver.execute_script("window.scrollTo(0, 0);")
    time.sleep(1)

    # ── 1. Find the Floor Plans trigger button ────────────────────────────────
    trigger = None
    for sel in [
        '#floorplans-dropdown-toggle',
        'button[data-selenium-id="dropdownMenuButtonFloorPlans"]',
        'button[id*="floorplans"][id*="toggle"]',
        'button[id*="floorplan"][id*="toggle"]',
    ]:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            if el.is_displayed():
                trigger = el
                dbg(wid, f"    Floor Plans trigger found: {sel}")
                break
        except:
            continue

    if not trigger:
        dbg(wid, "    ⚠️  Floor Plans trigger not found — trying sidebar filter fallback")
        _select_floorplans_sidebar(driver, wid)
        return

    # ── 2. Click trigger to open the dropdown panel ───────────────────────────
    # Use direct JS click — js_click() calls scrollIntoView which collapses the
    # Bootstrap dropdown before checkboxes can be interacted with
    driver.execute_script("arguments[0].click();", trigger)
    time.sleep(1.0)

    # ── 3. Find the open dropdown panel ──────────────────────────────────────
    panel = None
    for sel in [
        'section.dropdown-menu[aria-labelledby="floorplans-dropdown-toggle"]',
        '#floorplans-dropdown .dropdown-menu',
        '#floorplans-dropdown section',
        'section[aria-labelledby*="floorplans"]',
        '.dropdown-menu.show',
    ]:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            # Use checkbox-presence instead of is_displayed() —
            # Bootstrap dropdown may not add 'show' class in headless mode
            inner_cbs = el.find_elements(By.CSS_SELECTOR, "input[name='floorplans'], input[type='checkbox']")
            if inner_cbs:
                panel = el
                dbg(wid, f"    Dropdown panel found: {sel}")
                break
        except:
            continue

    if not panel:
        dbg(wid, "    ⚠️  Dropdown panel not visible after trigger click")
        return

    # ── 4. Find all floor plan checkboxes inside the panel ────────────────────
    checkboxes = []
    for sel in [
        "input.floorplans-checkbox[name='floorplans']",
        "input[name='floorplans']",
        "input[type='checkbox']",
    ]:
        try:
            checkboxes = panel.find_elements(By.CSS_SELECTOR, sel)
            if checkboxes:
                dbg(wid, f"    Found {len(checkboxes)} floor plan checkboxes via: {sel}")
                break
        except:
            continue

    if not checkboxes:
        dbg(wid, "    ⚠️  No checkboxes found in panel")
        return

    # ── 5. Check all unchecked boxes by clicking their label ──────────────────
    checked_count = 0
    already_checked = 0
    for cb in checkboxes:
        try:
            if cb.is_selected():
                already_checked += 1
                continue
            cb_id = cb.get_attribute('id') or ''
            # Click the label (not the input) — required on this platform
            lbl = None
            if cb_id:
                try:
                    lbl = panel.find_element(By.CSS_SELECTOR, f'label[for="{cb_id}"]')
                except:
                    pass
            if not lbl:
                try:
                    lbl = driver.execute_script(
                        "return arguments[0].closest('label') || arguments[0].parentElement;", cb)
                except:
                    pass
            # Direct JS click — js_click()'s scrollIntoView collapses the dropdown
            driver.execute_script("arguments[0].click();", lbl if lbl else cb)
            checked_count += 1
            time.sleep(0.1)
        except:
            continue

    dbg(wid, f"    Checked {checked_count} new + {already_checked} already = "
             f"{checked_count + already_checked} total floor plan checkboxes")
    time.sleep(0.3)

    # ── 6. Click Done button ──────────────────────────────────────────────────
    done_clicked = False
    for sel in [
        '#floorplans-done',
        'button[id*="done"]',
        'button[class*="done"]',
    ]:
        try:
            done_btn = driver.find_element(By.CSS_SELECTOR, sel)
            # Use direct JS click — js_click() calls scrollIntoView which causes
            # the Bootstrap dropdown panel to lose visibility, making is_displayed()
            # return False and the Done click silently fail
            driver.execute_script("arguments[0].click();", done_btn)
            done_clicked = True
            dbg(wid, f"    Clicked Done via: {sel}")
            break
        except:
            continue

    if not done_clicked:
        dbg(wid, "    ⚠️  Done button not found — pressing Escape")
        try:
            driver.find_element(By.TAG_NAME, 'body').send_keys(Keys.ESCAPE)
        except:
            pass


def _extract_model5_tables(driver, prop, url, wid):
    """Extract unit data from Model 5 table format.
    After selecting all floor plans, the page has multiple sections:
      - Plan header: e.g. "A1" (h2/h3)
      - Subtitle: "1 Bedroom | 1 Bathroom"
      - HTML table: Apartment | Sq. Ft. | Rent | Amenities | Action
    Primary strategy: HTML table parsing (most reliable).
    Fallback: body text regex.
    """
    # Primary: HTML table parsing
    units = _extract_model5_html_tables(driver, prop, url, wid)
    if units:
        return units

    # Fallback: body text regex
    seen = set()
    body_text = ''
    try:
        body_text = driver.find_element(By.TAG_NAME, 'body').text
    except:
        return []

    current_model = ''
    current_beds = ''
    current_baths = ''

    # Split by plan sections: "A1\n1 Bedroom | 1 Bathroom\n..."
    plan_sections = re.split(r'\n(?=[A-Z]\d[\w]*\s*\n\s*\d\s*Bed)', body_text, flags=re.I)
    if len(plan_sections) <= 1:
        plan_sections = re.split(r'(?=\n[A-Z]\d[\w]*\s*\n)', body_text)

    for section in plan_sections:
        section = section.strip()
        if not section:
            continue

        header_m = re.match(r'^([A-Za-z]{0,3}\d[\w\-]{0,12})\s*\n', section, re.I)
        if header_m:
            current_model = header_m.group(1).strip()

        beds_m = RE_BEDS.search(section[:200])
        baths_m = RE_BATH.search(section[:200])
        if beds_m:
            current_beds = beds_m.group(1)
        if baths_m:
            current_baths = baths_m.group(1)

        # Rows: #XXXX  862  $1,211
        for row_m in re.finditer(r'#((?:[A-Za-z]{1,2}-?)?\d[\d\w-]*)\s+(\d{3,5})\s+\$([\d,]+(?:\.\d{2})?)', section):
            apt = row_m.group(1).strip()
            sqft = row_m.group(2).strip()
            rent_val = row_m.group(3).replace(',', '')

            if apt.lower() in seen:
                continue
            seen.add(apt.lower())

            rest = section[row_m.end():row_m.end() + 300]
            amenities = ''
            amen_m = re.search(r'(?:Amenities|Features)[:\s]*(.*?)(?:APPLY|$)', rest, re.I | re.S)
            if amen_m:
                amenities = amen_m.group(1).strip()

            avail = ''
            avail_m = re.search(r'(?:Date\s+)?Available[:\s]*([^\n]*)', rest, re.I)
            if avail_m:
                avail_raw = (avail_m.group(1) or '').strip()
                avail = get_date(avail_raw if avail_raw else 'Available')

            try:
                rent = f"${int(float(rent_val)):,}"
            except:
                rent = f"${rent_val}"

            floor_val = ''
            if amenities:
                _ord = {'first': '1', 'second': '2', 'third': '3', 'fourth': '4',
                        'fifth': '5', 'sixth': '6', 'seventh': '7', 'eighth': '8'}
                _fm = re.search(
                    r'\b(first|second|third|fourth|fifth|sixth|seventh|eighth)\s+floor\b',
                    amenities, re.I)
                if _fm:
                    floor_val = _ord[_fm.group(1).lower()]

            units.append(make_row({
                'apt_number': apt,
                'model_number': current_model,
                'beds': current_beds,
                'baths': current_baths,
                'sqft': sqft,
                'available_date': avail,
                'rent': rent,
                'raw_text': row_m.group(0) + rest[:200],
                'raw_amenities': amenities,
            }, prop, floor_val, url))

    return units


def _extract_model5_html_tables(driver, prop, url, wid):
    """
    Parse HTML tables directly for Model 5.
    Page structure after selecting all floor plans:
      [h2/h3] A1                       ← plan name
      [p/div] 1 Bedroom | 1 Bathroom   ← bed/bath info
      [table]
        [thead] Apartment | Sq. Ft. | Rent | Amenities | Action
        [tbody rows] #1215 | 862 | $1,211 / Estimate... | ADA Accessible... | APPLY NOW
      [h2/h3] A2
      [table] ...
    """
    units = []
    seen = set()
    current_model = ''
    current_beds = ''
    current_baths = ''

    # Walk all h2/h3/h4/h5 and table elements in DOM order
    all_elements = driver.find_elements(
        By.CSS_SELECTOR,
        "h1, h2, h3, h4, h5, p, div.floorplan-section, div[class*='plan'], table")

    for el in all_elements:
        try:
            tag = el.tag_name.lower()
            text = safe_text(el).strip()
        except:
            continue

        if tag in ('h1', 'h2', 'h3', 'h4', 'h5'):
            # Plan name: short alphanumeric like "A1", "B2", "C1", single letter "A", "B",
            # or digit-letter code like "2-1"
            if re.match(r'^(?:[A-Z]\d[\w\-]*|\d[\dA-Z\-]+|[A-Z])$', text, re.I) and len(text) <= 10:
                if text != current_model:   # new plan — clear stale beds/baths
                    current_beds = ''
                    current_baths = ''
                current_model = text
            # Long plan names like "Belgrave (Plan B)", "Harrington (Plan A)"
            elif re.match(r'^[\w][\w\s\-]*\(plan\s+[a-z]\)', text, re.I) and len(text) <= 50:
                if text != current_model:   # new plan — clear stale beds/baths
                    current_beds = ''
                    current_baths = ''
                current_model = text
            # Could also have beds/baths inline: "A1\n1 Bedroom | 1 Bathroom"
            beds_m = RE_BEDS.search(text)
            baths_m = RE_BATH.search(text)
            if beds_m:
                current_beds = beds_m.group(1)
            if baths_m:
                current_baths = baths_m.group(1)
            continue

        if tag in ('p', 'div'):
            if tag == 'div':
                # floorplan-section div: read data-name attr for plan name
                cls = el.get_attribute('class') or ''
                if 'floorplan-section' in cls:
                    data_name = el.get_attribute('data-name') or ''
                    if data_name:
                        current_model = data_name.strip()
                        current_beds = ''
                        current_baths = ''
                    beds_m = RE_BEDS.search(text[:300])
                    baths_m = RE_BATH.search(text[:300])
                    if beds_m:
                        current_beds = beds_m.group(1)
                    if baths_m:
                        current_baths = baths_m.group(1)
                    continue
            # Subtitle lines like "1 Bedroom | 1 Bathroom" or "3 Bedrooms | 2 Bathrooms"
            if re.search(r'\d\s*Bed|\d\s*Bath', text, re.I) and len(text) < 60:
                beds_m = RE_BEDS.search(text)
                baths_m = RE_BATH.search(text)
                if beds_m:
                    current_beds = beds_m.group(1)
                if baths_m:
                    current_baths = baths_m.group(1)
            continue

        if tag != 'table':
            continue

        # It's a table — parse it
        try:
            rows = el.find_elements(By.CSS_SELECTOR, "tr")
            if len(rows) < 2:
                continue

            # Identify header columns
            header_cells = rows[0].find_elements(By.CSS_SELECTOR, "th, td")
            headers = [safe_text(c).lower() for c in header_cells]
            if not headers:
                continue

            apt_i   = next((i for i, h in enumerate(headers) if 'apartment' in h or 'unit' in h or 'apt' in h), 0)
            sqft_i  = next((i for i, h in enumerate(headers) if 'sq' in h or 'ft' in h or 'size' in h), 1)
            rent_i  = next((i for i, h in enumerate(headers) if 'rent' in h or 'price' in h or 'cost' in h), 2)
            amen_i  = next((i for i, h in enumerate(headers) if 'amenit' in h or 'feature' in h), None)
            floor_i = next((i for i, h in enumerate(headers) if h.strip() in ('floor', 'fl', 'level')), None)
            avail_i = next((i for i, h in enumerate(headers) if 'avail' in h or 'date' in h or 'move' in h), None)
            # Combined bed/bath/sqft column: header contains both "bed" and "bath"
            sqft_combined = sqft_i is not None and 'bed' in headers[sqft_i] and 'bath' in headers[sqft_i]

            for row in rows[1:]:
                cells = row.find_elements(By.CSS_SELECTOR, "td")
                if len(cells) < 3:
                    continue

                def cell(idx):
                    return safe_text(cells[idx]) if idx is not None and idx < len(cells) else ''

                # Apartment number — strip leading #
                apt_cell_full = cell(apt_i)
                apt = apt_cell_full.strip().lstrip('#').strip()
                if not apt or not re.search(r'\d', apt):
                    continue
                if apt.lower() in seen:
                    continue
                seen.add(apt.lower())

                sqft_raw = cell(sqft_i)
                # Extract sqft (and optionally beds/baths) from cell
                _sq_m = re.search(r'([\d,]+)\s*(?:SqFt|Sq\.?\s*Ft\.?|SF)\b', sqft_raw, re.I)
                if sqft_combined:
                    # Combined "Bed/Bath/Sqft" column: cell is "1\n1\n473 SqFt" — positional nums
                    _nums = re.findall(r'\d[\d,]*', sqft_raw)
                    if len(_nums) >= 3:
                        sqft = _nums[-1].replace(',', '') if _sq_m else _nums[-1].replace(',', '')
                        if not current_beds:  current_beds  = _nums[0]
                        if not current_baths: current_baths = _nums[1]
                    elif _sq_m:
                        sqft = _sq_m.group(1).replace(',', '')
                    else:
                        sqft = ''
                elif _sq_m:
                    sqft = _sq_m.group(1).replace(',', '')
                else:
                    sqft = re.sub(r'[^\d]', '', sqft_raw)
                # Rent cell may contain "$1,211\nEstimate your costs >" — get first price
                rent_raw = cell(rent_i)
                rent = get_rent(rent_raw)
                amenities = cell(amen_i) if amen_i is not None else ''

                # Floor: explicit column > amenities ordinal ("Third Floor") > apt-number fallback
                _ORDINAL_FLOOR = {
                    'first': '1', 'second': '2', 'third': '3',
                    'fourth': '4', 'fifth': '5', 'sixth': '6',
                    'seventh': '7', 'eighth': '8',
                }
                if floor_i is not None:
                    floor_val = re.sub(r'[^\d]', '', cell(floor_i)) or ''
                else:
                    floor_val = ''
                    if amenities:
                        _fm = re.search(
                            r'\b(first|second|third|fourth|fifth|sixth|seventh|eighth)\s+floor\b',
                            amenities, re.I)
                        if _fm:
                            floor_val = _ORDINAL_FLOOR[_fm.group(1).lower()]

                avail_raw = cell(avail_i) if avail_i is not None else ''
                avail_date = get_date(avail_raw) if avail_raw else ''
                # Fallback: check apt cell and last cell for embedded date/availability
                if not avail_date:
                    avail_date = get_date(apt_cell_full)
                if not avail_date and len(cells) >= 4:
                    avail_date = get_date(cell(len(cells) - 1))

                units.append(make_row({
                    'apt_number': apt,
                    'model_number': current_model,
                    'beds': current_beds,
                    'baths': current_baths,
                    'sqft': sqft,
                    'available_date': avail_date,
                    'rent': rent,
                    'raw_text': ' | '.join(safe_text(c) for c in cells),
                    'raw_amenities': amenities,
                }, prop, floor_val, url))
        except:
            continue

    dbg(wid, f"      HTML table parse → {len(units)} units")
    return units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 6 SCRAPER
# ══════════════════════════════════════════════════════════════════════════════
# Pattern: single-page Vue.js SPA — all units on one page, vertically listed.
# Each card = one floor plan's best available unit + optional expand dropdown.
# Sites: strattonparkapt.com/models

def _scrape_model6(driver, url, prop, wid):
    """
    Model 6: Single-page Vue.js unit list (RealPage/Resman backend, e.g. /models path).
    All units live on one page. Each card shows the best (primary) available unit;
    an "N Other Available Units" span expands additional rows per card.
    Unavailable cards have no myresman/units Apply link — skip them.

    Fixed bugs vs original:
      - card selector broadened to div.wrap-model-item (not .model-list.item)
      - available check covers BOTH myresman and /units/ (townhomes)
      - expanded rows use div.wrap-model-info.related scoped to card
      - model_number regex captures full remainder after dash
      - primary row data scoped to div.wrap-model-info:not(.related)
      - expanded rows use row-specific raw_text and raw_amenities
      - expand span search iterates ALL spans to find the matching one
      - dedup via seen set on apt_number
      - fallback floor derived from leading digits of apt_number
    """
    units = []
    seen  = set()

    dbg(wid, "  [M6] Model 6 strategy — single-page Vue.js unit list")

    # ── Wait for at least one card ───────────────────────────────────────────
    try:
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "div.wrap-model-item"))
        )
    except Exception as e:
        # Distinguish "page rendered but zero cards" (likely genuine zero
        # availability — e.g. mosaicpasadena.com, which 3rd-party listing
        # sites also showed as fully unavailable in Jul 2026) from "page never
        # rendered" (real load/selector failure). Same return either way;
        # this only makes the run log diagnostic.
        try:
            body_len = len(driver.find_element(By.TAG_NAME, 'body').text or '')
        except Exception:
            body_len = -1
        if body_len > 500:
            dbg(wid, f"  [M6] No div.wrap-model-item cards but page rendered "
                     f"({body_len} chars body) — likely zero units currently "
                     f"available rather than a selector failure.")
        else:
            dbg(wid, f"  [M6] Timeout waiting for div.wrap-model-item "
                     f"(body {body_len} chars — page may not have loaded): {e}")
        return units

    # ── Scroll to trigger Vue.js lazy rendering, then dismiss overlays ───────
    scroll_to_bottom(driver, pause=0.8)
    time.sleep(1.0)
    dismiss(driver)

    # ── Re-fetch after scroll so lazy-loaded cards are included ─────────────
    cards = driver.find_elements(By.CSS_SELECTOR, "div.wrap-model-item")
    avail_count = 0
    dbg(wid, f"  [M6] {len(cards)} total cards after scroll")

    for ci, card in enumerate(cards):
        try:
            # ── Skip unavailable cards — no Apply/unit link present ──────────
            # Townhomes link to /units/; regular units link to myresman
            avail_links = card.find_elements(
                By.CSS_SELECTOR, "a[href*='myresman'], a[href*='/units/']"
            )
            if not avail_links:
                continue

            avail_count += 1
            card_text = safe_text(card)

            # ── Beds / Baths (shared across all rows of this card) ───────────
            beds, baths = "", ""
            try:
                bed_el   = card.find_element(By.CSS_SELECTOR, "div.bed > h4")
                bed_text = safe_text(bed_el)
                bm  = RE_BEDS.search(bed_text)
                beds  = bm.group(1) if bm else ""
                btm = RE_BATH.search(bed_text)
                baths = btm.group(1) if btm else ""
            except Exception:
                pass
            # Secondary fallback: subtitle element has clean text like
            # "Unit 436 - 1 Bed | 1 Bath" — no digit immediately after "Bath"
            # (card_text concatenates "1 Bath2 Other..." which breaks \b boundary)
            if not beds or not baths:
                try:
                    sub_el_text = safe_text(
                        card.find_element(By.CSS_SELECTOR, "div.model-subtitle")
                    )
                except Exception:
                    sub_el_text = ""
                if sub_el_text:
                    bm  = RE_BEDS.search(sub_el_text)
                    if bm  and not beds:  beds  = bm.group(1)
                    btm = RE_BATH.search(sub_el_text)
                    if btm and not baths: baths = btm.group(1)

            # ── Promo (shared across all rows of this card) ──────────────────
            promo = ""
            try:
                promo = safe_text(card.find_element(By.CSS_SELECTOR, "div[class*='special']"))
            except Exception:
                pass

            # ── Scope primary row extraction to div.wrap-model-info:not(.related) ──
            primary_row = None
            try:
                primary_row = card.find_element(
                    By.CSS_SELECTOR, "div.wrap-model-info:not(.related)"
                )
            except Exception:
                pass  # will fall back to card-level selectors below

            def _field(sel, scope=None):
                """Return safe_text of sel scoped to scope (or card if None)."""
                try:
                    return safe_text((scope or card).find_element(By.CSS_SELECTOR, sel))
                except Exception:
                    return ""

            # ── Apt number + model_number (from model-subtitle on card) ──────
            apt_number, model_number = "", ""
            try:
                sub_text = _field("div.model-subtitle")
                # Capture FULL remainder after dash — e.g. "1 bdrm Townhome"
                am = re.search(r'Unit\s+([\w-]+)\s*[-\u2013]\s*(.+)$', sub_text, re.I)
                if am:
                    apt_number   = am.group(1).strip()
                    model_number = am.group(2).strip()
                else:
                    am2 = re.search(r'Unit\s+([\w-]+)', sub_text, re.I)
                    apt_number = am2.group(1).strip() if am2 else sub_text.strip()
            except Exception:
                pass

            # ── Primary row: Rent (span, not div) ───────────────────────────
            rent = ""
            if primary_row is not None:
                rent = get_rent(_field("div.rent > span", primary_row))
                if not rent:
                    rent = get_rent(_field("div.rent", primary_row))
            if not rent:
                # Final fallback: card-level span then div then full card
                rent = (get_rent(_field("div.rent > span"))
                        or get_rent(_field("div.rent > div"))
                        or get_rent(card_text))

            # ── Primary row: Available date ──────────────────────────────────
            available_date = ""
            scope_for_date = primary_row or card
            try:
                available_date = get_date(
                    _field("div.available > div:last-child", scope_for_date)
                )
            except Exception:
                pass
            if not available_date:
                available_date = get_date(card_text)

            # ── Primary row: Sqft ────────────────────────────────────────────
            sqft = ""
            scope_for_sqft = primary_row or card
            for sqft_sel in ["div.sqft > div", "div.sqft"]:
                raw_sq = _field(sqft_sel, scope_for_sqft)
                sm = RE_SQFT.search(raw_sq)
                if sm:
                    sqft = sm.group(1)
                    break
                # bare number (e.g. "660") returned by div.sqft > div — no SqFt suffix
                nm = re.match(r'^(\d[\d,]*)$', raw_sq.strip())
                if nm:
                    sqft = nm.group(1)
                    break
            # NOTE: do NOT fall back to card_text — rent value precedes "Sq. Ft." label
            # and RE_SQFT would match the rent digit instead of the real sqft.

            # ── Primary row: Floor ───────────────────────────────────────────
            floor = ""
            scope_for_floor = primary_row or card
            try:
                fl_text = _field(
                    "div.floor > div:not(.mobile-floor-prefix)", scope_for_floor
                )
                fm = re.search(r'(\d+)', fl_text)
                floor = fm.group(1) if fm else ""
            except Exception:
                pass
            # Fallback: leading digits of apt_number encode the floor
            if not floor and apt_number:
                fm = re.match(r'(\d+)', apt_number)
                floor = fm.group(1) if fm else ""

            # ── Primary row: Deposit / Term → raw_amenities ──────────────────
            scope_for_dep = primary_row or card
            deposit = _field("div.deposit > div", scope_for_dep)
            term    = _field("div.term > div",    scope_for_dep)
            raw_amenities = " | ".join(filter(None, [
                f"Deposit: {deposit}" if deposit else "",
                f"Term: {term}"       if term    else "",
            ]))

            # ── Inner helper: dedup + emit one unit row ──────────────────────
            def _add_unit(an, r, d, sq, fl, bd, bt, mn, raw_t, raw_a, prm):
                if an and an.lower() in seen:
                    return
                if an:
                    seen.add(an.lower())
                units.append(make_row({
                    "apt_number":       an,
                    "model_number":     mn,
                    "beds":             bd,
                    "baths":            bt,
                    "sqft":             sq,
                    "available_date":   d,
                    "rent":             r,
                    "raw_text":         raw_t,
                    "raw_amenities":    raw_a,
                    "special_promotion": prm,
                }, prop, fl, url))

            # ── Emit primary unit ────────────────────────────────────────────
            _add_unit(
                apt_number, rent, available_date, sqft, floor,
                beds, baths, model_number,
                card_text, raw_amenities, promo,
            )

            # ── Expand "N Other Available Units" — iterate ALL spans ─────────
            expand_spans = card.find_elements(By.CSS_SELECTOR, "div.model-units > span")
            expand_span  = None
            for sp in expand_spans:
                if re.search(r'\d+\s+other\s+available', safe_text(sp), re.I):
                    expand_span = sp
                    break

            if expand_span is not None:
                dbg(wid, f"  [M6] card {ci}: expanding '{safe_text(expand_span)}'")
                try:
                    js_click(driver, expand_span)
                    time.sleep(1.5)

                    # Expanded rows: div.wrap-model-info.related scoped to CARD
                    # (NOT div.model-units > div — that selector was wrong)
                    expanded_rows = card.find_elements(
                        By.CSS_SELECTOR, "div.wrap-model-info.related"
                    )
                    dbg(wid, f"  [M6] card {ci}: {len(expanded_rows)} expanded rows")

                    for row_el in expanded_rows:
                        row_text = safe_text(row_el)
                        if not row_text or len(row_text) < 5:
                            continue

                        # Apt / model from subtitle inside this expanded row
                        e_apt, e_mn = "", model_number
                        try:
                            e_sub = safe_text(
                                row_el.find_element(By.CSS_SELECTOR, "div.model-subtitle")
                            )
                            am_e = re.search(
                                r'Unit\s+([\w-]+)\s*[-\u2013]\s*(.+)$', e_sub, re.I
                            )
                            if am_e:
                                e_apt = am_e.group(1).strip()
                                e_mn  = am_e.group(2).strip()
                            else:
                                am2 = re.search(r'Unit\s+([\w-]+)', e_sub, re.I)
                                e_apt = am2.group(1).strip() if am2 else ""
                        except Exception:
                            # No subtitle in row — try parsing row_text directly
                            am_e = re.search(
                                r'Unit\s+([\w-]+)\s*[-\u2013]\s*(.+)$', row_text, re.I
                            )
                            if am_e:
                                e_apt = am_e.group(1).strip()
                                e_mn  = am_e.group(2).strip()
                            else:
                                am2 = re.search(r'Unit\s+([\w-]+)', row_text, re.I)
                                e_apt = am2.group(1).strip() if am2 else ""

                        # Expanded rows use div.rent > div (NOT span) per navigator findings
                        e_rent = ""
                        try:
                            e_rent = get_rent(
                                safe_text(row_el.find_element(By.CSS_SELECTOR, "div.rent > div"))
                            )
                        except Exception:
                            pass
                        if not e_rent:
                            e_rent = get_rent(row_text) or rent

                        # Date, sqft, floor — scoped to this row element
                        e_date = ""
                        try:
                            e_date = get_date(
                                safe_text(row_el.find_element(
                                    By.CSS_SELECTOR, "div.available > div:last-child"
                                ))
                            )
                        except Exception:
                            pass
                        if not e_date:
                            e_date = get_date(row_text) or available_date

                        e_sq = ""
                        for _sq_sel in ["div.sqft > div", "div.sqft"]:
                            try:
                                _sq_txt = safe_text(
                                    row_el.find_element(By.CSS_SELECTOR, _sq_sel)
                                )
                                sm_e = RE_SQFT.search(_sq_txt)
                                if sm_e:
                                    e_sq = sm_e.group(1)
                                    break
                                # div.sqft > div may return bare "660" with no SqFt suffix
                                nm_e = re.match(r'^(\d[\d,]*)$', _sq_txt.strip())
                                if nm_e:
                                    e_sq = nm_e.group(1)
                                    break
                            except Exception:
                                pass
                        if not e_sq:
                            e_sq = sqft  # inherit from primary row, never parse full row_text

                        e_fl = floor
                        try:
                            fl_e_text = safe_text(
                                row_el.find_element(
                                    By.CSS_SELECTOR,
                                    "div.floor > div:not(.mobile-floor-prefix)"
                                )
                            )
                            fm_e = re.search(r'(\d+)', fl_e_text)
                            e_fl = fm_e.group(1) if fm_e else floor
                        except Exception:
                            pass
                        # Fallback floor from leading digits of apt_number
                        if not e_fl and e_apt:
                            fm_e2 = re.match(r'(\d+)', e_apt)
                            e_fl = fm_e2.group(1) if fm_e2 else floor

                        # Row-specific deposit/term for raw_amenities
                        e_deposit = ""
                        e_term    = ""
                        try:
                            e_deposit = safe_text(
                                row_el.find_element(By.CSS_SELECTOR, "div.deposit > div")
                            )
                        except Exception:
                            pass
                        try:
                            e_term = safe_text(
                                row_el.find_element(By.CSS_SELECTOR, "div.term > div")
                            )
                        except Exception:
                            pass
                        e_raw_amenities = " | ".join(filter(None, [
                            f"Deposit: {e_deposit}" if e_deposit else "",
                            f"Term: {e_term}"       if e_term    else "",
                        ]))

                        _add_unit(
                            e_apt or f"{apt_number}_x{len(units)}",
                            e_rent, e_date, e_sq, e_fl,
                            beds, baths, e_mn,
                            row_text, e_raw_amenities, promo,
                        )

                except Exception as ex:
                    dbg(wid, f"  [M6] card {ci} expand error: {ex}")

        except Exception as e:
            dbg(wid, f"  [M6] card {ci} error: {e}")
            continue

    dbg(wid, f"  [M6] {avail_count} available cards → {len(units)} units total")
    return units


def _scrape_model7(driver, url, prop, wid):
    """
    Model 7: Entrata nexus_v2 platform (e.g. deerbrookgardens.com).

    Listing page variants:
      - Standard:  div.fp-card  +  a.primary.btn[href*='/floorplans/']  ("VIEW DETAILS")
      - Alternate: li.fp-grid-item  +  a.btn.outline[href*='/floorplans/']  ("DETAILS")

    Navigation: JS-click the "View Details" button → detail page →
                click a.back-btn to return → repeat.
    NEVER uses driver.back() or driver.get() — click-based navigation only.

    Detail page: .unit-card cards with .unit-number, .availability-text, .price-value.
    Floor: spec-item whose SVG has class "lucide-building" (NOT "lucide-building-2").
    """
    units, seen = [], set()
    dbg(wid, "  [M7] Model 7 strategy — Entrata nexus_v2 click → detail page .unit-card → a.back-btn")

    # ── Detect listing template ────────────────────────────────────────────────
    card_sel = None
    btn_sel  = None
    for cs, bs in [("div.fp-card", "a.primary.btn[href*='/floorplans/']"),
                   ("li.fp-grid-item", "a.btn.outline[href*='/floorplans/']"),
                   ("li.fp-group-item", "a.secondary-action[href*='/floorplans/']")]:
        try:
            WebDriverWait(driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, cs))
            )
            card_sel = cs
            btn_sel  = bs
            break
        except Exception:
            continue

    if card_sel is None:
        dbg(wid, "  [M7] Timeout — no fp-card or fp-grid-item found")
        return units

    dbg(wid, f"  [M7] Template: {card_sel}")
    scroll_to_bottom(driver, pause=0.8)
    time.sleep(1.0)
    dismiss(driver)

    # ── First pass: collect plan metadata (model name, beds, baths, sqft) ─────
    # Metadata is captured once; elements are re-found by index after each back
    # navigation because any held reference is stale once the DOM changes.
    plan_meta = []
    for card in driver.find_elements(By.CSS_SELECTOR, card_sel):
        try:
            # Only include cards that carry a valid (non-empty) detail-page href
            btn = card.find_element(By.CSS_SELECTOR, btn_sel)
            if not (btn.get_attribute("href") or "").strip():
                continue
            card_text = safe_text(card)
            model_name = ""
            for sel in ["h2", "h3", "h4", "h5", "[class*='name']", "[class*='title']"]:
                try:
                    t = safe_text(card.find_element(By.CSS_SELECTOR, sel))
                    if t and len(t) <= 25 and "$" not in t and "avail" not in t.lower():
                        model_name = t
                        break
                except Exception:
                    pass
            # Use rendered text (.text) not textContent for regex — textContent concatenates
            # adjacent labels/values without spaces (e.g. "1 baRent"), breaking word boundaries
            card_text_rendered = card.text.strip()
            bm  = RE_BEDS.search(card_text_rendered) or RE_BEDS.search(card_text)
            btm = RE_BATH.search(card_text_rendered) or RE_BATH.search(card_text)
            beds_v  = bm.group(1)  if bm  else ""
            baths_v = btm.group(1) if btm else ""
            # sqft: try label-then-value first ("SQ. FT\n473"), then digit-first in textContent
            _sqft_m = re.search(r'Sq\.?\s*Ft\.?\s*[:\s]\s*([\d,]+)', card_text_rendered, re.I) \
                   or re.search(r'Sq\.?\s*Ft\.?\s*([\d,]+)', card_text, re.I)
            if _sqft_m:
                sqft_v = _sqft_m.group(1).replace(',', '')
            else:
                sm = RE_SQFT.search(card_text_rendered) or RE_SQFT.search(card_text)
                sqft_v = sm.group(1).replace(',', '') if sm else ""
            plan_meta.append({
                "model": model_name,
                "beds":  beds_v,
                "baths": baths_v,
                "sqft":  sqft_v,
            })
        except Exception:
            pass  # card has no valid detail button — skip

    dbg(wid, f"  [M7] {len(plan_meta)} plans with detail buttons")

    # ── Click each plan's detail button, scrape units, click back-btn ─────────
    # consec_fail guards against a cascade: if the listing page stops coming
    # back (seen live on theirisliving 2026-07-16: one plan's detail page had
    # no back-btn, and every later iteration then timed out), abort the loop
    # after 3 straight failures instead of burning ~30s per remaining plan.
    pi = 0
    consec_fail = 0
    total_fail = 0    # never resets — hard cap against a site that flaps
    retried = set()   # plan indices already given one retry — never retry twice
    while pi < len(plan_meta):
        plan = plan_meta[pi]
        advance = True         # set False to retry this same plan index once
        detail_rendered = False  # True once the detail page showed >=1 unit card
        try:
            # Re-find cards fresh — DOM is live after each back navigation.
            # 30s (not 15): the 2026-07-16 test run showed the SPA regularly
            # taking >15s to re-render fp-cards after a back-btn click, which
            # made this wait time out and silently skip real plans (A2 lost
            # its 2 units that way).
            WebDriverWait(driver, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, card_sel))
            )
            scroll_to_bottom(driver, pause=0.5)
            time.sleep(0.5)

            cards = driver.find_elements(By.CSS_SELECTOR, card_sel)
            # Build an ordered list of (card, button) pairs that have valid hrefs
            btn_cards = []
            for card in cards:
                try:
                    b = card.find_element(By.CSS_SELECTOR, btn_sel)
                    if (b.get_attribute("href") or "").strip():
                        btn_cards.append((card, b))
                except Exception:
                    pass

            if pi >= len(btn_cards):
                dbg(wid, f"  [M7] plan {pi+1} — card index out of range after back, skipping")
                pi += 1
                continue

            card, btn = btn_cards[pi]
            plan_label = plan["model"] or f"plan-{pi+1}"
            dbg(wid, f"  [M7] plan {pi+1}/{len(plan_meta)}: {plan_label} — clicking detail button")

            # Scroll button into viewport then JS-click (anti-detection safe)
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
            time.sleep(0.4)
            js_click(driver, btn)
            time.sleep(random.uniform(3.5, 5.0))
            wait_for_page_load(driver)
            dismiss(driver)
            # Wait for the detail page to actually render before querying it.
            # The fixed sleep above is not always enough: in the 2026-07-16
            # test run, plans B1–B4 reported "0 unit cards" AND a missing
            # back-btn together — i.e. the SPA detail view simply hadn't
            # mounted yet (B1 had 3 real units in the previous run). Either
            # .unit-card or a.back-btn appearing means the view is mounted;
            # a genuinely empty plan still renders its back button.
            try:
                WebDriverWait(driver, 25).until(
                    lambda d: d.find_elements(By.CSS_SELECTOR, ".unit-card")
                           or d.find_elements(By.CSS_SELECTOR, "a.back-btn")
                )
            except Exception:
                pass  # fall through — the scrape below reports what it finds
            # Units are below the fold (~1735 px) so a full scroll is required
            scroll_to_bottom(driver, pause=0.8)
            time.sleep(0.5)

            # ── Scrape unit cards on detail page ──────────────────────────────
            unit_cards = driver.find_elements(By.CSS_SELECTOR, ".unit-card")
            detail_rendered = len(unit_cards) > 0
            dbg(wid, f"  [M7] {len(unit_cards)} unit cards found for {plan_label}")

            for uc in unit_cards:
                try:
                    uc_text = safe_text(uc)
                    if not uc_text or "no units" in uc_text.lower():
                        continue

                    apt = ""
                    try:
                        apt = safe_text(uc.find_element(By.CSS_SELECTOR, ".unit-number"))
                    except Exception:
                        pass

                    avail = ""
                    try:
                        avail = get_date(safe_text(uc.find_element(By.CSS_SELECTOR, ".availability-text")))
                    except Exception:
                        avail = get_date(uc_text)

                    rent = ""
                    try:
                        # .price-value may contain a range like "$869\n- $969\nper month";
                        # get_rent() extracts the minimum value.
                        rent = get_rent(safe_text(uc.find_element(By.CSS_SELECTOR, ".price-value")))
                    except Exception:
                        rent = get_rent(uc_text)

                    # Floor: find the spec-item whose SVG carries class "lucide-building"
                    # but NOT "lucide-building-2" (that icon is the building/block number).
                    floor = ""
                    try:
                        floor_val = driver.execute_script("""
                            var items = arguments[0].querySelectorAll('.unit-specs .spec-item');
                            for (var i = 0; i < items.length; i++) {
                                var svg = items[i].querySelector('svg');
                                if (!svg) continue;
                                var cls = svg.getAttribute('class') || '';
                                if (cls.includes('lucide-building') && !cls.includes('lucide-building-2')) {
                                    var span = items[i].querySelector('span');
                                    return span ? span.textContent.trim() : '';
                                }
                            }
                            return '';
                        """, uc)
                        if floor_val:
                            fm = re.search(r"(\d+)", floor_val)
                            floor = fm.group(1) if fm else ""
                    except Exception:
                        pass

                    if apt and apt.lower() in seen:
                        continue
                    if apt:
                        seen.add(apt.lower())
                    units.append(make_row({
                        "apt_number":        apt,
                        "model_number":      plan["model"],
                        "beds":              plan["beds"],
                        "baths":             plan["baths"],
                        "sqft":              plan["sqft"],
                        "available_date":    avail,
                        "rent":              rent,
                        "raw_text":          uc_text,
                        "raw_amenities":     "",
                        "special_promotion": "",
                    }, prop, floor, url))

                except Exception as e:
                    dbg(wid, f"  [M7] unit card error: {e}")

            consec_fail = 0  # reached end of scrape without a page-level error

        except Exception as e:
            consec_fail += 1
            total_fail += 1
            dbg(wid, f"  [M7] plan {pi+1} click/scrape error "
                     f"({consec_fail} consecutive, {total_fail} total): {e}")
            if pi not in retried:
                retried.add(pi)
                advance = False
                dbg(wid, f"  [M7] plan {pi+1} will be retried once after recovery")

        # ── Navigate back via a.back-btn — do NOT use driver.back() ───────────
        # The back button's href points directly to the listing page; clicking it
        # is required because driver.back() mis-fires on this platform.
        try:
            back_btn = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a.back-btn"))
            )
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", back_btn)
            time.sleep(0.3)
            js_click(driver, back_btn)
            time.sleep(random.uniform(2.5, 3.5))
            wait_for_page_load(driver)
            dbg(wid, f"  [M7] plan {pi+1} — back-btn clicked, listing page restored")
        except Exception as e:
            dbg(wid, f"  [M7] a.back-btn not found on plan {pi+1}: {e} — reloading listing URL")
            # 0 unit cards + no back-btn together means the detail view never
            # mounted (a genuinely empty plan still renders its back button) —
            # the plan's real units were never seen, so retry it once.
            if not detail_rendered and pi not in retried:
                retried.add(pi)
                advance = False
                dbg(wid, f"  [M7] plan {pi+1} detail never rendered — retrying once after reload")
            driver.get(url)
            time.sleep(random.uniform(3.0, 4.5))
            wait_for_page_load(driver)
            dismiss(driver)
            # The Entrata nexus_v2 SPA can take 20s+ to render fp-cards after
            # a hard reload (observed ~22s on theirisliving through the
            # residential proxy) — far longer than the loop's 15s presence
            # wait. Without this longer wait the next iteration times out on
            # a still-loading page, its back-btn wait also fails, and every
            # remaining plan cascades the same way. Wait here until the
            # listing is genuinely back before continuing.
            try:
                WebDriverWait(driver, 45).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, card_sel))
                )
                scroll_to_bottom(driver, pause=0.5)
                dismiss(driver)
                # Recovery clears the failure streak: in the 2026-07-16 run 3
                # the site stalled ~2 min (likely nav throttling), the final
                # reload DID re-render, and the breaker still tripped on the
                # stale count — abandoning 13 healthy plans right after the
                # page came back. total_fail (never reset) remains the guard
                # against a site that flaps forever.
                consec_fail = 0
                dbg(wid, f"  [M7] listing re-rendered after reload — resuming")
            except Exception:
                consec_fail += 1
                total_fail += 1
                dbg(wid, f"  [M7] listing did NOT re-render within 45s after "
                         f"reload ({consec_fail} consecutive, {total_fail} total)")

        if consec_fail >= 3 or total_fail >= 8:
            dbg(wid, f"  [M7] aborting ({consec_fail} consecutive / "
                     f"{total_fail} total failures) — returning "
                     f"{len(units)} units collected so far")
            break

        if advance:
            pi += 1

    dbg(wid, f"  [M7] done — {len(units)} units total")
    return units


def _scrape_model8(driver, url, prop, wid):
    """
    Model 8: RRAC/Repli360 platform (e.g. marquisonevans.com).

    Listing page: div.rracFloorplan cards — each plan renders 3× in DOM
    (grid/list/mobile variants). Deduplicate by data-id.
    Button: a.btn.btn-primary (href="javascript:;") → opens modal on same page.
    Modal: .rrac-popup.rrac_modal_container → .appUnitListScreen tbody tr rows.
    Close: a.rrac_galleryClose — no page navigation, modal just disappears.
    """
    units = []
    seen_apts = set()
    dbg(wid, "  [M8] Model 8 strategy — RRAC modal click → scrape → close")

    # ── Wait for floor plan cards ──────────────────────────────────────────────
    try:
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "div.rracFloorplan"))
        )
    except Exception:
        dbg(wid, "  [M8] Timeout — div.rracFloorplan never appeared")
        return units

    scroll_to_bottom(driver, pause=0.5)
    time.sleep(1.0)
    dismiss(driver)

    # ── Collect unique plans by data-id (eliminates 3× DOM duplication) ───────
    plan_meta = driver.execute_script("""
        var seen = {}, plans = [];
        var cards = document.querySelectorAll('div.rracFloorplan');
        for (var i = 0; i < cards.length; i++) {
            var c = cards[i];
            var pid = c.getAttribute('data-id') || '';
            if (!pid || seen[pid]) continue;
            seen[pid] = true;
            plans.push({
                pid:       pid,
                fpname:    c.getAttribute('data-fpname') || '',
                beds:      c.getAttribute('data-bed') || '',
                sqft:      c.getAttribute('data-size') || '',
                card_text: c.innerText || '',
                domIndex:  i
            });
        }
        return plans;
    """) or []
    dbg(wid, f"  [M8] {len(plan_meta)} unique plans (DOM has "
             f"{len(driver.find_elements(By.CSS_SELECTOR, 'div.rracFloorplan'))} total cards)")

    # Word-to-digit mapping for beds (e.g. "One Bedroom" → "1")
    _WORD_NUM = {
        'studio': '0', 'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5'
    }

    # ── Iterate each unique plan ───────────────────────────────────────────────
    for plan in plan_meta:
        pid       = plan['pid']
        fpname    = plan['fpname']
        beds_raw  = plan['beds']
        sqft_raw  = plan['sqft']
        card_text = plan.get('card_text', '')
        dom_idx   = int(plan['domIndex'])

        # Beds: try digit prefix first, then word-to-number
        beds_m = RE_BEDS.search(beds_raw)
        if beds_m:
            plan_beds = beds_m.group(1)
        else:
            plan_beds = ''
            for word, num in _WORD_NUM.items():
                if word in (beds_raw + ' ' + card_text).lower():
                    plan_beds = num
                    break

        # Baths: from card_text (e.g. "ONE BEDROOM | 1 BATH | 670 SQFT")
        ba_m = RE_BATH.search(card_text)
        plan_baths = ba_m.group(1) if ba_m else ''

        # Sqft: from card_text first, fall back to data-size
        sq_m = RE_SQFT.search(card_text) or RE_SQFT.search(sqft_raw)
        plan_sqft = sq_m.group(1).replace(',', '') if sq_m else ''

        dbg(wid, f"  [M8] Plan {fpname} (id={pid})")

        # Re-find cards fresh each iteration (stale-element safety after modal close)
        try:
            all_cards = driver.find_elements(By.CSS_SELECTOR, "div.rracFloorplan")
            if dom_idx >= len(all_cards):
                dbg(wid, f"  [M8]   index {dom_idx} out of range — skipping")
                continue
            card = all_cards[dom_idx]
        except Exception as e:
            dbg(wid, f"  [M8]   card re-find failed: {e}")
            continue

        # Find VIEW AVAILABILITY button inside this card
        try:
            btn = card.find_element(By.CSS_SELECTOR, "a.btn.btn-primary")
        except Exception:
            dbg(wid, f"  [M8]   no a.btn.btn-primary — no availability, skipping")
            continue

        # Scroll into view and JS-click
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
        time.sleep(0.3)
        try:
            js_click(driver, btn)
        except Exception as e:
            dbg(wid, f"  [M8]   click failed: {e}")
            continue

        # Wait for modal to appear — #rrac_apartment_details shows/hides via AJAX
        try:
            WebDriverWait(driver, 15).until(
                EC.visibility_of_element_located(
                    (By.CSS_SELECTOR, "#rrac_apartment_details")
                )
            )
        except Exception:
            dbg(wid, f"  [M8]   modal never appeared for {fpname} — skipping")
            try:
                driver.find_element(By.CSS_SELECTOR, "a.rrac_galleryClose").click()
            except Exception:
                pass
            time.sleep(0.5)
            continue

        time.sleep(0.8)

        # ── Scrape unit rows from modal table ──────────────────────────────────
        try:
            rows = driver.find_elements(By.CSS_SELECTOR, ".appUnitListScreen tbody tr")
            for row in rows:
                # Skip header rows (contain <th> elements, not <td>)
                if row.find_elements(By.TAG_NAME, "th"):
                    continue
                try:
                    tds = row.find_elements(By.TAG_NAME, "td")
                    if len(tds) < 5:
                        continue

                    # Unit number
                    try:
                        apt_num = row.find_element(By.CSS_SELECTOR, "b.unitNumber").text.strip()
                    except Exception:
                        apt_num = tds[0].text.strip()

                    # Rent — use span.unit_price_value inside td.rrac_unit_price
                    try:
                        rent_txt = row.find_element(
                            By.CSS_SELECTOR, "td.rrac_unit_price span.unit_price_value"
                        ).text.strip()
                    except Exception:
                        rent_txt = tds[1].text.strip()
                    rent = get_rent(rent_txt)

                    # Available date — use .text (NOT safe_text) to avoid hidden-span concat bug
                    # tds[4] is standard column; some sites (7-col layout) have date at tds[5]
                    avail_txt = tds[4].text.strip()
                    avail = get_date(avail_txt)
                    if not avail:
                        for td in tds[5:]:
                            avail = get_date(td.text.strip())
                            if avail:
                                break

                    # Sqft / beds / baths — from plan-level card_text extraction
                    sqft   = int(plan_sqft) if plan_sqft else None
                    beds_i = int(plan_beds) if plan_beds else None
                    baths_f = float(plan_baths) if plan_baths else None

                    raw = row.text.strip()
                    if apt_num.lower() in seen_apts:
                        continue
                    seen_apts.add(apt_num.lower())
                    unit = make_row(
                        {
                            'apt_number': apt_num,
                            'model_number': fpname,
                            'beds': beds_i,
                            'baths': baths_f,
                            'sqft': sqft,
                            'available_date': avail,
                            'rent': rent,
                            'raw_text': raw,
                            'raw_amenities': '',
                        },
                        prop, '', url
                    )
                    units.append(unit)

                except Exception as row_e:
                    dbg(wid, f"  [M8]   row parse error: {row_e}")
                    continue

        except Exception as e:
            dbg(wid, f"  [M8]   table scrape error: {e}")

        dbg(wid, f"  [M8]   plan {fpname}: scraped, closing modal")

        # ── Close modal ────────────────────────────────────────────────────────
        try:
            close_btn = driver.find_element(By.CSS_SELECTOR, "a.rrac_galleryClose")
            js_click(driver, close_btn)
        except Exception:
            try:
                driver.execute_script("close_rrac_Floorplan_Details();")
            except Exception:
                pass

        # Wait for modal to disappear
        try:
            WebDriverWait(driver, 8).until(
                EC.invisibility_of_element_located(
                    (By.CSS_SELECTOR, "#rrac_apartment_details")
                )
            )
        except Exception:
            pass
        time.sleep(0.5)

    dbg(wid, f"  [M8] done — {len(units)} units total")
    return units


def _scrape_model9(driver, url, prop, wid):
    """
    Model 9: MAA platform (maac.com).

    Horizontal carousel — cards lazy-render as user clicks Next.
    Selectors (2025 redesign):
      card:      .property-available-apartments__card
      unit#:     .property-available-apartments__unit-number
      price:     .property-available-apartments__price   (use textContent via safe_text)
      details:   .property-available-apartments__details-list li
                   li[0] = beds/baths  li[1] = sqft  li[2] = avail date
      amenities: .property-available-apartments__card-amenities
      nav:       .property-available-apartments__nav-button  [0]=prev [1]=next
    """
    units = []
    seen_apts = set()
    dbg(wid, "  [M9] Model 9 strategy — MAA carousel click-through")

    # Scroll to #available-units section
    driver.execute_script("window.location.hash = '#available-units';")
    time.sleep(1.0)

    try:
        WebDriverWait(driver, 25).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, ".property-available-apartments__card")
            )
        )
    except Exception:
        dbg(wid, "  [M9] Timeout — .property-available-apartments__card never appeared")
        return units

    time.sleep(1.0)
    dismiss(driver)

    def _parse_cards():
        new_count = 0
        for card in driver.find_elements(
                By.CSS_SELECTOR, ".property-available-apartments__card"):
            try:
                unit_els = card.find_elements(
                    By.CSS_SELECTOR,
                    ".property-available-apartments__unit-number")
                if not unit_els:
                    continue
                unit_txt = safe_text(unit_els[0]).strip()
                apt_num = re.sub(r'(?i)^unit\s*#?\s*', '', unit_txt).strip()
                if not apt_num or apt_num in seen_apts:
                    continue
                seen_apts.add(apt_num)
                new_count += 1

                raw_text = safe_text(card)
                try:
                    price_el = card.find_element(
                        By.CSS_SELECTOR,
                        ".property-available-apartments__price")
                    rent = get_rent(safe_text(price_el))
                except Exception:
                    rent = ''

                lis = card.find_elements(
                    By.CSS_SELECTOR,
                    ".property-available-apartments__details-list li")
                beds_i = baths_f = sqft = None
                avail = ''
                if len(lis) >= 1:
                    t0 = safe_text(lis[0])
                    bm = RE_BEDS.search(t0); bam = RE_BATH.search(t0)
                    beds_i  = int(bm.group(1))   if bm  else None
                    baths_f = float(bam.group(1)) if bam else None
                if len(lis) >= 2:
                    sm = RE_SQFT.search(safe_text(lis[1]))
                    sqft = int(sm.group(1).replace(',', '')) if sm else None
                if len(lis) >= 3:
                    avail = get_date(safe_text(lis[2]).strip())

                try:
                    raw_amenities = safe_text(card.find_element(
                        By.CSS_SELECTOR,
                        ".property-available-apartments__card-amenities"))
                except Exception:
                    raw_amenities = ''

                # Model name: look for plan-name element, fall back to empty
                model_number = ''
                try:
                    mn_els = card.find_elements(
                        By.CSS_SELECTOR,
                        ".property-available-apartments__plan-name,"
                        ".property-available-apartments__model-name")
                    if mn_els:
                        model_number = safe_text(mn_els[0]).strip()
                except Exception:
                    pass

                # Per-unit promotion (e.g. "Unit Special" chips on MAA cards)
                unit_special = ''
                try:
                    for spec_sel in [
                        '[class*="unit-special"]', '[class*="unit-specials"]',
                        '[class*="apartment-special"]', '[class*="concession"]',
                        '[class*="promotion"]', '[class*="special-offer"]',
                    ]:
                        spec_els = card.find_elements(By.CSS_SELECTOR, spec_sel)
                        for sel_el in spec_els:
                            txt = safe_text(sel_el).strip()
                            # Guard: skip empty, pure-label, and runaway blobs
                            if txt and 5 < len(txt) < 200:
                                # Strip "Unit Special" / "Special Offer" label prefix
                                txt = re.sub(
                                    r'^(?:Unit\s+Special|Special\s+Offer)\s*',
                                    '', txt, flags=re.I).strip()
                                if txt:
                                    unit_special = txt
                                    break
                        if unit_special:
                            break
                except Exception:
                    pass

                units.append(make_row({
                    'apt_number':      apt_num,
                    'model_number':    model_number,
                    'beds':            beds_i,
                    'baths':           baths_f,
                    'sqft':            sqft,
                    'available_date':  avail,
                    'rent':            rent,
                    'raw_text':        raw_text[:300],
                    'raw_amenities':   raw_amenities,
                    'special_promotion': unit_special,
                }, prop, '', url))
            except Exception as e:
                dbg(wid, f"  [M9] card parse error: {e}")
        return new_count

    _parse_cards()
    dbg(wid, f"  [M9] initial parse: {len(units)} units")

    # Click Next button to cycle through carousel slides
    nav_btns = driver.find_elements(
        By.CSS_SELECTOR, ".property-available-apartments__nav-button")
    next_btn = nav_btns[1] if len(nav_btns) >= 2 else (nav_btns[0] if nav_btns else None)
    if next_btn:
        stale = 0
        for _ in range(80):
            try:
                driver.execute_script("arguments[0].click()", next_btn)
                time.sleep(0.45)
                new = _parse_cards()
                if new == 0:
                    stale += 1
                    if stale >= 3:
                        break
                else:
                    stale = 0
            except Exception:
                break

    dbg(wid, f"  [M9] done — {len(units)} units total")
    return units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 10 — apts247.info DOM template (no API)
# ══════════════════════════════════════════════════════════════════════════════

def _scrape_model10(driver, url, prop, wid):
    """
    Model 10: apts247.info DOM template (DOM scrape).
    Floor plan cards:  div.fp-card[data-floorplan]  (plan metadata)
    Unit cards:        div.fp-card[data-apartment]   (one row per available unit)
    Click each fp-select-floorplan button so all unit cards render, then collect.
    """
    dbg(wid, "  [M10] Model 10 strategy — apts247 DOM template")

    # Click every plan button so units expand into the DOM
    for btn in driver.find_elements(By.CSS_SELECTOR, "button.fp-select-floorplan"):
        try:
            driver.execute_script("arguments[0].click()", btn)
            time.sleep(0.6)
        except Exception:
            pass
    # Wait for at least one unit card to appear after all clicks
    try:
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "div.fp-card[data-apartment]"))
        )
        time.sleep(0.5)
    except Exception:
        pass

    # Build plan metadata keyed by data-floorplan ID
    plan_meta = {}
    for card in driver.find_elements(By.CSS_SELECTOR, "div.fp-card[data-floorplan]:not([data-apartment])"):
        fp_id = card.get_attribute("data-floorplan") or ""
        if not fp_id:
            continue
        try:
            name = card.find_element(By.CSS_SELECTOR, ".fp-name").text.strip()
        except Exception:
            name = ""
        card_text = safe_text(card)
        bm = RE_BEDS.search(card_text)
        bam = RE_BATH.search(card_text)
        sqm = RE_SQFT.search(card_text)
        plan_meta[fp_id] = {
            'name': name,
            'beds': bm.group(1) if bm else '',
            'baths': bam.group(1) if bam else '',
            'sqft': sqm.group(1).replace(',', '') if sqm else '',
        }

    units = []
    seen = set()
    for card in driver.find_elements(By.CSS_SELECTOR, "div.fp-card[data-apartment]"):
        # Try to get real unit number from inner elements; data-apartment is an internal DB ID
        apt_num = ''
        for apt_sel in ['.fp-apt-number', '.fp-unit-number',
                        '[class*="apt-number"]', '[class*="unit-number"]',
                        '.fp-name.fp-number', '.fp-name']:
            try:
                el = card.find_element(By.CSS_SELECTOR, apt_sel)
                raw = el.text.strip().lstrip('#').strip()
                if raw:
                    apt_num = raw
                    break
            except Exception:
                pass
        if not apt_num:
            card_text_pre = safe_text(card)
            # Handle floor-unit format like "#9-9207" or "#201"
            m = re.search(r'#(\d+(?:-\d{2,5})?[A-Za-z]?)\b', card_text_pre)
            if not m:
                m = re.search(r'(?:Apt\.?|Unit)\s*#?\s*([A-Z]?\d{3,5}[A-Za-z]?)\b', card_text_pre, re.I)
            apt_num = m.group(1) if m else (card.get_attribute("data-apartment") or "")
        if not apt_num or apt_num in seen:
            continue
        seen.add(apt_num)
        fp_id = card.get_attribute("data-floorplan") or ""
        plan = plan_meta.get(fp_id, {})

        # Use safe_text (textContent) — works even when unit card is CSS-hidden
        card_text = safe_text(card)

        # Target the rent span directly — avoids reading deposit/fee amounts as rent
        try:
            rent_el = card.find_element(By.CSS_SELECTOR, '.fp-price-rent')
            rent = get_rent(safe_text(rent_el)) or get_rent(card_text)
        except Exception:
            rent = get_rent(card_text)

        avail_m = re.search(r'Available[:\s]+(\d{1,2}/\d{1,2}/\d{2,4})', card_text, re.I)
        avail_txt = avail_m.group(1) if avail_m else ''

        floor_m = re.search(r'\bFloor:\s*(\d+)', card_text, re.I)
        floor_txt = floor_m.group(1) if floor_m else ''

        plan_m = re.search(r'Floor\s+Plan:\s*(\S+)', card_text, re.I)
        plan_name = (plan_m.group(1) if plan_m else '') or plan.get('name', '')

        sqft_m = RE_SQFT.search(card_text)
        sqft_txt = sqft_m.group(1).replace(',', '') if sqft_m else plan.get('sqft', '')

        bm = RE_BEDS.search(card_text)
        bam = RE_BATH.search(card_text)
        # Studios are sometimes labelled "Studio" rather than "0 Bedroom"
        beds_val = bm.group(1) if bm else plan.get('beds', '')
        if not beds_val and re.search(r'\bstudio\b', card_text, re.I):
            beds_val = '0'

        row = make_row({
            'apt_number':        apt_num,
            'model_number':      plan_name,
            'beds':              beds_val,
            'baths':             bam.group(1) if bam else plan.get('baths', ''),
            'sqft':              sqft_txt,
            'available_date':    avail_txt,
            'rent':              rent,
            'raw_text':          card_text[:400],
            'raw_amenities':     '',
            'special_promotion': '',
        }, prop, floor_txt, url)
        units.append(row)

    dbg(wid, f"  [M10] done — {len(units)} units")
    return units


def _scrape_model11(driver, url, prop, wid):
    """
    Model 11: Venterra Living — single-page unit listing with inline expand.

    Primary: parse the `vt_units` JS array embedded in the page source.
    All units are present at load time; the "View X more" buttons only
    toggle CSS visibility — no XHR needed.

    Fallback: click every a.view-more-units button, then walk .is-bed-section
    > .clearfix.is-fp DOM cards.
    """
    dbg(wid, "  [M11] Model 11 strategy — Venterra Living (vt_units JSON)")

    src = driver.page_source

    # ── Primary: vt_units JSON array ─────────────────────────────────────────
    vt_match = re.search(r'var\s+vt_units\s*=\s*(\[.*?\]);\s*(?:\n|var\s)', src, re.DOTALL)
    if vt_match:
        try:
            vt_units = json.loads(vt_match.group(1))
            dbg(wid, f"  [M11] vt_units: {len(vt_units)} raw entries")

            units = []
            for u in vt_units:
                if str(u.get('unit_available', '1')) == '0':
                    continue

                apt_num   = str(u.get('unit_name', '') or '').strip()
                model_num = str(u.get('unit_parent_floorplan_code', '') or '').strip()
                beds_raw  = u.get('unit_bedrooms')
                baths_raw = u.get('unit_bathrooms')
                sqft_raw  = u.get('unit_sqft')
                avail     = str(u.get('unit_available_on', '') or '').strip()
                rent_raw  = str(u.get('unit_rent_best', '') or u.get('unit_rent_min', '') or '').strip()
                # vt_units gives bare numbers; prefix $ so get_rent() can parse
                if rent_raw and re.fullmatch(r'[\d,]+(?:\.\d{2})?', rent_raw):
                    rent_raw = f'${rent_raw}'
                floor_raw = str(u.get('unit_floor_level', '') or '').strip()
                promo     = str(u.get('unit_specials_message', '') or '').strip()
                bldg      = str(u.get('unit_building_number', '') or '').strip()

                try:
                    sqft = int(str(sqft_raw).replace(',', '')) if sqft_raw else None
                except (ValueError, TypeError):
                    sqft = None

                raw_text = (f"Apt {apt_num} | {model_num} | "
                            f"{beds_raw}bed {baths_raw}bath {sqft_raw}sqft | "
                            f"{avail} | ${rent_raw} | {floor_raw} | Bldg {bldg}")

                row = make_row({
                    'apt_number':        apt_num,
                    'model_number':      model_num,
                    'beds':              int(beds_raw) if beds_raw is not None else None,
                    'baths':             float(baths_raw) if baths_raw is not None else None,
                    'sqft':              sqft,
                    'available_date':    avail,
                    'rent':              get_rent(rent_raw),
                    'raw_text':          raw_text,
                    'raw_amenities':     '',
                    'special_promotion': promo,
                }, prop, floor_raw, url)
                units.append(row)

            dbg(wid, f"  [M11] done — {len(units)} available units")
            return units

        except (json.JSONDecodeError, ValueError) as e:
            dbg(wid, f"  [M11] vt_units parse error: {e} — falling back to DOM")

    # ── Fallback: DOM scrape with click-to-expand ─────────────────────────────
    dbg(wid, "  [M11] vt_units not found — DOM fallback")
    try:
        for btn in driver.find_elements(By.CSS_SELECTOR, 'a.view-more-units'):
            try:
                if btn.is_displayed():
                    js_click(driver, btn)
                    time.sleep(0.8)
            except Exception:
                pass

        units = []
        for section in driver.find_elements(By.CSS_SELECTOR, '.is-bed-section'):
            for card in section.find_elements(By.CSS_SELECTOR, '.clearfix.is-fp'):
                try:
                    fp_unit   = card.find_element(By.CSS_SELECTOR, '.fp-unit')
                    apt_raw   = safe_text(fp_unit.find_element(By.CSS_SELECTOR, '.unit-name'))
                    sqft_txt  = safe_text(fp_unit.find_element(By.CSS_SELECTOR, '.unit-sq-ft'))
                    floor_txt = safe_text(fp_unit.find_element(By.CSS_SELECTOR, '.unit-floorlevel'))
                except Exception:
                    continue

                try:
                    rent_txt = safe_text(card.find_element(By.CSS_SELECTOR, '.fp-details-header p'))
                except Exception:
                    rent_txt = ''
                try:
                    model_raw = safe_text(card.find_element(By.CSS_SELECTOR, '.floorplan-name span em'))
                except Exception:
                    model_raw = ''
                try:
                    avail_txt = safe_text(card.find_element(By.CSS_SELECTOR, '.is-avail-now, .ac-available'))
                except Exception:
                    avail_txt = ''

                sqft_m    = re.search(r'(\d[\d,]*)', sqft_txt)
                sqft      = int(sqft_m.group(1).replace(',', '')) if sqft_m else None
                apt_clean = re.sub(r'^(?:Apartment\s*:?\s*|Apt\s*)', '', apt_raw, flags=re.I).strip()
                mdl_clean = re.sub(r'^Floorplan\s*:?\s*', '', model_raw, flags=re.I).strip()
                flr_clean = re.sub(r'^/\s*', '', floor_txt).strip()

                row = make_row({
                    'apt_number':        apt_clean,
                    'model_number':      mdl_clean,
                    'beds':              None,
                    'baths':             None,
                    'sqft':              sqft,
                    'available_date':    avail_txt,
                    'rent':              get_rent(rent_txt),
                    'raw_text':          f"{apt_clean} {mdl_clean} {sqft_txt} {flr_clean} {rent_txt} {avail_txt}",
                    'raw_amenities':     '',
                    'special_promotion': '',
                }, prop, flr_clean, url)
                units.append(row)

        dbg(wid, f"  [M11] DOM fallback — {len(units)} units")
        return units

    except Exception as e:
        dbg(wid, f"  [M11] DOM fallback error: {e}")
        return []


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 13 — Catalina/RentVision sites (floorplanDetailsBtn → unit table)
# Also handles LiveBH sub-variant (livebh.com): card links → .unit-slide carousel
# ══════════════════════════════════════════════════════════════════════════════


def _scrape_livebh(driver, url, prop, wid):
    """
    LiveBH sub-variant of Model 13 (livebh.com).
    Listing: a.d-flex.flex-column plan cards (may have SHOW MORE button).
    Detail:  .unit-slide elements — all pre-loaded in DOM, no carousel interaction.
    Back:    .breadcrumb a[href*='floor-plans'] click.
    """
    dbg(wid, "  [M13/LiveBH] LiveBH strategy")

    time.sleep(3)
    wait_for_page_load(driver)
    dismiss(driver)
    scroll_to_bottom(driver, pause=0.5)
    time.sleep(1.5)

    list_url = driver.current_url

    # Click SHOW MORE if present to reveal all plan cards
    try:
        for btn in driver.find_elements(By.CSS_SELECTOR, 'button.v-btn'):
            if 'show more' in safe_text(btn).lower() and btn.is_displayed():
                js_click(driver, btn)
                time.sleep(2)
                scroll_to_bottom(driver, pause=0.4)
                time.sleep(1)
                break
    except Exception:
        pass

    # Collect plan hrefs + metadata from listing cards
    plans = []
    try:
        cards = driver.find_elements(By.CSS_SELECTOR, 'a.d-flex.flex-column')
        for card in cards:
            href = card.get_attribute('href') or ''
            if not href or 'floor-plans' not in href.lower():
                continue
            card_text = safe_text(card)
            b  = RE_BEDS.search(card_text)
            ba = RE_BATH.search(card_text)
            sq = RE_SQFT.search(card_text)
            # Plan name: first short non-numeric line
            plan_name = ''
            for line in card_text.split('\n'):
                line = line.strip()
                if line and len(line) <= 50 and '$' not in line \
                        and not re.search(r'\d\s*(Bed|Bath|Sq)', line, re.I) \
                        and 'available' not in line.lower():
                    plan_name = line
                    break
            # Only include plans with available units
            if re.search(r'available\s+units\s*:\s*0\b', card_text, re.I):
                continue
            plans.append({
                'href':  href,
                'model': plan_name,
                'beds':  b.group(1)  if b  else '',
                'baths': ba.group(1) if ba else '',
                'sqft':  sq.group(1).replace(',', '') if sq else '',
            })
    except Exception as e:
        dbg(wid, f"    Card collection error: {e}")

    dbg(wid, f"    Found {len(plans)} available plans")

    # ── Fallback (LiveBH frontend redeploy, ~Jul 2026) ────────────────────────
    # The class-based selector above (Vuetify utility classes) matched nothing
    # on riverhaus-creekside across 5 straight attempts while a manual browser
    # check showed plan cards present ("available units: 5+"), i.e. the site
    # shipped a UI update that reshuffled classes. Plan-detail links are the
    # stable structure: every card links to a sub-path of the listing URL
    # (<listing>/<plan-slug>). Collect by href pattern instead — immune to
    # class churn. Names/specs get refined from each detail page's h1 anyway.
    if not plans:
        try:
            base = list_url.split('#')[0].split('?')[0].rstrip('/')
            seen_hrefs = set()
            for a in driver.find_elements(By.CSS_SELECTOR, "a[href*='floor-plans']"):
                href = (a.get_attribute('href') or '').split('#')[0].split('?')[0].rstrip('/')
                # Must be a strict sub-path of the listing page (a plan detail),
                # not the listing itself, a breadcrumb, or another property.
                if not href or not href.startswith(base + '/') or href in seen_hrefs:
                    continue
                seen_hrefs.add(href)
                card_text = safe_text(a)
                if re.search(r'available\s+units\s*:\s*0\b', card_text, re.I):
                    continue
                b  = RE_BEDS.search(card_text)
                ba = RE_BATH.search(card_text)
                sq = RE_SQFT.search(card_text)
                plan_name = ''
                for line in card_text.split('\n'):
                    line = line.strip()
                    if line and len(line) <= 50 and '$' not in line \
                            and not re.search(r'\d\s*(Bed|Bath|Sq)', line, re.I) \
                            and 'available' not in line.lower():
                        plan_name = line
                        break
                plans.append({
                    'href':  href,
                    'model': plan_name,
                    'beds':  b.group(1)  if b  else '',
                    'baths': ba.group(1) if ba else '',
                    'sqft':  sq.group(1).replace(',', '') if sq else '',
                })
            if plans:
                dbg(wid, f"    Found {len(plans)} plans via href-pattern fallback")
        except Exception as e:
            dbg(wid, f"    Href-fallback collection error: {e}")

    if not plans:
        return []

    all_units = []
    seen_apts = set()

    for idx, plan in enumerate(plans):
        dbg(wid, f"    ── Plan {idx+1}/{len(plans)}: {plan['model'] or '?'} ──")

        driver.get(plan['href'])
        time.sleep(random.uniform(2.5, 3.5))
        wait_for_page_load(driver)
        dismiss(driver)
        scroll_to_bottom(driver, pause=0.4)
        time.sleep(1)

        # Refine plan name from h1 if blank
        if not plan['model']:
            try:
                h1 = driver.find_element(By.CSS_SELECTOR, 'h1')
                t = safe_text(h1).strip()
                if t and len(t) <= 60 and '$' not in t:
                    plan['model'] = t
            except Exception:
                pass

        # Scrape all .unit-slide elements (all in DOM, carousel position irrelevant)
        slides = driver.find_elements(By.CSS_SELECTOR, '.unit-slide')
        dbg(wid, f"      → {len(slides)} unit slides")

        for slide in slides:
            try:
                slide_text = safe_text(slide)

                apt = ''
                try:
                    apt = safe_text(slide.find_element(By.CSS_SELECTOR, 'h3')).strip()
                except Exception:
                    pass
                if not apt or not re.search(r'\d', apt):
                    continue
                if apt.lower() in seen_apts:
                    continue
                seen_apts.add(apt.lower())

                rent  = get_rent(slide_text)
                sq_m  = RE_SQFT.search(slide_text)
                sqft  = sq_m.group(1).replace(',', '') if sq_m else plan['sqft']

                avail = ''
                try:
                    avail_el = slide.find_element(By.CSS_SELECTOR, 'p.available-on')
                    avail = get_date(safe_text(avail_el))
                except Exception:
                    avail = get_date(slide_text)

                all_units.append(make_row({
                    'apt_number':     apt,
                    'model_number':   plan['model'],
                    'beds':           plan['beds'],
                    'baths':          plan['baths'],
                    'sqft':           sqft,
                    'available_date': avail,
                    'rent':           rent,
                    'raw_text':       slide_text,
                }, prop, '', plan['href']))
            except Exception as e:
                dbg(wid, f"      Slide error: {e}")

        dbg(wid, f"      {len(all_units)} units so far")

        # Back to listing via breadcrumb click
        back_ok = False
        try:
            for link in driver.find_elements(By.CSS_SELECTOR, '.breadcrumb a, nav a'):
                href = link.get_attribute('href') or ''
                txt = safe_text(link).strip().lower()
                if 'floor-plan' in href.lower() and 'floor-plan' in txt \
                        and href.rstrip('/') != driver.current_url.rstrip('/'):
                    js_click(driver, link)
                    time.sleep(random.uniform(1.5, 2.0))
                    wait_for_page_load(driver)
                    back_ok = True
                    dbg(wid, f"    ← Back via breadcrumb")
                    break
        except Exception:
            pass

        if not back_ok:
            driver.get(list_url)
            wait_for_page_load(driver)
            dbg(wid, f"    ← Back via list_url")
        scroll_to_bottom(driver, pause=0.4)
        time.sleep(1)

    dbg(wid, f"  [M13/LiveBH] done -- {len(all_units)} units")
    return all_units


def _scrape_model13(driver, url, prop, wid):
    """
    Model 13: Catalina/RentVision-style sites.

    Detection: a.floorplanDetailsBtn + div.floorplanAvailability on /floorplans page.

    Flow:
      1. /floorplans listing -> snapshot plan count + card metadata
         (walk up DOM from button until element contains BED+BATH text)
      2. Per plan (index loop):
         a. Verify on listing, re-find a.floorplanDetailsBtn buttons
         b. js_click buttons[idx] -- never driver.get(href) for forward nav
         c. Detail page: h1 = model name, .floorplan-stats = beds/baths/sqft
         d. Table rows: cells[0]=apt (3-5 digits), cells[1]=rent,
            cells[-2]=date (unit rows contain embedded lease-term sub-rows,
            so each unit row has many cells; identified by apt# pattern)
         e. driver.get(list_url) back -- reliable, no driver.back() risk
    """
    # LiveBH sub-variant: different platform, different selectors
    if 'livebh.com' in url.lower():
        return _scrape_livebh(driver, url, prop, wid)

    dbg(wid, "  [M13] Model 13 -- Catalina/RentVision (See Details -> unit table)")
    all_units = []
    seen_apts = set()

    time.sleep(2)
    scroll_to_bottom(driver, pause=0.5)
    time.sleep(1)

    list_url = driver.current_url

    # Snapshot plan count + listing card metadata
    plan_metas = driver.execute_script("""
        var results = [];
        var btns = document.querySelectorAll('a.floorplanDetailsBtn');
        btns.forEach(function(btn) {
            var card = btn;
            for (var i = 0; i < 15 && card && card !== document.body; i++) {
                card = card.parentElement;
                var t = (card ? card.innerText || '' : '');
                if (/\\d\\s*BED/i.test(t) && /\\d\\s*BATH/i.test(t)) break;
            }
            results.push({
                href: btn.getAttribute('href') || '',
                card_text: card ? card.innerText.trim() : ''
            });
        });
        return results;
    """) or []

    plan_count = len(plan_metas)
    dbg(wid, f"    Found {plan_count} plan buttons")
    if not plan_count:
        return []

    for idx in range(plan_count):
        meta      = plan_metas[idx] if idx < len(plan_metas) else {}
        card_text = str(meta.get('card_text', '') or '')
        fallback_href = str(meta.get('href', '') or '').strip()
        if fallback_href:
            fallback_href = urljoin(list_url, fallback_href)

        # Listing card fallback: beds/baths/sqft + model name
        b = RE_BEDS.search(card_text); ba = RE_BATH.search(card_text); sq = RE_SQFT.search(card_text)
        beds_val  = b.group(1)  if b  else ''
        baths_val = ba.group(1) if ba else ''
        sqft_val  = sq.group(1).replace(',', '') if sq else ''
        model_fallback = ''
        for line in card_text.split('\n'):
            line = line.strip()
            if (line and len(line) <= 60 and '$' not in line
                    and not re.search(r'\d\s*(BED|BATH|SQ)', line, re.I)
                    and 'AVAILABLE' not in line.upper()
                    and 'PRICES' not in line.upper()):
                model_fallback = line; break

        dbg(wid, f"    -- Plan {idx+1}/{plan_count}: {model_fallback or '?'} --")

        # Ensure on listing page
        current_path = urlparse(driver.current_url).path.rstrip('/')
        base_path    = urlparse(list_url).path.rstrip('/')
        if current_path != base_path:
            driver.get(list_url)
            wait_for_page_load(driver); dismiss(driver)
            scroll_to_bottom(driver, pause=0.4); time.sleep(1)

        # Re-find buttons + js_click
        buttons = driver.find_elements(By.CSS_SELECTOR, 'a.floorplanDetailsBtn')
        if idx >= len(buttons):
            dbg(wid, f"      Only {len(buttons)} buttons, need idx={idx} -- skipping")
            continue

        btn_label = safe_text(buttons[idx]).strip().lower()
        if 'waitlist' in btn_label or 'notify me' in btn_label:
            dbg(wid, f"      Skipping waitlist button: {btn_label!r}")
            continue

        try:
            js_click(driver, buttons[idx])
            try:
                WebDriverWait(driver, 10).until(EC.url_changes(driver.current_url))
            except Exception:
                pass
            time.sleep(random.uniform(2.0, 3.0))
            wait_for_page_load(driver); dismiss(driver)
        except Exception as e:
            dbg(wid, f"      js_click failed ({e}), falling back to driver.get")
            if fallback_href:
                driver.get(fallback_href)
                time.sleep(random.uniform(2.5, 3.5))
                wait_for_page_load(driver); dismiss(driver)
            else:
                continue

        # Extract model name from h1
        model_num = ''
        try:
            h1_text = driver.find_element(By.CSS_SELECTOR, 'h1').text.strip()
            if h1_text and len(h1_text) <= 60 and '$' not in h1_text:
                model_num = h1_text
        except Exception:
            pass
        if not model_num:
            model_num = model_fallback

        # Extract beds/baths/sqft from detail page
        try:
            stats_text = driver.find_element(By.CSS_SELECTOR, '.floorplan-stats').text.strip()
            b2 = RE_BEDS.search(stats_text); ba2 = RE_BATH.search(stats_text); sq2 = RE_SQFT.search(stats_text)
            if b2:  beds_val  = b2.group(1)
            if ba2: baths_val = ba2.group(1)
            if sq2: sqft_val  = sq2.group(1).replace(',', '')
        except Exception:
            pass  # listing card fallback values remain
        # Some sites (e.g. Lenox/RentVision) put correct sqft in a dedicated
        # div.floorplanSquareFootage element — override .floorplan-stats which
        # may show a stale plan's value. Structure: div.floorplanSquareFootage >
        # span.detailStat contains just the number (e.g. "1000").
        try:
            sq_el = driver.find_element(By.CSS_SELECTOR,
                'div.floorplanSquareFootage .detailStat, '
                '[class*="SquareFoot"] .detailStat')
            sq_raw = re.sub(r'[^\d]', '', sq_el.text.strip())
            if sq_raw and int(sq_raw) > 100:
                sqft_val = sq_raw
        except Exception:
            pass

        dbg(wid, f"      {model_num!r} | {beds_val}bd {baths_val}ba {sqft_val}sqft")

        # Extract units from Available Apartments table
        # Unit rows: cells[0]=apt# (3-5 digits), cells[1]=rent,
        # cells[-2]=available date, cells[-1]=Apply Now
        units_before = len(all_units)
        scroll_to_bottom(driver, pause=0.4)
        try:
            for row in driver.find_elements(By.CSS_SELECTOR, 'tr'):
                cells = row.find_elements(By.CSS_SELECTOR, 'td, th')
                # Skip calendar date-picker rows (7-col Sun–Sat table) and header/empty rows
                if len(cells) < 4 or len(cells) == 7:
                    continue
                apt_num = safe_text(cells[0]).strip().split('\n')[0].strip()
                if not re.match(
                    r'^[A-Za-z]{0,2}\d{3,}[A-Za-z]?$'   # 3+ digit apt (e.g. 0209, E208)
                    r'|^[A-Za-z]{1,2}-\d{2,}$'            # letter-dash-digit (e.g. A-12)
                    r'|^[A-Za-z]{1,2}\d{1,3}-\d{2,}$',    # letter+digit-digit (e.g. A1-123)
                    apt_num
                ):
                    continue
                rent_text = safe_text(cells[1]).strip()
                date_text = safe_text(cells[-2]).strip()
                row_text  = safe_text(row).strip()
                rent  = get_rent(rent_text) or get_rent(row_text)
                avail = get_date(date_text)  or get_date(row_text)
                floor_val = apt_num[0] if apt_num[0].isdigit() else ''
                uid = apt_num.lower()
                if uid not in seen_apts:
                    seen_apts.add(uid)
                    all_units.append(make_row({
                        'apt_number':     apt_num,
                        'model_number':   model_num,
                        'beds':           beds_val,
                        'baths':          baths_val,
                        'sqft':           sqft_val,
                        'available_date': avail,
                        'rent':           rent,
                        'raw_text':       row_text[:200],
                        'raw_amenities':  '',
                    }, prop, floor_val, url))
        except Exception as e:
            dbg(wid, f"      Table error: {e}")

        dbg(wid, f"      -> {len(all_units) - units_before} units")

        # Back to listing -- click nav/footer Floorplans link (pure click, no HTTP GET)
        try:
            list_path = urlparse(list_url).path
            back_link = driver.find_element(By.CSS_SELECTOR, f'a[href="{list_path}"]')
            js_click(driver, back_link)
            time.sleep(random.uniform(1.5, 2.5))
            wait_for_page_load(driver); dismiss(driver)
        except Exception as e:
            dbg(wid, f"      Nav link click failed ({e}), reloading listing")
            driver.get(list_url)
            wait_for_page_load(driver); dismiss(driver)
        scroll_to_bottom(driver, pause=0.4); time.sleep(1)

    dbg(wid, f"  [M13] done -- {len(all_units)} units")
    return all_units

def _scrape_model12(driver, url, prop, wid):
    """
    Model 12: MyResman portal — myresman.com/Portal/Applicants/Availability

    All unit cards are pre-loaded in the DOM with style="display:none".
    No XHR fires on button click — JS only toggles CSS visibility.
    Strategy: single execute_script pass reads all .unit.available-unit cards
    regardless of display state, bypassing Selenium visibility restrictions.
    """
    dbg(wid, "  [M12] Model 12 strategy — MyResman portal (DOM pre-loaded units)")

    driver.get(url)
    time.sleep(random.uniform(3.5, 5.5))
    wait_for_page_load(driver)
    dismiss(driver)

    # ── Single JS extraction pass ─────────────────────────────────────────────
    raw_units = driver.execute_script("""
        var results = [];
        var cards = document.querySelectorAll('div.unit.available-unit');
        for (var i = 0; i < cards.length; i++) {
            var card = cards[i];
            var u = {};

            u.plan = card.getAttribute('data-unit-type') || '';

            var h4 = card.querySelector('.panel-heading h4');
            u.apt_number = h4 ? (h4.textContent || '').trim() : '';

            u.sqft = ''; u.beds = ''; u.baths = '';
            u.building = ''; u.floor = ''; u.deposit = '';
            var rows = card.querySelectorAll('.fw');
            for (var j = 0; j < rows.length; j++) {
                var lbl = rows[j].querySelector('.fl label');
                var val = rows[j].querySelector('.fv');
                if (!lbl || !val) continue;
                var key = (lbl.textContent || '').trim().toLowerCase().replace(/:$/, '');
                var v   = (val.textContent || '').trim();
                if (/sq.?ft|square/.test(key))       u.sqft     = v;
                else if (/^bed/.test(key))            u.beds     = v;
                else if (/^bath/.test(key))           u.baths    = v;
                else if (key === 'building')          u.building = v;
                else if (key === 'floor')             u.floor    = v;
                else if (key === 'deposit')           u.deposit  = v;
            }

            // Rent from .unit-rent-table — td.unit-rent-value or 2nd td per row
            // Values may appear as "1,020.00" (no $ sign)
            var rent = '';
            var tbl = card.querySelector('.unit-rent-table');
            if (tbl) {
                // Prefer explicit .unit-rent-value cell
                var rentCell = tbl.querySelector('td.unit-rent-value');
                if (rentCell) {
                    rent = (rentCell.textContent || '').trim();
                }
                if (!rent) {
                    var trs = tbl.querySelectorAll('tr');
                    for (var k = 1; k < trs.length; k++) {
                        var cells = trs[k].querySelectorAll('td');
                        if (cells.length >= 2) {
                            var p = (cells[1].textContent || '').trim();
                            if (/[\\d,]+\\.\\d{2}/.test(p) || /\\$[\\d,]/.test(p)) {
                                rent = p; break;
                            }
                        }
                    }
                }
            }
            u.rent_raw = rent;

            var avail = card.querySelector('.available-on');
            u.available_on = avail ? (avail.textContent || '').trim() : '';

            u.raw_text = (card.textContent || '').replace(/\\s+/g, ' ').trim();
            results.push(u);
        }
        return results;
    """) or []

    # ── Fallback: click all Show Units buttons then re-extract ────────────────
    if not raw_units:
        dbg(wid, "  [M12] no units in DOM — trying click-expand fallback")
        try:
            for btn in driver.find_elements(By.CSS_SELECTOR, 'button.show-units.pull-right'):
                try:
                    if '0 Unit' not in safe_text(btn):
                        js_click(driver, btn)
                        time.sleep(0.6)
                except Exception:
                    pass
            time.sleep(1.0)
            raw_units = driver.execute_script("""
                return Array.from(document.querySelectorAll('div.unit.available-unit')).map(function(c){
                    return {
                        plan: c.getAttribute('data-unit-type')||'',
                        apt_number: (function(){var h=c.querySelector('.panel-heading h4');return h?(h.textContent||'').trim():'';})(),
                        rent_raw: (function(){
                            var t=c.querySelector('.unit-rent-table');if(!t)return'';
                            var rv=t.querySelector('td.unit-rent-value');if(rv){return(rv.textContent||'').trim();}
                            var trs=t.querySelectorAll('tr');
                            for(var k=1;k<trs.length;k++){var cs=trs[k].querySelectorAll('td');if(cs.length>=2){var p=(cs[1].textContent||'').trim();if(/[\\d,]+\\.\\d{2}/.test(p)||/\\$[\\d,]/.test(p))return p;}}
                            return'';
                        })(),
                        available_on: (function(){var a=c.querySelector('.available-on');return a?(a.textContent||'').trim():'';})(),
                        raw_text: (c.textContent||'').replace(/\\s+/g,' ').trim(),
                        sqft:'', beds:'', baths:'', building:'', floor:'', deposit:''
                    };
                });
            """) or []
        except Exception as e:
            dbg(wid, f"  [M12] click fallback error: {e}")

    dbg(wid, f"  [M12] raw units from DOM: {len(raw_units)}")

    promo = scrape_promotions(driver)
    units = []

    for u in raw_units:
        apt_num   = str(u.get('apt_number') or '').strip()
        plan      = str(u.get('plan') or '').strip()
        raw_text  = str(u.get('raw_text') or '').strip()
        rent_raw  = str(u.get('rent_raw') or '').strip()
        avail_txt = str(u.get('available_on') or '').strip()
        floor_val = str(u.get('floor') or '').strip()
        building  = str(u.get('building') or '').strip()
        sqft_raw  = str(u.get('sqft') or '').strip()
        beds_raw  = str(u.get('beds') or '').strip()
        baths_raw = str(u.get('baths') or '').strip()

        if not apt_num and not plan:
            continue

        try:
            sqft = int(sqft_raw.replace(',', '')) if sqft_raw else None
        except (ValueError, TypeError):
            sqft = None

        try:
            beds = int(beds_raw) if beds_raw else None
        except (ValueError, TypeError):
            m_b = RE_BEDS.search(raw_text)
            beds = int(m_b.group(1)) if m_b else None

        try:
            baths = float(baths_raw) if baths_raw else None
        except (ValueError, TypeError):
            m_ba = RE_BATH.search(raw_text)
            baths = float(m_ba.group(1)) if m_ba else None

        # rent_raw may be "1,020.00" (no $) — prefix $ so get_rent() parses it
        if rent_raw and re.fullmatch(r'[\d,]+(?:\.\d{2})?', rent_raw):
            rent_raw = f'${rent_raw}'
        rent_str = get_rent(rent_raw) if rent_raw else get_rent(raw_text)

        row = make_row({
            'apt_number':        apt_num,
            'model_number':      plan,
            'beds':              beds,
            'baths':             baths,
            'sqft':              sqft,
            'available_date':    avail_txt,
            'rent':              rent_str,
            'raw_text':          raw_text,
            'raw_amenities':     f"Building {building}".strip() if building else '',
            'special_promotion': promo,
        }, prop, floor_val, url)
        units.append(row)

    dbg(wid, f"  [M12] done — {len(units)} available units")
    return units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 17 — Cortland platform (/available-apartments/ listing page)
# ══════════════════════════════════════════════════════════════════════════════
# Pattern: /floorplans/ → replace with /available-apartments/ → all units pre-loaded
#          in .apartments__card elements, no clicking or pagination needed.


def _scrape_model17(driver, url, prop, wid):
    """
    Cortland platform (cortland.com).
    All available units are pre-loaded on /available-apartments/ as .apartments__card elements.
    Strategy:
      1. Build available-apartments URL from the floorplans URL
      2. Load page, dismiss, scroll to load all cards
      3. Extract each .apartments__card
    """
    dbg(wid, "  🏗️ Model 17 strategy (Cortland)")

    # Build available-apartments URL
    avail_url = re.sub(r'/floorplans/?.*$', '/available-apartments/', url, flags=re.I)
    if avail_url == url:
        avail_url = url.rstrip('/') + '/../available-apartments/'

    dbg(wid, f"    Navigating → {avail_url}")
    driver.get(avail_url)
    time.sleep(random.uniform(4.0, 5.5))
    wait_for_page_load(driver)
    dismiss(driver)
    scroll_to_bottom(driver, pause=0.5)
    time.sleep(1.5)

    cards = driver.find_elements(By.CSS_SELECTOR, '.apartments__card')
    dbg(wid, f"    Found {len(cards)} unit cards")

    units = []
    seen = set()

    for card in cards:
        try:
            card_text = safe_text(card)

            # Apt number: "Apt #5104" → "5104"
            apt_raw = ''
            try:
                apt_raw = safe_text(
                    card.find_element(By.CSS_SELECTOR, '.apartments__card-number')).strip()
            except Exception:
                pass
            apt = re.sub(r'[^\w-]', '', apt_raw.replace('Apt', '').replace('#', '')).strip()
            if not apt or not re.search(r'\d', apt):
                continue
            if apt.lower() in seen:
                continue
            seen.add(apt.lower())

            # Model name
            model_name = ''
            try:
                model_name = safe_text(
                    card.find_element(By.CSS_SELECTOR, '.apartments__card-floorplan')).strip()
            except Exception:
                pass

            # Rent: "Starting at $1,701" → "$1,701"
            rent = ''
            try:
                rent = get_rent(safe_text(
                    card.find_element(By.CSS_SELECTOR, '.apartments__card-price')))
            except Exception:
                pass

            # Beds / Baths / Sqft: "1 Bed | 1 Bath | 666 sq. ft."
            beds = baths = sqft = ''
            try:
                main_info = safe_text(
                    card.find_element(By.CSS_SELECTOR, '.apartments__card-info--main'))
                b  = RE_BEDS.search(main_info)
                ba = RE_BATH.search(main_info)
                sq = RE_SQFT.search(main_info)
                if b:  beds  = b.group(1)
                if ba: baths = ba.group(1)
                if sq: sqft  = sq.group(1).replace(',', '')
            except Exception:
                pass

            # Floor: "Building 1 | Floor 1" → "1"
            floor_val = ''
            try:
                loc_text = safe_text(
                    card.find_element(By.CSS_SELECTOR, '.apartments__card-info--location'))
                fl_m = re.search(r'Floor\s+(\d+)', loc_text, re.I)
                if fl_m:
                    floor_val = fl_m.group(1)
            except Exception:
                pass

            # Available date
            avail = ''
            try:
                avail_text = safe_text(
                    card.find_element(By.CSS_SELECTOR, '.apartments__card-info--avail'))
                avail = get_date(avail_text)
            except Exception:
                pass

            units.append(make_row({
                'apt_number':     apt,
                'model_number':   model_name,
                'beds':           beds,
                'baths':          baths,
                'sqft':           sqft,
                'available_date': avail,
                'rent':           rent,
                'raw_text':       card_text,
            }, prop, floor_val, avail_url))

        except Exception as e:
            dbg(wid, f"    Card error: {e}")

    dbg(wid, f"    Model 17 total: {len(units)} units")
    return units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 15 — FloorPlansV3 CMS (div.floorplan-block → div.unit-show-hide expand)
# ══════════════════════════════════════════════════════════════════════════════

def _scrape_model15(driver, url, prop, wid):
    """
    Model 15: FloorPlansV3 CMS -- single-page expand pattern.
    Example: villasatwaterchase.com/Floor-plans.aspx

    All floor plan cards pre-loaded as div.floorplan-block with data attrs.
    Clicking div.unit-show-hide reveals div.par-units with div.unit-container entries.
    Plans showing "Contact Us" have no available units and are skipped.
    """
    dbg(wid, "  [M15] Model 15 -- FloorPlansV3 single-page expand")

    time.sleep(random.uniform(3.5, 5.5))
    wait_for_page_load(driver)
    scroll_to_bottom(driver)
    dismiss(driver)

    cards = driver.find_elements(By.CSS_SELECTOR, 'div.floorplan-block')
    dbg(wid, f"    Found {len(cards)} floorplan-block cards")

    all_units = []
    seen_apts = set()

    for card_idx, card in enumerate(cards):
        try:
            # Plan metadata from data attributes
            model_num = (card.get_attribute('data-floorplan-name') or '').strip()
            beds_raw  = (card.get_attribute('data-bed')  or '').strip()
            baths_raw = (card.get_attribute('data-bath') or '').strip()
            sqft_attr = (card.get_attribute('data-sqft') or '').strip()

            # Skip plans with no toggle button
            try:
                toggle = card.find_element(By.CSS_SELECTOR, 'div.unit-show-hide')
            except Exception:
                dbg(wid, f"    Card {card_idx}: no toggle button -- skipping")
                continue

            # Skip "Contact Us" plans (no available units)
            if 'contact' in safe_text(toggle).lower():
                dbg(wid, f"    Card {card_idx} ({model_num}): Contact Us -- skipping")
                continue

            # par-units panel ID = floorplan ID with 'floorplan_' -> 'par_'
            fp_id  = card.get_attribute('id') or ''
            par_id = fp_id.replace('floorplan_', 'par_') if fp_id else ''

            # Expand unit panel — units load via XHR, need ~3s
            js_click(driver, toggle)
            time.sleep(random.uniform(2.5, 3.5))

            # Find par-units panel by ID
            panel = None
            if par_id:
                try:
                    panel = driver.find_element(By.ID, par_id)
                except Exception:
                    pass
            if panel is None:
                dbg(wid, f"    Card {card_idx} ({model_num}): par-units #{par_id} not found -- skipping")
                try: js_click(driver, toggle)
                except Exception: pass
                continue

            unit_containers = panel.find_elements(By.CSS_SELECTOR, 'div.unit-container')
            dbg(wid, f"    Plan {card_idx+1}: {model_num!r} | {beds_raw}bd {baths_raw}ba {sqft_attr}sqft | {len(unit_containers)} units")

            plan_count = 0
            for uc in unit_containers:
                try:
                    # apt_number
                    apt_num = ''
                    try:
                        num_txt = safe_text(uc.find_element(By.CSS_SELECTOR, '.unit-number'))
                        apt_m   = re.search(r'#\s*(\S+)', num_txt)
                        apt_num = apt_m.group(1).strip() if apt_m else re.sub(r'(?i)unit\s*#?\s*', '', num_txt).strip()
                    except Exception:
                        pass
                    if not apt_num:
                        continue

                    uid = apt_num.lower()
                    if uid in seen_apts:
                        continue
                    seen_apts.add(uid)

                    # sqft
                    sqft_val = sqft_attr
                    try:
                        sqft_txt = safe_text(uc.find_element(By.CSS_SELECTOR, '.unit-sqft'))
                        sq_m = re.search(r'([\d,]+)', sqft_txt)
                        if sq_m: sqft_val = sq_m.group(1).replace(',', '')
                    except Exception:
                        pass

                    # available_date
                    avail = ''
                    try:
                        uc_text = safe_text(uc)
                        avail_m = re.search(r'Available\s*:\s*(.+?)(?:\n|Lease|$)', uc_text, re.I)
                        if avail_m:
                            raw_av = avail_m.group(1).strip()
                            avail  = 'Available Now' if raw_av.upper() == 'NOW' else (get_date(raw_av) or raw_av)
                    except Exception:
                        pass

                    # rent
                    rent = ''
                    rent_txt = ''
                    try:
                        rent_txt = safe_text(uc.find_element(By.CSS_SELECTOR, '.unit-rent'))
                        rent = get_rent(rent_txt)
                    except Exception:
                        pass

                    # amenities
                    amenities = ''
                    try:
                        li_els    = uc.find_elements(By.CSS_SELECTOR, 'ul.unit-amenity-list li')
                        amenities = ' | '.join(safe_text(li) for li in li_els if safe_text(li))
                    except Exception:
                        pass

                    # beds/baths from plan data attrs
                    b  = RE_BEDS.search(beds_raw)  if beds_raw  else None
                    ba = RE_BATH.search(baths_raw) if baths_raw else None
                    beds_val  = b.group(1)  if b  else beds_raw
                    baths_val = ba.group(1) if ba else baths_raw

                    floor_val = apt_num[0] if apt_num and apt_num[0].isdigit() else ''

                    all_units.append(make_row({
                        'apt_number':     apt_num,
                        'model_number':   model_num,
                        'beds':           beds_val,
                        'baths':          baths_val,
                        'sqft':           sqft_val,
                        'available_date': avail,
                        'rent':           rent,
                        'raw_text':       safe_text(uc)[:200],
                        'raw_amenities':  amenities,
                    }, prop, floor_val, url))
                    plan_count += 1

                except Exception as e:
                    dbg(wid, f"      Unit parse error: {e}")
                    continue

            dbg(wid, f"      -> {plan_count} units")

            # Collapse panel
            try:
                js_click(driver, toggle)
                time.sleep(0.3)
            except Exception:
                pass

        except Exception as e:
            dbg(wid, f"    Card {card_idx} error: {e}")
            continue

    dbg(wid, f"  [M15] done -- {len(all_units)} units")
    return all_units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL 14 — RealPage leasing widget (iframe#rp-leasing-widget)
# ══════════════════════════════════════════════════════════════════════════════

def _dismiss_pre_widget_gate(driver, wid, max_attempts=3):
    """Some properties place a fraud-prevention / consent interstitial in the
    main document in front of the RealPage widget — e.g. RentVision's "Agree
    to Move Forward" step, or a SNAPPT/VERO disclaimer with an accept button —
    and iframe#rp-leasing-widget never mounts until it's clicked through.

    This was previously misdiagnosed as RealPage's WAF blocking the proxy
    pool, but that theory doesn't survive championsparkhomes.com — this
    file's own canonical "known-good" example — failing the exact same way:
    a WAF singling out RealPage's own reference site makes no sense, while a
    newly-added consent gate on that property does.

    Runs in the main document, before switching into any iframe. Clicks up
    to `max_attempts` matching buttons in sequence (a couple of properties
    chain a "review criteria" step and a separate "agree" step). If nothing
    matches, this is a silent no-op and the normal iframe wait proceeds
    exactly as before — sites with no gate are unaffected."""
    GATE_XPATH = (
        ".//*[self::button or self::a or self::input[@type='submit' or @type='button']]"
        "[contains(translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'agree')"
        " or contains(translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'accept')"
        " or contains(translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'acknowledge')"
        " or contains(translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'move forward')"
        " or contains(translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'continue')"
        # RealPage OLE "Welcome To Online Leasing" interstitial: a "Start" button
        # sits in front of the floor-plan list on the #OllrDiv / #ollWidget
        # variants. Match it by exact word so we don't catch "Get Started Now"
        # style CTAs elsewhere — normalize-space(.)='start' is the widget's button.
        " or translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='start'"
        " or translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='get started']"
    )
    for attempt in range(max_attempts):
        try:
            candidates = driver.find_elements(By.XPATH, GATE_XPATH)
            clickable = [b for b in candidates if b.is_displayed() and b.is_enabled()]
            if not clickable:
                return
            dbg(wid, f"    [M14] Pre-widget gate detected "
                      f"({safe_text(clickable[0])[:40]!r}) — clicking through "
                      f"(attempt {attempt + 1}/{max_attempts})")
            js_click(driver, clickable[0])
            time.sleep(1.5)
        except Exception as e:
            dbg(wid, f"    [M14] Gate-dismiss attempt {attempt + 1} error (non-fatal): {e}")
            return


def _scrape_model14(driver, url, prop, wid):
    """
    Model 14 — RealPage leasing widget embedded in iframe#rp-leasing-widget.
    Example: championsparkhomes.com

    Flow:
      1. Wait for iframe#rp-leasing-widget → switch into it
      2. Find all buttons matching "(N) Available" (skip "Check Availability")
      3. For each plan: js_click button → wait for detail page → expand
         'p.link-more-less.more' (Show More) if present → extract unit rows
         → click #footer-back-button → wait for plan list to re-render → repeat
    """
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC

    dbg(wid, "  [M14] Model 14 strategy — RealPage iframe widget")
    all_units = []
    seen_apts = set()

    # Local sqft pattern: handles ranges like "750 - 850 sq ft" → always returns lower bound
    _RE_SQFT_M14 = re.compile(r'([\d,]+)\s*(?:-\s*[\d,]+\s*)?(?:sq\.?\s*ft|SF)\b', re.I)

    wait = WebDriverWait(driver, 35)

    # ── Step 0: Dismiss any pre-widget consent/fraud-prevention gate ────────
    _dismiss_pre_widget_gate(driver, wid)

    # ── Step 1: Locate the widget mount, then enter it ────────────────────────
    # RealPage OLE mounts its leasing UI in one of THREE ways depending on how
    # the property embeds it (all verified live 2026-07-16):
    #   (a) iframe#rp-leasing-widget      — must switch_to.frame() then scrape
    #   (b) div#OllrDiv  (bare *.onlineleasing.realpage.com hosts)  — mounts
    #       inline in the MAIN document; NO iframe ever appears
    #   (c) div#ollWidget (property-hosted, e.g. championsparkhomes) — also inline
    # The old code waited only for (a) and returned [] on the div variants, which
    # is why ~16 RealPage URLs scored zero. The rendered UI is identical across
    # all three (same "(N) Available" cards, same #footer-back-button detail
    # pages) — the ONLY difference is whether we must enter an iframe first.
    #
    # Strategy: poll for whichever mount appears + actually populates (the widget
    # injects content asynchronously after an XHR, so "element present" isn't
    # enough — we wait until it has real child content). If it's the iframe,
    # switch in. Otherwise stay in the main document. Either way Steps 2-4 below
    # run unchanged in the active context.
    IFRAME_SEL = "iframe#rp-leasing-widget"
    DIV_MOUNTS = ("div#OllrDiv", "div#ollWidget")

    def _widget_ready():
        """Return 'iframe' | 'div' | None. 'div' only once the container has
        hydrated (non-trivial child content), so we don't proceed into an
        empty shell that the XHR hasn't filled yet."""
        if driver.find_elements(By.CSS_SELECTOR, IFRAME_SEL):
            return 'iframe'
        for sel in DIV_MOUNTS:
            for el in driver.find_elements(By.CSS_SELECTOR, sel):
                try:
                    # innerText length is a reliable "has it hydrated" signal —
                    # the empty <div id="OllrDiv"></div> shell has ~0 chars.
                    txt = driver.execute_script(
                        "return (arguments[0].innerText || '').trim();", el)
                    if txt and len(txt) > 40:
                        return 'div'
                except Exception:
                    continue
        return None

    mount = None
    deadline = time.time() + 35
    while time.time() < deadline:
        mount = _widget_ready()
        if mount:
            break
        # A late-appearing consent/Start gate can block hydration — retry dismiss.
        _dismiss_pre_widget_gate(driver, wid, max_attempts=1)
        time.sleep(1.0)

    if mount == 'iframe':
        try:
            wait.until(EC.frame_to_be_available_and_switch_to_it(
                (By.CSS_SELECTOR, IFRAME_SEL)))
            dbg(wid, "    ✓ Switched into iframe#rp-leasing-widget")
        except Exception as e:
            dbg(wid, f"    ❌ iframe present but switch failed: {e}")
            return []
    elif mount == 'div':
        # Inline mount — do NOT switch frame; scrape the main document directly.
        dbg(wid, "    ✓ Widget mounted inline (div#OllrDiv/#ollWidget) — "
                 "scraping in main document")
    else:
        # RealPage's OLE widget never populated within the timeout. Observed in
        # production this is almost always RealPage's own client-side failure
        # ("Unable to load widget — there was an issue while loading."), not an
        # anti-bot block: it recurs identically across fresh proxy IPs. Return
        # empty and let the phase-level retry pass handle it like any other zero.
        dbg(wid, "    ❌ RealPage widget did not load (no iframe / OllrDiv / ollWidget "
                 "populated within 35s) — returning 0 units")
        return []

    # ── Step 2: Wait for plan cards to render ────────────────────────────────
    AVAIL_XPATH = "//button[contains(text(), 'Available') and contains(text(), '(')]"
    try:
        wait.until(EC.presence_of_element_located((By.XPATH, AVAIL_XPATH)))
        time.sleep(1.5)
    except Exception:
        # Widget mount appeared but the plan/unit cards never rendered — the
        # widget loaded its shell then errored fetching inventory. Treat as a
        # normal zero-result; the phase-level retry will re-attempt.
        dbg(wid, "    ❌ RealPage widget loaded but no available-unit cards rendered "
                 "— returning 0 units")
        driver.switch_to.default_content()
        return []

    # ── Step 3: Snapshot plan count + card text (before any clicks) ──────────
    def _snapshot_plans():
        btns = driver.find_elements(By.XPATH, AVAIL_XPATH)
        out = []
        for btn in btns:
            txt = safe_text(btn)
            if not re.search(r'\(\d+\)\s*Available', txt):
                continue
            if not btn.is_displayed():
                continue
            try:
                # Walk up looking for the INDIVIDUAL plan card: must contain bed/bath/sqft
                # keywords AND be small enough (<800 chars) to be a single card, not the
                # outer container that holds ALL plans (which causes same model/sqft for every unit).
                card_text = driver.execute_script("""
                    var el = arguments[0];
                    for (var i = 0; i < 12; i++) {
                        el = el.parentElement;
                        if (!el) break;
                        var t = (el.innerText || '').trim();
                        var hasBedBath = /bed|bath|sq[\\s.]?ft/i.test(t);
                        if (hasBedBath && t.length > 30 && t.length < 800) return t;
                    }
                    // fallback: smallest ancestor with meaningful content
                    el = arguments[0];
                    for (var i = 0; i < 12; i++) {
                        el = el.parentElement;
                        if (!el) break;
                        var t = (el.innerText || '').trim();
                        if (t.length > 30 && t.length < 800) return t;
                    }
                    return '';
                """, btn)
            except Exception:
                card_text = ''
            out.append(card_text or '')
        return out

    plan_card_texts = _snapshot_plans()
    num_plans = len(plan_card_texts)
    dbg(wid, f"    Found {num_plans} available plans")

    # ── Step 4: Iterate through each plan ────────────────────────────────────
    for idx in range(num_plans):
        # Re-fetch visible Available buttons (DOM refreshes after Back navigation)
        try:
            btns = driver.find_elements(By.XPATH, AVAIL_XPATH)
            visible = [b for b in btns
                       if re.search(r'\(\d+\)\s*Available', safe_text(b)) and b.is_displayed()]
            if idx >= len(visible):
                dbg(wid, f"    Plan {idx+1}/{num_plans}: button missing — skipping")
                break
            btn = visible[idx]
            card_text = plan_card_texts[idx]
        except Exception as e:
            dbg(wid, f"    Plan {idx+1}/{num_plans}: fetch error: {e}")
            break

        # Parse plan-level specs from card text snapshot
        # Model name: first non-empty line of card text (e.g. "1-1", "B1UAX", "A2")
        model_num_from_card = ''
        if card_text:
            first_line = card_text.strip().split('\n')[0].strip()
            if first_line and len(first_line) <= 20 and '$' not in first_line and 'Available' not in first_line:
                model_num_from_card = first_line
        _bm = re.search(RE_BEDS, card_text)
        beds_val  = _bm.group(1) if _bm else ''
        _bam = re.search(RE_BATH, card_text)
        baths_val = _bam.group(1) if _bam else ''
        sqft_m    = re.search(_RE_SQFT_M14, card_text)
        sqft_val  = sqft_m.group(1).replace(',', '') if sqft_m else ''
        # Capture plan-level rent as fallback for single-unit plans with no price on detail page
        plan_rent_fallback = get_rent(card_text)

        dbg(wid, f"    Plan {idx+1}/{num_plans}: clicking → {safe_text(btn)[:50]}")
        try:
            js_click(driver, btn)
            wait.until(EC.presence_of_element_located((By.ID, "footer-back-button")))
            time.sleep(1.0)
        except Exception as e:
            dbg(wid, f"      ❌ Navigation failed: {e}")
            continue

        # Pull detail page body text — authoritative source for this specific plan
        try:
            detail_text = driver.find_element(By.TAG_NAME, 'body').text
        except Exception:
            detail_text = ''

        # Always extract beds/baths/sqft from detail page (overrides card snapshot which
        # may have been extracted from a shared outer container containing all plans).
        m = re.search(r'Bed(?:room)?s?\s*[:\n]\s*(\d+)', detail_text, re.I)
        if not m:
            m = re.search(RE_BEDS, detail_text)
        if m:
            beds_val = m.group(1)

        m = re.search(r'Bath(?:room)?s?\s*[:\n]\s*(\d+)', detail_text, re.I)
        if not m:
            m = re.search(RE_BATH, detail_text)
        if m:
            baths_val = m.group(1)

        # sqft: label format first ("Square Feet\n850"), then regex
        m = re.search(r'Square\s*Feet\s*[:\n]\s*([\d,]+)', detail_text, re.I)
        if not m:
            m = re.search(_RE_SQFT_M14, detail_text)
        if m:
            sqft_val = m.group(1).replace(',', '')

        # Model number: always try detail page DOM first (most reliable for current plan),
        # fall back to card snapshot value only if detail page yields nothing.
        model_num = ''
        _M14_SKIP = ('select', 'available', 'view', 'show', 'filter', 'floor plan',
                     'bedroom', 'bathroom', 'welcome', 'leasing', 'online', 'apply',
                     'back', 'contact', 'schedule', 'tour', 'get started', 'move-in',
                     'square', 'deposit', 'lease', 'details', 'amenities')
        try:
            for sel in ['[class*="floor-plan-name"]', '[class*="fp-name"]',
                        '[class*="plan-name"]', '[class*="plan-title"]',
                        'h2', 'h3', 'h4']:
                for el in driver.find_elements(By.CSS_SELECTOR, sel):
                    t = safe_text(el).strip()
                    if not t or len(t) > 30 or '$' in t:
                        continue
                    lc = t.lower()
                    if any(w in lc for w in _M14_SKIP):
                        continue
                    model_num = t
                    break
                if model_num:
                    break
        except Exception:
            pass
        if not model_num:
            model_num = model_num_from_card

        # Expand "Show More (N)" if present
        try:
            show_more_els = driver.find_elements(By.CSS_SELECTOR, 'p.link-more-less.more')
            if show_more_els and show_more_els[0].is_displayed():
                js_click(driver, show_more_els[0])
                # Wait up to 6s for it to disappear/change class
                for _ in range(15):
                    time.sleep(0.4)
                    rem = driver.find_elements(By.CSS_SELECTOR, 'p.link-more-less.more')
                    if not rem or not rem[0].is_displayed():
                        break
                time.sleep(0.5)
                dbg(wid, "      ✓ Expanded Show More")
        except Exception as e:
            dbg(wid, f"      Show More error (non-fatal): {e}")

        # Extract unit rows from page text
        # Pattern: #XXXX  $X–$Y*  Available Now / Month D, YYYY
        units_before = len(all_units)
        try:
            body_text = driver.find_element(By.TAG_NAME, 'body').text
            lines = [l.strip() for l in body_text.split('\n') if l.strip()]
            i = 0
            while i < len(lines):
                # Standard: "#1234"  |  Floor-unit: "#1 - 1234" (livebayvuetampa style)
                apt_m = re.search(r'#\d+\s*-\s*(\d{3,6}[A-Za-z]?)|#(\d{3,6}(?:-[A-Za-z][A-Za-z0-9]*)?)', lines[i])
                if apt_m:
                    apt_raw = apt_m.group(1) or apt_m.group(2)
                    apt_num = '#' + apt_raw
                    # Scan up to 10 lines — some plans show floor/beds before price
                    chunk = ' '.join(lines[i:i+10])
                    rent = get_rent(chunk) or plan_rent_fallback
                    avail = get_date(chunk)
                    floor_val = apt_raw[0] if apt_raw[0].isdigit() and apt_raw[0] != '0' else ''

                    uid = apt_num.lower()
                    if uid not in seen_apts:
                        seen_apts.add(uid)
                        all_units.append(make_row({
                            'apt_number':     apt_num,
                            'model_number':   model_num,
                            'beds':           beds_val,
                            'baths':          baths_val,
                            'sqft':           int(sqft_val) if sqft_val.isdigit() else sqft_val,
                            'available_date': avail,
                            'rent':           rent,
                            'raw_text':       chunk[:200],
                            'raw_amenities':  '',
                        }, prop, floor_val, url))
                i += 1
        except Exception as e:
            dbg(wid, f"      ❌ Unit extraction error: {e}")

        dbg(wid, f"      → {len(all_units) - units_before} units")

        # Navigate back to plan list
        try:
            back_btn = driver.find_element(By.ID, "footer-back-button")
            js_click(driver, back_btn)
            wait.until(EC.presence_of_element_located((By.XPATH, AVAIL_XPATH)))
            time.sleep(random.uniform(1.0, 2.0))
        except Exception as e:
            dbg(wid, f"      ❌ Back navigation error: {e}")
            break

    driver.switch_to.default_content()

    # ── Fallback: click-through detail flow produced nothing ─────────────────
    # The per-plan detail navigation keys on #footer-back-button. If a mount
    # variant renders the plan list but not that same detail flow, the loop
    # above yields 0 units. Rather than return empty, salvage plan-level rows
    # from the card snapshots we already captured (model, beds, baths, sqft,
    # starting rent) so the property still contributes data. These are
    # plan-level (not per-apartment) rows — flagged via apt_number so downstream
    # can tell them apart from full unit-level extractions.
    if not all_units and plan_card_texts:
        dbg(wid, f"  [M14] detail flow yielded 0 — salvaging {len(plan_card_texts)} "
                 f"plan-level rows from card snapshots")
        for card_text in plan_card_texts:
            if not card_text:
                continue
            first_line = card_text.strip().split('\n')[0].strip()
            model_num = (first_line if first_line and len(first_line) <= 20
                         and '$' not in first_line and 'available' not in first_line.lower()
                         else '')
            _b  = re.search(RE_BEDS, card_text)
            _ba = re.search(RE_BATH, card_text)
            _sq = re.search(_RE_SQFT_M14, card_text)
            _avail_m = re.search(r'\((\d+)\)\s*Available', card_text)
            rent = get_rent(card_text)
            if not (model_num or rent or (_sq and _sq.group(1))):
                continue
            key = f"plan:{model_num}:{_sq.group(1) if _sq else ''}".lower()
            if key in seen_apts:
                continue
            seen_apts.add(key)
            all_units.append(make_row({
                'apt_number':     f"{model_num} (plan)" if model_num else "plan",
                'model_number':   model_num,
                'beds':           _b.group(1) if _b else '',
                'baths':          _ba.group(1) if _ba else '',
                'sqft':           _sq.group(1).replace(',', '') if _sq else '',
                'available_date': '',
                'rent':           rent,
                'raw_text':       card_text[:200],
                'raw_amenities':  '',
            }, prop, '', url))

    dbg(wid, f"  [M14] done — {len(all_units)} units total")
    return all_units


# ══════════════════════════════════════════════════════════════════════════════
# MODEL DETECTION + DISPATCH
# ══════════════════════════════════════════════════════════════════════════════

def detect_model(url):
    """Detect model from URL pattern alone.
    Returns 3 for SPA hash-routing (#/ in URL).
    Returns None for /floorplans URLs — Model 4 vs 5 requires page inspection.
    Model 7 (Entrata nexus_v2) is NOT detectable from URL alone — relies on
    detect_model_from_page() Signal D (DOM-based).
    """
    url_lower = url.lower()
    if 'championsparkhomes.com' in url_lower:
        return 14
    if 'londonbelle-apartments.com' in url_lower:
        return 14
    if 'sanremo-houston.com' in url_lower:
        return 14
    if re.search(r'#k=\d+', url_lower):
        return 14
    if 'venterraliving.com' in url_lower:
        return 11
    if 'myresman.com' in url_lower:
        return 12
    if 'strattonparkapt.com' in url_lower or re.search(r'/models(/|$)', url_lower):
        return 6
    if 'securecafe.com' in url_lower:
        return 4
    if 'liveretreatct.com' in url_lower:
        return 4
    if re.search(r'#/', url_lower):
        return 3
    if 'villasatwaterchase.com' in url_lower:
        return 15
    if 'cortland.com' in url_lower:
        return 17
    if 'livebh.com' in url_lower:
        return 13
    # Bootstrap 4 Model 5 sites: listing page renders availability buttons via JS,
    # making Signal B unreliable. Probe confirmed detail page has #floorplans-dropdown.
    if 'mesquitevillageapartments.com' in url_lower:
        return 5
    if 'belvedereatspringwoods.com' in url_lower:
        return 5
    if re.search(r'/floorplans?(/|$)', url_lower):
        return None  # needs detect_model_from_page()
    if 'maac.com' in url_lower:
        return 9
    return None  # unknown path — let page inspection decide


def detect_model_from_page(driver, url, wid):
    """Detect model by inspecting the loaded list page — no navigation needed.

    Signal priority:
      A. Model 5: #floorplans-dropdown element present (Entrata platform marker)
      B. Model 4/5: href pattern of availability links
         — real /floorplans/<slug> hrefs → Model 5
         — JS-only / no href → Model 4
      C. Model 3: body contains "View N Apartments" text
      D. Default → Model 4
    """
    # Fast path: URL already tells us it's Model 3
    url_lower = url.lower()
    if re.search(r'#/', url_lower) or re.search(r'#/', driver.current_url.lower()):
        return 3

    # Signal E: RRAC/Repli360 platform (must be FIRST — JS hrefs would trigger Signal B → M4)
    try:
        m8 = driver.execute_script("""
            var hasScript = document.querySelectorAll('script[src*="app.repli360.com"]').length > 0;
            var hasCards  = document.querySelectorAll('div.rracFloorplan').length > 0;
            return hasScript || hasCards;
        """)
        if m8:
            dbg(wid, "    detect_from_page: Signal E → Model 8 (RRAC/Repli360)")
            return 8
    except Exception:
        pass

    try:
        # Signal F: apts247.info DOM template — button.fp-select-floorplan present
        m10 = driver.execute_script(
            "return document.querySelectorAll('button.fp-select-floorplan').length > 0;")
        if m10:
            dbg(wid, "    detect_from_page: Signal F → Model 10 (apts247 DOM template)")
            return 10
    except Exception:
        pass

    try:
        # Signal H: FloorPlansV3 — div.floorplan-block + div.unit-show-hide
        m15 = driver.execute_script("""
            return document.querySelectorAll('div.floorplan-block').length > 0 &&
                   document.querySelectorAll('div.unit-show-hide').length > 0;
        """)
        if m15:
            dbg(wid, "    detect_from_page: Signal H \u2192 Model 15 (FloorPlansV3)")
            return 15
    except Exception:
        pass

    try:
        # Signal G: Catalina-style — a.floorplanDetailsBtn + div.floorplanAvailability
        m13 = driver.execute_script("""
            return document.querySelectorAll('a.floorplanDetailsBtn').length > 0 &&
                   document.querySelectorAll('div.floorplanAvailability').length > 0;
        """)
        if m13:
            dbg(wid, "    detect_from_page: Signal G → Model 13 (Catalina-style floorplanDetailsBtn)")
            return 13
    except Exception:
        pass

    try:
        # Signal A: Model 5 has a floor-plans dropdown filter rendered on the list page
        m5_dropdown = driver.execute_script("""
            return !!(
                document.querySelector('#floorplans-dropdown') ||
                document.querySelector('[data-target="#floorplans-dropdown"]') ||
                document.querySelector('[data-bs-target="#floorplans-dropdown"]') ||
                document.querySelector('button[data-filter="floorplans"]')
            );
        """)
        if m5_dropdown:
            dbg(wid, "    detect_from_page: Signal A → Model 5 (dropdown filter)")
            return 5

        # Signal D: G5 platform — must check BEFORE Signal B because G5 "View Details"
        # buttons have real /floorplans/ hrefs that would falsely trigger Signal B → Model 5.
        # Covers both G5 listing templates: div.fp-card (standard) and li.fp-grid-item (alternate).
        m7 = driver.execute_script("""
            var hasCards = (
                document.querySelectorAll('div.fp-card').length > 0 ||
                document.querySelectorAll('li.fp-grid-item').length > 0 ||
                document.querySelectorAll('li.fp-group-item').length > 0
            );
            var hasBtns = (
                document.querySelectorAll('a.primary.btn[href*="/floorplans/"]').length > 0 ||
                document.querySelectorAll('a.btn.outline[href*="/floorplans/"]').length > 0 ||
                document.querySelectorAll('a.secondary-action[href*="/floorplans/"]').length > 0
            );
            return hasCards && hasBtns;
        """)
        if m7:
            dbg(wid, "    detect_from_page: Signal D → Model 7 (G5 fp-card/fp-grid-item)")
            return 7

        # Signal B: availability link href type
        href_info = driver.execute_script("""
            var real = 0, js = 0;
            document.querySelectorAll('a').forEach(function(a) {
                var t = (a.textContent || '').toLowerCase().trim();
                if (!t.includes('availab') && !t.includes('view')) return;
                var h = (a.getAttribute('href') || '').toLowerCase();
                if (!h || h.startsWith('javascript:') || h === '#') { js++; }
                else if (h.includes('/floorplans/') || h.includes('/floor-plans/')) { real++; }
            });
            return {real: real, js: js};
        """)
        if href_info:
            real = href_info.get('real', 0)
            js   = href_info.get('js', 0)
            dbg(wid, f"    detect_from_page: Signal B → real_hrefs={real}, js_hrefs={js}")
            if real > 0 and real >= js:
                return 5
            if js > 0 and js > real:
                return 4

        # Signal C: Model 3 body text pattern (SPA renders "View N Apartments" buttons)
        body = driver.find_element(By.TAG_NAME, 'body').text
        if re.search(r'view\s+\d+\s+apartments?', body, re.I):
            return 3

    except Exception as e:
        dbg(wid, f"    detect_from_page error: {e}")

    dbg(wid, "    detect_from_page: no clear signal → defaulting Model 4")
    return 4


# ── MAIN EXTRACT FUNCTION ────────────────────────────────────────────────────
# Cloudflare JS challenges ("Just a moment...") are auto-solved by UC — split
# them out so we can retry instead of bailing immediately.
_CF_JS_SIGNALS = (
    'just a moment', 'checking your browser',
    'enable javascript and cookies',
)
_BLOCK_SIGNALS = (
    'cloudflare',
    'ddos-guard', 'ddos protection',
    'verify you are human', 'please enable cookies',
)


def _is_dead_session(err_str):
    """Return True if Chrome/driver is unrecoverable and needs a restart."""
    err = err_str.lower()
    return any(phrase in err for phrase in (
        'invalid session id',
        'no such session',
        'session deleted',
        'chrome not reachable',
        'tab crashed',
        'page crashed',
        'renderer timeout',
        'target window already closed',
        'unable to connect to renderer',
        'failed to connect to chrome',
        'cannot connect to chrome',
        # Chrome process died — WebDriver port (localhost) refused connection
        'connection refused',
        'max retries exceeded',
        'newconnectionerror',
    ))


_RETRIABLE_ERRORS = (
    'timeout', 'timed out', 'time out',
    'net::err_timed_out', 'net::err_connection', 'net::err_name_not_resolved',
    'net::err_empty_response', 'err_empty_response',
    'no such element', 'stale element',
    'cannot determine loading status',
    'driver_init',
)

def _is_retriable(error: str) -> bool:
    """True for transient errors that are likely to succeed on a clean retry."""
    e = error.lower()
    return any(k in e for k in _RETRIABLE_ERRORS)


def extract(url, driver, wid, forced_model=None):
    url = url.strip()
    dbg(wid, f"\n{'='*50}\n  {url}")
    try:
        driver.get(url)
        time.sleep(random.uniform(5.5, 9.0))
        wait_for_page_load(driver)

        # ── Early health check: detect blocked/slow pages before doing any work ──
        try:
            body_text_raw = driver.find_element(By.TAG_NAME, 'body').text.strip()
            if len(body_text_raw) < 500:
                dbg(wid, f"  ⏳ Body only {len(body_text_raw)} chars — waiting extra time for page to render")
                time.sleep(random.uniform(8.0, 14.0))
                wait_for_page_load(driver)
                body_text_raw = driver.find_element(By.TAG_NAME, 'body').text.strip()
            bl = body_text_raw.lower()

            # Cloudflare JS challenge: UC auto-solves it — give it up to 3 extra
            # attempts (15-25s each) before giving up. Without proxies a fresh IP
            # needs more time than the initial wait already gave it.
            if any(s in bl for s in _CF_JS_SIGNALS):
                cleared = False
                for attempt in range(3):
                    dbg(wid, f"  ⏳ Cloudflare JS challenge — letting UC solve it (attempt {attempt+1}/3)")
                    time.sleep(random.uniform(15, 25))
                    wait_for_page_load(driver)
                    body_text_raw = driver.find_element(By.TAG_NAME, 'body').text.strip()
                    bl = body_text_raw.lower()
                    if not any(s in bl for s in _CF_JS_SIGNALS):
                        dbg(wid, "  ✅ Cloudflare challenge cleared")
                        cleared = True
                        break
                if not cleared:
                    dbg(wid, f"  🚫 Cloudflare JS challenge not cleared after retries — skipping")
                    return {'url': url, 'error': 'blocked', 'units': [], 'success': False,
                            'timestamp': datetime.now().isoformat(), 'bytes_used': 0}

            if any(s in bl for s in _BLOCK_SIGNALS):
                dbg(wid, f"  🚫 Blocked/challenge page detected (body={len(body_text_raw)} chars) — skipping")
                return {'url': url, 'error': 'blocked', 'units': [], 'success': False,
                        'timestamp': datetime.now().isoformat(), 'bytes_used': 0}
        except Exception:
            pass

        # Scrape promotions before dismissing popups
        promotion = scrape_promotions(driver)
        dismiss(driver)
        driver.execute_script("window.scrollTo(0, 300);")
        time.sleep(random.uniform(2.0, 3.5))
        promo2 = scrape_promotions(driver)
        if promo2 and promo2 != promotion:
            promotion = (promotion + ' | ' + promo2).strip(' |') if promotion else promo2
        if promotion:
            dbg(wid, f"  🎁 Promo: {promotion[:80]}")

        prop = get_property_name(url)
        if forced_model:
            model = forced_model
            dbg(wid, f"  📋 Forced: Model {model}")
        else:
            model = detect_model(url)
            if model is None:
                # Check cache before spending proxy bandwidth on page inspection
                cached = _cached_model(url)
                if cached is not None:
                    model = cached
                    dbg(wid, f"  📋 Cached: Model {model} (no page inspection needed)")
                else:
                    dbg(wid, "  📋 Model unknown from URL — inspecting page...")
                    model = detect_model_from_page(driver, url, wid)
            dbg(wid, f"  📋 Detected: Model {model}")

        all_units = []
        method = f"model{model}"

        if model == 3:
            all_units = _scrape_model3(driver, url, prop, wid)
        elif model == 5:
            all_units = _scrape_model5(driver, url, prop, wid)
        elif model == 6:
            all_units = _scrape_model6(driver, url, prop, wid)
        elif model == 7:
            all_units = _scrape_model7(driver, url, prop, wid)
        elif model == 8:
            all_units = _scrape_model8(driver, url, prop, wid)
        elif model == 9:
            all_units = _scrape_model9(driver, url, prop, wid)
        elif model == 10:
            all_units = _scrape_model10(driver, url, prop, wid)
        elif model == 11:
            all_units = _scrape_model11(driver, url, prop, wid)
        elif model == 12:
            all_units = _scrape_model12(driver, url, prop, wid)
        elif model == 13:
            all_units = _scrape_model13(driver, url, prop, wid)
        elif model == 14:
            all_units = _scrape_model14(driver, url, prop, wid)
        elif model == 15:
            all_units = _scrape_model15(driver, url, prop, wid)
        elif model == 17:
            all_units = _scrape_model17(driver, url, prop, wid)
        else:  # model == 4 (default)
            all_units = _scrape_model4(driver, url, prop, wid)

        # If primary model returned 0 units, try fallback strategies.
        # Models 6–15 have unique page structures — skip fallback chain for them.
        # Strategy: try each fallback on the CURRENT loaded DOM first (no proxy reload).
        # Only reload if the DOM-only attempt also returns 0 (covers cases where the
        # primary scraper navigated away from the listing page).
        # M3 navigates internally, so it's unsafe to run on current DOM — reload only.
        active_model = model
        if not all_units and model not in (6, 7, 8, 9, 10, 11, 12, 13, 14, 15):
            dbg(wid, f"  ⚠️ Model {model} returned 0 — trying fallbacks (DOM-first, reload only if needed)")
            for fallback_model, fallback_fn in [
                (3, _scrape_model3), (4, _scrape_model4), (5, _scrape_model5)
            ]:
                if fallback_model == model:
                    continue
                try:
                    # Pass 1: try fallback on current DOM (zero proxy cost).
                    # Skip for M3 — it does internal navigation and leaves driver in unknown state.
                    if fallback_model != 3:
                        all_units = fallback_fn(driver, url, prop, wid)
                        if all_units:
                            active_model = fallback_model
                            method = f"model{fallback_model}-fallback-dom"
                            dbg(wid, f"  ✅ Fallback model {fallback_model} (DOM): {len(all_units)} units")
                            break

                    # Pass 2: reload and retry only if DOM attempt found nothing
                    driver.get(url)
                    time.sleep(random.uniform(4.0, 6.0))
                    wait_for_page_load(driver)
                    dismiss(driver)
                    all_units = fallback_fn(driver, url, prop, wid)
                    if all_units:
                        active_model = fallback_model
                        method = f"model{fallback_model}-fallback"
                        dbg(wid, f"  ✅ Fallback model {fallback_model} (reload): {len(all_units)} units")
                        break
                except Exception as e:
                    dbg(wid, f"  ⚠️ Fallback model {fallback_model} error: {e}")
                    continue

        # M5 navigates away to a detail page — capture promos from the landing page too
        if active_model == 5 and all_units:
            promo_detail = scrape_promotions(driver)
            if promo_detail and promo_detail not in (promotion or ''):
                promotion = ((promotion + ' | ' + promo_detail).strip(' |')
                             if promotion else promo_detail)

        # Apply global promotion only where no per-unit promotion was captured (e.g. M9)
        for u in all_units:
            if not u.get('special_promotion'):
                u['special_promotion'] = promotion

        # Drop junk rows — apt_number must be a real unit identifier
        valid_units = [u for u in all_units if _is_valid_apt(u.get('apt_number', ''))]
        dropped = len(all_units) - len(valid_units)
        if dropped:
            dbg(wid, f"  🗑️  Dropped {dropped} junk apt rows (labels/headers scraped as units)")

        # Deduplicate
        seen_keys, unique = set(), []
        for u in valid_units:
            key = f"{u.get('property_name', '')}_{u.get('unit_model_combined') or u.get('apt_number', '')}"
            if key not in seen_keys:
                seen_keys.add(key)
                unique.append(u)

        # Signal parent process to cache the confirmed model (workers can't safely share
        # the cache file — concurrent writes would cause last-writer-wins data loss).
        cache_model = None
        if unique and not forced_model and _stored_model(url) != active_model:
            cache_model = active_model
            dbg(wid, f"  💾 Model {active_model} queued for cache update")

        bytes_used = _get_transfer_bytes(driver)
        dbg(wid, f"  🎯 {len(unique)} unique units via '{method}' | 📶 {_fmt_bytes(bytes_used)}")
        return {
            'url': url, 'method': method, 'units': unique,
            'success': bool(unique), 'timestamp': datetime.now().isoformat(),
            'bytes_used': bytes_used,
            'cache_model': cache_model,  # non-None means parent should update cache
        }
    except Exception as e:
        dbg(wid, f"  ❌ {e}")
        import traceback
        traceback.print_exc()
        return {'url': url, 'error': str(e), 'timestamp': datetime.now().isoformat(),
                'bytes_used': 0}


# ── APT NUMBER VALIDATOR ─────────────────────────────────────────────────────
# Known label/header/dropdown values that get scraped as unit rows on some sites.
_APT_JUNK_EXACT = frozenset({
    'all', 'available', 'available now', 'available homes', 'available home',
    'homes', 'home', 'units', 'unit', 'select', 'n/a', 'na', 'none', 'null',
    'any', 'floor plan', 'floor plans', 'floorplan', 'floorplans',
    'specials', 'special', 'leasing', 'contact', 'apply', 'apply now',
    'see available', 'view available', 'check availability',
})

def _is_valid_apt(apt):
    """Return True if apt_number is a real unit identifier.

    Rules (any violation → junk row):
      1. Must not be empty / NaN
      2. Must contain at least one digit — real apt numbers always do
         ("Available", "All", "Signature One Bedroom" → rejected)
      3. Must not be a known UI label/dropdown value
      4. Must not look like a full floor-plan name (3+ words, no digit run)
    """
    s = str(apt or '').strip()
    if not s or s.lower() in ('nan', 'none', ''):
        return False
    # Must contain at least one digit
    if not re.search(r'\d', s):
        return False
    # Known exact junk labels (case-insensitive)
    if s.lower() in _APT_JUNK_EXACT:
        return False
    # Looks like a plain English phrase: 3+ words with no digit run ≥ 2 chars
    # e.g. "Signature One Bedroom", "Deluxe Two Bedroom", "types Studio"
    words = s.split()
    if len(words) >= 3 and not re.search(r'\d{2,}', s):
        return False
    return True


# ── WORKER / SAVE / MAIN ─────────────────────────────────────────────────────
def worker(wid, urls, queue, headless=False, forced_model=None):
    pool        = ProxyPool()
    proxy       = pool.proxies[wid % len(pool.proxies)] if pool.proxies else None
    tunnel_port = pool.open_tunnel(proxy)

    try:
        d = make_driver(headless=headless, proxy_port=tunnel_port)
    except Exception as e:
        dbg(wid, f"  ❌ make_driver failed: {e}")
        pool.close_tunnel(proxy)
        for url in urls:
            queue.put({'url': url, 'error': f'driver_init: {e}', 'timestamp': datetime.now().isoformat()})
        return

    def _restart_driver() -> bool:
        nonlocal d
        try:
            d.quit()
        except Exception:
            pass
        try:
            d = make_driver(headless=headless, proxy_port=tunnel_port)
            return True
        except Exception as e:
            dbg(wid, f"  ❌ Driver restart failed: {e}")
            d = None
            return False

    def _renew_session(reason: str = '') -> bool:
        """Renew sticky-session and restart driver. Returns False if driver fails."""
        nonlocal d
        label = f" ({reason})" if reason else ''
        secs  = pool.seconds_remaining(proxy)
        dbg(wid, f"  🔄 Session renewing{label} — {secs:.0f}s left on old session")
        pool.renew_session(proxy)
        try:
            d.quit()
        except Exception:
            pass
        try:
            d = make_driver(headless=headless, proxy_port=tunnel_port)
            return True
        except Exception as e:
            dbg(wid, f"  ❌ Driver restart after renewal failed: {e}")
            d = None
            return False

    MAX_BLOCK_RETRIES = 2

    try:
        for i, url in enumerate(urls, 1):
            dbg(wid, f"\n[{i}/{len(urls)}]")

            if proxy and pool.needs_renewal(proxy):
                if not _renew_session('pre-URL expiry'):
                    for remaining in urls[i - 1:]:
                        queue.put({'url': remaining, 'error': 'session_renew_failed',
                                   'timestamp': datetime.now().isoformat()})
                    return

            result = None
            for attempt in range(MAX_BLOCK_RETRIES + 1):
                try:
                    result = extract(url, d, wid, forced_model=forced_model)
                except Exception as e:
                    if _is_dead_session(str(e)):
                        dbg(wid, f"  🔄 Chrome session died — restarting ({attempt+1})")
                        if not _restart_driver() or d is None:
                            result = {'url': url, 'error': 'driver_restart_failed', 'timestamp': datetime.now().isoformat()}
                            break
                        continue
                    result = {'url': url, 'error': str(e), 'timestamp': datetime.now().isoformat()}
                    break

                units  = result.get('units') or []
                method = result.get('method', '')
                err    = str(result.get('error', ''))

                # Success
                if units:
                    break

                # Chrome crash reported via error field
                if _is_dead_session(err):
                    dbg(wid, f"  🔄 Session died in result — restarting ({attempt+1})")
                    if not _restart_driver() or d is None:
                        result = {'url': url, 'error': 'driver_restart_failed', 'timestamp': datetime.now().isoformat()}
                        break
                    continue

                # Blocked or transient: renew proxy session for a fresh IP and retry
                is_blocked   = method == 'blocked'
                is_transient = err and _is_retriable(err)

                if (is_blocked or is_transient) and attempt < MAX_BLOCK_RETRIES and proxy:
                    reason = 'block detected' if is_blocked else f'transient: {err[:50]}'
                    dbg(wid, f"  🔁 {reason} — renewing session for fresh IP (attempt {attempt+1}/{MAX_BLOCK_RETRIES})")
                    if not _renew_session(reason):
                        result = {'url': url, 'error': 'session_renew_failed', 'timestamp': datetime.now().isoformat()}
                        break
                    time.sleep(random.uniform(5, 10))
                    continue

                break

            queue.put(result)
            if i < len(urls):
                time.sleep(random.uniform(5, 10))
    finally:
        try:
            d.quit()
        except Exception:
            pass
        pool.close_tunnel(proxy)
        pool.save()


def save(all_units):
    if not all_units:
        print("\n⚠️  No units extracted.")
        return None

    # Final safety net: remove any rows with invalid apt_number that slipped through
    before = len(all_units)
    all_units = [u for u in all_units if _is_valid_apt(u.get('apt_number', ''))]
    if len(all_units) < before:
        print(f"  🗑️  Removed {before - len(all_units)} junk rows (labels/headers scraped as units)")
    if not all_units:
        print("\n⚠️  No units remaining after junk filter.")
        return None

    cols = [
        'property_name', 'floor', 'apt_number', 'unit_model_combined',
        'garage', 'renovated', 'townhome',
        'rent', 'sqft', 'beds', 'baths', 'available_date',
        'special_promotion', 'source_url', 'scraped_at'
    ]
    df = pd.DataFrame(all_units).reindex(columns=cols, fill_value='')
    df['_key'] = df['property_name'] + '_' + df['unit_model_combined'].fillna(df['apt_number'])
    dupes = df[df.duplicated('_key', keep=False)]
    print(f"\n{'✅ No duplicates' if dupes.empty else f'⚠️  {len(dupes)} duplicate rows'}")
    df = df.drop(columns=['_key'])

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    df.to_csv(f"normal_layout_units_{ts}.csv", index=False)
    df.to_json(f"normal_layout_units_{ts}.json", orient='records', indent=2)
    # Update normal_results_latest.json with complete flat unit list for combined.py
    df.to_json('normal_results_latest.json', orient='records', indent=2)
    print(f"📁 normal_layout_units_{ts}.csv  ({len(df)} units)")
    print("\n🔍 Coverage:")
    for col in ['apt_number', 'unit_model_combined', 'rent', 'sqft',
                'beds', 'baths', 'available_date']:
        n = df[col].astype(str).str.strip().ne('').sum()
        pct = n / len(df) * 100
        print(f"  {'✅' if pct >= 80 else '⚠️' if pct >= 50 else '❌'} {col:25s}: {n}/{len(df)} ({pct:.0f}%)")
    return df


# ── MODEL CACHE ───────────────────────────────────────────────────────────────
# Persists confirmed model numbers per URL across runs.
#
# Format per entry:
#   { "model": 5, "hits": 12, "confirmed_at": "2026-05-08", "updated_at": "2026-05-08" }
#
# Strategy: UPDATE not APPEND.
#   - hits increments on every confirmed successful scrape → shows reliability
#   - updated_at refreshes on every confirmed hit → stale = not seen recently
#   - entries for URLs not in the active batch are pruned each run (no dead weight)
#   - entries older than CACHE_REVALIDATE_DAYS trigger a fresh detect_model_from_page()
#     in case a site migrated platforms
#
_MODEL_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'url_model_cache.json')
_model_cache: dict = {}
CACHE_REVALIDATE_DAYS = 30   # re-probe if not confirmed in this many days

def _load_model_cache():
    global _model_cache
    if os.path.exists(_MODEL_CACHE_FILE):
        try:
            with open(_MODEL_CACHE_FILE) as f:
                _model_cache = json.load(f)
        except Exception:
            _model_cache = {}

def _save_model_cache():
    tmp = _MODEL_CACHE_FILE + '.tmp'
    try:
        with open(tmp, 'w') as f:
            json.dump(_model_cache, f, indent=2)
        os.replace(tmp, _MODEL_CACHE_FILE)  # atomic on POSIX — never a half-written file
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass

def _cache_key(url: str) -> str:
    return url.strip().rstrip('/')

def _cached_model(url: str):
    """Return cached model int if entry is fresh, else None (triggers re-detection)."""
    entry = _model_cache.get(_cache_key(url))
    if not entry or not isinstance(entry, dict):
        return None
    try:
        age_days = (datetime.now().date() - datetime.fromisoformat(entry['updated_at']).date()).days
        if age_days > CACHE_REVALIDATE_DAYS:
            return None   # stale — let detect_model_from_page() re-confirm
    except Exception:
        return None
    return entry.get('model')

def _stored_model(url: str):
    """Return raw stored model int without staleness filtering (for change-detection guard)."""
    entry = _model_cache.get(_cache_key(url))
    if not entry or not isinstance(entry, dict):
        return None
    return entry.get('model')

def _cache_model(url: str, model: int):
    """Update in-memory cache entry. Caller must call _save_model_cache() to persist."""
    key = _cache_key(url)
    today = datetime.now().date().isoformat()
    existing = _model_cache.get(key) or {}
    if not isinstance(existing, dict):
        existing = {}
    _model_cache[key] = {
        'model':        model,
        'hits':         existing.get('hits', 0) + 1,
        'confirmed_at': existing.get('confirmed_at', today),
        'updated_at':   today,
    }

def _prune_model_cache(active_urls: list):
    """Remove entries for URLs no longer in the active scrape list."""
    active_keys = {_cache_key(u) for u in active_urls}
    before = len(_model_cache)
    stale_keys = [k for k in list(_model_cache) if k not in active_keys]
    for k in stale_keys:
        del _model_cache[k]
    if stale_keys:
        _save_model_cache()
        print(f"  🧹 Model cache pruned {len(stale_keys)} dead entries ({before} → {len(_model_cache)})")

_load_model_cache()

# ── FAILURE TRACKING ──────────────────────────────────────────────────────────
FAILURE_HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'normal_failure_history.json')


def _load_failure_history():
    if os.path.exists(FAILURE_HISTORY_FILE):
        try:
            with open(FAILURE_HISTORY_FILE) as f:
                return json.load(f)
        except:
            pass
    return {}


def _save_failure_history(history):
    with open(FAILURE_HISTORY_FILE, 'w') as f:
        json.dump(history, f, indent=2)


def _update_failure_history(all_results, history):
    today = datetime.now().strftime('%Y-%m-%d')
    critical = []
    for r in all_results:
        url = r['url']
        succeeded = bool(r.get('units'))
        entry = history.get(url, {
            'consecutive_fail_days': 0, 'last_fail_date': None,
            'last_success_date': None, 'notified_on': None,
        })
        if succeeded:
            entry['consecutive_fail_days'] = 0
            entry['last_success_date'] = today
            entry['notified_on'] = None
        else:
            if entry.get('last_fail_date') != today:
                entry['consecutive_fail_days'] = entry.get('consecutive_fail_days', 0) + 1
            entry['last_fail_date'] = today
            days = entry['consecutive_fail_days']
            if days >= 3 and entry.get('notified_on') != today:
                critical.append((url, days))
                entry['notified_on'] = today
        history[url] = entry
    return history, critical


def _send_notification(critical_urls):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] ALERT: {len(critical_urls)} URL(s) failing 3+ days", flush=True)
    for url, days in critical_urls:
        print(f"   ❌ {url}  ({days} days)", flush=True)


INCREMENTAL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'incremental_units.jsonl')

def _append_incremental(r):
    """Append this URL's units to the shared JSONL file the instant they're
    scraped, so main.py can push them to the Apify dataset mid-run instead
    of only after the whole pipeline finishes."""
    units = (r or {}).get('units') or []
    if not units:
        return
    try:
        with open(INCREMENTAL_FILE, 'a', encoding='utf-8') as f:
            for u in units:
                f.write(json.dumps(u) + '\n')
    except Exception:
        pass

def _run_batch(urls, nw, headless, t0, forced_model=None):
    # Prune against ALL known URLs (not just this batch) so single-URL runs don't
    # delete every other entry from the cache file.
    _prune_model_cache(ALL_URLS)

    buckets = [[] for _ in range(nw)]
    for i, u in enumerate(urls):
        buckets[i % nw].append(u)
    q = Queue()
    ps = [Process(target=worker, args=(i + 1, buckets[i], q, headless, forced_model)) for i in range(nw)]
    for p in ps:
        p.start()
        time.sleep(random.uniform(2.0, 4.0))  # stagger to prevent Chrome resource contention
    def _apply_cache(r):
        """Apply cache update from one result and atomically persist it."""
        cm = r.pop('cache_model', None)
        if cm is not None:
            _cache_model(r['url'], cm)
            _save_model_cache()  # atomic rename — safe to call after every result

    results = []
    while len(results) < len(urls):
        try:
            r = q.get(timeout=1)
            results.append(r)
            _apply_cache(r)
            if r: _append_incremental(r)
            n = len(r.get('units', []))
            site = r['url'].split('/')[2].replace('www.', '')
            bw = _fmt_bytes(r.get('bytes_used', 0))
            print(f"  {'✅' if n > 0 else '❌'} {len(results)}/{len(urls)} | {n:3d} units | "
                  f"{(time.time() - t0) / 60:.1f}m | {bw:>9} | {site} [{r.get('method', '?')}]", flush=True)
        except:
            if all(not p.is_alive() for p in ps):
                break
            continue
    # Drain any results that arrived after all processes exited
    while True:
        try:
            r = q.get_nowait()
            if r is None:
                continue
            results.append(r)
            _apply_cache(r)
            _append_incremental(r)
        except Exception:
            break
    for p in ps:
        p.join()
    # Guard: a worker can queue None on pathological exits — drop them first
    results = [r for r in results if r]
    # Safety net: if a worker process crashed hard it may not have queued all its URLs
    seen = {r['url'] for r in results}
    for url in urls:
        if url not in seen:
            results.append({'url': url, 'error': 'worker_died', 'units': [],
                            'timestamp': datetime.now().isoformat()})

    return results


def main():
    ap = argparse.ArgumentParser(description="Normal Layout Scraper v1.0")
    ap.add_argument('urls', nargs='*')
    ap.add_argument('--file', '-f')
    ap.add_argument('--model', '-m', type=int, choices=[3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17],
                    help='Force a specific model (3–12, 14). Auto-detected if omitted.')
    ap.add_argument('--workers', '-w', default='auto')
    ap.add_argument('--headless', action='store_true')
    ap.add_argument('--retries', type=int, default=2, help='How many times to retry failed URLs (default 2)')
    ap.add_argument('--retry-delay', type=int, default=30, help='Seconds to wait between retries (default 30s)')
    ap.add_argument('--all', action='store_true', help='Run all known URLs (auto-detect model)')
    ap.add_argument('--model3-all', action='store_true', help='Run all Model 3 (SPA hash-routing #/) URLs')
    ap.add_argument('--model4-all', action='store_true', help='Run all Model 4/5 (/floorplans auto-detect) URLs')
    ap.add_argument('--model5-all', action='store_true', help='Run all Model 4/5 (/floorplans auto-detect) URLs')
    ap.add_argument('--model8-all', action='store_true', help='Run all Model 8 (RRAC) URLs')
    ap.add_argument('--model9-all', action='store_true', help='Run all Model 9 (MAA) URLs')
    ap.add_argument('--model11-all', action='store_true', help='Run all Model 11 (Venterra Living) URLs')
    ap.add_argument('--model12-all', action='store_true', help='Run all Model 12 (MyResman portal) URLs')
    ap.add_argument('--model13-all', action='store_true',
                        help='Run all Model 13 URLs')
    ap.add_argument('--model14-all', action='store_true', help='Run all Model 14 (RealPage iframe widget) URLs')
    ap.add_argument('--model15-all', action='store_true',
                        help='Run all Model 15 (FloorPlansV3) URLs')
    ap.add_argument('--model17-all', action='store_true',
                        help='Run all Model 17 (Cortland) URLs')
    args = ap.parse_args()

    urls = list(args.urls)
    if args.file:
        with open(args.file) as f:
            urls += [l.strip() for l in f if l.strip() and not l.startswith('#')]
    if args.all:
        urls += ALL_URLS
    elif args.model3_all:
        urls = [u for u in ALL_URLS if detect_model(u) == 3]
    elif args.model4_all or args.model5_all:
        urls = [u for u in ALL_URLS if detect_model(u) is None]
    elif args.model8_all:
        urls = [u for u in ALL_URLS if any(d in u for d in ['marquisonevans', 'mqdeerfield', 'theparkatflowermound', 'reserveatkingwood'])]
    elif args.model9_all:
        urls = [u for u in ALL_URLS if 'maac.com' in u]
    elif args.model11_all:
        urls = [u for u in ALL_URLS if 'venterraliving.com' in u]
    elif args.model12_all:
        urls = [u for u in ALL_URLS if 'myresman.com' in u]
    elif args.model13_all:
        urls = [u for u in ALL_URLS if any(d in u for d in ['liveatcatalina','liveatwimbledon','liveatwindingcreek','sedonaparkapts','thehiddenoaks','thelenoxapartments','theparkatavanti','theparkatverona','villasatchaseoaks'])]
    elif args.model14_all:
        urls = [u for u in ALL_URLS if detect_model(u) == 14]
    elif args.model15_all:
        urls = [u for u in ALL_URLS if 'villasatwaterchase' in u]
    elif args.model17_all:
        urls = [u for u in ALL_URLS if 'cortland.com' in u]
    if not urls:
        urls = list(DEFAULT_URLS)

    # Deduplicate
    seen_u = set()
    urls = [u.strip() for u in urls if u.strip() and not (u.strip() in seen_u or seen_u.add(u.strip()))]

    # Worker count
    cpu_count = os.cpu_count() or 4
    if str(args.workers).lower() == 'auto' and sys.stdin.isatty():
        recommended = min(3, len(urls), cpu_count)
        print(f"\n💻 {cpu_count} CPU cores available.")
        print(f"   Recommended: {recommended}  |  Max sensible: {min(cpu_count, len(urls))}")
        while True:
            try:
                raw = input(f"\n   Workers [Enter for {recommended}]: ").strip()
                nw = int(raw) if raw else recommended
                if 1 <= nw <= 20:
                    break
            except ValueError:
                print("   Enter a valid integer.")
        nw = min(nw, len(urls))
    elif str(args.workers).lower() == 'auto':
        nw = min(cpu_count, 3, len(urls))
    else:
        nw = min(int(args.workers), len(urls))

    mode_tag = "headless" if args.headless else "headed"
    print(f"🏠 NORMAL LAYOUT SCRAPER v1.0  |  {len(urls)} URLs  |  {nw} workers  |  {mode_tag}\n")
    for u in urls:
        m = detect_model(u) or '?'
        print(f"  • [M{m}] {u}")
    print(flush=True)

    t0 = time.time()
    results = _run_batch(urls, nw, args.headless, t0, forced_model=args.model)
    all_results = list(results)

    # Retry loop — re-run failed URLs after a delay (lets anti-bot rate limits reset)
    for attempt in range(1, args.retries + 1):
        failed_urls = [r['url'] for r in all_results if not r.get('units')]
        if not failed_urls:
            break
        print(f"\n🔄 Retry {attempt}/{args.retries}: {len(failed_urls)} failed URLs — waiting {args.retry_delay}s for rate limits to reset...", flush=True)
        time.sleep(args.retry_delay)
        # Hybrid proxy mode: enable the standby proxy list for retry passes only
        if os.environ.get('PROXY_RETRY_ACTIVE') != '1' and os.path.exists(
                os.path.join(os.path.dirname(os.path.abspath(__file__)), 'proxy_list_retry.txt')):
            os.environ['PROXY_RETRY_ACTIVE'] = '1'
            print('🔀 Hybrid mode: enabling proxy list for retry passes', flush=True)
        retry_nw = min(nw, len(failed_urls))
        retry_results = _run_batch(failed_urls, retry_nw, args.headless, t0, forced_model=args.model)
        retry_map = {r['url']: r for r in retry_results}
        all_results = [retry_map.get(r['url'], r) for r in all_results]

    # Failure tracking
    history = _load_failure_history()
    history, critical = _update_failure_history(all_results, history)
    _save_failure_history(history)
    if critical:
        _send_notification(critical)

    # Summary
    all_units = [u for r in all_results for u in r.get('units', [])]
    print(f"\n{'=' * 55}")
    print(f"📊 {len(all_units)} total  |  "
          f"{sum(1 for r in all_results if r.get('units'))}/{len(urls)} OK  |  "
          f"{(time.time() - t0) / 60:.1f} min\n", flush=True)
    for r in all_results:
        site = r['url'].split('/')[2].replace('www.', '')
        model = detect_model(r['url'])
        print(f"  {'✅' if r.get('units') else '❌'} [M{model}] {site:<40} {len(r.get('units', [])):>5}  {r.get('method', '?')}")

    save(all_units)
    print("\n✅ Done!", flush=True)


if __name__ == '__main__':
    main()