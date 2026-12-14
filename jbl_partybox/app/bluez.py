"""BlueZ D-Bus helpers (Linux only) for dual-mode speakers.

A PartyBox is both a classic (BR/EDR) and a BLE device on the same address. When BlueZ is
connected over BR/EDR, no BLE GATT services show up; these helpers report what BlueZ sees
and let us re-create the classic link from the host side.
"""
import asyncio
import logging
import socket
from contextlib import asynccontextmanager

try:
    from dbus_fast import BusType, Message, MessageType, Variant
    from dbus_fast.aio import MessageBus
except ImportError:  # not on Linux
    MessageBus = None

BLUEZ = "org.bluez"
log = logging.getLogger("partybox.bluez")
adapter = None  # adapter id ("hci0") to use; None means BlueZ's first one
_INTERESTING = ("Paired", "Bonded", "Trusted", "Connected", "ServicesResolved", "AddressType", "Class", "Name")


def _on_adapter(path):
    return adapter is None or path.startswith(f"/org/bluez/{adapter}/")


async def _objects(bus):
    reply = await bus.call(Message(
        destination=BLUEZ, path="/", interface="org.freedesktop.DBus.ObjectManager", member="GetManagedObjects",
    ))
    if reply.message_type == MessageType.ERROR:
        raise RuntimeError(reply.error_name)
    return reply.body[0]


def _adapters(objects):
    found = []
    for path, ifaces in sorted(objects.items()):
        a = ifaces.get("org.bluez.Adapter1")
        if a:
            found.append({
                "id": path.rsplit("/", 1)[-1], "address": a["Address"].value,
                "name": (a["Alias"].value if "Alias" in a else "") or path.rsplit("/", 1)[-1],
                "powered": bool(a["Powered"].value),
                "ble": "central" in a["Roles"].value if "Roles" in a else None,
            })
    return found


async def health():
    """{"error": why BlueZ can't be used or None, "adapters": [...], "l2cap": bool}."""
    try:
        socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP).close()
        l2cap = True
    except (AttributeError, OSError):
        l2cap = False
    if MessageBus is None:
        return {"error": "BlueZ isn't available on this system", "adapters": [], "l2cap": l2cap}
    try:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    except Exception as e:
        return {"error": f"can't reach D-Bus ({e})", "adapters": [], "l2cap": l2cap}
    try:
        return {"error": None, "adapters": _adapters(await _objects(bus)), "l2cap": l2cap}
    except Exception as e:
        return {"error": f"can't reach BlueZ ({e})", "adapters": [], "l2cap": l2cap}
    finally:
        bus.disconnect()


async def set_powered(adapter_id, on=True):
    """Returns None or an error string, e.g. when rfkill blocks the adapter."""
    if MessageBus is None:
        return "BlueZ not available"
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        reply = await bus.call(Message(
            destination=BLUEZ, path=f"/org/bluez/{adapter_id}", interface="org.freedesktop.DBus.Properties",
            member="Set", signature="ssv", body=["org.bluez.Adapter1", "Powered", Variant("b", on)],
        ))
        return reply.error_name if reply.message_type == MessageType.ERROR else None
    finally:
        bus.disconnect()


async def _adapter_path(bus):
    if adapter:
        return f"/org/bluez/{adapter}"
    found = _adapters(await _objects(bus))
    if not found:
        raise RuntimeError("no Bluetooth adapter")
    return f"/org/bluez/{found[0]['id']}"


async def _discovery(bus, on):
    path = await _adapter_path(bus)
    if on:
        # One session covers both LE advertisements and classic pairing mode.
        await bus.call(Message(
            destination=BLUEZ, path=path, interface="org.bluez.Adapter1", member="SetDiscoveryFilter",
            signature="a{sv}", body=[{"Transport": Variant("s", "auto")}],
        ))
    reply = await bus.call(Message(
        destination=BLUEZ, path=path, interface="org.bluez.Adapter1", member="StartDiscovery" if on else "StopDiscovery",
    ))
    if on and reply.message_type == MessageType.ERROR:
        raise RuntimeError(_error("StartDiscovery", reply))


def _advertises_le(props):
    return "AdvertisingFlags" in props or bool(props.get("ServiceData")) or props.get("AddressType") == "random"


def advertised_product(props):
    # The 310 advertises its product ID little-endian, even after a rename.
    data = props.get("ManufacturerData", {}).get(0x0ECB, b"")
    if getattr(data, "value", data)[:2] == b"\x5d\x1f":
        return "1F5D"
    return None


def _looks_like_speaker(props, speaker_uuids):
    name = props.get("Alias") or props.get("Name") or props["Address"]
    uuids = {u.lower() for u in [*props.get("UUIDs", []), *props.get("ServiceData", {})]}
    partybox = bool(uuids & speaker_uuids) or "partybox" in name.lower() or bool(advertised_product(props))
    # A renamed speaker often doesn't show its PartyBox service once it's connected for audio, so
    # also accept everything of the audio/video major class (not phones, keyboards).
    return name, partybox, partybox or (props.get("Class", 0) >> 8) & 0x1F == 4


async def discover_nearby(seconds, speaker_uuids):
    """Speaker-like devices in range, including classic-only ones."""
    if MessageBus is None:
        return []
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        await _discovery(bus, True)
        await asyncio.sleep(seconds)
        found = []
        for path, ifaces in (await _objects(bus)).items():
            dev = ifaces.get("org.bluez.Device1")
            if not dev or not _on_adapter(path):
                continue
            props = {k: v.value for k, v in dev.items()}
            if "RSSI" not in props:
                continue
            name, partybox, speaker = _looks_like_speaker(props, speaker_uuids)
            if speaker:
                found.append({"address": props["Address"], "name": name, "partybox": partybox,
                              "rssi": props["RSSI"], "ble": _advertises_le(props),
                              "product_id": advertised_product(props)})
        return found
    finally:
        bus.disconnect()  # also ends this client's discovery session


@asynccontextmanager
async def _prefer_bearer(bus, path, props, bearer):
    previous = props.get("PreferredBearer")
    if not previous or previous == bearer:
        yield
        return

    async def set_bearer(value):
        return await bus.call(Message(
            destination=BLUEZ, path=path, interface="org.freedesktop.DBus.Properties", member="Set",
            signature="ssv", body=["org.bluez.Device1", "PreferredBearer", Variant("s", value)],
        ))

    reply = await set_bearer(bearer)
    if reply.message_type == MessageType.ERROR:
        log.warning("Could not prefer %s. Using the BlueZ default (%s)", bearer, reply.error_name)
    try:
        yield
    finally:
        if reply.message_type != MessageType.ERROR:
            restored = await set_bearer(previous)
            if restored.message_type == MessageType.ERROR:
                log.warning("Could not restore the Bluetooth bearer (%s)", restored.error_name)


@asynccontextmanager
async def prefer_le(device):
    """Keep Device1.Connect from opening audio for an unpaired BLE controller."""
    details = getattr(device, "details", None)
    path = details.get("path") if isinstance(details, dict) else None
    props = details.get("props", {}) if path else {}
    if (not path or not _on_adapter(path) or not props.get("PreferredBearer")
            or props.get("Paired") or props.get("Bonded") or props.get("Connected")):
        yield
        return
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        async with _prefer_bearer(bus, path, props, "le"):
            yield
    finally:
        bus.disconnect()


async def _pair_audio(bus, path, props, timeout):
    """Use a temporary agent only on the bus making this explicit pairing request."""
    agent = "/partybox/agent"
    registered = await bus.call(Message(
        destination=BLUEZ, path="/org/bluez", interface="org.bluez.AgentManager1", member="RegisterAgent",
        signature="os", body=[agent, "NoInputNoOutput"],
    ))
    if registered.message_type == MessageType.ERROR:
        return _error("RegisterAgent", registered)

    def authorize(msg):
        if (msg.message_type != MessageType.METHOD_CALL or msg.sender != registered.sender
                or msg.path != agent or msg.interface != "org.bluez.Agent1"):
            return None
        if msg.member in ("Cancel", "Release"):
            return Message.new_method_return(msg)
        if msg.body[:1] == [path] and msg.member in ("RequestAuthorization", "RequestConfirmation", "AuthorizeService"):
            return Message.new_method_return(msg)
        return Message.new_error(msg, "org.bluez.Error.Rejected", "Unexpected pairing request")

    bus.add_message_handler(authorize)
    async with _prefer_bearer(bus, path, props, "bredr"):
        reply = await asyncio.wait_for(bus.call(Message(
            destination=BLUEZ, path=path, interface="org.bluez.Device1", member="Pair",
        )), timeout)
    if reply.message_type == MessageType.ERROR and "AlreadyExists" not in reply.error_name:
        return _error("Pair", reply)
    return None


async def pair(address, timeout=30.0):
    """Pair and trust a speaker for Classic audio. Closing this bus releases its agent."""
    if MessageBus is None:
        return "BlueZ not available"
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        path, props = await _find_device(bus, address)
        if path is None:  # BlueZ forgets unpaired devices about 30 s after the scan
            await _discovery(bus, True)
            for _ in range(40):
                await asyncio.sleep(0.25)
                path, props = await _find_device(bus, address)
                if path:
                    break
            await _discovery(bus, False)
            if path is None:
                return "speaker not found; is it in pairing mode?"
        if not (props.get("Bonded") or props.get("Paired")):
            if err := await _pair_audio(bus, path, props, timeout):
                return err
        reply = await bus.call(Message(
            destination=BLUEZ, path=path, interface="org.freedesktop.DBus.Properties", member="Set",
            signature="ssv", body=["org.bluez.Device1", "Trusted", Variant("b", True)],
        ))
        return _error("Trusted", reply) if reply.message_type == MessageType.ERROR else None
    except asyncio.TimeoutError:
        return "timed out; is the speaker in pairing mode?"
    finally:
        bus.disconnect()


async def cancel_pairing(address):
    if MessageBus is None:
        return
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        path, _ = await _find_device(bus, address)
        if path:
            await bus.call(Message(destination=BLUEZ, path=path, interface="org.bluez.Device1", member="CancelPairing"))
    finally:
        bus.disconnect()


async def _find_device(bus, address):
    reply = await bus.call(Message(
        destination=BLUEZ, path="/", interface="org.freedesktop.DBus.ObjectManager", member="GetManagedObjects",
    ))
    if reply.message_type == MessageType.ERROR:
        return None, None
    for path, ifaces in reply.body[0].items():
        dev = ifaces.get("org.bluez.Device1")
        if dev and _on_adapter(path) and dev["Address"].value.upper() == address.upper():
            return path, {k: v.value for k, v in dev.items()}
    return None, None


async def device_info(address):
    """Returns a short dict of the BlueZ Device1 state, or None."""
    if MessageBus is None:
        return None
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        _, props = await _find_device(bus, address)
        if props is None:
            return None
        info = {k: props[k] for k in _INTERESTING if k in props}
        if "Class" in info:
            info["Class"] = hex(info["Class"])  # present only when BlueZ has seen it over BR/EDR
        info["UUIDs"] = len(props.get("UUIDs", []))
        return info
    finally:
        bus.disconnect()


async def dump_device(address):
    """Device1 UUIDs plus any GATT objects BlueZ created under the device, for diagnostics."""
    if MessageBus is None:
        return None
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        reply = await bus.call(Message(
            destination=BLUEZ, path="/", interface="org.freedesktop.DBus.ObjectManager", member="GetManagedObjects",
        ))
        objects = reply.body[0]
        path, props = await _find_device(bus, address)
        if path is None:
            return None
        children = sorted(
            f"{p[len(path):]}:{','.join(i.split('.')[-1] for i in ifaces if i.startswith('org.bluez'))}"
            for p, ifaces in objects.items() if p.startswith(path + "/")
        )
        uuids = [u[4:8] if u.endswith("-0000-1000-8000-00805f9b34fb") else u for u in props.get("UUIDs", [])]
        return {"uuids": uuids, "objects": children}
    finally:
        bus.disconnect()



async def link_state(address):
    """Report the host's audio link separately from a control-only LE connection."""
    if MessageBus is None:
        return None
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        objects = await _objects(bus)
        for path, ifaces in objects.items():
            dev = ifaces.get("org.bluez.Device1")
            if dev and _on_adapter(path) and dev["Address"].value.upper() == address.upper():
                audio = any(p.startswith(path + "/") and "org.bluez.MediaTransport1" in i
                            for p, i in objects.items())
                props = {k: v.value for k, v in dev.items()}
                classic = ifaces.get("org.bluez.Bearer.BREDR1", {}).get("Connected")
                return {
                    "connected": props["Connected"],
                    "audio": audio,
                    "has_a2dp": any(u.startswith("0000110b") for u in props.get("UUIDs", [])),
                    "product_id": advertised_product(props),
                    "ble": _advertises_le(props),
                    "paired": bool(props.get("Paired") or props.get("Bonded")),
                    "classic": classic.value if classic else audio,
                }
        return None
    finally:
        bus.disconnect()


async def paired_devices(speaker_uuids):
    """Paired audio devices: [{"address", "name", "partybox": advertises a PartyBox service/name}]."""
    if MessageBus is None:
        return []
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        reply = await bus.call(Message(
            destination=BLUEZ, path="/", interface="org.freedesktop.DBus.ObjectManager", member="GetManagedObjects",
        ))
        if reply.message_type == MessageType.ERROR:
            return []
        found = []
        for path, ifaces in reply.body[0].items():
            dev = ifaces.get("org.bluez.Device1")
            if not dev or not _on_adapter(path):
                continue
            props = {k: v.value for k, v in dev.items()}
            if not (props.get("Paired") or props.get("Bonded")):
                continue
            name, partybox, speaker = _looks_like_speaker(props, speaker_uuids)
            if speaker:
                found.append({"address": props["Address"], "name": name, "partybox": partybox,
                              "product_id": advertised_product(props)})
        return found
    finally:
        bus.disconnect()


async def media_control(address, action):
    """Send AVRCP to the player on the selected Bluetooth device."""
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        objects = await _objects(bus)
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if not device or not _on_adapter(path) or device["Address"].value.upper() != address.upper():
                continue
            control = interfaces.get("org.bluez.MediaControl1")
            if not control or "Player" not in control:
                continue
            reply = await bus.call(Message(
                destination=BLUEZ, path=control["Player"].value,
                interface="org.bluez.MediaPlayer1", member=action.capitalize(),
            ))
            if reply.message_type == MessageType.ERROR:
                raise RuntimeError(_error(action, reply))
            return True
        return False
    finally:
        bus.disconnect()


async def disconnect(address):
    """Device1.Disconnect, which also aborts a host connect still in progress."""
    if MessageBus is None:
        return
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        path, _ = await _find_device(bus, address)
        if path:
            reply = await bus.call(Message(destination=BLUEZ, path=path, interface="org.bluez.Device1", member="Disconnect"))
            if reply.message_type == MessageType.ERROR and reply.error_name != "org.bluez.Error.NotConnected":
                raise RuntimeError(_error("Disconnect", reply))
    finally:
        bus.disconnect()


BLOCK_SECONDS = 2  # how long the speaker is kept out while the host takes the link
BUSY_WAIT_SECONDS = 5  # how long to let a connect already in flight finish


def _error(member, reply):
    # BlueZ puts the actual reason (e.g. "br-connection-busy") in the message body
    detail = reply.body[0] if reply.body and isinstance(reply.body[0], str) else ""
    return f"{member}: {reply.error_name}" + (f" ({detail})" if detail else "")


async def relink(address, timeout=30.0, block=False):
    """Drop the speaker's link and re-create it from the host side (Device1.Connect).

    Sessions on a link the speaker set up itself (auto-reconnect of audio) get our control
    channel closed after a few seconds; on a host-initiated link it stays up. A trusted speaker
    reconnects by itself within about a second of being dropped and then wins the race against
    our Connect. With `block`, the speaker is blocked in BlueZ (pairing kept) for BLOCK_SECONDS so
    its own reconnect is rejected, then unblocked right before our Connect. Returns None on
    success or an error string.
    """
    if MessageBus is None:
        return "BlueZ not available"
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    blocked = False
    try:
        path, props = await _find_device(bus, address)
        if path is None:
            return "device unknown to BlueZ"

        async def call(member):
            reply = await asyncio.wait_for(bus.call(Message(
                destination=BLUEZ, path=path, interface="org.bluez.Device1", member=member,
            )), timeout)
            return None if reply.message_type != MessageType.ERROR else _error(member, reply)

        async def set_blocked(on):
            reply = await bus.call(Message(
                destination=BLUEZ, path=path, interface="org.freedesktop.DBus.Properties", member="Set",
                signature="ssv", body=["org.bluez.Device1", "Blocked", Variant("b", on)],
            ))
            return None if reply.message_type != MessageType.ERROR else _error("Blocked", reply)

        async def wait_connected(want, seconds):
            for _ in range(int(seconds / 0.25)):
                _, now = await _find_device(bus, address)
                if bool(now and now.get("Connected")) == want:
                    return True
                await asyncio.sleep(0.25)
            return False

        if props.get("Blocked"):  # left over from an interrupted relink
            await set_blocked(False)
        if block:
            err = await set_blocked(True)  # also drops the speaker's current link
            if err:
                return err
            blocked = True
            await wait_connected(False, 5)
            await asyncio.sleep(BLOCK_SECONDS)
            blocked = bool(await set_blocked(False))
        elif props.get("Connected"):
            await call("Disconnect")
            await wait_connected(False, 5)
            await asyncio.sleep(1)
        err = await call("Connect")
        if err and ("InProgress" in err or "busy" in err):
            # Something (usually the speaker itself) is already connecting; let it finish so the
            # next attempt starts from a settled link instead of colliding with it again.
            await wait_connected(True, BUSY_WAIT_SECONDS)
        return None if err is None or "AlreadyConnected" in err else err
    except asyncio.TimeoutError:
        return "timed out"
    finally:
        if blocked:  # never leave the speaker blocked, also when cancelled
            try:
                await asyncio.wait_for(bus.call(Message(
                    destination=BLUEZ, path=path, interface="org.freedesktop.DBus.Properties", member="Set",
                    signature="ssv", body=["org.bluez.Device1", "Blocked", Variant("b", False)],
                )), 3)
            except Exception:
                pass
        bus.disconnect()
