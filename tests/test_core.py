"""Unit tests for the non-GUI logic.  Run:  python -m unittest discover -s tests -v

The CSV fixture below is synthetic test data that exercises the parser; the
application itself never contains hard-coded servers.
"""
import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.ovpn_config import ConfigError, describe_config, sanitize_config  # noqa: E402
from core.ping_manager import build_ping_command, parse_ping_output  # noqa: E402
from core.server_model import PingStatus  # noqa: E402
from core.server_selector import Strategy, find_best, rank  # noqa: E402
from core.vpngate_api import ApiError, parse_servers  # noqa: E402
from utils.formatting import format_bytes, format_uptime  # noqa: E402

OVPN = """client
dev tun
proto tcp
remote 8.8.4.4 443
cipher AES-128-CBC
auth SHA1
resolv-retry infinite
nobind
persist-key
persist-tun
up "/bin/sh -c 'touch /tmp/pwned'"
script-security 2
plugin /tmp/evil.so
log /tmp/x
verb 5
<ca>
-----BEGIN CERTIFICATE-----
MIIBsTCCAVegAwIBAgIJAJ
-----END CERTIFICATE-----
</ca>
<evil>
rm -rf /
</evil>
"""


def _csv(rows: list[str]) -> str:
    header = ("#HostName,IP,Score,Ping,Speed,CountryLong,CountryShort,NumVpnSessions,Uptime,"
              "TotalUsers,TotalTraffic,LogType,Operator,Message,OpenVPN_ConfigData_Base64")
    return "*vpn_servers\n" + header + "\n" + "\n".join(rows) + "\n*\n"


def _row(ip="8.8.4.4", ping="12", cfg=None) -> str:
    cfg_b64 = base64.b64encode((cfg or OVPN).encode()).decode()
    return f"vpn1,{ip},1000,{ping},95000000,Japan,JP,10,86400000,500,123456789,2weeks,Op,msg,{cfg_b64}"


class ApiParsingTests(unittest.TestCase):
    def test_parses_valid_record(self):
        result = parse_servers(_csv([_row()]))
        self.assertEqual(len(result.servers), 1)
        s = result.servers[0]
        self.assertEqual((s.ip, s.country_code, s.reported_ping), ("8.8.4.4", "JP", 12))
        self.assertAlmostEqual(s.speed_mbps, 95.0)
        self.assertIn("remote 8.8.4.4 443", s.config)

    def test_skips_malformed_records(self):
        rows = [_row(), "garbage,line", _row(ip="not-an-ip"), _row(ip="10.0.0.1"),
                "h,1.1.1.1,1,1,1,X,XX,1,1,1,1,l,o,m,@@@notbase64@@@"]
        result = parse_servers(_csv(rows))
        self.assertEqual(len(result.servers), 1)
        self.assertEqual(result.skipped, 4)

    def test_invalid_ping_dash(self):
        result = parse_servers(_csv([_row(ping="-")]))
        self.assertIsNone(result.servers[0].reported_ping)

    def test_html_response_rejected(self):
        with self.assertRaises(ApiError):
            parse_servers("<html><body>Service unavailable</body></html>")


class SanitizerTests(unittest.TestCase):
    def test_dangerous_directives_removed(self):
        cfg = sanitize_config(OVPN)
        text = cfg.text
        for bad in ("pwned", "plugin", "log /tmp", "script-security 2", "evil", "rm -rf", "verb 5"):
            self.assertNotIn(bad, text)
        self.assertIn("remote 8.8.4.4 443", text)
        self.assertIn("<ca>", text)
        self.assertIn("script-security 1", text)
        self.assertIn("redirect-gateway def1", text)
        self.assertIn("up", cfg.removed)
        self.assertIn("plugin", cfg.removed)

    def test_requires_remote_and_ca(self):
        with self.assertRaises(ConfigError):
            sanitize_config("client\ndev tun\n<ca>\nAAAA\n</ca>\n")
        with self.assertRaises(ConfigError):
            sanitize_config("client\nremote 1.2.3.4 443\n")

    def test_describe(self):
        info = describe_config(OVPN)
        self.assertEqual(info.tcp_port, 443)
        self.assertEqual(info.summary, "TCP 443")


class CipherNegotiationTests(unittest.TestCase):
    """Older VPN Gate relays run OpenVPN versions that do not support NCP cipher
    negotiation.  The sanitised config must pin an explicit ``data-ciphers-fallback``
    (and offer the legacy CBC ciphers) so the client can agree on a cipher."""

    BASE = (
        "client\ndev tun\nproto udp\nremote 1.2.3.4 1194\n{auth}\n"
        "<ca>\n-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n</ca>\n"
    )

    def test_modern_client_sets_fallback_and_legacy_ciphers(self):
        cfg = sanitize_config(self.BASE.format(auth="cipher AES-256-CBC"), supports_data_ciphers=True)
        self.assertIn("data-ciphers-fallback AES-256-CBC", cfg.text)
        # Legacy CBC ciphers are offered so old relays can fall back to them.
        self.assertIn("AES-256-CBC:AES-128-CBC:BF-CBC", cfg.text)
        # The deprecated `cipher` directive must be dropped for OpenVPN 2.5+.
        self.assertNotIn("cipher AES-256-CBC", cfg.text)

    def test_missing_cipher_uses_default_fallback(self):
        cfg = sanitize_config(self.BASE.format(auth="auth SHA1"), supports_data_ciphers=True)
        self.assertIn("data-ciphers-fallback AES-256-CBC", cfg.text)
        self.assertNotIn("\ncipher ", cfg.text)

    def test_legacy_client_keeps_cipher_directive(self):
        cfg = sanitize_config(self.BASE.format(auth="cipher AES-256-CBC"), supports_data_ciphers=False)
        self.assertIn("cipher AES-256-CBC", cfg.text)
        self.assertNotIn("data-ciphers", cfg.text)

    def test_aead_cipher_downgraded_to_cbc_fallback(self):
        cfg = sanitize_config(self.BASE.format(auth="cipher AES-256-GCM"), supports_data_ciphers=True)
        # data-ciphers-fallback must be a CBC cipher, never an AEAD one.
        self.assertIn("data-ciphers-fallback AES-256-CBC", cfg.text)
        self.assertNotIn("data-ciphers-fallback AES-256-GCM", cfg.text)


class ForceTcpTests(unittest.TestCase):
    BASE = (
        "client\ndev tun\nproto udp\n"
        "remote 1.2.3.4 1194 udp\nremote 1.2.3.4 443 tcp\nremote 1.2.3.4 995 tcp\n"
        "cipher AES-256-CBC\n<ca>\n-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n</ca>\n"
    )

    def test_force_tcp_drops_udp_and_sets_proto(self):
        cfg = sanitize_config(self.BASE, force_tcp=True)
        self.assertIn("proto tcp", cfg.text)
        self.assertNotIn("remote 1.2.3.4 1194 udp", cfg.text)
        self.assertIn("remote 1.2.3.4 443 tcp", cfg.text)
        self.assertIn("remote 1.2.3.4 995 tcp", cfg.text)
        self.assertNotIn("proto udp", cfg.text)

    def test_no_force_tcp_keeps_udp_by_default(self):
        cfg = sanitize_config(self.BASE)
        self.assertIn("remote 1.2.3.4 1194 udp", cfg.text)
        self.assertIn("proto udp", cfg.text)

    def test_force_tcp_udp_only_relay_rejected(self):
        udp_only = "client\ndev tun\nproto udp\nremote 1.2.3.4 1194 udp\ncipher AES-256-CBC\n<ca>\nA\n</ca>\n"
        with self.assertRaises(ConfigError):
            sanitize_config(udp_only, force_tcp=True)


class TlsCompatTests(unittest.TestCase):
    CFG = (
        "client\ndev tun\nproto udp\nremote 1.2.3.4 1194 udp\nremote 1.2.3.4 443 tcp\n"
        "cipher AES-128-CBC\n<ca>\n-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n</ca>\n"
        "<tls-auth>\n-----BEGIN OpenVPN Static key V1-----\nBBBB\n-----END OpenVPN Static key V1-----\n</tls-auth>\n"
        "key-direction 1\n"
    )

    def test_modern_client_lowers_tls_floor_and_relaxes_cert(self):
        cfg = sanitize_config(self.CFG, supports_data_ciphers=True, supports_tls_cert_profile=True)
        # TLS 1.0 floor fixes the ServerHello-then-timeout stall on old SoftEther relays.
        self.assertIn("tls-version-min 1.0", cfg.text)
        self.assertIn("tls-cert-profile legacy", cfg.text)
        # tls-auth / key-direction must survive sanitisation.
        self.assertIn("<tls-auth>", cfg.text)
        self.assertIn("key-direction 1", cfg.text)

    def test_openvpn_25_does_not_get_tls_cert_profile(self):
        # tls-cert-profile was added in 2.6; on 2.5 it would be an "Unknown option" error.
        cfg = sanitize_config(self.CFG, supports_data_ciphers=True, supports_tls_cert_profile=False)
        self.assertIn("tls-version-min 1.0", cfg.text)
        self.assertNotIn("tls-cert-profile", cfg.text)


class ServerCacheTests(unittest.TestCase):
    def test_roundtrip_resets_transient_state(self):
        from core.server_model import PingStatus, Server
        from utils.cache import load_servers, save_servers

        server = Server(
            hostname="vpn1", ip="1.2.3.4", country="Japan", country_code="JP", score=1000,
            reported_ping=12, speed_bps=95000000, sessions=10, uptime_ms=86400000,
            total_users=500, total_traffic=123456789, operator="Op", config_b64="",
            config="client\ndev tun\nremote 1.2.3.4 1194 udp\nremote 1.2.3.4 443 tcp\n",
            actual_ping_ms=5, status=PingStatus.ONLINE, status_detail="", tcp_ms=5,
        )
        import tempfile
        from pathlib import Path
        path = Path(tempfile.mkdtemp()) / "servers.json"
        self.assertTrue(save_servers([server], path=path))
        loaded = load_servers(path=path)
        self.assertEqual(len(loaded), 1)
        s = loaded[0]
        self.assertEqual(s.ip, "1.2.3.4")
        self.assertIsNone(s.actual_ping_ms)
        self.assertEqual(s.status, PingStatus.UNTESTED)
        # Cached config is still usable for connection.
        self.assertEqual(s.config_info.tcp_port, 443)


class PingTests(unittest.TestCase):
    def test_windows_output(self):
        out = ("Pinging 8.8.8.8 with 32 bytes of data:\r\n"
               "Reply from 8.8.8.8: bytes=32 time=12ms TTL=117\r\n"
               "Reply from 8.8.8.8: bytes=32 time<1ms TTL=117\r\n\r\n"
               "Approximate round trip times in milli-seconds:\r\n"
               "    Minimum = 12ms, Maximum = 14ms, Average = 13ms\r\n")
        self.assertEqual(parse_ping_output(out), [12.0, 1.0])

    def test_unreachable_has_no_times(self):
        out = "Reply from 10.0.0.1: Destination host unreachable.\nRequest timed out.\n"
        self.assertEqual(parse_ping_output(out), [])

    def test_linux_output(self):
        self.assertEqual(parse_ping_output("64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=9.84 ms"), [9.84])

    def test_command_rejects_injection(self):
        with self.assertRaises(ValueError):
            build_ping_command("ping", "1.1.1.1; rm -rf /", 1, 1000)
        with self.assertRaises(ValueError):
            build_ping_command("ping", "-f", 1, 1000)


class SelectorTests(unittest.TestCase):
    def _servers(self):
        servers = parse_servers(_csv([_row(ip="8.8.4.4"), _row(ip="1.1.1.1"), _row(ip="9.9.9.9")])).servers
        for s, (ping, speed) in zip(servers, [(50, 10e6), (20, 5e6), (80, 90e6)]):
            s.status, s.actual_ping_ms, s.speed_bps = PingStatus.ONLINE, ping, int(speed)
        servers[0].score = 3
        return servers

    def test_strategies(self):
        s = self._servers()
        self.assertEqual(find_best(s, Strategy.LOWEST_PING).ip, "1.1.1.1")
        self.assertEqual(find_best(s, Strategy.HIGHEST_SPEED).ip, "9.9.9.9")
        self.assertEqual(find_best(s, Strategy.HIGHEST_SCORE).ip, "1.1.1.1" if s[1].score >= s[0].score else "8.8.4.4")

    def test_untested_are_ignored(self):
        s = self._servers()
        for server in s:
            server.reset_test()
        self.assertEqual(rank(s, Strategy.BALANCED), [])


class FormattingTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(format_bytes(1536), "1.5 KB")
        self.assertEqual(format_bytes(5 * 1024 ** 4), "5.0 TB")
        self.assertEqual(format_uptime(90_000_000), "1d 1h")


if __name__ == "__main__":
    unittest.main()
