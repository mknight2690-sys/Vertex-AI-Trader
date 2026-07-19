"""HTTP transport that bypasses Cloudflare using curl_cffi chrome impersonation."""
from __future__ import annotations

from typing import Any

try:
    from curl_cffi import requests as creq

    _HAS_CURL = True
except Exception:  # pragma: no cover
    import requests as creq  # type: ignore

    _HAS_CURL = False

# Order matters: some BloFin paths are WAF-sensitive to UA fingerprint.
_IMPERSONATE_CANDIDATES = ("chrome110", "safari17_0", "chrome120", "chrome124")


class CloudflareSession:
    def __init__(self) -> None:
        self._impersonate = _IMPERSONATE_CANDIDATES[0]
        self._headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://blofin.com",
            "Referer": "https://blofin.com/",
        }

    def request(self, method: str, url: str, headers=None, json=None, timeout=30.0, proxies=None, **kwargs):
        merged = dict(self._headers)
        if headers:
            merged.update(headers)
        last_err = None
        imps = _IMPERSONATE_CANDIDATES if _HAS_CURL else (None,)
        for imp in imps:
            opts: dict[str, Any] = {
                "method": method,
                "url": url,
                "headers": merged,
                "timeout": timeout,
            }
            if json is not None:
                opts["json"] = json
            if proxies:
                opts["proxies"] = proxies
            if _HAS_CURL and imp:
                opts["impersonate"] = imp
            try:
                resp = creq.request(**opts)
                # Cloudflare HTML challenge / block
                text_prefix = (getattr(resp, "text", "") or "")[:32].lower()
                if getattr(resp, "status_code", 0) == 403 and "<!doctype html" in text_prefix:
                    last_err = RuntimeError(f"cf_403 with {imp}")
                    continue
                if _HAS_CURL and imp:
                    self._impersonate = imp
                return resp
            except Exception as exc:
                last_err = exc
                continue
        if last_err:
            raise last_err
        raise RuntimeError("request failed")

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)


def patch_official_client_session(client) -> bool:
    """Replace requests.Session on an official Blofin client with curl_cffi."""
    try:
        client.session = CloudflareSession()
        return True
    except Exception:
        return False
