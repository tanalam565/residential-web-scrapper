# apify/actor-python-selenium ships Python, the Apify SDK, Google Chrome, and
# ChromeDriver preinstalled — exactly the stack unit_crawler.py / engrain_harvester.py
# need, since SeleniumBase drives the same Chrome + chromedriver underneath.
FROM apify/actor-python-selenium:3.13

# Install Python deps in their own layer so code edits don't invalidate the cache.
COPY --chown=myuser:myuser requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the scraper (bulk_executor.py, unit_crawler.py, engrain_harvester.py,
# crawler_helpers.py, proxy_handler.py, asset_mapper.py, site_urls.py, main.py).
# proxy_list.txt and the *_history.json / *_cache.json state files are deliberately
# excluded via .dockerignore — they're supplied at runtime via Actor input / the
# Key-Value Store instead of being baked into the image.
COPY --chown=myuser:myuser . ./

CMD ["python3", "main.py"]