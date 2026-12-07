"""Static application constants (no server data is hard-coded here)."""

APP_DISPLAY_NAME = "VPN Gate Manager"
APP_VERSION = "1.0.0"

#: Official VPN Gate public relay list API (CSV).
VPNGATE_API_URL = "https://www.vpngate.net/api/iphone/"

#: Plain-text "what is my IP" services, tried in order (all HTTPS).
PUBLIC_IP_SERVICES = (
    "https://api.ipify.org",
    "https://icanhazip.com",
    "https://ifconfig.me/ip",
)

OPENVPN_DOWNLOAD_URL = "https://openvpn.net/community-downloads/"

PRIVACY_NOTICE = (
    "VPN Gate relays are operated by volunteers. Operators may log your traffic "
    "and connection metadata, and nothing guarantees their honesty or uptime. "
    "Do not use these relays for sensitive activity, and prefer HTTPS everywhere."
)
