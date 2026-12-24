"""ENGINE-E2E: one channel identity, real telemetry and authorized Proxy playback (needs the PostgreSQL fixture)."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from control_plane.app import create_app
from control_plane.integration import Integration
from control_plane.links import (
    dvr_socket_path,
    gateway_config_path,
    gateway_health_path,
    render_dvr_channels,
    render_gateway_config,
    verify_links,
)
from control_plane.models import Channel
from control_plane.playback import check, sign
from control_plane.tests.test_api import API, MANAGE, MONITOR, DatabaseFixture, auth

NOW = 1_800_000_000
KEY = "ab" * 32
SECRET_BYTES = b"#EXTM3U\n#EXTINF:2.0,\n000000001.ts\n"


def private(path, text):
    Path(path).write_text(text)
    os.chmod(path, 0o600)


class EngineE2E(DatabaseFixture):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for name in ("gw", "live", "snap", "dvr"):
            (root / name).mkdir()
        private(root / "dvr-token", "dvr-reader-token")
        private(root / "key", KEY)
        self.integration = Integration(
            gateway_run_dir=str(root / "gw"),
            dvr_url="http://127.0.0.1:1",
            dvr_token_file=str(root / "dvr-token"),
            dvr_root=str(root / "dvr"),
            proxy_snapshot_dir=str(root / "snap"),
            proxy_live_dir=str(root / "live"),
            playback_key_file=str(root / "key"),
            public_base_url="https://engine.example",
            ticket_ttl_seconds=60,
            stale_seconds=5.0,
        )
        self.clock = [float(NOW)]
        self.dvr = {}  # path -> (status, bytes); a missing path is a transport error
        self.client = TestClient(
            create_app(
                self.settings,
                integration=self.integration,
                clock=lambda: self.clock[0],
                fetch=self.fetch,
            )
        )
        self.addCleanup(self.client.close)
        self.channel = self.create().json()
        self.uid = self.channel["id"]
        self.session = str(uuid4())

    def fetch(self, path):
        if path not in self.dvr:
            raise OSError("dvr down")
        return self.dvr[path]

    # ---- helpers -----------------------------------------------------------------------------------
    def model(self):
        return Channel.model_validate(
            self.client.get(f"{API}/{self.uid}", headers=auth()).json()
        )

    def write_gateway(self, **health):
        channel = self.model()
        directory = self.integration.gateway_dir(self.uid)
        directory.mkdir(exist_ok=True)
        gateway_config_path(self.integration, self.uid).write_text(
            json.dumps(render_gateway_config(channel, self.integration, "/dev/null"))
        )
        body = {
            "state": "Receiving",
            "heartbeat_epoch": int(self.clock[0]),
            "last_packet_epoch": int(self.clock[0]),
            "connected_seconds": 30,
            "reconnect_attempts": 1,
            "rtt_ms": 17.5,
            "bitrate_mbps": 5.98,
            "signal_present": True,
            "srt_transport": {
                "active": True,
                "connection_received_packets": 9990,
                "connection_detected_loss_packets": 10,
                "connection_retransmitted_packets": 14,
            },
        }
        body.update(health)
        gateway_health_path(self.integration, self.uid).write_text(json.dumps(body))

    def serve_dvr(self, alive=True, state="active"):
        recording = {
            "channel_id": self.uid,
            "recorder_alive": alive,
            "gateway_connected": alive,
            "signal_present": alive,
            "recorder": {},
            "active_session": {
                "channel_id": self.uid,
                "recording_session_id": self.session,
                "state": state,
            },
        }
        self.dvr[f"/api/v1/channels/{self.uid}/recording"] = (
            200,
            json.dumps(recording).encode(),
        )
        self.dvr[f"/api/v1/sessions/{self.session}"] = (
            200,
            json.dumps({"channel_id": self.uid}).encode(),
        )
        self.dvr[f"/proxy/{self.session}/index.m3u8"] = (200, SECRET_BYTES)
        self.dvr[f"/proxy/{self.session}/0/000000001.ts"] = (200, b"\x47" * 188)

    def ticket(self, body, token=MANAGE):
        return self.client.post(
            f"{API}/{self.uid}/playback", json=body, headers=auth(token)
        )

    def path_of(self, url):
        return url.removeprefix("https://engine.example")

    # ---- V1: identity ------------------------------------------------------------------------------
    def test_identity_is_one_uuid_in_all_three_components(self):
        channel = self.model()
        gateway = render_gateway_config(channel, self.integration, "/dev/null")
        dvr = render_dvr_channels([channel])
        self.assertEqual(gateway["channel_id"], self.uid)
        self.assertIn(self.uid, dvr)
        self.assertEqual(verify_links(channel, self.integration, gateway, dvr), [])
        self.assertTrue(
            gateway["dvr_sink"]["socket_path"].endswith(f"/{self.uid}.sock")
        )

    def test_any_identity_mismatch_is_named_and_refused(self):
        channel = self.model()
        good = render_gateway_config(channel, self.integration, "/dev/null")
        dvr = render_dvr_channels([channel])
        for field, value in (
            ("channel_id", "ch01"),
            ("health_path", "/tmp/elsewhere/health.json"),
            ("dvr_sink", {"socket_path": "/tmp/other.sock"}),
            ("configuration_revision", 99),
        ):
            with self.subTest(field):
                self.assertTrue(
                    verify_links(channel, self.integration, {**good, field: value}, dvr)
                )
        other = str(uuid4())
        self.assertTrue(
            verify_links(channel, self.integration, good, {other: {"name": "x"}})
        )
        self.assertTrue(verify_links(channel, self.integration, good, {}))
        self.assertTrue(verify_links(channel, self.integration, "not an object", dvr))
        self.assertEqual(dvr_socket_path(self.integration, self.uid).count(self.uid), 1)

    def test_gateway_with_a_foreign_identity_gives_no_telemetry(self):
        self.write_gateway()
        path = gateway_config_path(self.integration, self.uid)
        config = json.loads(path.read_text())
        config["channel_id"] = "ch01"
        path.write_text(json.dumps(config))
        value = self.client.get(
            f"{API}/{self.uid}/telemetry", headers=auth(MONITOR)
        ).json()
        self.assertFalse(value["available"])
        self.assertEqual(value["reason"], "identity_mismatch")

    # ---- V2: telemetry -----------------------------------------------------------------------------
    def test_fresh_gateway_is_measured_and_cites_its_source(self):
        self.write_gateway()
        self.serve_dvr()
        value = self.client.get(
            f"{API}/{self.uid}/telemetry", headers=auth(MONITOR)
        ).json()
        self.assertTrue(value["available"])
        monitoring = value["monitoring"]
        self.assertEqual(monitoring["channel_id"], self.uid)
        self.assertEqual(monitoring["input_bitrate_kbps"]["value"], 5980.0)
        self.assertEqual(monitoring["rtt_ms"]["value"], 17.5)
        self.assertEqual(monitoring["retransmissions"]["value"], 14)
        self.assertEqual(monitoring["loss_percent"]["value"], 0.1)
        self.assertEqual(monitoring["signal"]["value"], "present")
        self.assertEqual(monitoring["dvr"]["value"], "recording")
        self.assertEqual(monitoring["gateway_state"]["source"], "gateway_health")
        # Nothing in the Engine reports codecs or tracks, so they are unavailable rather than invented.
        self.assertFalse(monitoring["video"]["available"])
        self.assertFalse(monitoring["audio_tracks"]["available"])

    def test_stale_gateway_is_never_shown_as_current(self):
        self.write_gateway()
        self.clock[0] = NOW + 6
        value = self.client.get(
            f"{API}/{self.uid}/telemetry", headers=auth(MONITOR)
        ).json()
        self.assertFalse(value["available"])
        self.assertEqual(value["reason"], "stale")
        self.assertFalse(value["monitoring"]["input_bitrate_kbps"]["available"])
        self.assertEqual(value["monitoring"]["input_bitrate_kbps"]["reason"], "stale")

    def test_every_failing_source_names_its_reason(self):
        cases = {
            "no_endpoint": lambda: None,
            "unsupported_payload": lambda: gateway_health_path(
                self.integration, self.uid
            ).write_text("{"),
        }
        self.write_gateway()
        gateway_health_path(self.integration, self.uid).unlink()
        self.assertEqual(self.reason("gateway_state"), "no_endpoint")
        self.write_gateway()
        cases["unsupported_payload"]()
        self.assertEqual(self.reason("gateway_state"), "unsupported_payload")
        self.write_gateway(rtt_ms="fast")
        self.assertEqual(self.reason("gateway_state"), "unsupported_payload")
        self.write_gateway(heartbeat_epoch=int(NOW + 3600))
        self.assertEqual(self.reason("gateway_state"), "unsupported_payload")
        self.write_gateway(srt_transport={**self.transport(), "active": False})
        self.assertEqual(self.reason("rtt_ms"), "signal_absent")
        self.assertEqual(self.reason("dvr"), "request_failed")  # the DVR is down
        self.assertEqual(self.reason("proxy"), "no_endpoint")

    def transport(self):
        return {
            "connection_received_packets": 1,
            "connection_detected_loss_packets": 0,
            "connection_retransmitted_packets": 0,
        }

    def reason(self, field):
        value = self.client.get(
            f"{API}/{self.uid}/telemetry", headers=auth(MONITOR)
        ).json()
        return value["monitoring"][field].get("reason")

    def test_dvr_answers_for_another_channel_are_refused(self):
        self.serve_dvr()
        key = f"/api/v1/channels/{self.uid}/recording"
        body = json.loads(self.dvr[key][1])
        body["channel_id"] = str(uuid4())
        self.dvr[key] = (200, json.dumps(body).encode())
        self.write_gateway()
        self.assertEqual(self.reason("dvr"), "identity_mismatch")

    def test_proxy_snapshot_is_validated_and_ages_out(self):
        self.write_gateway()
        snapshot = {
            "version": "1.0",
            "contract_version": "2.0",
            "channel_id": self.uid,
            "observed_at_us": int(NOW * 1e6),
            "encoder_state": "RUNNING",
        }
        path = Path(self.integration.proxy_snapshot_dir) / f"{self.uid}.json"
        path.write_text(json.dumps(snapshot))
        value = self.client.get(
            f"{API}/{self.uid}/telemetry", headers=auth(MONITOR)
        ).json()
        self.assertEqual(value["monitoring"]["proxy"]["value"], "running")
        self.clock[0] = NOW + 20
        self.write_gateway()
        self.assertEqual(self.reason("proxy"), "stale")

    def test_monitoring_lists_every_channel_and_needs_a_credential(self):
        self.write_gateway()
        self.assertEqual(
            self.client.get("/api/v1/monitoring/channels").status_code, 401
        )
        listing = self.client.get(
            "/api/v1/monitoring/channels", headers=auth(MONITOR)
        ).json()
        self.assertEqual([c["channel_id"] for c in listing["channels"]], [self.uid])

    # ---- playback ----------------------------------------------------------------------------------
    def test_only_an_administrator_gets_a_ticket(self):
        self.assertEqual(self.ticket({"kind": "proxy-live"}, MONITOR).status_code, 403)
        self.assertEqual(
            self.client.post(
                f"{API}/{self.uid}/playback", json={"kind": "proxy-live"}
            ).status_code,
            401,
        )
        self.assertEqual(self.ticket({"kind": "original"}).status_code, 422)
        self.assertEqual(
            self.ticket({"kind": "proxy-live", "session_id": "x"}).status_code, 422
        )
        self.assertEqual(self.ticket({"kind": "proxy-dvr"}).status_code, 422)
        missing = self.client.post(
            f"{API}/{uuid4()}/playback", json={"kind": "proxy-live"}, headers=auth()
        )
        self.assertEqual(missing.status_code, 404)

    def test_live_ticket_plays_and_carries_no_credentials(self):
        directory = Path(self.integration.proxy_live_dir) / self.uid
        directory.mkdir()
        (directory / "index.m3u8").write_bytes(SECRET_BYTES)
        (directory / "000000001.ts").write_bytes(b"\x47" * 188)
        (directory / "private.m3u8").write_text("private")
        response = self.ticket({"kind": "proxy-live"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertTrue(body["live"])
        self.assertEqual(
            body["expires_at"],
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + 60)),
        )
        url = self.path_of(body["url"])
        playlist = self.client.get(url)  # no Authorization header at all
        self.assertEqual(playlist.status_code, 200)
        self.assertEqual(playlist.headers["cache-control"], "no-store")
        self.assertEqual(playlist.content, SECRET_BYTES)
        segment = self.client.get(url.replace("index.m3u8", "000000001.ts"))
        self.assertEqual(segment.content, b"\x47" * 188)
        self.assertEqual(
            self.client.get(url.replace("index.m3u8", "private.m3u8")).status_code, 404
        )

    def renditions(self):
        directory = Path(self.integration.proxy_live_dir) / self.uid
        directory.mkdir(exist_ok=True)
        for name in (
            "master.m3u8",
            "v.m3u8",
            "a0.m3u8",
            "a1.m3u8",
            "index.m3u8",
            "private.m3u8",
        ):
            (directory / name).write_bytes(b"#EXTM3U\n" + name.encode())
        for part in ("v", "a0", "a1"):
            (directory / part).mkdir(exist_ok=True)
            (directory / part / "000000001.ts").write_bytes(b"\x47" + part.encode())
            (directory / part / "private.json").write_text("map")
        return directory

    def test_live_ticket_prefers_master_and_falls_back_to_index(self):
        directory = Path(self.integration.proxy_live_dir) / self.uid
        directory.mkdir()
        (directory / "index.m3u8").write_bytes(SECRET_BYTES)
        first = self.ticket({"kind": "proxy-live"}).json()["url"]
        self.assertTrue(first.endswith("/live/index.m3u8"), first)
        self.renditions()
        second = self.ticket({"kind": "proxy-live"}).json()["url"]
        self.assertTrue(second.endswith("/live/master.m3u8"), second)

    def test_rendition_files_are_served_under_the_same_signed_path(self):
        self.renditions()
        url = self.path_of(self.ticket({"kind": "proxy-live"}).json()["url"])
        base = url.rsplit("/", 1)[0]
        for tail, expected in (
            ("master.m3u8", b"#EXTM3U\nmaster.m3u8"),
            ("v.m3u8", b"#EXTM3U\nv.m3u8"),
            ("a1.m3u8", b"#EXTM3U\na1.m3u8"),
            ("v/000000001.ts", b"\x47v"),
            ("a1/000000001.ts", b"\x47a1"),
        ):
            response = self.client.get(f"{base}/{tail}")  # no Authorization header
            self.assertEqual(response.status_code, 200, tail)
            self.assertEqual(response.content, expected, tail)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_rendition_negative_controls_serve_no_media_byte(self):
        self.renditions()
        self.serve_dvr()
        url = self.path_of(self.ticket({"kind": "proxy-live"}).json()["url"])
        base = url.rsplit("/", 1)[0]
        token = base.split("/")[2]
        expiry, signature = token.split(".")
        other = str(uuid4())
        dvr = self.path_of(
            self.ticket({"kind": "proxy-dvr", "session_id": self.session}).json()["url"]
        )
        attacks = {
            "private playlist": f"{base}/private.m3u8",
            "rendition map": f"{base}/v/private.json",
            "unknown part": f"{base}/x/000000001.ts",
            "track out of range": f"{base}/a9.m3u8",
            "track dir out of range": f"{base}/a9/000000001.ts",
            "playlist in a rendition dir": f"{base}/v/index.m3u8",
            "deeper path": f"{base}/v/a0/000000001.ts",
            "traversal in part": f"{base}/..%2f/000000001.ts",
            "traversal in name": f"{base}/v/..%2fprivate.json",
            "no signature": f"{base}/master.m3u8".replace(token, expiry),
            "other channel": f"{base}/master.m3u8".replace(self.uid, other),
            "later expiry": f"{base}/master.m3u8".replace(
                token, f"{int(expiry) + 999}.{signature}"
            ),
            "dvr ticket on live rendition": f"{base}/v/000000001.ts".replace(
                token, dvr.split("/")[2]
            ),
        }
        for name, attack in attacks.items():
            with self.subTest(name):
                response = self.client.get(attack)
                self.assertIn(response.status_code, {403, 404}, name)
                self.assertNotIn(b"#EXTM3U", response.content, name)
                self.assertNotIn(b"\x47", response.content, name)
        self.assertEqual(self.client.get(f"{base}/master.m3u8").status_code, 200)
        self.clock[0] = NOW + 60
        for tail in ("master.m3u8", "v.m3u8", "a1/000000001.ts"):
            self.assertEqual(self.client.get(f"{base}/{tail}").status_code, 403, tail)

    def test_a_rendition_file_that_is_a_link_is_not_served(self):
        directory = self.renditions()
        (directory / "v" / "000000002.ts").symlink_to(
            self.integration.playback_key_file
        )
        base = self.path_of(self.ticket({"kind": "proxy-live"}).json()["url"]).rsplit(
            "/", 1
        )[0]
        response = self.client.get(f"{base}/v/000000002.ts")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(KEY.encode(), response.content)

    def test_live_not_ready_is_409(self):
        url = self.path_of(self.ticket({"kind": "proxy-live"}).json()["url"])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "proxy_not_ready")

    def test_dvr_ticket_serves_proxy_playlist_and_segment(self):
        self.serve_dvr()
        body = self.ticket({"kind": "proxy-dvr", "session_id": self.session}).json()
        self.assertFalse(body["live"])
        url = self.path_of(body["url"])
        self.assertEqual(self.client.get(url).content, SECRET_BYTES)
        segment = url.rsplit("/", 1)[0] + "/0/000000001.ts"
        self.assertEqual(self.client.get(segment).content, b"\x47" * 188)

    def test_dvr_session_of_another_channel_gets_no_ticket(self):
        self.serve_dvr()
        self.dvr[f"/api/v1/sessions/{self.session}"] = (
            200,
            json.dumps({"channel_id": str(uuid4())}).encode(),
        )
        self.assertEqual(
            self.ticket({"kind": "proxy-dvr", "session_id": self.session}).status_code,
            404,
        )
        self.assertEqual(
            self.ticket({"kind": "proxy-dvr", "session_id": "../x"}).status_code, 422
        )

    def test_negative_set_gives_zero_media_bytes(self):
        directory = Path(self.integration.proxy_live_dir) / self.uid
        directory.mkdir()
        (directory / "index.m3u8").write_bytes(SECRET_BYTES)
        self.serve_dvr()
        live = self.path_of(self.ticket({"kind": "proxy-live"}).json()["url"])
        dvr = self.path_of(
            self.ticket({"kind": "proxy-dvr", "session_id": self.session}).json()["url"]
        )
        token = live.split("/")[2]
        expiry, signature = token.split(".")
        other = str(uuid4())
        flipped = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        attacks = {
            "no signature": live.replace(token, expiry),
            "empty signature": live.replace(token, f"{expiry}."),
            "bad signature": live.replace(token, f"{expiry}.{flipped}"),
            "later expiry": live.replace(token, f"{int(expiry) + 1000}.{signature}"),
            "other channel": live.replace(self.uid, other),
            "live ticket on dvr route": dvr.replace(dvr.split("/")[2], token),
            "dvr ticket on live route": live.replace(token, dvr.split("/")[2]),
            "other session": dvr.replace(self.session, str(uuid4())),
            "original route": f"/play/{token}/{self.uid}/original/index.m3u8",
            "dvr original path": f"/dvr/{self.session}/index.m3u8",
            "traversal": live.replace("index.m3u8", "..%2f..%2fkey"),
            "traversal 2": live.replace("/live/", "/live/../dvr/"),
        }
        for name, url in attacks.items():
            with self.subTest(name):
                response = self.client.get(url)
                self.assertIn(response.status_code, {403, 404, 405}, name)
                self.assertNotIn(b"#EXTM3U", response.content, name)
                self.assertNotIn(b"\x47", response.content, name)
        self.clock[0] = NOW + 60  # the ticket expires exactly at its expiry second
        self.assertEqual(self.client.get(live).status_code, 403)
        self.assertEqual(self.client.get(dvr).status_code, 403)

    def test_the_signature_binds_every_input(self):
        key = bytes.fromhex(KEY)
        good = sign(key, self.uid, "proxy-live", "-", NOW + 60)
        token = f"{NOW + 60}.{good}"
        self.assertTrue(check(key, self.uid, "proxy-live", "-", token, NOW))
        for args in (
            (str(uuid4()), "proxy-live", "-"),
            (self.uid, "proxy-dvr", "-"),
            (self.uid, "proxy-live", "other"),
        ):
            self.assertFalse(check(key, *args, token, NOW))
        self.assertFalse(check(bytes(32), self.uid, "proxy-live", "-", token, NOW))
        self.assertFalse(check(key, self.uid, "proxy-live", "-", token, NOW + 60))
        self.assertFalse(check(key, self.uid, "proxy-live", "-", "x" * 5000, NOW))

    def test_without_integration_the_accepted_contract_is_unchanged(self):
        plain = TestClient(create_app(self.settings))
        self.addCleanup(plain.close)
        value = plain.get(f"{API}/{self.uid}/telemetry", headers=auth(MONITOR)).json()
        self.assertEqual(
            value, {"available": False, "reason": "supervisor_not_connected"}
        )
        self.assertEqual(
            plain.post(
                f"{API}/{self.uid}/playback",
                json={"kind": "proxy-live"},
                headers=auth(),
            ).status_code,
            404,
        )
        committed = json.loads(Path("docs/openapi.json").read_text())
        self.assertEqual(plain.get("/openapi.json").json(), committed)
        paths = set(plain.get("/openapi.json").json()["paths"])
        self.assertFalse(
            {
                p
                for p in paths
                if "playback" in p or "monitoring" in p or p.startswith("/play")
            }
        )


if __name__ == "__main__":
    unittest.main()
