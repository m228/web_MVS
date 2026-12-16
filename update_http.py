"""HTTP for release assets. Reuse Windows' proxy routing decision for the Gitea gateway."""
import os
import threading
import time
import urllib.request
from urllib.parse import urlsplit


GATEWAY = "https://176.108.253.66/updates"
_HOST = urlsplit(GATEWAY).netloc
_lock = threading.Lock()
_route = None


def _registry_revision():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
        return winreg.QueryInfoKey(key)[2]


class _GatewayProxy(urllib.request.ProxyHandler):
    def __init__(self, proxies, bypass):
        self.bypass = bypass
        super().__init__(proxies)

    def proxy_open(self, request, proxy, scheme):
        if request.type != "https" or request.host != _HOST:
            return super().proxy_open(request, proxy, scheme)
        if self.bypass:
            return None
        # Authenticated and unusual forward proxies keep urllib's native authentication flow.
        route = urlsplit(proxy)
        if route.scheme not in ("http", "https") or route.username is not None or not route.netloc:
            return super().proxy_open(request, proxy, scheme)
        request.set_proxy(route.netloc, route.scheme)
        return None


def urlopen(request, timeout):
    global _route
    url = request if isinstance(request, str) else request.full_url
    if os.name != "nt" or not url.startswith(GATEWAY + "/") or urllib.request.getproxies_environment():
        return urllib.request.urlopen(request, timeout=timeout)
    # Windows resolves reverse DNS to evaluate its bypass list. Calling it for each 256 KiB range
    # can add 10s per block. Invalidate the decision on either a settings change or the TTL.
    proxies = urllib.request.getproxies()
    if "https" not in proxies:
        return urllib.request.urlopen(request, timeout=timeout)
    try:
        key = (tuple(sorted(proxies.items())), _registry_revision())
    except OSError:
        return urllib.request.urlopen(request, timeout=timeout)
    with _lock:
        if not _route or _route[0] != key or time.monotonic() >= _route[1]:
            bypass = urllib.request.proxy_bypass(_HOST)
            opener = urllib.request.build_opener(_GatewayProxy(proxies, bypass))
            _route = (key, time.monotonic() + 300, opener)
        opener = _route[2]
    return opener.open(request, timeout=timeout)
