"""
Throttles for the mobile health API.
"""

from rest_framework.throttling import AnonRateThrottle


class MobileHealthThrottle(AnonRateThrottle):
    """
    Per-IP flood guard for the open health endpoint. It has its own scope, so
    it neither shares a bucket with the other throttles nor needs a rate in the
    global DRF settings.
    """

    scope = "mobile_health"
    rate = "30/min"
