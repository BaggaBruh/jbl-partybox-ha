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
        self.owner = self.paused = None
        self.session = 0
        self.output = self.sink = self.pulse = None
        self.changed = asyncio.Event()

    def update(self, pulse, sink, output):
        self.pulse, self.sink, self.output = pulse, sink, output
        self.changed.set()
        self.changed = asyncio.Event()

    @property
    def volume(self):
        return min(1.0, self.sink.volume.value_flat)

    async def set_volume(self, level):
        if self.sink is None:
            raise RuntimeError("Bluetooth audio output disconnected.")
        if not 0 <= level <= 1:
            raise ValueError("Volume must be between 0 and 100%.")
        async with asyncio.timeout(3):
            await self.pulse.volume_set_all_chans(self.sink, level)

    async def take(self, receiver):
        if self.owner is not None and self.owner is not receiver:
            await self.owner.interrupt()
        self.owner, self.paused = receiver, None
        self.session += 1

    def release(self, receiver, *, paused=False):
        if self.owner is receiver:
            self.owner = None
            if paused:
                self.paused = receiver
        if not paused and self.paused is receiver:
            self.paused = None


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
    address = mgr.audio_address
    if not address or (address not in mgr.known and not mgr.paired.get(address, {}).get("partybox")):
        return None
    for sink in sinks:
        if sink.port_active and sink.port_active.available == "no":
            continue
        props = sink.proplist
        if (props.get("bluetooth.protocol") == "a2dp_sink"
                and props.get("device.string", "").upper() == address.upper()
                and bluez._on_adapter(props.get("bluez.path", ""))):
            return sink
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
            worker.discovery = zc
            announcements = await zc.async_register_service(info)
            try:
                yield worker
            finally:
                announcements.cancel()
                goodbyes = await zc.async_unregister_service(info)
                await goodbyes


async def _monitor(mgr, pulse):
    """One PulseAudio subscription drives both receivers and the volume control."""
    playback = mgr.playback
    changed = asyncio.Event()
    watcher = asyncio.create_task(_watch_outputs(pulse, changed))
    previous = None
    try:
        while True:
            changed.clear()
            if watcher.done():
                await watcher
                raise RuntimeError("Lost the PulseAudio subscription.")
            async with asyncio.timeout(5):
                sink = target(mgr, await pulse.sink_list())
            output = None
            if sink:
                address = mgr.audio_address
                name = mgr.state.get("name") or sink.description or mgr.device_name(address)
                output = Output(sink.name, sink.index, name, address)
            playback.update(pulse, sink, output)
            receiver = playback.owner or playback.paused
            current = (output, playback.volume if sink else None, sink.state if sink else None,
                       playback.owner, playback.paused, receiver.track if receiver else None)
            if current != previous:
                previous = current
                await mgr._emit_state()
            try:
                # Speaker selection and receiver health can change without a PulseAudio event.
                await asyncio.wait_for(changed.wait(), 2)
            except TimeoutError:
                pass
    finally:
        playback.update(None, None, None)
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


async def _serve(mgr, name, backend):
    playback = mgr.playback
    while True:
        selected = playback.output
        if not selected:
            await mgr.service_status(name, "waiting for the selected speaker's Bluetooth audio output (A2DP).",
                                     warning=True)
            await playback.changed.wait()
            continue
        async with _advertise(backend, selected, playback) as worker:
            previous = None
            while playback.output == selected:
                changed = playback.changed
                await mgr.service_status(name, "ready")
                await worker.update(playback.pulse)
                if playback.owner is worker:
                    previous = await _select_input(mgr, name, selected, previous)
                else:
                    previous = None
                await changed.wait()


async def run(mgr, name):
    if mgr.playback is None:
        mgr.playback = Playback()
    if name == "Audio":
        from pulsectl_asyncio import PulseAsync
    else:
        if name == "AirPlay":
            import airplay as backend
        else:
            import cast as backend
        await asyncio.to_thread(backend.check)
    while True:
        try:
            if name != "Audio":
                await _serve(mgr, name, backend)
            else:
                with PulseAsync("PartyBox", server=PULSE_SERVER) as pulse:
                    await pulse.connect(timeout=5)
                    await mgr.service_status(name, "ready")
                    await _monitor(mgr, pulse)
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
            await mgr.service_status(name, f"unavailable. {reason} Retrying in 15 s.", warning=True)
            await asyncio.sleep(15)
