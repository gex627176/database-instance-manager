import ipaddress

from django.conf import settings
from django.core.exceptions import ValidationError


def validate_instance_host(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ValidationError("请使用 IPv4 或 IPv6 地址，不支持域名。") from exc
    if not any(address in ipaddress.ip_network(network.strip())
               for network in settings.INSTANCE_ALLOWED_NETWORKS):
        raise ValidationError("实例地址不在允许的网段内。")
