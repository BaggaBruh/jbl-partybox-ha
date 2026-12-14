# Changelog

## Unreleased

### Playback

- Set the Bluetooth output volume directly and avoid applying Cast volume twice.
  Use 0–100% in the panel and the existing MQTT volume entity. Update automations
  using speaker steps. The raw `volume/set` topic still accepts 0–32.
- Route play and pause to Cast, local Music Assistant AirPlay or the available
  Bluetooth player. Keep speaker commands for control-only links and other sources.
  Show the sender's title and artist when available and clear ended sessions.
- Make **Disconnect** close the host Bluetooth link, stop streams and remove
  advertisements even during playback. Keep the pairing. Wait for the ATT reader
  to exit before closing its socket so the next Bluetooth operation can complete.

- Advertise the selected PartyBox by name as a network speaker. AirPlay and Cast
  are independent options, both off by default. MQTT and Bluetooth control work
  with both receivers disabled.
- Bundle Shairport Sync for direct AirPlay from phones and Music Assistant. It
  accepts playback without a password, so use it on a trusted network.
- Let Home Assistant's Google Cast integration and Music Assistant's Chromecast
  provider discover an audio player. Play MP3, FLAC and WAV from the same host,
  with play, pause, stop, mute and volume control. Reject remote URLs and redirects.
- Accept local streams from the optional AirCast bridge on its assigned port.
  Its extra AirPlay listing can have a `+` suffix. Music Assistant may keep
  separate queues or group players that share an IP address.
- Give the new stream control before sending audio. Switching between the app's
  receivers stops the previous stream. Close the old Cast channel when changing
  apps so AirCast can reconnect. Ignore idle connections, status requests and
  paused Cast preloads when deciding which receiver can play.
- On the 310, select Bluetooth when AirPlay or Cast starts or resumes. Keep
  AUX and USB selected while idle. If control reconnects during playback, select
  Bluetooth then.
- Match the selected adapter and A2DP output, even when idle. On output loss,
  withdraw the listings, close the listeners and stop audio. Restore the same
  identities on reconnect. Keep audio off the host's default output.
- Document setup, local network requirements and the delay with video.

### Bluetooth and controls

- Use one time-limited scan for LE and Classic devices. Keep automatic reconnects out
  of active scans. Identify renamed 310s from their advertisements and show nearby
  paired speakers, signal strength and the active connection type.
- Use **Connect** for LE control without requiring A2DP. **Pair and connect** explicitly
  pairs for audio, including on previously remembered speakers. Scope pairing to the
  selected device, restore the previous Bluetooth preference and report trust failures.
- Reuse an active audio link on the 310 before trying a host reconnect. Remember the
  model, name and working connection type. Check adapter, BLE and Classic socket support
  and resume auto-connect after recovery.
- Send a heartbeat on refresh, handle incomplete replies, read firmware from feature
  reports when needed and limit names to 16 UTF-8 bytes without cutting a character.
- Document and use the 310's input command to switch between Bluetooth, AUX and USB
  from the panel or MQTT. Read back input and name after changes. The input command
  for other models is unknown.
- On the 310, show only Rock, Neon, Club, Flow and Ripple. Hide unsupported controls
  such as power off and reject unsupported commands. Keep other models' choices.
- Read the 310's light state, lock a colour or cycle hues and control strobe, music and
  selective flashes separately. Switching the lights off clears all three. Refresh the
  reported state after changes.

### Home Assistant

- Keep the audio source sensor. On the 310, add an input selector, colour lock and
  flash switches. Match the effect list to the model and withdraw
  unsupported controls. Update MQTT discovery when the model, name, firmware or
  capabilities change and tolerate partial state on reconnect.
- Support the Supervisor socket for broker credentials. Skip identical discovery
  messages, republish on Home Assistant restart and mark old speakers offline.
- Show service status in the panel and log warnings for missing dependencies,
  unavailable Bluetooth or host audio, busy ports, broker errors and failed playback.
  Retry temporary failures independently while the other services keep running.
- Run the audio workers without root privileges. Close receivers, MQTT and panel
  connections on shutdown and update availability.
- Improve the phone layout, include light and adapter details in scrubbed diagnostics,
  and update the protocol notes, setup guide, screenshots, demo and regression tests.

### Hardware checks

Verified input switching and all three flash controls on a PartyBox 310 running
firmware 1.55.0. Music Assistant played a full playlist over AirPlay without
interruptions and streamed over Cast on Home Assistant OS. Home Assistant also
played a local WAV through its native Cast entity and switched to Music Assistant's
AirPlay player and back to Cast with one active receiver at a time. An iPhone
played through direct AirPlay and AirCast. The 310 acknowledged the automatic
Bluetooth input command on both paths. After one restart, AirCast dropped its
extra listing while direct AirPlay and Cast were available.

## 1.3.0

- **Faster reconnects when the speaker reconnects itself first:** after Home Assistant loses the
  race twice, the speaker is blocked in Bluetooth for 2 s (its pairing is kept), so the host can
  take the link. It's always unblocked afterwards, also if the app stops halfway.
- **Connect** in the panel does the same when the speaker beats it to the link.
- **Connect** in the panel now always sets up the classic link from Home Assistant for speakers
  with Bluetooth audio, then uses it, instead of trying BLE first.
- One successful BLE connection no longer makes the app prefer BLE for a speaker that needs classic
  Bluetooth. Before, this made Connect fail with `br-connection-unknown`.
- A connect that's already in progress is allowed to finish instead of being retried at once.
- No more BLE fallback attempts while the speaker is linked, which can't succeed and cost ~8 s.
- The debug log shows BlueZ's full reason when a re-link fails, such as `br-connection-busy`.

## 1.2.0

- **Pair from the panel:** Scan also finds speakers in pairing mode, and **Pair and connect** pairs
  and trusts them.
- **Settings** menu (gear icon) with the Bluetooth adapter selector, the auto-connect setting and
  a diagnostics download.
- **Bluetooth health check:** the panel says when there's no adapter, BlueZ can't be reached or the
  adapter is off, with a button to switch it on.
- **Model capabilities:** the panel and MQTT only offer what your speaker supports, using the
  speaker's own feature report and the model table from the JBL app. Shows the model name.
- **Download diagnostics:** a report for bug reports with personal details removed.

## 1.1.0

- The panel lists speakers you connected to before and paired audio devices, not only scan results.
- New **Auto-connect** setting in the panel: last used speaker, a specific speaker, or off.
  It replaces the `auto_connect` option, whose value is used once as the starting point.
- Scanning or pressing Connect force-stops auto-connect, including a Bluetooth connect in flight.
  It stays paused for 2 minutes after a scan or failed connect, then resumes (or use **Resume now**).
- A new Connect replaces one in progress; connections in progress can be cancelled.
- A manual connect sets up the Bluetooth link from the host, like automatic reconnects.
- If a speaker you switched to disappears, the app returns to the auto-connect speaker after 1 minute.
- **Forget** removes a speaker from the panel's list (it stays paired in Bluetooth).

## 1.0.0: first public release

- Control a JBL PartyBox from Home Assistant: volume, mute, playback, bass boost, custom EQ,
  light show, feedback tones, volume boost, panel lock, rename and power off.
- Sidebar panel with a debug console, and 22 MQTT-discovered entities for automations.
- Works when Home Assistant is also the speaker's audio source, through GATT over classic
  Bluetooth, with fast host-initiated auto reconnect.
- Tested on one PartyBox model; reports from other models are welcome.

## 0.4.3

- Security: the web panel only accepts connections from the Home Assistant ingress gateway.
  Before, with host networking, anyone on the LAN could reach it on port 8099.

## 0.4.2

- Every reconnect re-creates the Bluetooth link from the host, the only kind of link the
  speaker keeps the control channel open on. Reconnects take ~5–10 s instead of 20–30 s.
- Startup auto-connect uses the same path, so the first connection after a restart is stable.
- Host connects to a speaker that's off time out after 12 s instead of hanging for 30 s.
- Retained MQTT commands are ignored.

## 0.4.1

- Faster retries: no slow BLE scan on automatic retries, BlueZ polled every second.
- Debug log shows how long each reconnect took.

## 0.4.0

- MQTT discovery: the speaker appears in Home Assistant with 22 entities (volume, mute,
  playback, bass boost, EQ, light show, settings, battery, connectivity).
- Watchdog reconnects links that die silently.

## 0.3.x

- GATT over classic Bluetooth (ATT on L2CAP PSM 31) for speakers that are connected to the
  host for audio; replaces the SPP attempt.
- Answers the speaker's own ATT requests; tolerates the missing CCCD.
- Re-links from the host after a quick drop; waits for audio before opening the channel.
- Light toggle sends both the main-switch and pattern-OFF commands.
- Device info parsed in the speaker's token/length/value format.

## 0.2.0

- Classic Bluetooth fallback when no BLE GATT service is found.

## 0.1.x

- First version: BLE GATT connection, web UI, PartyBox protocol from the Android app.
- Finds the PartyBox characteristics in any GATT service.
