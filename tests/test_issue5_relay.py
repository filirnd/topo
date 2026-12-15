import json
import unittest

from datetime import timezone

from tapo_cloud_app import CloudMediaWorker, _FragmentedMp4Assembler
from tapo_cloud_probe import TapoCloud


def box(name: bytes, payload: bytes) -> bytes:
    return (len(payload) + 8).to_bytes(4, "big") + name + payload


class FragmentedMp4Tests(unittest.TestCase):
    def test_split_reads_emit_complete_init_and_fragments(self) -> None:
        init = box(b"ftyp", b"isom") + box(b"moov", b"topo")
        fragment1 = box(b"moof", b"one") + box(b"mdat", b"frame-1")
        fragment2 = box(b"moof", b"two") + box(b"mdat", b"frame-2")
        assembler = _FragmentedMp4Assembler()

        emitted = []
        stream = init + fragment1 + fragment2
        for offset in range(0, len(stream), 3):
            emitted.extend(assembler.feed(stream[offset : offset + 3]))

        self.assertEqual(assembler.init_segment, init)
        self.assertEqual(emitted, [init + fragment1, fragment2])
        self.assertTrue(all(chunk.count(b"moof") == 1 for chunk in emitted))


class RelayControlTests(unittest.TestCase):
    def test_control_frame_contains_boundary_and_ack_headers(self) -> None:
        class FakeSocket:
            def __init__(self) -> None:
                self.data = b""

            def sendall(self, data: bytes) -> None:
                self.data += data

        sock = FakeSocket()
        CloudMediaWorker._send_relay_control(
            sock,
            {"type": "notification", "params": {"event_type": "stream_sequence"}},
            sequence=7,
            data_received="25",
            session_id="session-1",
        )
        self.assertTrue(sock.data.startswith(b"----client-stream-boundary--\r\n"))
        self.assertIn(b"Content-Type: application/json\r\n", sock.data)
        self.assertIn(b"X-Data-Window-Size: 50\r\n", sock.data)
        self.assertIn(b"X-Data-Received: 25\r\n", sock.data)
        self.assertIn(b"X-Session-Id: session-1\r\n", sock.data)
        body = sock.data.split(b"\r\n\r\n", 1)[1].split(b"\r\n", 1)[0]
        self.assertEqual(json.loads(body)["params"]["event_type"], "stream_sequence")


class RecordingPaginationTests(unittest.TestCase):
    def test_recordings_are_requested_in_pages_of_fifty(self) -> None:
        cloud = object.__new__(TapoCloud)
        cloud._recording_timezone = lambda base_url, device: ("UTC", timezone.utc)
        calls = []

        def services_sync(base_url, device, requests, *, fresh_connection=False):
            method = requests[0]["method"]
            if method == "getUserID":
                return [{"method": method, "error_code": 0, "result": {"user_id": 9}}]
            utility = requests[0]["params"]["playback"]["search_video_utility"]
            start_index = utility["start_index"]
            calls.append((start_index, utility["end_index"], utility["id"]))
            count = 50 if start_index == 0 else 2
            items = []
            for index in range(count):
                start = 1_798_000_000 + start_index + index
                items.append({"clip": {"startTime": start, "endTime": start + 1}})
            return [{"method": method, "error_code": 0, "result": {"playback": {"search_video_results": items}}}]

        cloud.services_sync = services_sync
        cloud._camera_service_result = lambda responses, method: responses[0]["result"]
        result = cloud.recordings_for_day("https://example.invalid", {"deviceId": "camera"}, "20261013")

        self.assertEqual(len(result["clips"]), 52)
        self.assertEqual(calls, [(0, 49, 9), (50, 99, 9)])


if __name__ == "__main__":
    unittest.main()
