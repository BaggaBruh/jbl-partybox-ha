"""Decode a single local Cast stream in an unprivileged process."""
import http.client
import json
import select
import sys
from contextlib import closing
from urllib.parse import urlsplit

import miniaudio as ma


class Stream(ma.StreamableSource):
    def __init__(self, response):
        self.response = response
        self.position = 0

    def read(self, num_bytes):
        data = self.response.read(num_bytes)
        self.position += len(data)
        return data

    def seek(self, offset, origin):
        # WAV readers skip metadata chunks even on live streams.
        if origin == ma.SeekOrigin.END:
            return False
        if origin == ma.SeekOrigin.START:
            offset -= self.position
        return 0 <= offset <= 1024 * 1024 and len(self.read(offset)) == offset


def play(sink, url):
    backends = [ma.Backend.PULSEAUDIO]
    # A specific PulseAudio device ID prevents fallback to the default output.
    devices = ma.Devices(backends).get_playbacks()
    device_id = next(d["id"] for d in devices if ma.ffi.string(ma.ffi.cast("char *", d["id"])) == sink.encode())
    src = urlsplit(url)
    connection = http.client.HTTPSConnection if src.scheme == "https" else http.client.HTTPConnection
    with closing(connection(src.hostname, src.port, timeout=10)) as conn:
        conn.request("GET", src.path + ("?" + src.query if src.query else ""))
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"audio request returned HTTP {response.status}")
        kind = response.headers.get_content_type().split("/")[-1].removeprefix("x-")
        if kind not in ("wav", "flac", "mp3", "mpeg"):
            kind = src.path.rsplit(".", 1)[-1].lower()
        fmt = {"wav": ma.FileFormat.WAV, "flac": ma.FileFormat.FLAC, "mp3": ma.FileFormat.MP3,
               "mpeg": ma.FileFormat.MP3}.get(kind)
        if not fmt:
            raise RuntimeError("expected MP3, FLAC or WAV audio")
        source = Stream(response)
        stream = ma.stream_any(source, source_format=fmt)
        with ma.PlaybackDevice(device_id=device_id, backends=backends, app_name="PartyBox Cast") as device:
            # The receiver grants playback after the other audio source stops.
            paused = True
            print("ready", flush=True)
            while paused or device.running:
                if not select.select([sys.stdin], [], [], 0.1)[0]:
                    continue
                line = sys.stdin.buffer.raw.readline()
                if not line:
                    return
                volume = json.loads(line)
                if volume is None:
                    device.stop()
                else:
                    device.set_master_volume(volume)
                    if paused:
                        device.start(stream)
                paused = volume is None
            if source.error_in_readcallback:
                raise source.error_in_readcallback


if __name__ == "__main__":
    try:
        play(*json.loads(sys.stdin.buffer.raw.readline()))
    except Exception as exc:
        # Signed media URLs must stay out of process arguments and logs.
        print(str(exc) if type(exc) is RuntimeError else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
