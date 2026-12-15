"""Shared channel profile and address policy. No DNS or process actions."""

import ipaddress
from .models import ConfigWrite, NUMERIC_HOST
from .settings import Settings


class ProfileViolation(Exception):
    """The binding is outside the permitted local test range."""


class InvalidConfiguration(Exception):
    """The combined request violates configuration or deployment policy."""


def enforce_profile(settings: Settings, config: ConfigWrite, port: int) -> None:
    """Apply environment policies without making outbound connections."""
    local = settings.profile == "local"
    if local and (
        not config.bind_host.is_loopback
        or not 12020 <= port <= 12029
        or any(
            not ipaddress.IPv4Network(cidr).subnet_of(
                ipaddress.IPv4Network("127.0.0.0/8")
            )
            for cidr in config.allowed_cidrs
        )
    ):
        raise ProfileViolation
    if config.mode == "caller":
        try:
            ip = ipaddress.IPv4Address(config.remote_host)
        except ipaddress.AddressValueError:
            if NUMERIC_HOST.fullmatch(config.remote_host.removesuffix(".")):
                raise InvalidConfiguration from None
            ip = None
        if local:
            if ip is None or not ip.is_loopback:
                raise InvalidConfiguration
        elif not settings.caller_egress or (
            ip is not None
            and (
                ip.is_unspecified
                or ip.is_multicast
                or ip.is_link_local
                or ip.is_reserved
                or not any(ip in network for network in settings.caller_egress)
            )
        ):
            raise InvalidConfiguration
