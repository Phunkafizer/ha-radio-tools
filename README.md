# Radio Tools for Home Assistant

A Home Assistant custom integration that adds a **Radio Tools** sidebar panel for building, previewing, capturing, and transmitting RF signals through any configured `radio_frequency` transmitter or receiver entity (such as [RFM Gateway](https://github.com/Phunkafizer/RFM-gateway) or RaspyRFM) using [`rf-protocols`](https://github.com/home-assistant-libs/rf-protocols).

<table>
  <tr>
    <td align="center">
      <img src="./assets/hapanel.png" alt="Intertechno Classic Rotary Code Wheel and Live RX Oscilloscope"><br>
      <sub><b>Intertechno Classic Rotary Wheel &amp; Live RX Oscilloscope</b></sub>
    </td>
    <td align="center">
      <img src="./assets/hapanel2.png" alt="Brennenstuhl / ELRO DIP-Switch Bank, Signal Preview, and Transmit History"><br>
      <sub><b>Brennenstuhl / ELRO DIP-Switch &amp; Transmit History</b></sub>
    </td>
  </tr>
</table>

## Supported Hardware & RF Devices

Works with any Home Assistant `radio_frequency` transmitter and/or receiver integration (e.g. RFM Gateway, RaspyRFM, ESPHome) and a wide range of 433 MHz / 868 MHz / 315 MHz OOK devices:

<p align="center">
  <img src="./assets/devices.jpg" alt="RFM Gateway hardware surrounded by compatible 433 MHz and 868 MHz RF sockets, dimmers, switches, and remotes" width="760">
</p>

## Features

- **Native Home Assistant Panel** (`Radio Tools` in the sidebar, light & dark theme aware)
- **Live RX Oscilloscope** — subscribe to any `radio_frequency` receiver entity to visualize incoming OOK frames in real time, inspect raw microsecond timings, browse captured frames, and load any captured signal into **Raw OOK Timings** with one click for instant replay
- **Create Switch Entities on the Fly** — turn any tested switchable RF command into a persistent Home Assistant `switch.*` entity directly from the panel (no restart required) and manage or delete created switches right in the UI
- **Automatic Transmitter & Receiver Discovery** — lists all configured `radio_frequency` entities with frequency range compatibility checks
- **Dynamic Protocol Support** — exposes all protocols from `rf-protocols` (plus built-in FS20 fallback when running on older `rf-protocols` releases):
  - **Brennenstuhl / ELRO (DIP-Switch)** — interactive 5-DIP switch bank + Unit A–E (encoded via `PT2262Command`)
  - **Intertechno Classic (Code Wheel A–P)** — interactive 16-position rotary code wheel (click, step, or scroll), Group 1–4, Channel 1–4 (encoded via `PT2262Command`)
  - **ITTristate / PT2262 (Raw)** — interactive 12-symbol tristate editor (`0`, `1`, `F`, `X`)
  - **Intertechno Self-Learning / KAKU** — 26-bit ID, Group, Channel 1–16, Switch or Dim mode
  - **ELV FS20 (868.35 MHz)** — quaternary housecode & address, full `FS20CommandType` list, optional extension byte
  - **EV1527 / RT1527** — 20-bit device ID + 4-bit button/data
  - **Pilota Casa** — 16-bit ID, Group, Channel, On/Off
  - **Somfy RTS (433.42 MHz)** — 24-bit address, 16-bit rolling code (with optional auto-increment), MY/UP/DOWN/PROG
  - **Novy Cooker Hood**, **CAME**, **Hörmann HSM**, **Marantec**, **Harbor Breeze A25**
  - **Raw OOK Timings** — direct signed microsecond sequences (Flipper RAW `.sub` format)
- **Signal Preview** — SVG OOK waveform preview, generated tristate code / metadata, and raw timings inspection without transmitting
- **Quick Send ON / OFF** & **Session Transmit History** with one-click Load / Resend

## Installation

### Manual

1. Copy `custom_components/radio_tools` into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration** and search for **Radio Tools**.
4. Open **Radio Tools** from the sidebar.

### Home Assistant Marketplace (Custom Repository)

1. Open **Home Assistant Marketplace** and add this repository as a custom integration repository.
2. Install **Radio Tools** and restart Home Assistant.
3. Add the **Radio Tools** integration via **Settings → Devices & Services**.

## Requirements

- Home Assistant 2026.5.0+ (with the `radio_frequency` platform and `rf-protocols`)
- At least one configured `radio_frequency` transmitter and/or receiver integration (e.g., RFM Gateway, RaspyRFM, ESPHome)
