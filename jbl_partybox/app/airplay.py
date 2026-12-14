"""AirPlay audio via the bundled Shairport Sync receiver."""
import asyncio
import os
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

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

    async def start(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.setblocking(False)
            env = {"PARTYBOX_IP": self.ip, "PARTYBOX_METADATA_PORT": str(sock.getsockname()[1]),
                   "PULSE_SERVER": PULSE_SERVER, "PULSE_SINK": self.output.sink}
            self.proc = await asyncio.create_subprocess_exec(
                BINARY, "-c", str(CONFIG), "-a", self.output.name,
                user="nobody", group="nogroup", extra_groups=[], env=env)
            try:
                async with asyncio.timeout(6):
                    return await service_info(sock, self.ip)
            except TimeoutError as exc:
                raise RuntimeError("Shairport Sync did not start. Check port 5019 and PulseAudio.") from exc

    async def interrupt(self):
        # End the sending client's session. Keep the service advertised.
        self.playback.release(self)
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
            self.playback.release(self)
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
