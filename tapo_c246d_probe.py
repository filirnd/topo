#!/usr/bin/env python3
"""Read-only C246D dual-lens diagnostic probe.

This tool reuses an existing Topo/Tapo cloud session and produces a redacted
JSON report. It never asks for or prints the account password, cloud token,
camera id, relay URL, relay token, or media bytes.

The probe is intentionally separate from the desktop app: experimental relay
variants must not change the normal live-stream implementation.
"""

from __future__ import annotations

import argparse
import json
import socket
import ssl
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from tapo_cloud_probe import (
    LOGIN_URL,
    TapoCloud,
    error_code,
    load_session,
    result_of,
)


VARIANTS: list[tuple[str, dict[str, object]]] = [
    ("baseline", {}),
    ("stream_type_1", {"streamType": 1}),
    ("stream_type_2", {"streamType": 2}),
    ("channel_1", {"channel": 1}),
    ("stream_type_1_channel_1", {"streamType": 1, "channel": 1}),
    ("stream_type_2_channel_1", {"streamType": 2, "channel": 1}),
    ("stream_id_main2", {"streamId": "main2"}),
    ("stream_name_main2", {"streamName": "main2"}),
]


def _response_summary(response: object) -> dict:
    if not isinstance(response, dict):
        return {"response_type": type(response).__name__}
    result = result_of(response)
    summary: dict[str, object] = {
        "error_code": error_code(response),
        "response_keys": sorted(str(key) for key in response.keys()),
    }
    if isinstance(result, dict):
        summary["result_keys"] = sorted(str(key) for key in result.keys())
    return summary


def _component_summary(response: object) -> dict:
    summary = _response_summary(response)
    if not isinstance(response, dict):
        return summary
    result = result_of(response)
    component = result.get("app_component") if isinstance(result, dict) else None
    items = component.get("app_component_list") if isinstance(component, dict) else None
    if isinstance(items, list):
        summary["component_names"] = sorted(
            str(item.get("name"))
            for item in items
            if isinstance(item, dict) and item.get("name")
        )
    return summary


def _video_summary(response: object) -> dict:
    summary = _response_summary(response)
    if not isinstance(response, dict):
        return summary
    result = result_of(response)
    video = result.get("video") if isinstance(result, dict) else None
    if isinstance(video, dict):
        streams: dict[str, dict[str, object]] = {}
        for name, value in video.items():
            if not isinstance(value, dict):
                continue
            entry: dict[str, object] = {}
            for key in ("name", "resolution", "encode_type", "quality"):
                if key in value:
                    entry[key] = value[key]
            streams[str(name)] = entry
        summary["streams"] = streams
    capability = result.get("video_capability") if isinstance(result, dict) else None
    if isinstance(capability, dict):
        summary["capability_streams"] = sorted(str(key) for key in capability.keys())
    return summary


def _camera_summary(device: dict, index: int) -> dict:
    return {
        "camera_index": index,
        "model": device.get("deviceModel") or device.get("device_model") or "<n/a>",
        "hardware_version": device.get("hwVer") or device.get("hw_version") or "<n/a>",
        "firmware_version": (
            device.get("swVer")
            or device.get("sw_version")
            or device.get("firmwareVersion")
            or "<n/a>"
        ),
        "account_status": device.get("status"),
    }


def collect_capabilities(client: TapoCloud, base_url: str, device: dict) -> dict:
    requests = [
        (
            "getAppComponentList",
            {
                "method": "getAppComponentList",
                "params": {"app_component": {"name": ["app_component_list"]}},
            },
        ),
        (
            "getVideoQualities",
            {
                "method": "getVideoQualities",
                "params": {"video": {"name": ["main", "minor", "main2", "minor2"]}},
            },
        ),
        (
            "getVideoCapability",
            {
                "method": "getVideoCapability",
                "params": {
                    "video_capability": {
                        "name": ["main", "minor", "main2", "minor2"]
                    }
                },
            },
        ),
    ]
    output: dict[str, object] = {}
    for method, request in requests:
        try:
            responses = client.services_sync(
                base_url, device, [request], fresh_connection=True
            )
            response = responses[0] if responses else {}
            if method == "getAppComponentList":
                output[method] = _component_summary(response)
            elif method in {"getVideoQualities", "getVideoCapability"}:
                output[method] = _video_summary(response)
            else:
                output[method] = _response_summary(response)
        except Exception as exc:
            output[method] = {"error": str(exc)}
    return output


def _relay_request(
    client: TapoCloud, base_url: str, device: dict, overrides: dict[str, object]
) -> dict:
    device_id = str(device.get("deviceId") or "")
    if not device_id:
        raise RuntimeError("camera has no device id")
    client.discover_cipc_url(base_url)
    player_id = str(uuid.uuid4())
    request = {
        "deviceId": device_id,
        "dataTimeoutCount": 0,
        "cloudType": 2,
        "deviceType": device.get("deviceType") or "SMART.IPCAMERA",
        "playerId": player_id,
        "rootCaVer": "1",
        "streamType": 0,
        "preConnection": 0,
        "resolution": "HD",
    }
    request.update(overrides)
    response = client.post_cipc("/v2/relay/request", request, player_id)
    relay = result_of(response)
    summary = _response_summary(response)
    summary["request"] = _safe_request_summary(request)
    if isinstance(relay, dict):
        summary["relay_fields"] = sorted(
            key
            for key in relay.keys()
            if key not in {"relayUrl", "relayToken", "sessionToken", "cdnUrl", "relayBusinessUrl", "elbCookie"}
        )
        summary["relay_available"] = bool(
            relay.get("relayUrl") and (relay.get("relayToken") or relay.get("sessionToken"))
        )
    return summary


def _safe_request_summary(request: dict[str, object]) -> dict[str, object]:
    return {
        key: request[key]
        for key in ("streamType", "channel", "streamId", "streamName", "resolution")
        if key in request
    }


def probe_relay_variants(client: TapoCloud, base_url: str, device: dict) -> list[dict]:
    results = []
    for name, overrides in VARIANTS:
        try:
            result = _relay_request(client, base_url, device, overrides)
            result["variant"] = name
        except Exception as exc:  # Keep one rejected variant from hiding the rest.
            result = {"variant": name, "error": str(exc)}
        results.append(result)
    return results


def probe_media_variants(client: TapoCloud, base_url: str, device: dict) -> list[dict]:
    """Read a bounded amount of each relay variant without saving media."""
    results = []
    for name, overrides in VARIANTS:
        try:
            result = _relay_media_once(client, base_url, device, overrides)
            result["variant"] = name
        except Exception as exc:  # Keep the diagnostic report complete.
            result = {"variant": name, "error": str(exc)}
        results.append(result)
    return results


def _relay_media_once(
    client: TapoCloud, base_url: str, device: dict, overrides: dict[str, object]
) -> dict:
    device_id = str(device.get("deviceId") or "")
    client.discover_cipc_url(base_url)
    player_id = str(uuid.uuid4())
    request = {
        "deviceId": device_id,
        "dataTimeoutCount": 0,
        "cloudType": 2,
        "deviceType": device.get("deviceType") or "SMART.IPCAMERA",
        "playerId": player_id,
        "rootCaVer": "1",
        "streamType": 0,
        "preConnection": 0,
        "resolution": "HD",
    }
    request.update(overrides)
    response = client.post_cipc("/v2/relay/request", request, player_id)
    relay = result_of(response)
    if error_code(response) != 0 or not isinstance(relay, dict):
        return {"request": _safe_request_summary(request), "negotiation": _response_summary(response)}
    relay_url = str(relay.get("relayUrl") or "")
    relay_token = str(relay.get("relayToken") or relay.get("sessionToken") or "")
    if not relay_url or not relay_token:
        return {"request": _safe_request_summary(request), "negotiation": {"relay_available": False}}
    parsed = urlsplit(relay_url if "://" in relay_url else "https://" + relay_url)
    if not parsed.hostname:
        return {"request": _safe_request_summary(request), "error": "relay has no hostname"}
    path = parsed.path or "/"
    path += ("?" + parsed.query if parsed.query else "?") + "&retryTime=0"
    headers = {
        "Host": parsed.hostname,
        "User-Agent": "Client=TP-Link_Tapo_Android Android 3.21.114/1.3",
        "Keep-Relay": "3600",
        "Accept": "*/*",
        "Content-Type": "multipart/mixed;boundary=--client-stream-boundary--",
        "Content-Length": "9223372036854775807",
        "X-token": relay_token,
        "X-Client-Model": str(device.get("deviceModel") or "C246D"),
        "X-Client-UUID": player_id,
        "X-Redirect-Times": "0",
        "X-Pull-Mode": "2",
        "X-Version": "2.0",
        "X-Arrive-Latency": "0",
        "Connection": "Keep-alive",
    }
    if relay.get("elbCookie"):
        headers["Cookie"] = str(relay["elbCookie"])
    raw_request = (
        f"POST {path} HTTP/1.1\r\n"
        + "".join(f"{key}: {value}\r\n" for key, value in headers.items())
        + "\r\n"
    ).encode("ascii")
    total_bytes = 0
    parts = 0
    encrypted = False
    started = time.monotonic()
    with socket.create_connection((parsed.hostname, parsed.port or 443), timeout=12) as plain:
        with client.verify_context.wrap_socket(plain, server_hostname=parsed.hostname) as sock:
            sock.settimeout(4)
            sock.sendall(raw_request)
            response_headers, buffer = _read_http_headers(sock)
            deadline = started + 5
            while time.monotonic() < deadline:
                try:
                    line = _read_line(sock, buffer)
                except socket.timeout:
                    break
                if not line or line in (b"\r", b"\n"):
                    continue
                if b"--device-stream-boundary--" not in line:
                    continue
                part_headers: dict[str, str] = {}
                while True:
                    header_line = _read_line(sock, buffer)
                    if not header_line:
                        break
                    try:
                        key, value = header_line.decode("latin1").split(":", 1)
                    except ValueError:
                        continue
                    part_headers[key.strip().lower()] = value.strip()
                length = int(part_headers.get("content-length", "0"))
                if part_headers.get("x-if-encrypt") == "1":
                    encrypted = True
                if length > 0:
                    _read_exact(sock, buffer, length)
                    total_bytes += length
                    parts += 1
    return {
        "request": _safe_request_summary(request),
        "http_status": response_headers.get("status", "<unknown>"),
        "content_type": response_headers.get("content-type", "<missing>"),
        "media_parts": parts,
        "media_bytes": total_bytes,
        "encrypted": encrypted,
    }


def _read_http_headers(sock: ssl.SSLSocket) -> tuple[dict[str, str], bytearray]:
    buffer = bytearray()
    while b"\r\n\r\n" not in buffer and len(buffer) < 65536:
        chunk = sock.recv(8192)
        if not chunk:
            raise RuntimeError("relay closed while reading HTTP headers")
        buffer.extend(chunk)
    end = buffer.find(b"\r\n\r\n")
    if end < 0:
        raise RuntimeError("relay HTTP headers are too large")
    lines = bytes(buffer[:end]).decode("latin1", "replace").split("\r\n")
    result = {"status": lines[0] if lines else "<missing>"}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            result[key.strip().lower()] = value.strip()
    return result, bytearray(buffer[end + 4 :])


def _read_line(sock: socket.socket, buffer: bytearray) -> bytes:
    while b"\r\n" not in buffer:
        chunk = sock.recv(8192)
        if not chunk:
            raise RuntimeError("relay closed")
        buffer.extend(chunk)
    end = buffer.find(b"\r\n")
    line = bytes(buffer[:end])
    del buffer[: end + 2]
    return line


def _read_exact(sock: socket.socket, buffer: bytearray, length: int) -> None:
    remaining = length
    while remaining:
        if buffer:
            take = min(len(buffer), remaining)
            del buffer[:take]
            remaining -= take
            continue
        chunk = sock.recv(min(8192, remaining))
        if not chunk:
            raise RuntimeError("relay closed during media packet")
        buffer.extend(chunk)


def load_devices(client: TapoCloud) -> tuple[str, list[dict]]:
    session = load_session()
    if not session or not session.get("token"):
        raise RuntimeError("no saved Tapo session; log in through Topo first")
    base_url = str(session.get("base_url") or LOGIN_URL)
    client.token = str(session["token"])
    return base_url, client.list_cameras(base_url)


def main() -> int:
    parser = argparse.ArgumentParser(description="Topo C246D dual-lens diagnostics")
    parser.add_argument("--camera-index", type=int, default=1, help="1-based camera index")
    parser.add_argument("--report", type=Path, default=Path("topo-c246d-diagnostic.json"))
    parser.add_argument("--relay-variants", action="store_true", help="test candidate CIPC relay request variants")
    parser.add_argument("--media-variants", action="store_true", help="read each candidate relay for up to five seconds without saving video")
    args = parser.parse_args()
    client = TapoCloud()
    try:
        base_url, devices = load_devices(client)
        if not devices:
            raise RuntimeError("Tapo returned no cameras")
        if not 1 <= args.camera_index <= len(devices):
            raise ValueError(f"camera index must be between 1 and {len(devices)}")
        device = devices[args.camera_index - 1]
        report: dict[str, object] = {
            "probe": "topo-c246d-diagnostic",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "session": "reused_saved_session",
            "camera": _camera_summary(device, args.camera_index),
        }
        print(f"Camera {args.camera_index}: {report['camera']}")
        print("Collecting read-only camera capabilities…")
        report["capabilities"] = collect_capabilities(client, base_url, device)
        if args.relay_variants or args.media_variants:
            print("Testing candidate CIPC relay variants…")
            report["relay_variants"] = probe_relay_variants(client, base_url, device)
        if args.media_variants:
            print("Reading bounded media samples; no video is saved…")
            report["media_variants"] = probe_media_variants(client, base_url, device)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Diagnostic report saved to: {args.report}")
        print("The report contains no account password, cloud token, camera id, relay URL, or media bytes.")
        return 0
    except (OSError, RuntimeError, ValueError, socket.timeout) as exc:
        print(f"Diagnostic failed: {exc}")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
