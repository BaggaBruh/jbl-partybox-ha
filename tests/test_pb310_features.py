"""PartyBox 310 verified controls, light-info parsing, health checks, and partial Classic replies."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fastclock  # noqa: E402,F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jbl_partybox" / "app"))
import bluez  # noqa: E402
import protocol as p  # noqa: E402
import speaker  # noqa: E402

speaker.STATE_FILE = Path(tempfile.gettempdir()) / "last_device_pb310.json"
speaker.STATE_FILE.unlink(missing_ok=True)

# Audio source setter
assert p.set_audio_source("bluetooth") == bytes.fromhex("aa 13 04 00 36 01 01")
assert p.set_audio_source("aux") == bytes.fromhex("aa 13 04 00 36 01 02")
assert p.set_audio_source("usb") == bytes.fromhex("aa 13 04 00 36 01 03")

# Light info request, flash modes, color lock, and AA 32 parsing
assert p.req_light_info() == bytes.fromhex("aa 31 00")
assert p.set_light_toggle("flash_constant", True) == bytes.fromhex("aa 33 04 00 33 01 01")
assert p.set_light_toggle("flash_music", False) == bytes.fromhex("aa 33 04 00 34 01 00")
assert p.set_light_toggle("flash_selective", True) == bytes.fromhex("aa 33 04 00 35 01 01")
assert p.set_light_toggle("light_color_lock", False) == bytes.fromhex("aa 33 04 00 36 01 00")

light_payload = bytes.fromhex("00 31 01 04 32 03 00 ff 33 33 01 01 34 01 00 35 01 01 36 01 00")
parsed = p.parse_frame(p.RESP_LIGHT_INFO, light_payload)
assert parsed == {
    "light_pattern": 4,
    "light_on": True,
    "light_color": "#00ff33",
    "flash_constant": True,
    "flash_music": False,
    "flash_selective": True,
    "light_color_lock": False,
}, parsed

# PB310 capability filtering
caps = p.capabilities({"product_id": "1F5D"})
assert list(caps["light_patterns"].values()) == ["Rock", "Neon", "Club", "Flow", "Ripple"]
assert caps["audio_sources"] == ["bluetooth", "aux", "usb"]
assert not caps["power_off"]
assert all(caps[name] for name in p.LIGHT_TOGGLES)
assert p.capabilities({"product_id": "5D1F"}) == caps
for pid in ("1F61", None):
    other = p.capabilities({"product_id": pid, **parsed})
    assert other["light_patterns"] == p.LIGHT_PATTERNS
    assert not other["audio_sources"]
    assert not any(other[name] for name in p.LIGHT_TOGGLES)

# Startup Bluetooth BLE and L2CAP health checks
m = speaker.SpeakerManager(auto_connect=False)
m.health = {"error": None, "adapters": [{"id": "hci0", "address": "00:11:22:33:44:55", "name": "hci0", "powered": True, "ble": False}], "l2cap": True}
assert "BLE" in m._bluetooth_problem()["problem"]
m.health = {"error": None, "adapters": [{"id": "hci0", "address": "00:11:22:33:44:55", "name": "hci0", "powered": True, "ble": True}], "l2cap": False}
assert "L2CAP" in m._bluetooth_problem()["problem"]
m.health = {"error": None, "adapters": [{"id": "hci0", "address": "00:11:22:33:44:55", "name": "hci0", "powered": True, "ble": True}], "l2cap": True}
assert m._bluetooth_problem()["problem"] is None


# Missing full device info is normal on a working 310 Classic link.
async def test_partial_devinfo_and_light_off():
    sent = []

    class FakeAtt:
        is_connected = True

        async def write(self, data):
            sent.append(data)
            if data == p.req_player_info():
                await mgr._handle(p.frame(p.RESP_PLAYER_INFO, bytes([0, 0x42, 1, 12])))
            elif data == p.req_feature_info():
                await mgr._handle(p.frame(p.RET_FEATURE_INFO, bytes.fromhex("a1 03 01 37 00 a3 01 01 a5 01 01")))

        async def close(self):
            self.is_connected = False

    mgr = speaker.SpeakerManager(auto_connect=True)
    mgr.address, mgr.status, mgr.transport = "12:34:56:78:9A:BC", "connected", "att"
    mgr.link = FakeAtt()

    props = {"ManufacturerData": {0x0ECB: bytes.fromhex("5d 1f 00")}}
    mgr.state["product_id"] = bluez.advertised_product(props)
    assert mgr.state["product_id"] == "1F5D"
    await mgr.refresh()
    assert mgr.state.get("firmware") == "1.55.0", mgr.state
    assert mgr._link_up()

    # Turning lights off clears pattern and all three flash modes
    sent.clear()
    await mgr.action("light", False)
    assert sent.count(p.req_light_info()) == 1
    assert p.set_light_pattern(0) in sent
    assert p.set_light_toggle("flash_constant", False) in sent
    assert p.set_light_toggle("flash_music", False) in sent
    assert p.set_light_toggle("flash_selective", False) in sent


fastclock.run(test_partial_devinfo_and_light_off())
print("ok")
