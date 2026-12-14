"""AirPlay audio via the bundled Shairport Sync receiver."""
import asyncio
import os
import re
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
from zeroconf import ServiceInfo

from audio import PULSE_SERVER

BINARY = "/usr/local/bin/shairport-sync"
CONFIG = Path(__file__).with_name("airplay.conf")
SERVICE = "_raop._tcp.local."


def check():
    if not os.access(CONFIG, os.R_OK):
        raise RuntimeError("Cannot read airplay.conf.")
    subprocess.run([BINARY, "--version"], check=True, capture_output=True, timeout=5)


async def service_info(sock, ip):
    # Shairport Sync reports its real port and TXT records after the listener is ready.
    while True:
        packet = await asyncio.get_running_loop().sock_recv(sock, 4096)
        if not packet.startswith(b"ssncsvrg"):
            continue
        records = packet[8:].decode().splitlines()
        fields = dict(line.split("=", 1) for line in records)
        if fields["service"] != "_raop._tcp":
            continue
        txt = dict(line[4:].split("=", 1) for line in records if line.startswith("txt="))
        name = fields["name"]
        return ServiceInfo(SERVICE, f"{name}.{SERVICE}", port=int(fields["port"]),
                           properties=txt, parsed_addresses=[ip], server=f"partybox-{name[:12]}.local.")


class Receiver:
    def __init__(self, ip, output, playback):
        self.ip, self.output, self.playback = ip, output, playback
        self.proc = None
        self.stream = None
        self.metadata = None
        self.remote = {}
        self.track = ("", "")

    async def start(self):
        sock = self.metadata = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.setblocking(False)
        env = {"PARTYBOX_IP": self.ip, "PARTYBOX_METADATA_PORT": str(sock.getsockname()[1]),
               "PULSE_SERVER": PULSE_SERVER, "PULSE_SINK": self.output.sink}
        self.proc = await asyncio.create_subprocess_exec(
            BINARY, "-c", str(CONFIG), "-a", self.output.name,
            user="nobody", group="nogroup", extra_groups=[], env=env)
        try:
            async with asyncio.timeout(6):
                info = await service_info(sock, self.ip)
        except TimeoutError as exc:
            raise RuntimeError("Shairport Sync did not start. Check port 5019 and PulseAudio.") from exc
        asyncio.get_running_loop().add_reader(sock, self._metadata)
        return info

    def _metadata(self):
        packet = self.metadata.recv(4096)
        key = packet[:8]
        if key in (b"ssncconn", b"ssncpend"):
            # Shairport can keep a corked PulseAudio stream after the sender leaves.
            self.playback.release(self)
            self.stream = None
            self.remote.clear()
            self.track = ("", "")
        elif key == b"ssncmdst":
            self.track = ("", "")
        elif key == b"coreminm":
            self.track = (packet[8:].decode("utf-8", "replace"), self.track[1])
        elif key == b"coreasar":
            self.track = (self.track[0], packet[8:].decode("utf-8", "replace"))
        elif key in (b"ssncclip", b"ssncacre", b"ssncdaid"):
            self.remote[key] = packet[8:].decode("ascii", "replace")

    async def transport(self, action):
        # Music Assistant advertises a DACP endpoint for the sending session.
        remote = self.remote.get(b"ssncacre", "")
        dacp = self.remote.get(b"ssncdaid", "")
        if (self.remote.get(b"ssncclip") != self.ip or not re.fullmatch(r"[0-9]{1,10}", remote)
                or not re.fullmatch(r"[0-9A-Fa-f]{1,16}", dacp)):
            raise RuntimeError("Use the AirPlay sender's playback controls.")
        kind = "_dacp._tcp.local."
        info = await self.discovery.async_get_service_info(kind, f"iTunes_Ctrl_{dacp}.{kind}", timeout=1500)
        if not info or self.ip not in info.parsed_addresses() or not 39831 <= info.port <= 49831:
            raise RuntimeError("Cannot find the local Music Assistant playback controls.")
        url = f"http://{self.ip}:{info.port}/ctrl-int/1/{action}"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
            async with client.get(url, headers={"Active-Remote": remote}, allow_redirects=False) as reply:
                if not 200 <= reply.status < 300:
                    raise RuntimeError(f"AirPlay control failed (HTTP {reply.status}).")

    async def interrupt(self):
        # End the sending client's session. Keep the service advertised.
        self.playback.release(self)
        if self.metadata:
            asyncio.get_running_loop().remove_reader(self.metadata)
            self.metadata.close()
            self.metadata = None
        self.remote.clear()
        self.track = ("", "")
        self.stream = None
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    async def update(self, pulse):
        if self.proc is None:
            # Wait for the interrupted listener to release its port.
            async with self.playback.lock:
                await self.start()
        if self.proc.returncode is not None:
            raise RuntimeError(f"receiver exited with code {self.proc.returncode}.")
        proc = self.proc
        async with asyncio.timeout(3):
            streams = await pulse.sink_input_list()
        # Match our own stream. A connected or paused sender can keep it corked.
        stream = next((s for s in streams if s.sink == self.output.index
                       and s.proplist.get("application.name") == "Shairport Sync"
                       and s.proplist.get("application.process.id") == str(proc.pid)), None)
        if not stream or stream.corked:
            if stream and not stream.mute:
                await pulse.mute(stream, True)
            self.stream = None
            self.playback.release(self, paused=stream is not None and bool(self.remote))
            return
        if self.stream == stream.index:
            return
        async with self.playback.lock:
            if proc is not self.proc:
                return
            await self.playback.take(self)
            await pulse.mute(stream, False)
            self.stream = stream.index


@asynccontextmanager
async def receiver(ip, output, playback):
    player = Receiver(ip, output, playback)
    try:
        yield await player.start(), player
    finally:
        await player.interrupt()
