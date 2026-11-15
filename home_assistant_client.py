"""Shared, bounded HA state cache and a persistent HTTP connection.

Only GET state reads are supported. Failed reads never return an old state.
"""
import copy
from datetime import datetime, timezone
import http.client
import json
import socket
import threading
import time
from urllib.parse import quote, urlsplit


class HomeAssistantClient:
    def __init__(self, timeout=5, clock=time.monotonic):
        self.timeout = timeout
        self.clock = clock
        self._lock = threading.Lock()
        self._source = None
        self._connection = None
        self._cache = {}

    def _close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _fetch(self, url, token, entity):
        address = urlsplit(url)
        if (address.scheme not in ('http', 'https') or not address.hostname
                or address.username is not None or address.password is not None
                or address.query or address.fragment):
            raise ValueError('Invalid Home Assistant URL')
        path = address.path.rstrip('/') + '/api/states/' + quote(entity, safe='')
        for attempt in range(2):
            reused = self._connection is not None
            if self._connection is None:
                cls = (http.client.HTTPSConnection if address.scheme == 'https'
                       else http.client.HTTPConnection)
                self._connection = cls(address.hostname, address.port, timeout=self.timeout)
            try:
                self._connection.request('GET', path, headers={
                    'Authorization': 'Bearer ' + token,
                    'Accept': 'application/json',
                })
                response = self._connection.getresponse()
                body = response.read(1024 * 1024 + 1)
                status = response.status
                if len(body) > 1024 * 1024:
                    raise ValueError('Home Assistant response too large')
                if response.will_close:
                    self._close()
                if status != 200:
                    message = {401: 'Authentication failed', 404: 'Entity not found'}.get(
                        status, 'Home Assistant HTTP ' + str(status))
                    raise ValueError(message)
                payload = json.loads(body)
                if not isinstance(payload, dict) or 'state' not in payload:
                    raise ValueError('Invalid Home Assistant state response')
                if not isinstance(payload.get('attributes', {}), dict):
                    raise ValueError('Invalid Home Assistant state attributes')
                return payload
            except (socket.timeout, TimeoutError):
                self._close()
                raise
            except (OSError, http.client.HTTPException):
                self._close()
                # Retry an idempotent read once when an idle keep-alive socket
                # was closed by HA. Do not retry timeouts or HTTP error statuses.
                if not reused or attempt:
                    raise
            except Exception:
                self._close()
                raise

    def read(self, url, token, entity, max_age=5, force=False):
        url = str(url or '').strip().rstrip('/')
        entity = str(entity or '').strip()
        result = dict(configured=bool(url and token and entity), connected=False,
                      entity=entity or None, state=None, attributes={}, error=None)
        # One lock both coalesces concurrent reads and protects HTTPConnection,
        # which cannot be shared concurrently by the API and background threads.
        with self._lock:
            source = (url, token)
            if source != self._source:
                self._close()
                self._cache.clear()
                self._source = source
            if not result['configured']:
                return result
            cached = self._cache.get(entity)
            if cached is not None and not force:
                checked, previous = cached
                ttl = max_age if previous['connected'] else min(max_age, 5)
                if self.clock() - checked < ttl:
                    return copy.deepcopy(previous)
            try:
                payload = self._fetch(url, token, entity)
                result.update(connected=True, state=payload['state'],
                              attributes=payload.get('attributes', {}),
                              last_reported=payload.get('last_reported'),
                              last_updated=payload.get('last_updated'),
                              checked_at=datetime.now(timezone.utc).isoformat())
            except Exception as error:
                result['error'] = str(error)
            if len(self._cache) >= 64 and entity not in self._cache:
                self._cache.clear()
            self._cache[entity] = (self.clock(), copy.deepcopy(result))
            return result

    def close(self):
        with self._lock:
            self._close()
            self._cache.clear()
