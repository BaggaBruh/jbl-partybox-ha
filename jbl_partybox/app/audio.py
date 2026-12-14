"""Run each opted-in receiver only while the selected Bluetooth audio output exists."""
import asyncio
import ipaddress
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import NamedTuple

from ifaddr import get_adapters
from zeroconf import IPVersion
from zeroconf.asyncio import AsyncZeroconf

import bluez
import protocol as p

log = logging.getLogger("partybox.audio")
PULSE_SERVER = os.environ.get("PULSE_SERVER", "unix:/run/audio/pulse.sock")


class Playback:
    """Serialize receiver changes and stop the previous output before granting audio."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.owner = None
        self.session = 0

    async def take(self, receiver):
        if self.owner is not None and self.owner is not receiver:
            await self.owner.interrupt()
        self.owner = receiver
        self.session += 1

    def release(self, receiver):
        if self.owner is receiver:
            self.owner = None


class Output(NamedTuple):
    sink: str
    index: int
    name: str
    address: str


def lan_address():
    routes = [line.split() for line in Path("/proc/net/route").read_text().splitlines()[1:]]
    default = min((r for r in routes if r[1] == "00000000" and r[7] == "00000000"),
                  key=lambda r: int(r[6]), default=None)
    addresses = []
    for adapter in get_adapters():
        if default and adapter.name != default[0]:
            continue
        for entry in adapter.ips:
            if entry.is_IPv4:
                ip = ipaddress.ip_address(entry.ip)
                if ip.is_private and not ip.is_loopback and not ip.is_link_local:
                    addresses.append(entry.ip)
    if len(addresses) != 1:
        raise RuntimeError("no unique local IPv4 address for audio playback")
    return addresses[0]


def target(mgr, sinks):
    address = mgr.address or mgr.autoconnect_target()
    if not address or (address not in mgr.known and not mgr.paired.get(address, {}).get("partybox")):
        return None
    for sink in sinks:
        if sink.port_active and sink.port_active.available == "no":
            continue
        props = sink.proplist
        if (props.get("bluetooth.protocol") == "a2dp_sink"
                and props.get("device.string", "").upper() == address.upper()
                and bluez._on_adapter(props.get("bluez.path", ""))):
            name = mgr.state.get("name") or sink.description or mgr.device_name(address)
            return Output(sink.name, sink.index, name, address)
    return None


async def _watch_outputs(pulse, changed):
    async for _ in pulse.subscribe_events("sink", "card", "sink_input"):
        changed.set()


async def _select_input(mgr, name, selected, previous):
    if not p.is_310(mgr.state.get("product_id")) or mgr.address != selected.address:
        return None
    connected = mgr.status == "connected"
    current = (mgr.playback.session, connected)
    if current != previous:
        if not connected:
            log.warning("%s: cannot select Bluetooth until speaker control reconnects", name)
        else:
            try:
                await mgr.action("audio_source", "bluetooth")
            except Exception as exc:
                log.warning("%s: could not select Bluetooth input: %s", name, str(exc) or type(exc).__name__)
    return current


@asynccontextmanager
async def _advertise(backend, selected, playback):
    ip = await asyncio.to_thread(lan_address)
    async with backend.receiver(ip, selected, playback) as (info, worker):
        async with AsyncZeroconf(interfaces=[ip], ip_version=IPVersion.V4Only) as zc:
            announcements = await zc.async_register_service(info)
            try:
                yield worker
            finally:
                announcements.cancel()
                goodbyes = await zc.async_unregister_service(info)
                await goodbyes


async def _monitor(mgr, name, backend, pulse):
    changed = asyncio.Event()
    watcher = asyncio.create_task(_watch_outputs(pulse, changed))

    async def output():
        changed.clear()
        async with asyncio.timeout(5):
            return target(mgr, await pulse.sink_list())

    async def wait_for_change():
        # Check speaker selection and receiver health even without PulseAudio events.
        if watcher.done():
            await watcher
            raise RuntimeError("Lost the PulseAudio subscription.")
        try:
            await asyncio.wait_for(changed.wait(), 2)
        except TimeoutError:
            pass

    try:
        while True:
            selected = await output()
            if not selected:
                await mgr.service_status(name, "waiting for the selected speaker's Bluetooth audio output (A2DP).",
                                         warning=True)
                await wait_for_change()
                continue
            async with _advertise(backend, selected, mgr.playback) as worker:
                previous = None
                while await output() == selected:
                    await mgr.service_status(name, "ready")
                    if name == "AirPlay":
                        await worker.update(pulse)
                    if mgr.playback.owner is worker:
                        previous = await _select_input(mgr, name, selected, previous)
                    else:
                        previous = None
                    await wait_for_change()
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


async def run(mgr, name):
    from pulsectl_asyncio import PulseAsync

    if name == "AirPlay":
        import airplay as backend
    else:
        import cast as backend
    if mgr.playback is None:
        mgr.playback = Playback()
    await asyncio.to_thread(backend.check)
    while True:
        try:
            with PulseAsync("PartyBox " + name, server=PULSE_SERVER) as pulse:
                try:
                    await pulse.connect(timeout=5)
                except Exception as exc:
                    raise RuntimeError("Cannot reach Home Assistant audio. Check PulseAudio.") from exc
                await _monitor(mgr, name, backend, pulse)
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
            await mgr.service_status(name, f"unavailable. {reason} Retrying in 15 s.", warning=True)
            await asyncio.sleep(15)
