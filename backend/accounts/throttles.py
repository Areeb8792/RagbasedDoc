"""
Fail-safe rate limiting for global (anon/user) and scoped endpoints.

Ensures Redis outages, connection timeouts, memory exhaustion (OOM), or LRU key
eviction cannot crash requests with 500s or silently disable authentication
brute-force protections.
"""
import logging
import sys
import threading
from django.conf import settings
from django.core.cache.backends.locmem import LocMemCache
from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle, UserRateThrottle

logger = logging.getLogger(__name__)

_EMERGENCY_LOCK = threading.Lock()
_EMERGENCY_CACHE = LocMemCache(
    'morpheus-emergency-throttle',
    {'OPTIONS': {'MAX_ENTRIES': 5000}},
)
_LAST_ALERT_KEY = 'morpheus:throttle_redis_degraded_alert'


def clear_emergency_throttle_cache() -> None:
    """Clears the process-local emergency throttle cache (intended for test setup)."""
    with _EMERGENCY_LOCK:
        _EMERGENCY_CACHE.clear()


class _ResilientThrottleMixin:
    """
    Shared fail-safe throttling behavior:
    - Enforces primary distributed cache (Redis in production).
    - Simultaneously tracks and falls back to a bounded local LocMemCache bucket on
      cache exceptions or key evictions (`EMERGENCY_THROTTLE_ALWAYS_ENFORCE`).
    - Never returns True silently (never fails open) when Redis errors out.
    """

    def _record_degraded_event(self, request, reason: str) -> None:
        scope_label = getattr(self, 'scope', None) or self.__class__.__name__
        logger.error(
            "[THROTTLE] Primary cache unavailable for scope=%s (%s); enforcing emergency local throttle.",
            scope_label,
            reason,
        )
        with _EMERGENCY_LOCK:
            already_logged = _EMERGENCY_CACHE.get(_LAST_ALERT_KEY)
            if not already_logged:
                _EMERGENCY_CACHE.set(_LAST_ALERT_KEY, True, timeout=60)
                try:
                    from accounts.views import get_client_ip
                    from audit.services import log_audit_event

                    user_obj = getattr(request, 'user', None)
                    log_audit_event(
                        actor=user_obj if getattr(user_obj, 'is_authenticated', False) else None,
                        action='throttle_backend_degraded',
                        target_type='RateLimit',
                        target_id=str(scope_label)[:64],
                        metadata={'scope': str(scope_label), 'reason': reason[:120]},
                        ip_address=get_client_ip(request) or None,
                    )
                except Exception:
                    pass

    def _check_local_emergency_bucket(self, key: str, now: float) -> bool:
        emergency_key = f"emg:{key}"
        with _EMERGENCY_LOCK:
            history = list(_EMERGENCY_CACHE.get(emergency_key, []))
            cutoff = now - self.duration
            history = [ts for ts in history if ts > cutoff]
            if len(history) >= self.num_requests:
                _EMERGENCY_CACHE.set(emergency_key, history, timeout=self.duration)
                self.history = history
                return False
            history.insert(0, now)
            _EMERGENCY_CACHE.set(emergency_key, history, timeout=self.duration)
            self.history = history
            return True

    def _evaluate_resilient_bucket(self, request) -> bool:
        self.key = self.get_cache_key(request, getattr(self, '_current_view', None))
        if self.key is None:
            return True

        self.now = self.timer()
        enforce_local_floor = getattr(
            settings,
            'EMERGENCY_THROTTLE_ALWAYS_ENFORCE',
            not ('test' in sys.argv or 'pytest' in sys.modules),
        )

        primary_allowed = True
        primary_ok = False
        try:
            self.history = list(self.cache.get(self.key, []))
            while self.history and self.history[-1] <= self.now - self.duration:
                self.history.pop()
            if len(self.history) >= self.num_requests:
                primary_allowed = False
            else:
                self.history.insert(0, self.now)
                self.cache.set(self.key, self.history, self.duration)
                primary_allowed = True
            primary_ok = True
        except Exception as exc:
            self._record_degraded_event(request, type(exc).__name__)
            primary_allowed = True

        if not primary_ok or enforce_local_floor:
            local_allowed = self._check_local_emergency_bucket(self.key, self.now)
            if not primary_allowed or not local_allowed:
                if primary_ok and primary_allowed and not local_allowed:
                    self._record_degraded_event(request, 'cache_eviction_floor_triggered')
                return False
            return True

        return primary_allowed


class ResilientAnonRateThrottle(_ResilientThrottleMixin, AnonRateThrottle):
    def allow_request(self, request, view):
        if getattr(request, 'user', None) and request.user.is_authenticated:
            return True
        if self.rate is None:
            return True
        self._current_view = view
        return self._evaluate_resilient_bucket(request)


class ResilientUserRateThrottle(_ResilientThrottleMixin, UserRateThrottle):
    def allow_request(self, request, view):
        if self.rate is None:
            return True
        self._current_view = view
        return self._evaluate_resilient_bucket(request)


class ResilientScopedRateThrottle(_ResilientThrottleMixin, ScopedRateThrottle):
    def allow_request(self, request, view):
        if request.method == 'OPTIONS':
            return True
        self.scope = getattr(view, self.scope_attr, None)
        if not self.scope:
            return True
        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)
        if self.num_requests is None:
            return True
        self._current_view = view
        return self._evaluate_resilient_bucket(request)
