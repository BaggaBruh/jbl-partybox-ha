"""Audio-only Cast V2 receiver for Home Assistant and Music Assistant."""
import asyncio
import json
import logging
import re
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from google.protobuf.message import DecodeError
from pychromecast.generated.cast_channel_pb2 import CastMessage
from zeroconf import ServiceInfo

from audio import PULSE_SERVER

log = logging.getLogger("partybox.cast")
SERVICE = "_googlecast._tcp.local."
NS = "urn:x-cast:com.google.cast."
RECEIVER, MEDIA, HEARTBEAT = NS + "receiver", NS + "media", NS + "tp.heartbeat"
CONNECTION = NS + "tp.connection"
APPS = {"CC1AD845": "Default Media Receiver", "C35B0678": "Music Assistant"}
PLAYER = Path(__file__).with_name("cast_player.py")


@cache
def check():
    import miniaudio  # noqa: F401

    if not PLAYER.is_file():
        raise RuntimeError("Missing Cast audio worker.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory(dir="/data") as directory:
        cert, key = Path(directory) / "cert", Path(directory) / "key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-noenc", "-subj", "/CN=PartyBox", "-days", "365", "-keyout", key, "-out", cert],
                       check=True, capture_output=True, timeout=5)
        context.load_cert_chain(cert, key)
    return context


def local_media(url, peer):
    # Only fetch streams served on this host.
    if not isinstance(url, str) or any(ord(c) < 33 for c in url):
        return False
    try:
        src = urlsplit(url)
        if (src.hostname != peer or src.username is not None or src.fragment
                or not src.path.startswith("/")):
            return False
        if src.port in (8123, 8097):
            return src.scheme in ("http", "https")
        # AirCast serves each session on an ephemeral port.
        return (src.scheme == "http" and src.port is not None and src.port >= 32768 and not src.query
                and re.fullmatch(r"/stream-[0-9]+\.(flac|wav|mp3)", src.path) is not None)
    except ValueError:
        return False


class Receiver:
    def __init__(self, sink, playback):
        self.sink = sink
        self.playback = playback
        self.output = playback.output
        self.clients = {}
        self.volume = {"level": playback.volume, "muted": False, "controlType": "attenuation"}
        self.app = None
        self.session = None
        self.player = None
        self.media = None
        self.media_id = 0
        self.state = "IDLE"
        self.position = 0
        self.started = 0
        self.reason = None

    @property
    def track(self):
        metadata = self.media.get("metadata") if self.media else None
        if not isinstance(metadata, dict):
            return "", ""
        title = metadata.get("title") or metadata.get("songName")
        artist = metadata.get("artist")
        return (title if isinstance(title, str) else "", artist if isinstance(artist, str) else "")

    def status(self, namespace):
        if namespace == RECEIVER:
            apps = []
            if self.app:
                apps.append({"appId": self.app, "displayName": APPS[self.app], "sessionId": self.session,
                             "transportId": self.session, "namespaces": [{"name": MEDIA}]})
            return {"type": "RECEIVER_STATUS", "status": {"volume": self.volume, "applications": apps,
                                                          "isActiveInput": True, "isStandBy": False}}
        items = []
        if self.media:
            seconds = self.position + (time.monotonic() - self.started if self.state == "PLAYING" else 0)
            item = {"mediaSessionId": self.media_id, "media": self.media, "currentTime": seconds,
                    "playerState": self.state, "playbackRate": 1, "supportedMediaCommands": 1}
            if self.reason:
                item["idleReason"] = self.reason
            items.append(item)
        return {"type": "MEDIA_STATUS", "status": items}

    def send(self, writer, namespace, data, request_id=None):
        if writer.is_closing() or writer not in self.clients:
            return
        if request_id is not None:
            data = {**data, "requestId": request_id}
        source = self.session if namespace in (MEDIA, CONNECTION) else "receiver-0"
        msg = CastMessage(protocol_version=0, payload_type=0, source_id=source,
                          destination_id=self.clients[writer][0], namespace=namespace, payload_utf8=json.dumps(data))
        packet = msg.SerializeToString()
        writer.write(struct.pack(">I", len(packet)) + packet)

    def broadcast(self, namespace, requester=None, request_id=None):
        status = self.status(namespace)
        for writer in self.clients:
            self.send(writer, namespace, status, request_id if writer is requester else None)

    async def update(self, pulse):
        if self.volume["level"] != self.playback.volume:
            self.volume["level"] = self.playback.volume
            self.broadcast(RECEIVER)

    def control(self):
        if self.player and self.player.returncode is None:
            gain = None if self.state == "PAUSED" else int(not self.volume["muted"])
            self.player.stdin.write((json.dumps(gain) + "\n").encode())

    async def stop(self, reason="CANCELLED"):
        self.playback.release(self)
        proc, self.player = self.player, None
        self.state, self.reason = "IDLE", reason
        if proc and proc.returncode is None:
            proc.terminate()
            await proc.wait()

    async def interrupt(self, *, notify=True):
        await self.stop("INTERRUPTED")
        if self.media:
            self.broadcast(MEDIA)
        if self.session:
            # AirCast keeps the old transport until the receiver closes its channel.
            for writer in self.clients:
                self.send(writer, CONNECTION, {"type": "CLOSE"})
        self.app = self.session = self.media = None
        if notify:
            self.broadcast(RECEIVER)

    async def finished(self, proc):
        result = await proc.wait()
        if self.player is proc:
            self.playback.release(self)
            self.player = None
            self.state, self.reason = "IDLE", "ERROR" if result else "FINISHED"
            if result:
                log.warning("Cast audio stopped with exit code %s", result)
            self.broadcast(MEDIA)

    async def load(self, media, autoplay):
        await self.stop()
        self.media_id += 1
        self.media, self.reason, self.position = media, None, 0
        self.state = "BUFFERING" if autoplay else "PAUSED"
        proc = self.player = await asyncio.create_subprocess_exec(
            sys.executable, "-B", str(PLAYER), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            env={"PULSE_SERVER": PULSE_SERVER}, user="nobody", group="nogroup", extra_groups=[])
        proc.stdin.write((json.dumps([self.sink, media["contentId"]]) + "\n").encode())
        if await asyncio.wait_for(proc.stdout.readline(), 12) != b"ready\n":
            raise RuntimeError("Could not open Cast audio")
        if autoplay:
            await self.play()
        asyncio.create_task(self.finished(proc))

    async def play(self):
        await self.playback.take(self)
        self.started, self.state = time.monotonic(), "PLAYING"
        self.control()

    async def transport(self, action, requester=None, request_id=None):
        if action == "pause" and self.state == "PLAYING":
            self.position += time.monotonic() - self.started
            self.state = "PAUSED"
            self.control()
            self.playback.release(self, paused=True)
        elif action == "play" and self.state == "PAUSED":
            await self.play()
        self.broadcast(MEDIA, requester, request_id)

    async def command(self, writer, msg, data):
        ns, action, rid = msg.namespace, data.get("type"), data.get("requestId")
        if ns == RECEIVER:
            if action == "LAUNCH":
                if data.get("appId") not in APPS:
                    self.send(writer, ns, {"type": "LAUNCH_ERROR", "reason": "APP_NOT_FOUND"}, rid)
                    return
                if self.app != data["appId"]:
                    if self.app:
                        await self.interrupt(notify=False)
                    self.app, self.session = data["appId"], uuid.uuid4().hex
            elif action == "STOP":
                if data.get("sessionId", self.session) != self.session:
                    self.send(writer, ns, {"type": "INVALID_REQUEST", "reason": "INVALID_SESSION_ID"}, rid)
                    return
                await self.interrupt(notify=False)
            elif action == "SET_VOLUME":
                value = data["volume"]
                if "level" in value:
                    if self.output != self.playback.output:
                        return
                    level = float(value["level"])
                    await self.playback.set_volume(level)
                    self.volume["level"] = level
                if "muted" in value:
                    self.volume["muted"] = bool(value["muted"])
                self.control()
            elif action != "GET_STATUS":
                return
        elif ns == MEDIA and self.session and msg.destination_id == self.session:
            if action == "LOAD":
                media = data.get("media")
                peer = writer.get_extra_info("peername")[0]
                if not isinstance(media, dict) or not local_media(media.get("contentId"), peer):
                    log.warning("Cast needs a local Home Assistant, Music Assistant or AirCast stream")
                    self.send(writer, ns, {"type": "LOAD_FAILED", "reason": "INVALID_PARAMETER"}, rid)
                    return
                try:
                    await self.load(media, data.get("autoplay", True))
                except (OSError, RuntimeError, TimeoutError) as exc:
                    log.warning("Cast playback failed: %s", str(exc) or type(exc).__name__)
                    await self.stop("ERROR")
                    self.send(writer, ns, {"type": "LOAD_FAILED"}, rid)
                    self.broadcast(ns)
                    return
            elif data.get("mediaSessionId", self.media_id) != self.media_id:
                self.send(writer, ns, {"type": "INVALID_REQUEST", "reason": "INVALID_MEDIA_SESSION_ID"}, rid)
                return
            elif action == "STOP":
                await self.stop()
            elif action == "PLAY" and isinstance(data.get("customData"), dict) and "metadata" in data["customData"]:
                # Music Assistant refreshes radio metadata with PLAY, even while paused.
                if self.media:
                    self.media["metadata"] = data["customData"]["metadata"]
            elif action in ("PAUSE", "PLAY"):
                await self.transport(action.lower(), writer, rid)
                return
            elif action != "GET_STATUS":
                self.send(writer, ns, {"type": "INVALID_REQUEST", "reason": "INVALID_COMMAND"}, rid)
                return
        else:
            return
        if action == "GET_STATUS":
            self.send(writer, ns, self.status(ns), rid)
        else:
            self.broadcast(ns, writer, rid)

    async def client(self, reader, writer):
        try:
            # Only local HA and Music Assistant can see signed media URLs or send commands.
            if writer.get_extra_info("peername")[0] != writer.get_extra_info("sockname")[0]:
                return
            self.clients[writer] = "sender-0", asyncio.current_task()
            while True:
                async with asyncio.timeout(40):
                    size = int.from_bytes(await reader.readexactly(4), "big")
                    if not 0 < size <= 65536:
                        return
                    msg = CastMessage.FromString(await reader.readexactly(size))
                if not msg.payload_utf8:
                    continue
                data = json.loads(msg.payload_utf8)
                if not isinstance(data, dict):
                    return
                self.clients[writer] = msg.source_id, asyncio.current_task()
                if msg.namespace == CONNECTION and data.get("type") == "CONNECT":
                    # AirCast waits for the receiver before sending LAUNCH.
                    if msg.destination_id == "receiver-0":
                        self.send(writer, RECEIVER, self.status(RECEIVER))
                elif msg.namespace == HEARTBEAT and data.get("type") == "PING":
                    self.send(writer, HEARTBEAT, {"type": "PONG"})
                elif msg.namespace in (RECEIVER, MEDIA):
                    async with self.playback.lock:
                        await self.command(writer, msg, data)
                await asyncio.wait_for(writer.drain(), 5)
        except (asyncio.IncompleteReadError, OSError, TimeoutError):
            pass
        except (DecodeError, KeyError, TypeError, ValueError, RecursionError):
            log.warning("Invalid Cast message")
        finally:
            self.clients.pop(writer, None)
            writer.close()

    async def close(self):
        # A pending HTTP load must not delay withdrawal on Bluetooth loss.
        tasks = [task for _, task in self.clients.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.stop()


@asynccontextmanager
async def receiver(ip, output, playback):
    name = output.name
    uid = uuid.uuid5(uuid.NAMESPACE_URL, "partybox:" + output.address.upper())
    model = "PartyBox"
    info = ServiceInfo(SERVICE, f"PartyBox-{uid.hex}.{SERVICE}", port=8009, parsed_addresses=[ip],
                       properties={"id": uid.hex, "fn": name, "md": model, "ca": "4", "st": "0", "ve": "05"},
                       server=f"partybox-{uid.hex}.local.")

    async def device_info(_):
        return web.json_response({"name": name, "device_info": {
            "name": name, "ssdp_udn": str(uid), "manufacturer": "JBL", "model_name": model,
            "capabilities": {"display_supported": False, "multizone_supported": False}},
            "multizone": {"groups": [], "dynamic_groups": []}})

    tls = check()
    app = web.Application()
    app.router.add_get("/setup/eureka_info", device_info)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    player = Receiver(output.sink, playback)
    try:
        await web.TCPSite(runner, ip, 8443, ssl_context=tls).start()
        async with await asyncio.start_server(player.client, ip, 8009, ssl=tls, ssl_handshake_timeout=5) as server:
            try:
                yield info, player
            finally:
                server.close()
                await player.close()
    finally:
        await runner.cleanup()
