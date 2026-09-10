#!/usr/bin/env python3
"""
network_proxy.py — Load-balanced proxy rotation with local tunnel authentication.

How it works (no MV2 extension needed):
  1. ProxyPool assigns the least-used proxy to each worker.
  2. ProxyTunnel starts a local TCP server on 127.0.0.1:PORT.
  3. Chrome connects to --proxy-server=127.0.0.1:PORT (no credentials needed).
  4. Tunnel injects Proxy-Authorization and forwards traffic to the upstream proxy.

── proxy_list.txt format (one proxy per line) ────────────────────────────────────
Paste your Decodo HTTPS endpoint URLs exactly as provided, one per line.
Do NOT include a session ID — the code generates a fresh one per URL automatically.

  https://user-USERNAME:PASSWORD@gate.decodo.com:10001

Lines starting with # are ignored.
Add as many lines as you have endpoint slots (e.g. 10 lines for 10 workers).

── Session renewal ─────────────────────────────────────────────────────────────
ProxyPool tracks per-session age and exposes needs_renewal() so workers can
proactively rotate to a fresh sticky-session IP before the provider TTL fires.
SESSION_TTL defaults to 570 s (renew 30 s before a 10-min provider window).
"""

import asyncio, base64, json, os, re, socket as _socket, socketserver, threading, time
from collections import defaultdict
from urllib.parse import urlparse

_DIR        = os.path.dirname(os.path.abspath(__file__))
PROXY_FILE  = os.path.join(_DIR, 'proxy_list.txt')
STATS_FILE  = os.path.join(_DIR, 'proxy_stats.json')


# ── Proxy config loader ───────────────────────────────────────────────────────

def _parse_proxies(lines: list[str]) -> list[dict]:
    """
    Parse proxy lines from proxy_list.txt.
    Accepts both one-per-line and single-line JSON-array formats:
        host:port:username:password
        https://username:password@host:port
        [https://...10001,https://...10002,...,https://...10010]
    """
    # Filter comment/blank lines, then join and re-split on URL boundaries.
    # Handles three formats:
    #   one-per-line:          https://user:pass@host:10001\nhttps://...
    #   comma-separated array: [https://...10001,https://...10002,...]
    #   space-separated:       https://...10001 https://...10002
    content = ' '.join(
        l.strip() for l in lines
        if l.strip() and not l.strip().startswith('#')
    )
    content = content.strip().lstrip('[').rstrip(']').strip()

    # Split on any comma/whitespace boundary that is followed by a URL or host:port
    entries = re.split(r'[,\s]+(?=https?://|[a-zA-Z0-9._-]+:\d+:)', content)

    proxies = []
    for raw in entries:
        raw = raw.strip().strip('"\'').rstrip(',').strip()
        if not raw:
            continue
        if '://' in raw:
            p    = urlparse(raw)
            host = p.hostname or ''
            port = str(p.port or 10001)
            user = p.username or ''
            pw   = p.password or ''
        else:
            parts = raw.split(':')
            if len(parts) != 4:
                print(f'⚠️  Skipping malformed proxy line: {raw}')
                continue
            host, port, user, pw = parts
        if not host or not user:
            print(f'⚠️  Skipping unparseable proxy: {raw}')
            continue
        key = f'{host}:{port}:{user}:{pw}'
        proxies.append({'host': host, 'port': port, 'user': user, 'pass': pw, 'key': key})
    return proxies


# ── Local threaded tunnel ─────────────────────────────────────────────────────

class ProxyTunnel:
    """
    Transparent HTTP/CONNECT tunnel using blocking sockets + threads.

    Chrome uses --proxy-server=127.0.0.1:<local_port> with no credentials.
    The tunnel injects Proxy-Authorization and forwards to the real upstream proxy.
    Uses a ThreadingTCPServer (blocking I/O) instead of asyncio to avoid macOS
    event-loop DNS hang issues with outbound connections to proxy endpoints.

    Usage:
        tunnel = ProxyTunnel('gate.yourprovider.com', 10001, 'user', 'pass')
        port = tunnel.start()
        driver = make_driver(proxy_port=port)
        ...
        tunnel.stop()
    """

    # How long (seconds) a resolved IP is trusted before re-resolving on next failure
    _IP_TTL = 300

    def __init__(self, host: str, port: int, username: str, password: str,
                 local_port: int = 0):
        self._hostname      = host          # original hostname, kept for re-resolution
        self.upstream_port  = int(port)
        self.auth_header    = (
            'Proxy-Authorization: Basic '
            + base64.b64encode(f'{username}:{password}'.encode()).decode()
            + '\r\n'
        ).encode()
        self._requested_port = local_port
        self.local_port      = 0
        self._server: socketserver.TCPServer | None = None
        self._thread: threading.Thread | None       = None
        self._ip_lock        = threading.Lock()
        self._ip_resolved_at = 0.0
        # Resolve now in the calling thread (main process) where DNS is not serialized.
        self.upstream_host   = self._resolve_ip()

    def _resolve_ip(self) -> str:
        """
        Resolve proxy hostname → first IP that actually accepts a TCP connection
        on the upstream port (within 3 s per IP).  Falls back to the raw hostname
        if no IP connects.

        Decodo/load-balanced proxies return 10–14 IPs; only a subset serve proxy
        traffic on port 10001–10010.  Taking [0] blindly picks a CDN/anycast IP
        that times out — this probe-first approach avoids that stall.

        DNS lookup is threaded (5 s timeout) because macOS serialises getaddrinfo
        across all threads, causing 40-second hangs inside daemon-thread handlers.
        """
        ips: list[str] = []

        def _dns():
            try:
                addrs = _socket.getaddrinfo(self._hostname, self.upstream_port,
                                            _socket.AF_INET)
                # de-dup while preserving order
                seen: set[str] = set()
                for a in addrs:
                    ip = a[4][0]
                    if ip not in seen:
                        seen.add(ip)
                        ips.append(ip)
            except Exception:
                pass

        t = threading.Thread(target=_dns, daemon=True)
        t.start()
        t.join(timeout=5)

        if not ips:
            self._ip_resolved_at = time.time()
            return self._hostname

        # Probe each IP; return the first one that accepts a TCP connection.
        for ip in ips:
            try:
                s = _socket.create_connection((ip, self.upstream_port), timeout=3)
                s.close()
                self._ip_resolved_at = time.time()
                return ip
            except OSError:
                continue

        # All IPs failed TCP probe — fall back to hostname (let kernel retry)
        self._ip_resolved_at = time.time()
        return self._hostname

    def _get_upstream_ip(self) -> str:
        """Return cached IP; re-resolve if TTL expired (load-balancer rotation)."""
        with self._ip_lock:
            if time.time() - self._ip_resolved_at > self._IP_TTL:
                self.upstream_host = self._resolve_ip()
            return self.upstream_host

    def start(self) -> int:
        """Start the tunnel in a background daemon thread. Returns local port."""
        tunnel = self

        class _Handler(socketserver.BaseRequestHandler):
            def handle(self):
                client   = self.request
                upstream = None
                try:
                    client.settimeout(15)
                    raw = client.recv(65536)
                    if not raw:
                        return
                    headers, sep, body = raw.partition(b'\r\n\r\n')
                    if not sep:
                        return
                    block = headers + b'\r\n' + tunnel.auth_header + b'\r\n' + body

                    ip = tunnel._get_upstream_ip()
                    try:
                        upstream = _socket.create_connection(
                            (ip, tunnel.upstream_port), timeout=15)
                    except OSError:
                        # IP may have rotated (load balancer); force re-resolve once
                        with tunnel._ip_lock:
                            tunnel.upstream_host   = tunnel._resolve_ip()
                            tunnel._ip_resolved_at = time.time()
                        upstream = _socket.create_connection(
                            (tunnel.upstream_host, tunnel.upstream_port), timeout=15)

                    upstream.sendall(block)

                    stop = threading.Event()

                    def _pipe(src, dst):
                        try:
                            src.settimeout(2)
                            while not stop.is_set():
                                try:
                                    data = src.recv(65536)
                                except _socket.timeout:
                                    continue
                                if not data:
                                    break
                                dst.sendall(data)
                        except Exception:
                            pass
                        finally:
                            stop.set()

                    t = threading.Thread(target=_pipe, args=(upstream, client), daemon=True)
                    t.start()
                    _pipe(client, upstream)
                    t.join(timeout=5)
                except Exception:
                    pass
                finally:
                    try:
                        if upstream:
                            upstream.close()
                    except Exception:
                        pass

        class _Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        ready = threading.Event()
        err_box: list[Exception] = []

        def _run():
            try:
                srv = _Server(('127.0.0.1', self._requested_port), _Handler)
                self._server = srv
                self.local_port = srv.server_address[1]
            except Exception as e:
                err_box.append(e)
            finally:
                ready.set()
            if self._server:
                self._server.serve_forever()

        self._thread = threading.Thread(target=_run, daemon=True, name='proxy-tunnel')
        self._thread.start()
        ready.wait(timeout=5)
        if err_box:
            raise RuntimeError(f'ProxyTunnel failed to start: {err_box[0]}')
        if not self._server:
            raise RuntimeError('ProxyTunnel timed out on startup')
        return self.local_port

    def renew_credentials(self, new_user: str, new_pass: str):
        """Swap proxy credentials in-place (safe to call between URL navigations)."""
        self.auth_header = (
            'Proxy-Authorization: Basic '
            + base64.b64encode(f'{new_user}:{new_pass}'.encode()).decode()
            + '\r\n'
        ).encode()

    def stop(self):
        """Shut down the TCP server."""
        if self._server:
            try:
                self._server.shutdown()
            except Exception:
                pass
            self._server = None


# ── ProxyPool ─────────────────────────────────────────────────────────────────

import threading as _threading



class ProxyPool:
    """
    Thread-safe proxy pool with least-bandwidth-first assignment and
    automatic sticky-session renewal.

    Usage (per scraper worker):
        pool        = ProxyPool()
        proxy       = pool.proxies[wid % len(pool.proxies)] if pool.proxies else None
        tunnel_port = pool.open_tunnel(proxy)
        driver      = make_driver(proxy_port=tunnel_port)
        ...
        # Before each URL:
        if pool.needs_renewal(proxy):
            pool.renew_session(proxy)
            driver.quit(); driver = make_driver(proxy_port=tunnel_port)
        ...
        pool.close_tunnel(proxy)
        pool.save()
    """

    # Renew 30 s before the provider's 10-min sticky window expires
    SESSION_TTL = 570

    def __init__(self):
        self._lock            = _threading.Lock()
        self._tunnels:        dict[str, ProxyTunnel] = {}
        self._session_starts: dict[str, float]       = {}
        self.proxies = self._load_proxies()
        stats = self._load_stats()
        self.proxy_bw    = defaultdict(int,   stats.get('proxy_bw',    {}))
        self.url_history = defaultdict(float, stats.get('url_history', {}))
        self.url_counts  = defaultdict(int,   stats.get('url_counts',  {}))

    # ── Loaders ───────────────────────────────────────────────────────────────

    def _load_proxies(self) -> list[dict]:
        path = PROXY_FILE
        if not os.path.exists(path):
            # Hybrid mode: main.py stages the proxy list as proxy_list_retry.txt.
            # The scrapers set PROXY_RETRY_ACTIVE=1 before spawning retry-pass
            # workers, so pass 1 runs direct and only retries use the proxy.
            retry_file = os.path.join(_DIR, 'proxy_list_retry.txt')
            if os.environ.get('PROXY_RETRY_ACTIVE') == '1' and os.path.exists(retry_file):
                path = retry_file
            else:
                print('⚠️  proxy_list.txt not found — running without proxies')
                return []
        with open(path) as f:
            proxies = _parse_proxies(f.readlines())
        print(f'🔌 Loaded {len(proxies)} proxies from {os.path.basename(path)}')
        return proxies

    def _load_stats(self) -> dict:
        if os.path.exists(STATS_FILE):
            try:
                with open(STATS_FILE) as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    # ── Public API ────────────────────────────────────────────────────────────

    def get_proxy(self) -> dict | None:
        """Return the proxy with the lowest cumulative bandwidth this session."""
        if not self.proxies:
            return None
        with self._lock:
            return min(self.proxies, key=lambda p: self.proxy_bw[p['key']])

    def open_tunnel(self, proxy: dict | None) -> int | None:
        """
        Start a local TCP tunnel for this proxy and return the local port.
        Uses the plain proxy username — Decodo sticky sessions are port-based.
        """
        if proxy is None:
            return None
        key  = proxy['key']
        with self._lock:
            if key not in self._tunnels:
                t = ProxyTunnel(proxy['host'], proxy['port'], proxy['user'], proxy['pass'])
                t.start()
                self._tunnels[key]        = t
                self._session_starts[key] = time.time()
            return self._tunnels[key].local_port

    def close_tunnel(self, proxy: dict | None):
        """Stop the tunnel for this proxy (call when the worker is done)."""
        if proxy is None:
            return
        key = proxy['key']
        with self._lock:
            t = self._tunnels.pop(key, None)
            self._session_starts.pop(key, None)
        if t:
            t.stop()

    def renew_session(self, proxy: dict | None):
        """
        Reset the session timer for this proxy.
        Decodo sessions are port-based; the caller should restart the browser
        to get a fresh connection (and thus a new IP) on the same port.
        """
        if proxy is None:
            return
        key = proxy['key']
        with self._lock:
            self._session_starts[key] = time.time()

    def needs_renewal(self, proxy: dict | None) -> bool:
        """True when the sticky session has < 60 s left before the provider drops it."""
        if proxy is None:
            return False
        start = self._session_starts.get(proxy['key'], 0)
        return start > 0 and (time.time() - start) >= (self.SESSION_TTL - 60)

    def seconds_remaining(self, proxy: dict | None) -> float:
        if proxy is None:
            return float('inf')
        start = self._session_starts.get(proxy['key'], 0)
        return max(0.0, self.SESSION_TTL - (time.time() - start))

    def record(self, proxy: dict | None, url: str, bytes_used: int):
        """Record bytes used for a URL on a given proxy."""
        if proxy is None or bytes_used <= 0:
            return
        with self._lock:
            key  = proxy['key']
            self.proxy_bw[key] += bytes_used
            n    = self.url_counts[url]
            prev = self.url_history[url]
            self.url_history[url] = (prev * n + bytes_used) / (n + 1)
            self.url_counts[url]  = n + 1

    def save(self):
        """Persist bandwidth stats to proxy_stats.json."""
        with self._lock:
            data = {
                'proxy_bw':    dict(self.proxy_bw),
                'url_history': dict(self.url_history),
                'url_counts':  dict(self.url_counts),
            }
        with open(STATS_FILE, 'w') as f:
            json.dump(data, f, indent=2)

    def reset_session_bw(self):
        """Reset per-session bandwidth counters (call at start of each run)."""
        with self._lock:
            self.proxy_bw = defaultdict(int)

    def report(self):
        """Print bandwidth usage per proxy this session."""
        if not self.proxies:
            return
        print('\n📊 Proxy bandwidth this session:')
        for p in sorted(self.proxies, key=lambda p: -self.proxy_bw[p['key']]):
            mb    = self.proxy_bw[p['key']] / (1024 * 1024)
            label = f"{p['host']}:{p['port']}  {p['user'][:30]}"
            print(f"  {label:<50} {mb:6.1f} MB")

    def top_urls_by_bandwidth(self, n: int = 20):
        """Print top N URLs by historical average bandwidth."""
        if not self.url_history:
            print('No URL bandwidth history yet.')
            return
        print(f'\n📈 Top {n} URLs by avg bandwidth:')
        ranked = sorted(self.url_history.items(), key=lambda x: -x[1])[:n]
        for url, avg_bytes in ranked:
            mb    = avg_bytes / (1024 * 1024)
            count = self.url_counts.get(url, 0)
            print(f'  {mb:6.2f} MB  (n={count:3d})  {url}')

    def __len__(self) -> int:
        return len(self.proxies)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    pool = ProxyPool()
    if pool.proxies:
        print(f'\n📋 {len(pool.proxies)} proxies loaded:')
        for i, p in enumerate(pool.proxies, 1):
            print(f'  {i:2d}. {p["host"]}:{p["port"]}  user={p["user"]}')
    pool.top_urls_by_bandwidth()