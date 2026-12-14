FROM python:3.12-slim-trixie AS builder
RUN apt-get update && apt-get install --no-install-recommends -y \
    autoconf automake build-essential curl libtool pkg-config libconfig-dev libpopt-dev \
    libssl-dev libpulse-dev libavcodec-dev libavformat-dev libavutil-dev libswresample-dev
WORKDIR /build
# Start muted until playback is granted and never migrate to the default output.
RUN curl -fsSL --retry 3 https://codeload.github.com/mikebrady/shairport-sync/tar.gz/7ce90d89529dd760488f20592a7cbff626672f6c -o source.tar.gz \
    && echo 'f5b3b66f57197f11526de2e3c1c22e24ed6552e247242bf0ec89e5d3d7410dd5  source.tar.gz' | sha256sum -c - \
    && tar -xzf source.tar.gz --strip-components=1 \
    && sed -i 's/PA_STREAM_START_CORKED |/PA_STREAM_DONT_MOVE | PA_STREAM_START_MUTED | PA_STREAM_START_CORKED |/' audio_pa.c \
    && grep -q 'PA_STREAM_DONT_MOVE | PA_STREAM_START_MUTED' audio_pa.c \
    && autoreconf -fi \
    && ./configure --with-ssl=openssl --with-pulseaudio --with-ffmpeg --with-metadata-multicast \
    && make && strip shairport-sync

FROM python:3.12-slim-trixie
RUN apt-get update && apt-get install --no-install-recommends -y libconfig11 libpopt0 libpulse0 libavcodec61 openssl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /build/shairport-sync /usr/local/bin/
COPY --from=builder /build/LICENSE* /usr/local/share/doc/shairport-sync/
RUN shairport-sync --version

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ .
COPY config.yaml .
# Both audio receivers run as nobody.
RUN chmod 0644 airplay.conf cast_player.py

CMD ["python", "-u", "server.py"]
