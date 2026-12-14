# JBL PartyBox

Control your PartyBox from the sidebar or automations. You can also use Home Assistant
to play music through the speaker over Bluetooth.

## Before you start

- The Home Assistant host needs a Bluetooth adapter within range of the speaker.
- Close the JBL PartyBox app on your phone: the speaker accepts one control connection at a time.
- For automations, install the **Mosquitto broker** app and set up the **MQTT** integration.
  This app finds the broker and its credentials by itself.

## Connecting

1. Open **PartyBox** in the sidebar.
2. Press **Scan**, then **Connect** next to your speaker.

The speaker is remembered: the app reconnects after drop-outs, power cycles and restarts.
**Disconnect** in the panel stops that until you connect again.

The list shows speakers you connected to before and audio devices paired with the host, even when
they're off, so you don't have to scan for them. **Forget** removes a speaker from the list; it
doesn't unpair it.

### Bluetooth control and audio

Choose **Connect** for Bluetooth LE control. On a 310 this works without pairing for
audio. For audio, put the speaker in pairing mode, press **Scan** and select
**Pair and connect**. If you are already controlling an unpaired speaker, disconnect
in the panel first. A paired 310 can use its existing audio link for control.

### PartyBox 310

Choose Bluetooth, AUX or USB under **Sound**. **Light show** offers Rock, Neon, Club,
Flow and Ripple. Pick a colour to lock it, or turn off **Color lock** to cycle through
hues. Turning off **Lights** also stops the three white flash modes. The 310 ignores the
power-off command, so the app hides that button.

### Settings

The gear icon opens **Bluetooth adapter**, **Auto-connect** and **Download diagnostics**.
For audio, pair the speaker on the adapter you choose.

### Auto-connect

The **Auto-connect** setting picks what the app connects to by itself: the last used
speaker (default), a specific speaker, or nothing.

**Scan** and **Connect** always win. They stop any automatic attempt immediately, and auto-connect
stays paused for 2 minutes after a scan or a failed connect so you can choose in peace; **Resume
now** ends the pause early. If you switch to another speaker and it disappears, the app retries it
for a minute and then returns to the auto-connect speaker. A speaker that's already connected stays
connected during a scan.

## Automations

The speaker shows up under Settings → Devices & services → MQTT with entities for volume, mute,
play/pause/next/previous, bass boost, custom EQ, the light show (on/off, colour, patterns as
effects), feedback tones, volume boost, panel lock, power off (where supported), player status,
song, artist, audio source and a **Connected** sensor. Everything except **Connected** is
unavailable while the speaker is disconnected, so you can trigger on **Connected** turning on,
for example to set a start-up volume.

**Volume** uses 0–100% in the panel and the existing MQTT number entity. Adjust
automations that set this number in speaker steps. For example, use 50 for the
old value 16. The raw `volume/set` topic keeps its 0–32 range. With A2DP the app
sets the selected Bluetooth output directly. Control-only connections and other
inputs still use the speaker's own steps.

The **Audio source** sensor shows the current input when the speaker reports it.
On the 310, use **Input** in the panel or an automation to switch between Bluetooth,
AUX and USB. The command to switch inputs on other models is unknown. The 310 also
has separate switches for colour lock and each white flash mode.

## Playing over Wi-Fi

Pair the speaker for audio and enable AirPlay, Cast or both in the app configuration.
The app advertises the selected PartyBox as a network speaker under its Bluetooth
name. Check **Speakers** for each receiver's status.

On the 310, starting or resuming playback selects Bluetooth automatically, even if the speaker
was on AUX or USB. If the control link is down, the app logs a warning and selects
Bluetooth when control returns during playback. An idle receiver leaves the input
alone. On other models, select Bluetooth manually.

**Disconnect** stops the receivers and disconnects the speaker from this host
without forgetting its pairing. An idle A2DP output stays available. Losing that output stops playback and withdraws
the advertisements. A saved player may still appear as unavailable in Home Assistant.
Reconnecting brings the receiver back. The app never switches playback to the host's
default speaker.

When you switch between the app's receivers, the new stream stops the previous one
before playing. Connecting a client, checking status or volume, and loading a paused
Cast track leave the current receiver alone. A quiet passage still counts as playback.
Play and pause control Cast or a local Music Assistant AirPlay session. Other
AirPlay senders may require their own controls. The panel and MQTT show titles
and artists when supplied. The app leaves other audio on the host alone. Network and Bluetooth buffering can
produce a noticeable delay with video.

**AirPlay** uses the bundled Shairport Sync receiver. Enable it only on a trusted
network. Anyone who can reach the receiver can play audio without a password.
Choose the speaker in the AirPlay picker or Music Assistant's AirPlay provider.
The Music Assistant integration can expose it as a media player in Home Assistant.
AirCast is not required.

**Cast** works with Home Assistant's Google Cast integration and Music Assistant's
Chromecast provider running on the same host. It accepts MP3, FLAC and WAV streams
served from the host's LAN IPv4 address on port 8123 or 8097. The optional AirCast
app may also advertise a second AirPlay speaker with a `+` suffix. The Cast receiver
accepts AirCast's local stream on its assigned port. Remote URLs, redirects, video,
speaker groups and apps requiring a certified Chromecast are unsupported.

With all three enabled, you may see direct AirPlay, Cast and the AirCast copy with
a `+` suffix. These are three routes to the same speaker. Music Assistant can keep
separate queues for them or link Cast to another player sharing the host's IP
address. Check the output protocol in the player's settings to identify the route.
If you only need direct AirPlay, leave Cast disabled in this app.

MQTT controls and Bluetooth LE control work without either receiver.

## Options

| Option | Default | Description |
|---|---|---|
| `airplay` | `false` | Publish the selected Bluetooth audio output as an AirPlay speaker |
| `cast` | `false` | Accept audio from local Home Assistant and Music Assistant Cast players |
| `heartbeat_interval` | `5` | Seconds between keep-alive packets |
| `scan_timeout` | `8` | Seconds per scan |
| `mqtt_discovery` | `true` | Publish the speaker to Home Assistant over MQTT |
| `discovery_prefix` | `homeassistant` | MQTT discovery prefix |
| `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password` | | Only for a broker other than the Mosquitto app |

## Troubleshooting

If a receiver is missing, check the app log for warnings. The host needs a matching
A2DP output in PulseAudio, one private IPv4 address on the default interface and
working multicast DNS. AirPlay uses TCP 5019. Cast needs TCP 8009 and 8443.
The app reports a missing dependency or busy port and keeps the other services running.

Open **Debug** at the bottom of the panel. It logs every frame sent to and received from the
speaker, plus connection events, and lets you send raw frames such as `AA 41 00`.

- **A red notice about Bluetooth:** the app can't find or use an adapter. If the adapter is off,
  the notice has a button to switch it on.
- **Missing controls** can depend on the model or the speaker's feature report. The
  input selector, colour lock and three flash controls are currently verified on the 310.
- **Doesn't find the speaker:** make sure it's on and not connected to the JBL app.
- **Connects, then drops after a few seconds:** the app re-links from the host automatically;
  if it keeps happening, the `re-linking …` lines in the log show why.
- **A control does nothing:** not every model supports every command; the log shows whether the
  speaker acknowledged it (`ack … status 0`).

**Download diagnostics** in the settings saves a report for bug reports, with MAC addresses, names,
serial numbers and song titles removed.

Questions are welcome in [Discussions](https://github.com/BaggaBruh/jbl-partybox-ha/discussions);
please add your speaker model to the
[Tested models](https://github.com/BaggaBruh/jbl-partybox-ha/discussions/2) thread.

## Disclaimer

This app was built with substantial AI assistance from a reverse-engineered,
unofficial protocol. Hardware checks include a PartyBox 310 on firmware 1.55.0. It's provided as is under
the MIT license. Not affiliated with JBL or Harman. See the
[project README](https://github.com/BaggaBruh/jbl-partybox-ha#ai-disclaimer) for details.
