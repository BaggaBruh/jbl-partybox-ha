<div align="center">

<img src="docs/icon.png" width="128" alt="PartyBox icon">

# PartyBox for Home Assistant

**Control a JBL PartyBox and play music through it from Home Assistant.**

[![Tests](https://github.com/BaggaBruh/jbl-partybox-ha/actions/workflows/tests.yml/badge.svg)](https://github.com/BaggaBruh/jbl-partybox-ha/actions/workflows/tests.yml)
![Version](https://img.shields.io/badge/version-1.3.0-ff6b00)
![Home Assistant app](https://img.shields.io/badge/Home%20Assistant-app-41BDF5?logo=homeassistant&logoColor=white)
![MQTT discovery](https://img.shields.io/badge/MQTT-discovery-660066?logo=mqtt&logoColor=white)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Platforms](https://img.shields.io/badge/arch-amd64%20%7C%20aarch64-lightgrey)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Built with AI](https://img.shields.io/badge/built%20with-AI%20assistance-8A2BE2)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshot-dark.png">
  <img src="docs/screenshot-light.png" width="720" alt="PartyBox 710 panel in Home Assistant with all 12 light patterns and the Power off button">
</picture>

</div>

## Features

- 🎚️ **Sound**: volume (0–100%), mute, bass boost, 3-band custom EQ
- ⏯️ **Playback**: play, pause, next, previous, with song, artist and status
- 📶 **Network speaker** via AirPlay and Cast, with Bluetooth audio to the PartyBox
- 💡 **Light show** supports on/off, 12 patterns and any RGB colour
- 🔊 **PartyBox 310** adds input selection, colour cycling and three white flash controls.
  The app hides **Power off** and limits the light show to five patterns only after it detects a 310.
- ⚙️ **Speaker settings** include feedback tones, volume boost, top-panel lock, rename and power off where supported
- 🏠 **Automations** use MQTT discovery and credentials from the Mosquitto app
- 🔁 **Stays connected**: reconnects in about 5–10 s after drop-outs, power cycles and restarts
- 🔀 **Speaker selection**: pair from the panel, remembered speakers, a choice of auto-connect
  speaker and Bluetooth adapter
- 🧩 **Model aware**: only offers the controls your speaker reports, with a health check for Bluetooth
- 🐞 **Debug console**: every frame sent and received, a raw-frame sender and a scrubbed diagnostics download

The protocol was reverse engineered from the official JBL PartyBox Android app (3.14.20);
see [PROTOCOL.md](PROTOCOL.md). Not affiliated with or endorsed by JBL/Harman.

> [!NOTE]
> This project was built with AI assistance. See the [AI disclaimer](#ai-disclaimer).

## Install

You need Home Assistant OS or Supervised, with a Bluetooth adapter in range of the speaker.

[![Add repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FBaggaBruh%2Fjbl-partybox-ha)

1. Click the button above, or add `https://github.com/BaggaBruh/jbl-partybox-ha` under
   Settings → Apps → **App store** → ⋮ → **Repositories**.
2. Install **JBL PartyBox**, start it and enable **Show in sidebar**.

<details>
<summary>Manual install (local app)</summary>

Copy the [`jbl_partybox`](jbl_partybox) folder to `/addons/jbl_partybox` on the Home Assistant
host (for example through the **Samba share** app's `addons` share), then App store → ⋮ →
**Check for updates** and install it from *Local apps*.
</details>

## Use

1. Close the JBL PartyBox app on your phone (the speaker allows one control connection).
2. Open **PartyBox** in the sidebar, press **Scan** and choose **Connect** for Bluetooth LE control.
   To use Home Assistant as an audio source, put the speaker in pairing mode and select
   **Pair and connect**.

The speaker is remembered and reconnected automatically. See [DOCS.md](jbl_partybox/DOCS.md)
for options and troubleshooting.

## Playing music

Pair the speaker for Bluetooth audio and enable `airplay`, `cast` or both in the app's
configuration. Both are off by default. The app advertises the PartyBox by name as a
speaker on your local network while its A2DP output exists, including when idle.
Disconnecting that output removes the listing and stops playback. When you switch
between AirPlay and Cast, the new stream takes over without mixing the two.

On the 310, starting or resuming a stream selects Bluetooth automatically when the
control connection is available. We don't know the input command for other models,
so select Bluetooth on the speaker itself.

AirPlay accepts audio without a password on the local network. Use it only on a trusted
network. The Cast receiver accepts local audio streams from Home Assistant, Music
Assistant and AirCast on the same host. Buffering can put music behind the picture
when watching video. See [playback setup and limits](jbl_partybox/DOCS.md#playing-over-wi-fi).

## Home Assistant entities

With the Mosquitto app and the MQTT integration set up, the speaker appears as a device under
Settings → Devices & services → MQTT.

| Entity | Type |
|---|---|
| Connected | binary sensor (stays available while the speaker is off) |
| Volume, EQ bass/mid/treble | number |
| Mute, Custom EQ, Feedback tones, Volume boost, Lock top panel | switch |
| Bass boost (Off / Boost 1 / Boost 2) | select |
| Input (Bluetooth, AUX or USB, 310 only) | select |
| Colour lock, Flash strobe, Flash music, Flash selective on the 310 | switch |
| Light show (on/off, RGB, patterns as effects) | light |
| Play, Pause, Next, Previous, Refresh, Power off (where supported) | button |
| Player status, Song, Artist, Audio source, Battery, Charging | sensor |

Everything except **Connected** is unavailable while the speaker is disconnected. Raw topics
live under `partybox/<mac>/…`.

**Volume** now uses 0–100% in the panel and the same Home Assistant number entity.
Update automations that set speaker steps directly through that entity (16 becomes 50%).
The raw `volume/set` topic still takes 0–32. Use `volume_percent/set` for percentages.
**Disconnect** stops the app's streams, withdraws both receivers and disconnects
the host from the speaker. Pairing is preserved.

<details>
<summary><b>Example automation:</b> set the volume when the speaker connects</summary>

```yaml
automation:
  - alias: PartyBox start-up volume
    triggers:
      - trigger: state
        entity_id: binary_sensor.living_room_connected
        to: "on"
    actions:
      - action: number.set_value
        target:
          entity_id: number.living_room_volume
        data:
          value: 50
```

Entity IDs follow your speaker's name; check them under the MQTT device.
</details>

## How it works

```mermaid
flowchart LR
    UI[Sidebar panel] <-->|WebSocket| App
    HA[Home Assistant] <-->|MQTT discovery| Broker[(Mosquitto)] <--> App
    Player[AirPlay or local Cast] --> App
    App -->|Audio| PulseAudio --> BlueZ
    App[PartyBox app] <-->|D-Bus| BlueZ
    App <-->|"ATT over L2CAP PSM 31"| Speaker[[PartyBox]]
    BlueZ <-->|"classic link + A2DP"| Speaker
```

The speaker speaks a small `AA <cmd> <len> <payload>` protocol over two GATT characteristics.
Bluetooth LE control works independently of an audio connection. When Home Assistant
already has an audio connection to a 310, the app can use GATT over **Classic Bluetooth**
on that link. If the speaker drops the channel, the app reconnects from the host.
[PROTOCOL.md](PROTOCOL.md) has the details.

<details>
<summary><b>Options</b></summary>

| Option | Default | |
|---|---|---|
| `airplay` | `false` | Allow AirPlay audio from the local network without a password |
| `cast` | `false` | Accept Cast audio from Home Assistant or Music Assistant on this host |
| `heartbeat_interval` | `5` | Seconds between keep-alive packets (the speaker may override this) |
| `scan_timeout` | `8` | Seconds per scan |
| `mqtt_discovery` | `true` | Publish the speaker to Home Assistant over MQTT |
| `discovery_prefix` | `homeassistant` | MQTT discovery prefix |
| `mqtt_host` / `mqtt_port` / `mqtt_username` / `mqtt_password` | | Only for a broker other than the Mosquitto app |
</details>

## Repository layout

| Path | |
|---|---|
| [`jbl_partybox/`](jbl_partybox) | The Home Assistant app: manifest, Dockerfile, docs, changelog |
| [`jbl_partybox/app/`](jbl_partybox/app) | Protocol, Bluetooth links, audio receivers, MQTT bridge and web UI |
| [`PROTOCOL.md`](PROTOCOL.md) | The reverse-engineered protocol and connection behaviour |
| [`tests/`](tests) | Simulation tests (no Bluetooth needed) |
| [`tools/`](tools) | BLE test script, mock UI server, APK decompile helper, icon generator |
| [`AGENTS.md`](AGENTS.md) | Context for AI coding assistants |

## Development

```bash
pip install -r requirements-dev.txt
python tools/mock_server.py --demo     # UI against a simulated speaker on http://localhost:8099
python tests/run_all.py                # all simulation tests, on a simulated clock (a few seconds)
python tools/ble_test.py scan          # talk to a real speaker over BLE with bleak
```

Regenerating the decompiled APK is described in [tools/decompile](tools/decompile/README.md).
Bump `version` in [`jbl_partybox/config.yaml`](jbl_partybox/config.yaml) and add a
[changelog](jbl_partybox/CHANGELOG.md) entry with every change.

## Community

- 🔊 **[Tested models](https://github.com/BaggaBruh/jbl-partybox-ha/discussions/2)**: tell others whether it works on your PartyBox
- ❓ **[Q&A](https://github.com/BaggaBruh/jbl-partybox-ha/discussions/categories/q-a)**: questions and setup help
- 💡 **[Ideas](https://github.com/BaggaBruh/jbl-partybox-ha/discussions/categories/ideas)**: controls or features you'd like
- 🐞 **[Issues](https://github.com/BaggaBruh/jbl-partybox-ha/issues/new/choose)**: bugs, ideally with the panel's Debug log

## AI disclaimer

This project was built with substantial help from an AI coding assistant (Anthropic's Claude,
via Claude Code). The AI decompiled and analysed the JBL app, wrote most of the code, tests and
documentation, and debugged the connection behaviour from logs. A human directed the work and
tested every version on real hardware.

What that means for you:

- **Hardware coverage is limited.** The original app was tested on one speaker. The PartyBox
  310 input and light controls were also checked on firmware 1.55.0. Other models may
  support different commands or behave differently over Bluetooth.
- **The protocol is inferred, not official.** It comes from decompiled code and observed
  traffic, so parts of [PROTOCOL.md](PROTOCOL.md) may be incomplete or wrong.
- **The tests are simulations.** The scripts in [`tests/`](tests) model the speaker's
  behaviour with fakes; they don't prove it works on your hardware.
- **Review before you rely on it.** Read the code before running it on your system, and treat
  commands like *Power off*, *Rename* and raw frames with care.

Bug reports with the panel's **Debug** log are very welcome.

## License

[MIT](LICENSE). Provided as is, without warranty: see the license for details.

---

<sub>JBL and PartyBox are trademarks of Harman International Industries. This is an independent,
unofficial project, not affiliated with, endorsed or sponsored by JBL or Harman. No JBL code is
included: the decompiled app is used for interoperability research only and isn't distributed.</sub>
