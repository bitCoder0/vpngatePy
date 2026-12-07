# VPN Gate Manager

A desktop application (Python 3.11+, PySide6) that downloads the public relay list from the official
[VPN Gate API](https://www.vpngate.net/api/iphone/), measures real ICMP latency to every relay, and
connects to the relay you choose using **OpenVPN Community Edition**.

![screenshot](assets/screenshot.png)

> **Privacy notice.** VPN Gate relays are run by volunteers. Operators may log your traffic and
> connection metadata. Do not use them for anything sensitive, and prefer HTTPS everywhere.

## Features

* Official CSV API (`https://www.vpngate.net/api/iphone/`), TLS verification always on, timeouts, progress bar,
  cancellation. Malformed records are skipped and counted, never fatal.
* Real ping testing with the Windows `ping -n <count> -w <timeout>` command (or the platform equivalent),
  bounded concurrency, stop button, per-server *Timeout / ICMP blocked / Error* statuses.
  **Actual ping** (measured by this app) is always shown separately from **Reported ping** (measured by VPN Gate).
* Sortable, searchable table; filters for country, minimum speed, maximum actual ping, hide unreachable,
  tested only, favourites; multi-select; double-click to choose a server.
* Server details panel, connection panel with duration, public VPN IP and a live (redacted) OpenVPN log.
* "Find Best Server": lowest ping, highest speed, balanced speed/latency, or highest score. Only servers that
  passed *your* connectivity test are ranked, and it never connects without you pressing **Connect**.
* Favourites and settings persisted as JSON.

## 1. Requirements

* Windows 10 / 11 (developed to be portable; Linux/macOS also work for browsing and ping testing)
* Python **3.11 or newer** – <https://www.python.org/downloads/> (tick *Add python.exe to PATH*)
* OpenVPN Community Edition (only needed to actually connect)

## 2. Install and launch

```powershell
cd VPNGateManager
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

To connect to a VPN the app must run **as Administrator** (see section 4). Either start the terminal with
*Run as administrator* first, or press **Restart as Administrator** in the app when it asks.

Run the unit tests (parser, config sanitiser, ping parser, selector):

```powershell
python -m unittest discover -s tests -v
```

## 3. Installing OpenVPN Community Edition on Windows

1. Download the Windows installer (MSI) from <https://openvpn.net/community-downloads/>.
2. Run it as Administrator and choose **Customize** (or the default install). Make sure these are selected:
   * *OpenVPN* (core) and *OpenVPN Service* (optional)
   * **Wintun** / **OpenVPN Data Channel Offload (DCO)** drivers (OpenVPN 2.6+), or
   * **TAP Virtual Ethernet Adapter** (OpenVPN 2.5 and older)
3. Finish the installer. The default executable is `C:\Program Files\OpenVPN\bin\openvpn.exe`.

### Configure the executable path

The app searches `PATH` and the standard install folders automatically. To override:
**Settings → OpenVPN → Executable → Browse…** and pick `openvpn.exe`, then use
**Check OpenVPN, privileges and adapters** to verify. An explicitly configured path is never silently replaced
by an auto-detected one.

## 4. Administrator privileges and network adapters

`openvpn.exe` has to create a virtual adapter and change the routing table, which Windows only allows for
administrators.

* The app detects this (`IsUserAnAdmin`) and refuses to start a connection without it, showing exactly why.
* **Restart as Administrator** triggers a normal Windows UAC prompt for a fresh copy of the app.
* **OpenVPN 2.6+** creates its Wintun/DCO adapter automatically. **OpenVPN ≤ 2.5** needs the *TAP-Windows*
  adapter; the environment check runs `openvpn --show-adapters` and tells you if none is installed (re-run the
  installer and tick *TAP Virtual Ethernet Adapter*).
* Nothing is simulated: if OpenVPN, privileges or adapters are missing you get an explanation instead of a fake
  connection.

## 5. How it works

### Server list
`core/vpngate_api.py` streams the CSV, skips the `*vpn_servers` marker, reads the `#HostName,IP,Score,…`
header row to map columns by name, ignores the trailing `*`, validates each record (public IPv4/IPv6 address,
numeric fields, country code, Base64 configuration) and de-duplicates by IP.

### Ping testing
`core/ping_manager.py` runs a `QThread` driving a `ThreadPoolExecutor` (default 24 concurrent probes,
configurable). Every probe runs `ping` with an argument list (no shell) on a validated IP, parses only reply
lines (so Windows' summary line is ignored), and averages the replies.

| Status | Meaning |
| --- | --- |
| Online | ICMP replies received; latency shown |
| Timeout | No ICMP reply. **Not proof the relay is down** – many hosts drop ping |
| ICMP blocked | No ICMP reply, but the relay's TCP port (from its config) accepted a connection |
| Error | Local problem (no `ping` command, no route, …) |

Windows reports sub-millisecond replies as `time<1ms`; those are recorded as 1 ms.

### Connecting
1. The relay's Base64 configuration is decoded and **rebuilt through an allow-list sanitiser**
   (`core/ovpn_config.py`). Directives that can run programs or touch files (`up`, `down`, `route-up`,
   `tls-verify`, `plugin`, `script-security 2`, `log`, `management`, `ca <file>` …) are dropped; their *names*
   (never values) are shown in the log.
2. The sanitised file is written to a private temporary directory and deleted when the connection ends.
3. OpenVPN is started with `subprocess.Popen([...], shell=False)`; its output is streamed live, redacted, to the
   log panel.
4. The connection is only "Connected" after OpenVPN prints **Initialization Sequence Completed**. Known
   failure messages (auth, adapter, access denied, TLS, cipher, routes) are translated into explanations.
5. A timeout (default 60 s) aborts attempts that never complete. An unexpected OpenVPN exit is reported.
6. After connecting, the public IP is fetched over HTTPS from a public IP-check service and displayed.

On Windows the OpenVPN process is stopped with `TerminateProcess`; the adapter driver cleans up the tunnel.

### Best server strategies
* **Lowest actual ping** – measured latency, ties broken by speed.
* **Highest reported speed** – VPN Gate's reported bandwidth.
* **Balanced** – the average of the speed percentile and the (inverted) latency percentile, robust to outliers.
* **Highest score** – VPN Gate's own score.

## 6. Security

* All remote data (CSV fields, configs) is treated as untrusted: validated, length-limited, stripped of control
  characters, and displayed as plain text (never interpreted as HTML).
* Downloaded configs are never executed or passed verbatim to OpenVPN.
* TLS certificate verification is never disabled; only HTTPS URLs are used.
* No credentials are stored; log lines are redacted (key material, passwords, tokens, temp paths).
* Only public IP addresses are accepted as relay addresses and passed to `ping`.

## 7. Troubleshooting

| Symptom | Fix |
| --- | --- |
| "OpenVPN Community Edition was not found" | Install it (section 3) or set the path in **Settings** |
| "Administrator privileges are required" | Use **Restart as Administrator**, or start your terminal as admin |
| "No TAP-Windows adapter" / "All TAP-Windows adapters … in use" | Re-run the OpenVPN installer with the TAP adapter, or install OpenVPN 2.6+ (Wintun); close other VPN clients |
| "Access is denied" / route errors | Not elevated – run as Administrator |
| TLS handshake failed / connection timeout | The volunteer relay is offline or blocked by your network; pick another server (prefer lower Actual Ping) |
| Cipher negotiation errors | Use OpenVPN 2.5+ or try another relay |
| Everything shows *Timeout* | Your firewall may block ICMP outbound; servers that accept their TCP port show *ICMP blocked* |
| "Could not reach the VPN Gate API" | No internet, firewall/proxy, or vpngate.net is temporarily unavailable. The old list is kept |
| "TLS certificate verification failed" | Check the system clock and any HTTPS-inspecting antivirus/proxy |
| Flags appear as two letters | Windows has no colour flag emoji; this is cosmetic |

Logs: `%APPDATA%\VPNGateManager\logs\vpngate_manager.log`. Settings: `%APPDATA%\VPNGateManager\settings.json`.

## 8. Project layout

```
VPNGateManager/
  main.py                 entry point, exception hooks
  requirements.txt
  config/constants.py     API URL, IP-check services, notices
  core/
    vpngate_api.py        CSV download + parsing + validation
    server_model.py       Server, PingStatus, PingResult
    ovpn_config.py        config parsing + allow-list sanitiser
    ping_manager.py       ICMP/TCP probing, QThread + thread pool
    vpn_manager.py        OpenVPN discovery, process lifecycle, log analysis
    server_selector.py    ranking strategies
    network.py            public IP lookup
    tasks.py              generic QThread task runner
  gui/
    main_window.py        wiring of everything
    server_table.py       model, filter/sort proxy, view
    server_details.py     details panel
    connection_panel.py   connect/disconnect, status, log
    settings_dialog.py    settings + environment check
    best_server_dialog.py "Find Best Server"
    styles.py, widgets.py dark theme and small widgets
  utils/                  settings (JSON), logging, formatting, OS helpers
  tests/test_core.py
```

## 9. Limitations

* Windows is the primary target; OpenVPN connections need elevation.
* Relays are volunteer-run; availability and quality vary and VPN Gate may list servers that no longer answer.
* UDP-only relays that drop ICMP cannot be probed any other way and will show *Timeout*.
