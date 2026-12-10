/**
 * Home Assistant custom panel for Radio Tools.
 * Build, preview, and transmit RF commands via rf-protocols and radio_frequency transmitters.
 */

const TRISTATE_CYCLE = ["0", "1", "F", "X"];

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatFrequencyMhz(hz) {
  const num = Number(hz);
  if (!Number.isFinite(num) || num <= 0) return "—";
  return `${(num / 1_000_000).toFixed(3).replace(/\.?0+$/, "")} MHz`;
}

function formatRanges(ranges) {
  if (!Array.isArray(ranges) || ranges.length === 0) return "Unknown range";
  return ranges
    .map(([lo, hi]) => {
      if (lo === hi) return formatFrequencyMhz(lo);
      return `${formatFrequencyMhz(lo)} – ${formatFrequencyMhz(hi)}`;
    })
    .join(", ");
}

class RadioToolsPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });

    this._hass = null;
    this._narrow = false;
    this._panel = null;
    this._loaded = false;
    this._loading = false;
    this._busy = false;

    this._protocols = [];
    this._transmitters = [];
    this._receivers = [];
    this._switches = [];
    this._lights = [];
    this._buttons = [];
    this._selectedTransmitter = "";
    this._selectedReceiver = "";
    this._selectedProtocolId = "";
    this._paramStore = {}; // protocolId -> { key: value }
    this._autoIncrementSomfy = true;

    this._rxListening = false;
    this._rxUnsub = null;
    this._rxError = null;
    this._rxFrames = [];
    this._selectedRxIndex = 0;

    this._showCreateEntity = null; // null | "switch" | "light" | "button"
    this._newEntityName = "";
    this._newLightDimmable = true;
    this._preview = null;
    this._status = null; // { type: "success" | "error" | "info", text: string }
    this._history = [];
  }

  set hass(hass) {
    this._hass = hass;
    const menuBtn = this.shadowRoot?.querySelector("ha-menu-button");
    if (menuBtn) {
      menuBtn.hass = hass;
      menuBtn.narrow = this._narrow;
    }
    if (!this._loaded && !this._loading && hass) {
      this._loadInfo();
    }
  }

  set narrow(value) {
    this._narrow = Boolean(value);
    const menuBtn = this.shadowRoot?.querySelector("ha-menu-button");
    if (menuBtn) {
      menuBtn.narrow = this._narrow;
    }
  }

  set panel(value) {
    this._panel = value;
  }

  connectedCallback() {
    this._render();
    if (this._hass && !this._loaded && !this._loading) {
      this._loadInfo();
    }
  }

  disconnectedCallback() {
    this._stopRx();
  }

  async _loadInfo() {
    if (!this._hass) return;
    this._loading = true;
    this._render();

    try {
      const info = await this._hass.callWS({ type: "radio_tools/info" });
      this._protocols = Array.isArray(info.protocols) ? info.protocols : [];
      this._transmitters = Array.isArray(info.transmitters) ? info.transmitters : [];
      this._receivers = Array.isArray(info.receivers) ? info.receivers : [];
      this._switches = Array.isArray(info.switches) ? info.switches : [];
      this._lights = Array.isArray(info.lights) ? info.lights : [];
      this._buttons = Array.isArray(info.buttons) ? info.buttons : [];

      if (
        !this._selectedTransmitter ||
        !this._transmitters.some((t) => t.entity_id === this._selectedTransmitter)
      ) {
        const availableTx = this._transmitters.find((t) => t.available);
        this._selectedTransmitter =
          availableTx?.entity_id || this._transmitters[0]?.entity_id || "";
      }

      if (
        !this._selectedReceiver ||
        !this._receivers.some((r) => r.entity_id === this._selectedReceiver)
      ) {
        const availableRx = this._receivers.find((r) => r.available);
        this._selectedReceiver =
          availableRx?.entity_id || this._receivers[0]?.entity_id || "";
      }

      if (
        !this._selectedProtocolId ||
        !this._protocols.some((p) => p.id === this._selectedProtocolId)
      ) {
        this._selectedProtocolId = this._protocols[0]?.id || "";
      }

      for (const proto of this._protocols) {
        if (!this._paramStore[proto.id]) {
          const defaults = {};
          for (const f of proto.fields) {
            defaults[f.key] = f.default;
          }
          this._paramStore[proto.id] = defaults;
        }
      }

      this._loaded = true;
      this._status = null;
    } catch (err) {
      this._status = {
        type: "error",
        text: `Failed to load Radio Tools info: ${err?.message || err}`,
      };
    } finally {
      this._loading = false;
      this._render();
      if (this._selectedProtocolId) {
        this._requestPreview(true);
      }
    }
  }

  _getCurrentProtocol() {
    return this._protocols.find((p) => p.id === this._selectedProtocolId) || null;
  }

  _getCurrentTransmitter() {
    return (
      this._transmitters.find((t) => t.entity_id === this._selectedTransmitter) || null
    );
  }

  _getParams(protocolId = this._selectedProtocolId) {
    if (!this._paramStore[protocolId]) {
      this._paramStore[protocolId] = {};
    }
    return this._paramStore[protocolId];
  }

  _isFieldVisible(field, params) {
    if (!field.visible_when) return true;
    for (const [depKey, expected] of Object.entries(field.visible_when)) {
      const actual = params[depKey];
      if (Array.isArray(expected)) {
        if (!expected.includes(actual)) return false;
      } else if (actual !== expected) {
        return false;
      }
    }
    return true;
  }

  _getEffectiveFrequency(proto, params) {
    if (!proto) return 0;
    const raw = params.frequency ?? proto.default_frequency;
    const num = Number(raw);
    return Number.isFinite(num) && num > 0 ? num : proto.default_frequency;
  }

  _isFrequencySupported(tx, freqHz) {
    if (!tx || !freqHz) return true;
    if (!Array.isArray(tx.supported_frequency_ranges) || tx.supported_frequency_ranges.length === 0) {
      return true;
    }
    return tx.supported_frequency_ranges.some(([lo, hi]) => freqHz >= lo && freqHz <= hi);
  }

  _coerceFieldValue(field, rawValue) {
    if (field.type === "boolean") {
      return Boolean(rawValue);
    }
    if (field.type === "number") {
      if (rawValue === "" || rawValue === null || rawValue === undefined) {
        return field.required ? "" : "";
      }
      const n = Number(rawValue);
      return Number.isNaN(n) ? rawValue : n;
    }
    if (field.type === "select" && Array.isArray(field.options)) {
      const match = field.options.find((opt) => String(opt.value) === String(rawValue));
      return match ? match.value : rawValue;
    }
    return rawValue;
  }

  async _requestPreview(silent = false) {
    const proto = this._getCurrentProtocol();
    if (!this._hass || !proto) return;

    const params = { ...this._getParams(proto.id) };
    try {
      const res = await this._hass.callWS({
        type: "radio_tools/preview",
        protocol: proto.id,
        params,
      });
      this._preview = res;
      if (!silent) {
        this._status = {
          type: "info",
          text: `Generated ${res.timings_count} timing entries (${formatFrequencyMhz(res.frequency)}, ${res.modulation}).`,
        };
      }
    } catch (err) {
      if (!silent) {
        this._status = {
          type: "error",
          text: err?.message || "Invalid protocol parameters",
        };
      }
    }
    this._render();
  }

  async _sendCommand(overrideParams = null) {
    const proto = this._getCurrentProtocol();
    if (!this._hass || !proto) return;

    if (!this._selectedTransmitter) {
      this._status = {
        type: "error",
        text: "Please select an RF transmitter first.",
      };
      this._render();
      return;
    }

    const params = { ...this._getParams(proto.id), ...(overrideParams || {}) };
    if (overrideParams) {
      Object.assign(this._getParams(proto.id), overrideParams);
    }

    this._busy = true;
    this._status = null;
    this._render();

    const tx = this._getCurrentTransmitter();
    const timestamp = new Date().toLocaleTimeString();

    try {
      const res = await this._hass.callWS({
        type: "radio_tools/send",
        transmitter_entity_id: this._selectedTransmitter,
        protocol: proto.id,
        params,
      });

      this._preview = res;
      this._status = {
        type: "success",
        text: `Sent ${proto.name} via ${tx?.name || this._selectedTransmitter} (${formatFrequencyMhz(res.frequency)}, ${res.timings_count} pulses).`,
      };

      this._history.unshift({
        time: timestamp,
        protocolId: proto.id,
        protocolName: proto.name,
        transmitterId: this._selectedTransmitter,
        transmitterName: tx?.name || this._selectedTransmitter,
        params: { ...params },
        summary: res.summary || {},
        frequency: res.frequency,
        ok: true,
      });
      if (this._history.length > 20) {
        this._history.pop();
      }

      // Auto-increment Somfy RTS rolling code if enabled
      if (proto.id === "somfy_rts" && this._autoIncrementSomfy) {
        const cur = Number(this._getParams(proto.id).rolling_code ?? 0);
        if (Number.isFinite(cur)) {
          this._getParams(proto.id).rolling_code = (cur + 1) & 0xffff;
        }
      }
    } catch (err) {
      const message = err?.message || "Transmission failed";
      this._status = { type: "error", text: message };
      this._history.unshift({
        time: timestamp,
        protocolId: proto.id,
        protocolName: proto.name,
        transmitterId: this._selectedTransmitter,
        transmitterName: tx?.name || this._selectedTransmitter,
        params: { ...params },
        summary: { error: message },
        frequency: this._getEffectiveFrequency(proto, params),
        ok: false,
      });
      if (this._history.length > 20) {
        this._history.pop();
      }
    } finally {
      this._busy = false;
      this._render();
    }
  }

  _suggestEntityName(proto, params, kind) {
    if (!proto) return kind === "button" ? "RF Button" : "RF Switch";
    switch (proto.id) {
      case "brennenstuhl":
        return `Brennenstuhl ${params.system_code || "10101"} ${params.unit || "A"}`;
      case "intertechno_classic":
        return `Intertechno ${params.house || "A"} ${params.group || 1}-${params.channel || 1}`;
      case "kaku":
        return params.group
          ? `KAKU ${params.id ?? 0} Group`
          : `KAKU ${params.id ?? 0} Ch ${params.channel || 1}`;
      case "fs20":
        return `FS20 ${params.housecode || "11111111"} ${params.address || "1111"}`;
      case "pilota_casa":
        return `Pilota Casa ${params.id ?? 0} G${params.group ?? 1} C${params.channel ?? 1}`;
      case "pt2262":
        return `PT2262 ${String(params.data || "00000000000F").toUpperCase()}`;
      case "ev1527":
        return `EV1527 ${params.device_id ?? 0} Btn ${params.data ?? 0}`;
      case "somfy_rts":
        return `Somfy ${params.address || "0x123456"} ${params.button || "MY"}`;
      case "novy":
        return `Novy Ch ${params.channel ?? 1} ${params.button || "POWER"}`;
      case "came":
        return `CAME ${params.code || "0x001"}`;
      case "hormann":
        return `Hormann ${params.code || "0x0"}`;
      case "marantec":
        return `Marantec ${params.code || "0x0"}`;
      case "harbor_breeze_a25":
        return `Harbor Breeze ${params.address ?? 0} Cmd ${params.command ?? 0}`;
      case "raw_ook":
        return `Raw OOK ${formatFrequencyMhz(params.frequency || 433_920_000)}`;
      default:
        return `${proto.name} ${kind === "button" ? "Button" : "Switch"}`;
    }
  }

  async _createEntity(kind) {
    const proto = this._getCurrentProtocol();
    if (!this._hass || !proto) return;

    if (!this._selectedTransmitter) {
      this._status = {
        type: "error",
        text: "Please select an RF transmitter first.",
      };
      this._render();
      return;
    }

    const name = String(this._newEntityName || "").trim();
    if (!name) {
      this._status = {
        type: "error",
        text: `Please enter a name for the ${kind} entity.`,
      };
      this._render();
      return;
    }

    this._busy = true;
    this._status = null;
    this._render();

    const wsType =
      kind === "button"
        ? "radio_tools/create_button"
        : kind === "light"
          ? "radio_tools/create_light"
          : "radio_tools/create_switch";

    const payload = {
      type: wsType,
      name,
      transmitter_entity_id: this._selectedTransmitter,
      protocol: proto.id,
      params: { ...this._getParams(proto.id) },
    };
    if (kind === "light" && proto.dimmable) {
      payload.dimmable = Boolean(this._newLightDimmable);
    }

    try {
      const res = await this._hass.callWS(payload);
      if (kind === "button") {
        this._buttons = Array.isArray(res.buttons) ? res.buttons : this._buttons;
      } else if (kind === "light") {
        this._lights = Array.isArray(res.lights) ? res.lights : this._lights;
      } else {
        this._switches = Array.isArray(res.switches) ? res.switches : this._switches;
      }
      this._showCreateEntity = null;
      this._newEntityName = "";
      const entId =
        (kind === "button"
          ? res.button?.entity_id
          : kind === "light"
            ? res.light?.entity_id
            : res.switch?.entity_id) || name;
      this._status = {
        type: "success",
        text: `Created ${kind} entity ${entId}.`,
      };
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || `Failed to create ${kind} entity`,
      };
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _deleteSwitch(switchId) {
    if (!this._hass || !switchId) return;
    this._busy = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "radio_tools/delete_switch",
        switch_id: switchId,
      });
      this._switches = Array.isArray(res.switches) ? res.switches : [];
      this._status = {
        type: "info",
        text: "Switch entity removed.",
      };
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || "Failed to delete switch entity",
      };
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _deleteLight(lightId) {
    if (!this._hass || !lightId) return;
    this._busy = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "radio_tools/delete_light",
        light_id: lightId,
      });
      this._lights = Array.isArray(res.lights) ? res.lights : [];
      this._status = {
        type: "info",
        text: "Light entity removed.",
      };
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || "Failed to delete light entity",
      };
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _callLightService(entityId, turnOn) {
    if (!this._hass || !entityId) return;
    try {
      await this._hass.callService("light", turnOn ? "turn_on" : "turn_off", {
        entity_id: entityId,
      });
      this._status = {
        type: "success",
        text: `Called light.${turnOn ? "turn_on" : "turn_off"} on ${entityId}.`,
      };
      this._render();
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || `Failed to control ${entityId}`,
      };
      this._render();
    }
  }

  async _deleteButton(buttonId) {
    if (!this._hass || !buttonId) return;
    this._busy = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "radio_tools/delete_button",
        button_id: buttonId,
      });
      this._buttons = Array.isArray(res.buttons) ? res.buttons : [];
      this._status = {
        type: "info",
        text: "Button entity removed.",
      };
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || "Failed to delete button entity",
      };
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _callSwitchService(entityId, turnOn) {
    if (!this._hass || !entityId) return;
    try {
      await this._hass.callService("switch", turnOn ? "turn_on" : "turn_off", {
        entity_id: entityId,
      });
      this._status = {
        type: "success",
        text: `Called switch.${turnOn ? "turn_on" : "turn_off"} on ${entityId}.`,
      };
      this._render();
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || `Failed to control ${entityId}`,
      };
      this._render();
    }
  }

  async _callButtonPress(entityId) {
    if (!this._hass || !entityId) return;
    try {
      await this._hass.callService("button", "press", {
        entity_id: entityId,
      });
      this._status = {
        type: "success",
        text: `Called button.press on ${entityId}.`,
      };
      this._render();
    } catch (err) {
      this._status = {
        type: "error",
        text: err?.message || `Failed to press ${entityId}`,
      };
      this._render();
    }
  }

  async _startRx() {
    if (!this._hass || !this._selectedReceiver) return;
    await this._stopRx();
    this._rxError = null;
    try {
      const unsub = await this._hass.connection.subscribeMessage(
        (event) => {
          const ts = new Date().toLocaleTimeString();
          this._rxFrames.unshift({
            time: ts,
            frequency: event.frequency,
            modulation: event.modulation || "OOK",
            timings: Array.isArray(event.timings) ? event.timings : [],
            timings_count: event.timings_count || 0,
            timings_truncated: Boolean(event.timings_truncated),
            total_duration_us: event.total_duration_us || 0,
          });
          if (this._rxFrames.length > 15) {
            this._rxFrames.pop();
          }
          this._selectedRxIndex = 0;
          this._render();
        },
        {
          type: "radio_tools/subscribe_rx",
          receiver_entity_id: this._selectedReceiver,
        }
      );
      this._rxUnsub = unsub;
      this._rxListening = true;
    } catch (err) {
      this._rxListening = false;
      this._rxError = err?.message || "Failed to subscribe to RF receiver";
    }
    this._render();
  }

  async _stopRx() {
    const unsub = this._rxUnsub;
    this._rxUnsub = null;
    this._rxListening = false;
    if (typeof unsub === "function") {
      try {
        await unsub();
      } catch {
        // Ignore teardown errors if socket already closed
      }
    }
  }

  _loadRxIntoRawOok(frame) {
    if (!frame || !Array.isArray(frame.timings) || frame.timings.length === 0) return;
    if (!this._protocols.some((p) => p.id === "raw_ook")) return;
    this._selectedProtocolId = "raw_ook";
    const params = this._getParams("raw_ook");
    params.timings = frame.timings.join(", ");
    if (frame.frequency) {
      params.frequency = frame.frequency;
    }
    this._status = {
      type: "info",
      text: `Loaded ${frame.timings.length} received pulses into Raw OOK Timings.`,
    };
    this._render();
    this._requestPreview(true);
  }

  _buildOscilloscopeSvg(timings, totalDurationUs = 0) {
    if (!Array.isArray(timings) || timings.length === 0) {
      return `
        <svg class="scope-svg" viewBox="0 0 640 110" preserveAspectRatio="none" aria-label="Empty RF oscilloscope">
          <rect x="0" y="0" width="640" height="110" fill="#0d151c" />
          <line x1="0" y1="55" x2="640" y2="55" stroke="#1e3545" stroke-width="1" stroke-dasharray="4,4" />
          <text x="320" y="60" text-anchor="middle" fill="#4f748c" font-size="13" font-family="monospace">Waiting for RF signal…</text>
        </svg>
      `;
    }

    const slice = timings.slice(0, 180);
    const sliceUs = slice.reduce((acc, v) => acc + Math.abs(Number(v) || 0), 0);
    if (sliceUs <= 0) return "";

    const width = 640;
    const height = 110;
    const yHigh = 22;
    const yLow = 86;

    const vGrid = [];
    for (let i = 1; i < 10; i++) {
      const gx = ((width / 10) * i).toFixed(1);
      vGrid.push(`<line x1="${gx}" y1="0" x2="${gx}" y2="${height}" stroke="#172c3a" stroke-width="1" />`);
    }
    const hGrid = [22, 54, 86]
      .map((gy) => `<line x1="0" y1="${gy}" x2="${width}" y2="${gy}" stroke="#172c3a" stroke-width="1" stroke-dasharray="3,3" />`)
      .join("");

    let x = 0;
    const points = [];
    for (const raw of slice) {
      const val = Number(raw) || 0;
      const y = val > 0 ? yHigh : yLow;
      const dx = (Math.abs(val) / sliceUs) * width;
      points.push(`${x.toFixed(1)},${y}`);
      x += dx;
      points.push(`${x.toFixed(1)},${y}`);
    }

    const durMs = ((totalDurationUs || sliceUs) / 1000).toFixed(2);
    const divMs = (sliceUs / 10 / 1000).toFixed(2);

    return `
      <svg class="scope-svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-label="RF RX Oscilloscope">
        <rect x="0" y="0" width="${width}" height="${height}" fill="#0d151c" />
        ${vGrid.join("")}
        ${hGrid}
        <polyline fill="none" stroke="#00e676" stroke-width="2" stroke-linejoin="miter" points="${points.join(" ")}" />
        <text x="8" y="14" fill="#69f0ae" font-size="10.5" font-family="monospace">CH1 OOK · ${divMs} ms/div · total ${durMs} ms</text>
        <text x="${width - 8}" y="14" text-anchor="end" fill="#80cbc4" font-size="10.5" font-family="monospace">${slice.length}/${timings.length} pulses</text>
      </svg>
    `;
  }

  _buildWaveformSvg(timings) {
    if (!Array.isArray(timings) || timings.length === 0) {
      return '<div class="muted">No timings to display.</div>';
    }

    const slice = timings.slice(0, 120);
    const totalUs = slice.reduce((acc, v) => acc + Math.abs(Number(v) || 0), 0);
    if (totalUs <= 0) return "";

    const width = 640;
    const height = 64;
    const yHigh = 12;
    const yLow = 52;

    let x = 0;
    const points = [];
    for (const raw of slice) {
      const val = Number(raw) || 0;
      const isHigh = val > 0;
      const y = isHigh ? yHigh : yLow;
      const dx = (Math.abs(val) / totalUs) * width;
      points.push(`${x.toFixed(1)},${y}`);
      x += dx;
      points.push(`${x.toFixed(1)},${y}`);
    }

    const truncatedNote =
      timings.length > slice.length
        ? `<div class="helper">Showing first ${slice.length} of ${timings.length} pulses</div>`
        : "";

    return `
      <svg class="waveform" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-label="OOK signal waveform">
        <line x1="0" y1="${yLow}" x2="${width}" y2="${yLow}" stroke="var(--divider-color, #444)" stroke-width="1" stroke-dasharray="3,3" />
        <polyline fill="none" stroke="var(--primary-color, #03a9f4)" stroke-width="2" points="${points.join(" ")}" />
      </svg>
      ${truncatedNote}
    `;
  }

  _renderField(field, params) {
    const val = params[field.key] ?? field.default ?? "";
    const helper = field.helper_text
      ? `<div class="helper">${escapeHtml(field.helper_text)}</div>`
      : "";

    if (field.type === "dip5") {
      const bits = String(val || "00000").padEnd(5, "0").slice(0, 5);
      const switches = [0, 1, 2, 3, 4]
        .map((idx) => {
          const isOn = bits[idx] === "1";
          return `
            <button
              type="button"
              class="dip-switch ${isOn ? "on" : "off"}"
              data-dip-key="${escapeHtml(field.key)}"
              data-dip-idx="${idx}"
              title="DIP ${idx + 1}: ${isOn ? "ON (1)" : "OFF (0)"}"
            >
              <span class="dip-track"><span class="dip-knob"></span></span>
              <span class="dip-num">${idx + 1}</span>
            </button>
          `;
        })
        .join("");

      return `
        <div class="field field-full">
          <label>${escapeHtml(field.label)} <span class="mono badge">${escapeHtml(bits)}</span></label>
          <div class="dip-bank">${switches}</div>
          ${helper}
        </div>
      `;
    }

    if (field.type === "rotary16") {
      const options = Array.isArray(field.options) && field.options.length === 16
        ? field.options
        : Array.from({ length: 16 }, (_, i) => {
            const ch = String.fromCharCode(65 + i);
            return { value: ch, label: ch };
          });
      const currentVal = String(val || options[0].value).toUpperCase();
      const activeIdx = Math.max(
        0,
        options.findIndex((opt) => String(opt.value).toUpperCase() === currentVal)
      );
      const angleDeg = activeIdx * 22.5;

      const cx = 92;
      const cy = 92;
      const labelR = 73;
      const tickInner = 51;
      const tickOuter = 57;

      const positionsSvg = options
        .map((opt, idx) => {
          const deg = idx * 22.5;
          const rad = ((deg - 90) * Math.PI) / 180;
          const cos = Math.cos(rad);
          const sin = Math.sin(rad);
          const lx = (cx + labelR * cos).toFixed(1);
          const ly = (cy + labelR * sin).toFixed(1);
          const tx1 = (cx + tickInner * cos).toFixed(1);
          const ty1 = (cy + tickInner * sin).toFixed(1);
          const tx2 = (cx + tickOuter * cos).toFixed(1);
          const ty2 = (cy + tickOuter * sin).toFixed(1);
          const isActive = idx === activeIdx;

          return `
            <g class="rotary-pos ${isActive ? "active" : ""}" data-rotary-key="${escapeHtml(field.key)}" data-rotary-val="${escapeHtml(opt.value)}" role="button" tabindex="0" aria-label="House Code ${escapeHtml(opt.label)}">
              <line x1="${tx1}" y1="${ty1}" x2="${tx2}" y2="${ty2}" class="rotary-tick" />
              <circle cx="${lx}" cy="${ly}" r="12" class="rotary-hit" />
              <text x="${lx}" y="${ly}" text-anchor="middle" dominant-baseline="central" class="rotary-label">${escapeHtml(opt.label)}</text>
            </g>
          `;
        })
        .join("");

      return `
        <div class="field field-full">
          <label>${escapeHtml(field.label)} <span class="mono badge">${escapeHtml(options[activeIdx].label)}</span></label>
          <div class="rotary-wrap" data-rotary-wheel="${escapeHtml(field.key)}">
            <button type="button" class="rotary-step" data-rotary-step="${escapeHtml(field.key)}" data-step="-1" title="Previous (counter-clockwise)">◀</button>
            <svg class="rotary-svg" viewBox="0 0 184 184" width="184" height="184" aria-label="Intertechno rotary house code switch">
              <circle cx="${cx}" cy="${cy}" r="89" class="rotary-housing" />
              <circle cx="${cx}" cy="${cy}" r="50" class="rotary-well" />
              ${positionsSvg}
              <g class="rotary-rotor" style="transform: rotate(${angleDeg}deg); transform-origin: ${cx}px ${cy}px;">
                <circle cx="${cx}" cy="${cy}" r="42" class="rotary-knob" />
                <rect x="${cx - 4.5}" y="${cy - 28}" width="9" height="56" rx="2.5" class="rotary-slot" />
                <polygon points="${cx},${cy - 40} ${cx - 7},${cy - 25} ${cx + 7},${cy - 25}" class="rotary-pointer" />
              </g>
            </svg>
            <button type="button" class="rotary-step" data-rotary-step="${escapeHtml(field.key)}" data-step="1" title="Next (clockwise)">▶</button>
          </div>
          ${helper}
        </div>
      `;
    }

    if (field.type === "tristate12") {
      const code = String(val || "00000000000F").toUpperCase().padEnd(12, "0").slice(0, 12);
      const cells = Array.from({ length: 12 }, (_, idx) => {
        const sym = code[idx] || "0";
        return `
          <button
            type="button"
            class="tri-cell tri-${escapeHtml(sym)}"
            data-tri-key="${escapeHtml(field.key)}"
            data-tri-idx="${idx}"
            title="A${idx}: click to cycle 0 / 1 / F / X"
          >
            <span class="tri-sym">${escapeHtml(sym)}</span>
            <span class="tri-idx">A${idx}</span>
          </button>
        `;
      }).join("");

      return `
        <div class="field field-full">
          <label for="f-${escapeHtml(field.key)}">${escapeHtml(field.label)}</label>
          <div class="tri-grid">${cells}</div>
          <input
            id="f-${escapeHtml(field.key)}"
            type="text"
            class="mono"
            maxlength="12"
            data-field="${escapeHtml(field.key)}"
            value="${escapeHtml(val)}"
            placeholder="${escapeHtml(field.placeholder || "00000000000F")}"
          />
          ${helper}
        </div>
      `;
    }

    if (field.type === "boolean") {
      const checked = Boolean(val);
      return `
        <div class="field">
          <label>${escapeHtml(field.label)}</label>
          <div class="seg-group">
            <button
              type="button"
              class="seg-btn ${checked ? "active" : ""}"
              data-bool-key="${escapeHtml(field.key)}"
              data-bool-val="true"
            >ON</button>
            <button
              type="button"
              class="seg-btn ${!checked ? "active" : ""}"
              data-bool-key="${escapeHtml(field.key)}"
              data-bool-val="false"
            >OFF</button>
          </div>
          ${helper}
        </div>
      `;
    }

    if (field.type === "select" && Array.isArray(field.options)) {
      if (field.options.length <= 5 && field.options.every((o) => String(o.label).length <= 12)) {
        const btns = field.options
          .map((opt) => {
            const active = String(opt.value) === String(val);
            return `
              <button
                type="button"
                class="seg-btn ${active ? "active" : ""}"
                data-select-key="${escapeHtml(field.key)}"
                data-select-val="${escapeHtml(opt.value)}"
              >${escapeHtml(opt.label)}</button>
            `;
          })
          .join("");
        return `
          <div class="field">
            <label>${escapeHtml(field.label)}</label>
            <div class="seg-group">${btns}</div>
            ${helper}
          </div>
        `;
      }

      const opts = field.options
        .map((opt) => {
          const selected = String(opt.value) === String(val) ? "selected" : "";
          return `<option value="${escapeHtml(opt.value)}" ${selected}>${escapeHtml(opt.label)}</option>`;
        })
        .join("");

      return `
        <div class="field">
          <label for="f-${escapeHtml(field.key)}">${escapeHtml(field.label)}</label>
          <select id="f-${escapeHtml(field.key)}" data-field="${escapeHtml(field.key)}">
            ${opts}
          </select>
          ${helper}
        </div>
      `;
    }

    if (field.type === "timings") {
      return `
        <div class="field field-full">
          <label for="f-${escapeHtml(field.key)}">${escapeHtml(field.label)}</label>
          <textarea
            id="f-${escapeHtml(field.key)}"
            rows="4"
            class="mono"
            data-field="${escapeHtml(field.key)}"
            placeholder="${escapeHtml(field.placeholder || "")}"
          >${escapeHtml(val)}</textarea>
          ${helper}
        </div>
      `;
    }

    const inputType = field.type === "number" ? "number" : "text";
    const attrs = [
      `id="f-${escapeHtml(field.key)}"`,
      `type="${inputType}"`,
      `data-field="${escapeHtml(field.key)}"`,
      `value="${escapeHtml(val)}"`,
    ];
    if (field.min !== undefined) attrs.push(`min="${field.min}"`);
    if (field.max !== undefined) attrs.push(`max="${field.max}"`);
    if (field.step !== undefined) attrs.push(`step="${field.step}"`);
    if (field.placeholder) attrs.push(`placeholder="${escapeHtml(field.placeholder)}"`);
    if (field.type === "hex") attrs.push(`class="mono"`);

    const freqTag =
      field.key === "frequency"
        ? ` <span class="badge">${escapeHtml(formatFrequencyMhz(val))}</span>`
        : "";

    return `
      <div class="field">
        <label for="f-${escapeHtml(field.key)}">${escapeHtml(field.label)}${freqTag}</label>
        <input ${attrs.join(" ")} />
        ${helper}
      </div>
    `;
  }

  _renderProtocolSelect() {
    const groups = new Map();
    for (const proto of this._protocols) {
      const cat = proto.category || "Other";
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat).push(proto);
    }

    let html = "";
    for (const [cat, items] of groups.entries()) {
      html += `<optgroup label="${escapeHtml(cat)}">`;
      for (const proto of items) {
        const selected = proto.id === this._selectedProtocolId ? "selected" : "";
        html += `<option value="${escapeHtml(proto.id)}" ${selected}>${escapeHtml(proto.name)}</option>`;
      }
      html += `</optgroup>`;
    }
    return html;
  }

  _render() {
    const proto = this._getCurrentProtocol();
    const tx = this._getCurrentTransmitter();
    const params = proto ? this._getParams(proto.id) : {};
    const effFreq = this._getEffectiveFrequency(proto, params);
    const freqSupported = this._isFrequencySupported(tx, effFreq);

    const basicFields = proto
      ? proto.fields.filter((f) => !f.advanced && this._isFieldVisible(f, params))
      : [];
    const advancedFields = proto
      ? proto.fields.filter((f) => f.advanced && this._isFieldVisible(f, params))
      : [];

    const quickToggleField =
      proto?.quick_toggle_field &&
      basicFields.some((f) => f.key === proto.quick_toggle_field)
        ? proto.quick_toggle_field
        : null;
    const supportsQuickOnOff = Boolean(quickToggleField || proto?.id === "fs20");
    const isSwitchable = Boolean(proto?.switchable);

    const transmitterOptions = this._transmitters
      .map((t) => {
        const selected = t.entity_id === this._selectedTransmitter ? "selected" : "";
        const avail = t.available ? "" : " (unavailable)";
        return `<option value="${escapeHtml(t.entity_id)}" ${selected}>${escapeHtml(t.name)}${avail} — ${escapeHtml(formatRanges(t.supported_frequency_ranges))}</option>`;
      })
      .join("");

    const receiverOptions = this._receivers
      .map((r) => {
        const selected = r.entity_id === this._selectedReceiver ? "selected" : "";
        const avail = r.available ? "" : " (unavailable)";
        return `<option value="${escapeHtml(r.entity_id)}" ${selected}>${escapeHtml(r.name)}${avail} — ${escapeHtml(formatRanges(r.supported_frequency_ranges))}</option>`;
      })
      .join("");

    const activeRxFrame = this._rxFrames[this._selectedRxIndex] || null;
    const rxListRows =
      this._rxFrames.length === 0
        ? ""
        : this._rxFrames
            .map((frame, idx) => {
              const active = idx === this._selectedRxIndex ? "active" : "";
              const durMs = ((frame.total_duration_us || 0) / 1000).toFixed(1);
              return `
                <button type="button" class="rx-frame-btn ${active}" data-rx-select="${idx}">
                  <span>#${this._rxFrames.length - idx} · ${escapeHtml(frame.time)}</span>
                  <span class="mono">${frame.timings_count} pulses · ${durMs} ms</span>
                </button>
              `;
            })
            .join("");

    const summaryChips = this._preview?.summary
      ? Object.entries(this._preview.summary)
          .filter(([, v]) => v !== null && v !== undefined && v !== "")
          .map(
            ([k, v]) =>
              `<span class="chip"><strong>${escapeHtml(k)}:</strong> <span class="mono">${escapeHtml(v)}</span></span>`
          )
          .join("")
      : "";

    const totalCreatedEntities =
      this._switches.length + this._lights.length + this._buttons.length;
    const entityRows =
      totalCreatedEntities === 0
        ? `<div class="muted">No entities created yet. Use <strong>+ Create Switch</strong>, <strong>+ Create Light</strong>, or <strong>+ Add Button</strong> to create one.</div>`
        : [
            ...this._lights.map((lt) => {
              const summaryText = Object.entries(lt.summary || {})
                .filter(([, v]) => v !== null && v !== undefined && v !== "")
                .map(([k, v]) => `${k}=${v}`)
                .join(", ");
              return `
                <div class="history-item">
                  <div class="history-meta">
                    <strong>${escapeHtml(lt.name)}${lt.dimmable ? ` <span class="badge">dimmable</span>` : ""}</strong>
                    <span class="mono badge">${escapeHtml(lt.entity_id || "pending")}</span>
                  </div>
                  <div class="history-detail">${escapeHtml(lt.protocol_name)}${summaryText ? ` · <span class="mono">${escapeHtml(summaryText)}</span>` : ""}</div>
                  <div class="history-actions">
                    <span class="muted mono">${escapeHtml(lt.transmitter_entity_id)}</span>
                    <div class="inline-btns">
                      ${
                        lt.entity_id
                          ? `<button type="button" class="btn-small success" data-lt-on="${escapeHtml(lt.entity_id)}">ON</button>
                             <button type="button" class="btn-small danger" data-lt-off="${escapeHtml(lt.entity_id)}">OFF</button>`
                          : ""
                      }
                      <button type="button" class="btn-small" data-lt-del="${escapeHtml(lt.id)}">Delete</button>
                    </div>
                  </div>
                </div>
              `;
            }),
            ...this._switches.map((sw) => {
              const summaryText = Object.entries(sw.summary || {})
                .filter(([, v]) => v !== null && v !== undefined && v !== "")
                .map(([k, v]) => `${k}=${v}`)
                .join(", ");
              return `
                <div class="history-item">
                  <div class="history-meta">
                    <strong>${escapeHtml(sw.name)}</strong>
                    <span class="mono badge">${escapeHtml(sw.entity_id || "pending")}</span>
                  </div>
                  <div class="history-detail">${escapeHtml(sw.protocol_name)}${summaryText ? ` · <span class="mono">${escapeHtml(summaryText)}</span>` : ""}</div>
                  <div class="history-actions">
                    <span class="muted mono">${escapeHtml(sw.transmitter_entity_id)}</span>
                    <div class="inline-btns">
                      ${
                        sw.entity_id
                          ? `<button type="button" class="btn-small success" data-sw-on="${escapeHtml(sw.entity_id)}">ON</button>
                             <button type="button" class="btn-small danger" data-sw-off="${escapeHtml(sw.entity_id)}">OFF</button>`
                          : ""
                      }
                      <button type="button" class="btn-small" data-sw-del="${escapeHtml(sw.id)}">Delete</button>
                    </div>
                  </div>
                </div>
              `;
            }),
            ...this._buttons.map((btn) => {
              const summaryText = Object.entries(btn.summary || {})
                .filter(([, v]) => v !== null && v !== undefined && v !== "")
                .map(([k, v]) => `${k}=${v}`)
                .join(", ");
              return `
                <div class="history-item">
                  <div class="history-meta">
                    <strong>${escapeHtml(btn.name)}</strong>
                    <span class="mono badge">${escapeHtml(btn.entity_id || "pending")}</span>
                  </div>
                  <div class="history-detail">${escapeHtml(btn.protocol_name)}${summaryText ? ` · <span class="mono">${escapeHtml(summaryText)}</span>` : ""}</div>
                  <div class="history-actions">
                    <span class="muted mono">${escapeHtml(btn.transmitter_entity_id)}</span>
                    <div class="inline-btns">
                      ${
                        btn.entity_id
                          ? `<button type="button" class="btn-small primary" data-btn-press="${escapeHtml(btn.entity_id)}">Press</button>`
                          : ""
                      }
                      <button type="button" class="btn-small" data-btn-del="${escapeHtml(btn.id)}">Delete</button>
                    </div>
                  </div>
                </div>
              `;
            }),
          ].join("");

    const historyRows =
      this._history.length === 0
        ? `<div class="muted">No commands sent in this session yet.</div>`
        : this._history
            .map((item, idx) => {
              const summaryText = Object.entries(item.summary || {})
                .filter(([, v]) => v !== null && v !== undefined && v !== "")
                .map(([k, v]) => `${k}=${v}`)
                .join(", ");
              return `
                <div class="history-item ${item.ok ? "ok" : "err"}">
                  <div class="history-meta">
                    <span class="badge ${item.ok ? "badge-ok" : "badge-err"}">${item.ok ? "SENT" : "ERR"}</span>
                    <strong>${escapeHtml(item.protocolName)}</strong>
                    <span class="muted">${escapeHtml(item.time)}</span>
                  </div>
                  <div class="history-detail mono">${escapeHtml(summaryText || formatFrequencyMhz(item.frequency))}</div>
                  <div class="history-actions">
                    <span class="muted">${escapeHtml(item.transmitterName)}</span>
                    <button type="button" class="btn-small" data-history-load="${idx}">Load</button>
                    <button type="button" class="btn-small primary" data-history-resend="${idx}">Resend</button>
                  </div>
                </div>
              `;
            })
            .join("");

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          min-height: 100vh;
          background: var(--primary-background-color, #fafafa);
          color: var(--primary-text-color, #212121);
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
          box-sizing: border-box;
        }
        *, *::before, *::after { box-sizing: border-box; }

        .toolbar {
          display: flex;
          align-items: center;
          justify-content: space-between;
          height: 56px;
          padding: 0 16px;
          background: var(--app-header-background-color, var(--primary-color, #03a9f4));
          color: var(--app-header-text-color, #fff);
          position: sticky;
          top: 0;
          z-index: 10;
          box-shadow: 0 2px 4px rgba(0,0,0,0.12);
        }
        .toolbar-left {
          display: flex;
          align-items: center;
          gap: 12px;
        }
        .toolbar h1 {
          margin: 0;
          font-size: 20px;
          font-weight: 500;
        }
        .toolbar button {
          background: rgba(255,255,255,0.16);
          color: inherit;
          border: none;
          border-radius: 6px;
          padding: 6px 12px;
          cursor: pointer;
          font-size: 13px;
          font-weight: 500;
        }
        .toolbar button:hover {
          background: rgba(255,255,255,0.26);
        }

        .container {
          max-width: 1120px;
          margin: 0 auto;
          padding: 16px;
          display: grid;
          grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
          gap: 16px;
          align-items: start;
        }
        @media (max-width: 900px) {
          .container { grid-template-columns: 1fr; }
        }

        .stack {
          display: flex;
          flex-direction: column;
          gap: 16px;
        }

        .card {
          background: var(--card-background-color, #fff);
          border-radius: var(--ha-card-border-radius, 12px);
          border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(0,0,0,0.12)));
          padding: 16px;
          box-shadow: var(--ha-card-box-shadow, none);
        }
        .card-title {
          margin: 0 0 12px 0;
          font-size: 16px;
          font-weight: 500;
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
        }

        .fields-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
          gap: 14px;
        }
        .field {
          display: flex;
          flex-direction: column;
          gap: 6px;
        }
        .field-full {
          grid-column: 1 / -1;
        }
        label {
          font-size: 13px;
          font-weight: 500;
          color: var(--secondary-text-color, #666);
          display: flex;
          align-items: center;
          gap: 6px;
        }
        input[type="text"],
        input[type="number"],
        select,
        textarea {
          width: 100%;
          padding: 9px 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--primary-background-color, #fafafa);
          color: var(--primary-text-color, #212121);
          font-size: 14px;
          font-family: inherit;
        }
        input:focus, select:focus, textarea:focus {
          outline: 2px solid var(--primary-color, #03a9f4);
          outline-offset: -1px;
        }
        .mono {
          font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        }
        .helper {
          font-size: 12px;
          color: var(--secondary-text-color, #777);
        }
        .muted {
          font-size: 13px;
          color: var(--secondary-text-color, #777);
        }
        .desc {
          margin: 8px 0 14px 0;
          font-size: 13px;
          color: var(--secondary-text-color, #666);
          line-height: 1.4;
        }

        /* Segmented buttons */
        .seg-group {
          display: flex;
          flex-wrap: wrap;
          gap: 6px;
        }
        .seg-btn {
          flex: 1 1 auto;
          min-width: 44px;
          padding: 8px 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--primary-background-color, #fafafa);
          color: var(--primary-text-color, #212121);
          cursor: pointer;
          font-size: 13px;
          font-weight: 500;
        }
        .seg-btn.active {
          background: var(--primary-color, #03a9f4);
          color: #fff;
          border-color: var(--primary-color, #03a9f4);
        }

        /* DIP switch bank */
        .dip-bank {
          display: inline-flex;
          gap: 8px;
          padding: 10px 12px;
          border-radius: 10px;
          background: #b71c1c;
          width: fit-content;
        }
        .dip-switch {
          display: flex;
          flex-direction: column;
          align-items: center;
          gap: 5px;
          background: transparent;
          border: none;
          cursor: pointer;
          padding: 0;
          color: #fff;
        }
        .dip-track {
          width: 24px;
          height: 44px;
          border-radius: 4px;
          background: #2b2b2b;
          position: relative;
          display: block;
          box-shadow: inset 0 1px 3px rgba(0,0,0,0.6);
        }
        .dip-knob {
          position: absolute;
          left: 3px;
          width: 18px;
          height: 18px;
          border-radius: 3px;
          background: #f5f5f5;
          transition: top 0.12s ease;
        }
        .dip-switch.on .dip-knob { top: 3px; }
        .dip-switch.off .dip-knob { top: 23px; background: #bdbdbd; }
        .dip-num { font-size: 11px; font-weight: 700; }

        /* Intertechno 16-position rotary code wheel */
        .rotary-wrap {
          display: inline-flex;
          align-items: center;
          gap: 10px;
          width: fit-content;
          user-select: none;
        }
        .rotary-step {
          width: 32px;
          height: 32px;
          border-radius: 50%;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--primary-background-color, #f5f5f5);
          color: var(--primary-text-color, #212121);
          cursor: pointer;
          font-size: 12px;
          display: flex;
          align-items: center;
          justify-content: center;
        }
        .rotary-step:hover {
          border-color: var(--primary-color, #03a9f4);
          color: var(--primary-color, #03a9f4);
        }
        .rotary-svg {
          display: block;
          filter: drop-shadow(0 2px 4px rgba(0,0,0,0.22));
        }
        .rotary-housing {
          fill: #2c2f33;
          stroke: #484c52;
          stroke-width: 2;
        }
        .rotary-well {
          fill: #1a1c1f;
          stroke: #555;
          stroke-width: 1.5;
        }
        .rotary-tick {
          stroke: #8e9297;
          stroke-width: 1.5;
          stroke-linecap: round;
        }
        .rotary-pos {
          cursor: pointer;
        }
        .rotary-hit {
          fill: transparent;
        }
        .rotary-label {
          fill: #d0d4d9;
          font-size: 12px;
          font-weight: 600;
          font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
          pointer-events: none;
        }
        .rotary-pos:hover .rotary-label {
          fill: #ffffff;
        }
        .rotary-pos.active .rotary-label {
          fill: #ff5252;
          font-weight: 800;
          font-size: 13.5px;
        }
        .rotary-pos.active .rotary-tick {
          stroke: #ff5252;
          stroke-width: 2.5;
        }
        .rotary-rotor {
          transition: transform 0.16s cubic-bezier(0.25, 0.8, 0.25, 1);
          pointer-events: none;
        }
        .rotary-knob {
          fill: #e8eaed;
          stroke: #9aa0a6;
          stroke-width: 2;
        }
        .rotary-slot {
          fill: #3c4043;
          stroke: #202124;
          stroke-width: 1;
        }
        .rotary-pointer {
          fill: #d32f2f;
        }

        /* Tristate 12-symbol editor */
        .tri-grid {
          display: grid;
          grid-template-columns: repeat(12, minmax(0, 1fr));
          gap: 4px;
          margin-bottom: 6px;
        }
        @media (max-width: 600px) {
          .tri-grid { grid-template-columns: repeat(6, minmax(0, 1fr)); }
        }
        .tri-cell {
          display: flex;
          flex-direction: column;
          align-items: center;
          padding: 6px 2px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--primary-background-color, #fafafa);
          color: var(--primary-text-color, #212121);
          cursor: pointer;
        }
        .tri-cell.tri-0 { border-color: #1976d2; }
        .tri-cell.tri-1 { border-color: #388e3c; background: rgba(56,142,60,0.12); }
        .tri-cell.tri-F { border-color: #f57c00; background: rgba(245,124,0,0.12); }
        .tri-cell.tri-X { border-color: #8e24aa; background: rgba(142,36,170,0.12); }
        .tri-sym { font-size: 15px; font-weight: 700; font-family: monospace; }
        .tri-idx { font-size: 10px; opacity: 0.7; }

        /* Advanced details */
        details.advanced {
          margin-top: 14px;
          border-top: 1px solid var(--divider-color, rgba(0,0,0,0.12));
          padding-top: 10px;
        }
        details.advanced summary {
          cursor: pointer;
          font-size: 13px;
          font-weight: 500;
          color: var(--secondary-text-color, #666);
          margin-bottom: 10px;
        }

        /* Action bar */
        .actions {
          display: flex;
          flex-wrap: wrap;
          gap: 10px;
          margin-top: 16px;
          align-items: center;
        }
        .btn {
          padding: 10px 18px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--primary-background-color, #f5f5f5);
          color: var(--primary-text-color, #212121);
          font-size: 14px;
          font-weight: 500;
          cursor: pointer;
        }
        .btn:disabled { opacity: 0.5; cursor: not-allowed; }
        .btn.primary {
          background: var(--primary-color, #03a9f4);
          border-color: var(--primary-color, #03a9f4);
          color: #fff;
        }
        .btn.success {
          background: var(--success-color, #2e7d32);
          border-color: var(--success-color, #2e7d32);
          color: #fff;
        }
        .btn.danger {
          background: var(--error-color, #c62828);
          border-color: var(--error-color, #c62828);
          color: #fff;
        }

        .checkbox-row {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-top: 10px;
          font-size: 13px;
        }

        /* Banners & badges */
        .banner {
          padding: 10px 12px;
          border-radius: 8px;
          font-size: 13px;
          margin-top: 12px;
        }
        .banner.success {
          background: rgba(46, 125, 50, 0.14);
          color: var(--success-color, #2e7d32);
          border: 1px solid rgba(46, 125, 50, 0.35);
        }
        .banner.error {
          background: rgba(198, 40, 40, 0.14);
          color: var(--error-color, #c62828);
          border: 1px solid rgba(198, 40, 40, 0.35);
        }
        .banner.warn {
          background: rgba(245, 124, 0, 0.14);
          color: var(--warning-color, #e65100);
          border: 1px solid rgba(245, 124, 0, 0.35);
        }
        .banner.info {
          background: rgba(3, 169, 244, 0.12);
          color: var(--primary-color, #0277bd);
          border: 1px solid rgba(3, 169, 244, 0.3);
        }

        .chips {
          display: flex;
          flex-wrap: wrap;
          gap: 6px;
          margin-bottom: 10px;
        }
        .chip {
          font-size: 12px;
          padding: 4px 8px;
          border-radius: 999px;
          background: var(--primary-background-color, #f0f0f0);
          border: 1px solid var(--divider-color, #ddd);
        }
        .badge {
          font-size: 11px;
          padding: 2px 6px;
          border-radius: 4px;
          background: var(--primary-background-color, #eee);
          border: 1px solid var(--divider-color, #ccc);
        }
        .badge-ok { background: rgba(46,125,50,0.15); color: #2e7d32; border-color: rgba(46,125,50,0.4); }
        .badge-err { background: rgba(198,40,40,0.15); color: #c62828; border-color: rgba(198,40,40,0.4); }

        .waveform {
          width: 100%;
          height: 68px;
          background: var(--primary-background-color, #fafafa);
          border: 1px solid var(--divider-color, #ddd);
          border-radius: 8px;
          display: block;
        }
        .raw-timings {
          margin-top: 8px;
          max-height: 110px;
          overflow: auto;
          padding: 8px;
          border-radius: 6px;
          background: var(--primary-background-color, #fafafa);
          border: 1px solid var(--divider-color, #ddd);
          font-size: 11px;
          word-break: break-word;
        }

        /* History */
        .history-list {
          display: flex;
          flex-direction: column;
          gap: 8px;
          max-height: 360px;
          overflow-y: auto;
          overflow-x: hidden;
        }
        .history-item {
          padding: 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #ddd);
          background: var(--primary-background-color, #fafafa);
          display: flex;
          flex-direction: column;
          gap: 6px;
          min-width: 0;
        }
        .history-meta, .history-actions {
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          justify-content: space-between;
          gap: 6px 8px;
          font-size: 12px;
          min-width: 0;
        }
        .history-meta > *, .history-actions > span {
          min-width: 0;
          overflow-wrap: anywhere;
          word-break: break-word;
        }
        .history-detail {
          font-size: 12px;
          color: var(--secondary-text-color, #555);
          overflow-wrap: anywhere;
          word-break: break-word;
        }
        .btn-small {
          padding: 4px 10px;
          font-size: 12px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--card-background-color, #fff);
          color: var(--primary-text-color, #212121);
          cursor: pointer;
        }
        .btn-small.primary {
          background: var(--primary-color, #03a9f4);
          border-color: var(--primary-color, #03a9f4);
          color: #fff;
        }
        .btn-small.success {
          background: var(--success-color, #2e7d32);
          border-color: var(--success-color, #2e7d32);
          color: #fff;
        }
        .btn-small.danger {
          background: var(--error-color, #c62828);
          border-color: var(--error-color, #c62828);
          color: #fff;
        }
        .inline-btns {
          display: flex;
          gap: 6px;
          flex-shrink: 0;
          margin-left: auto;
        }
        .create-box {
          margin-top: 12px;
          padding: 12px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--primary-background-color, #fafafa);
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          align-items: center;
        }
        .create-box input {
          flex: 1 1 220px;
        }

        /* Live RX Oscilloscope */
        .rx-controls {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          align-items: center;
          margin-bottom: 10px;
        }
        .rx-controls select {
          flex: 1 1 180px;
        }
        .live-dot {
          width: 9px;
          height: 9px;
          border-radius: 50%;
          display: inline-block;
          background: #9e9e9e;
          margin-right: 6px;
        }
        .live-dot.on {
          background: #00e676;
          box-shadow: 0 0 8px #00e676;
          animation: rx-pulse 1.2s infinite;
        }
        @keyframes rx-pulse {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.35; }
        }
        .scope-svg {
          width: 100%;
          height: 112px;
          border-radius: 8px;
          border: 1px solid #233b4d;
          display: block;
        }
        .rx-frame-list {
          display: flex;
          flex-direction: column;
          gap: 4px;
          margin-top: 8px;
          max-height: 140px;
          overflow: auto;
        }
        .rx-frame-btn {
          display: flex;
          justify-content: space-between;
          align-items: center;
          width: 100%;
          padding: 6px 8px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, #ddd);
          background: var(--primary-background-color, #fafafa);
          color: var(--primary-text-color, #212121);
          cursor: pointer;
          font-size: 12px;
        }
        .rx-frame-btn.active {
          border-color: #00c853;
          background: rgba(0, 200, 83, 0.12);
        }
      </style>

      <div class="toolbar">
        <div class="toolbar-left">
          <ha-menu-button></ha-menu-button>
          <h1>Radio Tools</h1>
        </div>
        <button type="button" id="btn-refresh">${this._loading ? "Loading…" : "Refresh"}</button>
      </div>

      <div class="container">
        <div class="stack">
          <div class="card">
            <h2 class="card-title">RF Transmitter</h2>
            ${
              this._transmitters.length === 0
                ? `<div class="banner warn">
                    No RF transmitter entities found. Make sure an integration providing a
                    <code>radio_frequency</code> transmitter (e.g. RFM Gateway) is configured.
                  </div>`
                : `<div class="field">
                    <label for="tx-select">Target Transmitter</label>
                    <select id="tx-select">${transmitterOptions}</select>
                  </div>
                  ${
                    tx && !tx.available
                      ? `<div class="banner warn">Selected transmitter <code>${escapeHtml(tx.entity_id)}</code> is currently unavailable.</div>`
                      : ""
                  }
                  ${
                    tx && !freqSupported
                      ? `<div class="banner warn">
                          Warning: ${escapeHtml(formatFrequencyMhz(effFreq))} is outside the transmitter's supported range (${escapeHtml(formatRanges(tx.supported_frequency_ranges))}).
                        </div>`
                      : ""
                  }`
            }
          </div>

          <div class="card">
            <h2 class="card-title">Protocol &amp; Command</h2>
            ${
              this._protocols.length === 0
                ? `<div class="muted">${this._loading ? "Loading protocols…" : "No rf-protocols encoders available."}</div>`
                : `
                  <div class="field">
                    <label for="proto-select">Protocol</label>
                    <select id="proto-select">${this._renderProtocolSelect()}</select>
                  </div>
                  ${proto?.description ? `<p class="desc">${escapeHtml(proto.description)}</p>` : ""}

                  <div class="fields-grid">
                    ${basicFields.map((f) => this._renderField(f, params)).join("")}
                  </div>

                  ${
                    proto?.id === "somfy_rts"
                      ? `<label class="checkbox-row">
                          <input type="checkbox" id="somfy-auto-inc" ${this._autoIncrementSomfy ? "checked" : ""} />
                          Auto-increment rolling code after each send
                        </label>`
                      : ""
                  }

                  ${
                    advancedFields.length > 0
                      ? `<details class="advanced">
                          <summary>Advanced RF Settings (${escapeHtml(formatFrequencyMhz(effFreq))})</summary>
                          <div class="fields-grid">
                            ${advancedFields.map((f) => this._renderField(f, params)).join("")}
                          </div>
                        </details>`
                      : ""
                  }

                  <div class="actions">
                    <button type="button" class="btn primary" id="btn-send" ${this._busy || !this._selectedTransmitter ? "disabled" : ""}>
                      ${this._busy ? "Sending…" : "Send"}
                    </button>
                    ${
                      supportsQuickOnOff
                        ? `
                          <button type="button" class="btn success" id="btn-send-on" ${this._busy || !this._selectedTransmitter ? "disabled" : ""}>Send ON</button>
                          <button type="button" class="btn danger" id="btn-send-off" ${this._busy || !this._selectedTransmitter ? "disabled" : ""}>Send OFF</button>
                        `
                        : ""
                    }
                    <button type="button" class="btn" id="btn-preview" ${this._busy ? "disabled" : ""}>Preview</button>
                    ${
                      isSwitchable
                        ? `
                          <button type="button" class="btn" id="btn-toggle-create-switch" ${this._busy || !this._selectedTransmitter ? "disabled" : ""}>+ Create Switch</button>
                          <button type="button" class="btn" id="btn-toggle-create-light" ${this._busy || !this._selectedTransmitter ? "disabled" : ""}>+ Create Light</button>
                        `
                        : `<button type="button" class="btn" id="btn-toggle-create-button" ${this._busy || !this._selectedTransmitter ? "disabled" : ""}>+ Add Button</button>`
                    }
                  </div>

                  ${
                    this._showCreateEntity
                      ? `<div class="create-box">
                          <input
                            type="text"
                            id="new-entity-name"
                            value="${escapeHtml(this._newEntityName)}"
                            placeholder="${
                              this._showCreateEntity === "button"
                                ? "Button name (e.g. Garage Door)"
                                : this._showCreateEntity === "light"
                                  ? "Light name (e.g. Living Room Lamp)"
                                  : "Switch name (e.g. Coffee Maker)"
                            }"
                          />
                          ${
                            this._showCreateEntity === "light" && proto?.dimmable
                              ? `<label class="checkbox-row" style="margin-top: 0;">
                                  <input type="checkbox" id="new-light-dimmable" ${this._newLightDimmable ? "checked" : ""} />
                                  Dimmable (brightness slider)
                                </label>`
                              : ""
                          }
                          <button type="button" class="btn primary" id="btn-confirm-create-entity" ${this._busy ? "disabled" : ""}>
                            ${
                              this._showCreateEntity === "button"
                                ? "Save Button"
                                : this._showCreateEntity === "light"
                                  ? "Save Light"
                                  : "Save Switch"
                            }
                          </button>
                          <button type="button" class="btn" id="btn-cancel-create-entity" ${this._busy ? "disabled" : ""}>Cancel</button>
                        </div>`
                      : ""
                  }

                  ${
                    this._status
                      ? `<div class="banner ${escapeHtml(this._status.type)}">${escapeHtml(this._status.text)}</div>`
                      : ""
                  }
                `
            }
          </div>
        </div>

        <div class="stack">
          <div class="card">
            <h2 class="card-title">
              <span><span class="live-dot ${this._rxListening ? "on" : ""}"></span>RX Oscilloscope</span>
              ${
                this._rxFrames.length > 0
                  ? `<button type="button" class="btn-small" id="btn-clear-rx">Clear</button>`
                  : ""
              }
            </h2>
            ${
              this._receivers.length === 0
                ? `<div class="muted">No <code>radio_frequency</code> receiver entity found.</div>`
                : `
                  <div class="rx-controls">
                    <select id="rx-select">${receiverOptions}</select>
                    <button type="button" class="btn ${this._rxListening ? "danger" : "success"}" id="btn-toggle-rx">
                      ${this._rxListening ? "Stop" : "Listen"}
                    </button>
                  </div>
                  ${this._rxError ? `<div class="banner error">${escapeHtml(this._rxError)}</div>` : ""}
                  ${
                    activeRxFrame
                      ? `
                        <div class="chips">
                          <span class="chip"><strong>Time:</strong> ${escapeHtml(activeRxFrame.time)}</span>
                          ${activeRxFrame.frequency ? `<span class="chip"><strong>Freq:</strong> ${escapeHtml(formatFrequencyMhz(activeRxFrame.frequency))}</span>` : ""}
                          <span class="chip"><strong>Mod:</strong> ${escapeHtml(activeRxFrame.modulation)}</span>
                          <span class="chip"><strong>Pulses:</strong> ${escapeHtml(activeRxFrame.timings_count)}</span>
                        </div>
                      `
                      : ""
                  }
                  ${this._buildOscilloscopeSvg(activeRxFrame?.timings || [], activeRxFrame?.total_duration_us || 0)}
                  ${
                    activeRxFrame
                      ? `
                        <div class="actions" style="margin-top: 8px;">
                          <button type="button" class="btn-small primary" id="btn-rx-to-raw">Load into Raw OOK</button>
                        </div>
                        <details class="advanced">
                          <summary>Captured Raw Timings (µs)${activeRxFrame.timings_truncated ? " (truncated)" : ""}</summary>
                          <div class="raw-timings mono">${escapeHtml(activeRxFrame.timings.join(", "))}</div>
                        </details>
                      `
                      : ""
                  }
                  ${rxListRows ? `<div class="rx-frame-list">${rxListRows}</div>` : ""}
                `
            }
          </div>

          <div class="card">
            <h2 class="card-title">Signal Preview</h2>
            ${
              this._preview
                ? `
                  <div class="chips">
                    <span class="chip"><strong>Freq:</strong> ${escapeHtml(formatFrequencyMhz(this._preview.frequency))}</span>
                    <span class="chip"><strong>Mod:</strong> ${escapeHtml(this._preview.modulation)}</span>
                    <span class="chip"><strong>Repeats:</strong> ${escapeHtml(this._preview.repeat_count)}</span>
                    <span class="chip"><strong>Pulses:</strong> ${escapeHtml(this._preview.timings_count)}</span>
                    ${summaryChips}
                  </div>
                  ${this._buildWaveformSvg(this._preview.timings)}
                  <details class="advanced">
                    <summary>Raw Timings (µs)${this._preview.timings_truncated ? " (truncated)" : ""}</summary>
                    <div class="raw-timings mono">${escapeHtml((this._preview.timings || []).join(", "))}</div>
                  </details>
                `
                : `<div class="muted">Click <strong>Preview</strong> or <strong>Send</strong> to inspect the generated rf-protocols signal.</div>`
            }
          </div>

          <div class="card">
            <h2 class="card-title">
              <span>Created Entities (${totalCreatedEntities})</span>
            </h2>
            <div class="history-list">${entityRows}</div>
          </div>

          <div class="card">
            <h2 class="card-title">
              <span>Transmit History</span>
              ${this._history.length > 0 ? `<button type="button" class="btn-small" id="btn-clear-history">Clear</button>` : ""}
            </h2>
            <div class="history-list">${historyRows}</div>
          </div>
        </div>
      </div>
    `;

    const menuBtn = this.shadowRoot.querySelector("ha-menu-button");
    if (menuBtn) {
      menuBtn.hass = this._hass;
      menuBtn.narrow = this._narrow;
    }

    this._bindEvents();
  }

  _bindEvents() {
    const root = this.shadowRoot;
    const proto = this._getCurrentProtocol();

    root.getElementById("btn-refresh")?.addEventListener("click", () => {
      this._loadInfo();
    });

    root.getElementById("tx-select")?.addEventListener("change", (ev) => {
      this._selectedTransmitter = ev.target.value;
      this._render();
    });

    root.getElementById("rx-select")?.addEventListener("change", async (ev) => {
      this._selectedReceiver = ev.target.value;
      if (this._rxListening) {
        await this._startRx();
      } else {
        this._render();
      }
    });

    root.getElementById("btn-toggle-rx")?.addEventListener("click", async () => {
      if (this._rxListening) {
        await this._stopRx();
        this._render();
      } else {
        await this._startRx();
      }
    });

    root.getElementById("btn-clear-rx")?.addEventListener("click", () => {
      this._rxFrames = [];
      this._selectedRxIndex = 0;
      this._render();
    });

    root.getElementById("btn-rx-to-raw")?.addEventListener("click", () => {
      const frame = this._rxFrames[this._selectedRxIndex];
      if (frame) {
        this._loadRxIntoRawOok(frame);
      }
    });

    root.querySelectorAll("[data-rx-select]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._selectedRxIndex = Number(btn.dataset.rxSelect) || 0;
        this._render();
      });
    });

    root.getElementById("proto-select")?.addEventListener("change", (ev) => {
      this._selectedProtocolId = ev.target.value;
      this._status = null;
      this._preview = null;
      this._showCreateEntity = null;
      this._render();
      this._requestPreview(true);
    });

    root.getElementById("somfy-auto-inc")?.addEventListener("change", (ev) => {
      this._autoIncrementSomfy = Boolean(ev.target.checked);
    });

    root.getElementById("btn-send")?.addEventListener("click", () => {
      this._sendCommand();
    });

    root.getElementById("btn-send-on")?.addEventListener("click", () => {
      if (proto?.quick_toggle_field) {
        this._sendCommand({ [proto.quick_toggle_field]: true });
      } else if (proto?.id === "fs20") {
        const curCmd = this._getParams("fs20").command;
        const onCmd = !curCmd || curCmd === "OFF" ? "ON_100_PERCENT" : curCmd;
        this._sendCommand({ command: onCmd });
      }
    });

    root.getElementById("btn-send-off")?.addEventListener("click", () => {
      if (proto?.quick_toggle_field) {
        this._sendCommand({ [proto.quick_toggle_field]: false });
      } else if (proto?.id === "fs20") {
        this._sendCommand({ command: "OFF" });
      }
    });

    root.getElementById("btn-preview")?.addEventListener("click", () => {
      this._requestPreview(false);
    });

    root.getElementById("btn-toggle-create-switch")?.addEventListener("click", () => {
      this._showCreateEntity = this._showCreateEntity === "switch" ? null : "switch";
      if (this._showCreateEntity && proto) {
        this._newEntityName = this._suggestEntityName(proto, this._getParams(proto.id), "switch");
      }
      this._render();
      root.getElementById("new-entity-name")?.focus();
    });

    root.getElementById("btn-toggle-create-light")?.addEventListener("click", () => {
      this._showCreateEntity = this._showCreateEntity === "light" ? null : "light";
      if (this._showCreateEntity && proto) {
        this._newEntityName = this._suggestEntityName(proto, this._getParams(proto.id), "light");
        this._newLightDimmable = Boolean(proto.dimmable);
      }
      this._render();
      root.getElementById("new-entity-name")?.focus();
    });

    root.getElementById("new-light-dimmable")?.addEventListener("change", (ev) => {
      this._newLightDimmable = Boolean(ev.target.checked);
    });

    root.getElementById("btn-toggle-create-button")?.addEventListener("click", () => {
      this._showCreateEntity = this._showCreateEntity === "button" ? null : "button";
      if (this._showCreateEntity && proto) {
        this._newEntityName = this._suggestEntityName(proto, this._getParams(proto.id), "button");
      }
      this._render();
      root.getElementById("new-entity-name")?.focus();
    });

    root.getElementById("new-entity-name")?.addEventListener("input", (ev) => {
      this._newEntityName = ev.target.value;
    });

    root.getElementById("new-entity-name")?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && this._showCreateEntity) {
        ev.preventDefault();
        this._createEntity(this._showCreateEntity);
      }
    });

    root.getElementById("btn-confirm-create-entity")?.addEventListener("click", () => {
      if (this._showCreateEntity) {
        this._createEntity(this._showCreateEntity);
      }
    });

    root.getElementById("btn-cancel-create-entity")?.addEventListener("click", () => {
      this._showCreateEntity = null;
      this._render();
    });

    root.querySelectorAll("[data-sw-on]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._callSwitchService(btn.dataset.swOn, true);
      });
    });

    root.querySelectorAll("[data-sw-off]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._callSwitchService(btn.dataset.swOff, false);
      });
    });

    root.querySelectorAll("[data-sw-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._deleteSwitch(btn.dataset.swDel);
      });
    });

    root.querySelectorAll("[data-lt-on]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._callLightService(btn.dataset.ltOn, true);
      });
    });

    root.querySelectorAll("[data-lt-off]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._callLightService(btn.dataset.ltOff, false);
      });
    });

    root.querySelectorAll("[data-lt-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._deleteLight(btn.dataset.ltDel);
      });
    });

    root.querySelectorAll("[data-btn-press]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._callButtonPress(btn.dataset.btnPress);
      });
    });

    root.querySelectorAll("[data-btn-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._deleteButton(btn.dataset.btnDel);
      });
    });

    root.getElementById("btn-clear-history")?.addEventListener("click", () => {
      this._history = [];
      this._render();
    });

    // Standard inputs / selects / textareas
    root.querySelectorAll("[data-field]").forEach((el) => {
      const key = el.dataset.field;
      const field = proto?.fields.find((f) => f.key === key);
      if (!field) return;

      const handler = (ev) => {
        const params = this._getParams(proto.id);
        params[key] = this._coerceFieldValue(field, ev.target.value);
        if (el.tagName === "SELECT") {
          this._render();
          this._requestPreview(true);
        } else if (field.type === "tristate12") {
          const code = String(params[key] || "").toUpperCase().padEnd(12, "0").slice(0, 12);
          root.querySelectorAll(`[data-tri-key="${key}"]`).forEach((cell) => {
            const idx = Number(cell.dataset.triIdx);
            const sym = code[idx] || "0";
            cell.className = `tri-cell tri-${sym}`;
            const symEl = cell.querySelector(".tri-sym");
            if (symEl) symEl.textContent = sym;
          });
        }
      };

      el.addEventListener(el.tagName === "SELECT" ? "change" : "input", handler);
      if (el.tagName !== "SELECT") {
        el.addEventListener("change", () => {
          if (key === "frequency") {
            this._render();
          }
          this._requestPreview(true);
        });
      }
    });

    // Boolean segmented buttons
    root.querySelectorAll("[data-bool-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!proto) return;
        const key = btn.dataset.boolKey;
        this._getParams(proto.id)[key] = btn.dataset.boolVal === "true";
        this._render();
        this._requestPreview(true);
      });
    });

    // Select segmented buttons
    root.querySelectorAll("[data-select-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!proto) return;
        const key = btn.dataset.selectKey;
        const field = proto.fields.find((f) => f.key === key);
        if (!field) return;
        this._getParams(proto.id)[key] = this._coerceFieldValue(field, btn.dataset.selectVal);
        this._render();
        this._requestPreview(true);
      });
    });

    // DIP5 switches
    root.querySelectorAll("[data-dip-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!proto) return;
        const key = btn.dataset.dipKey;
        const idx = Number(btn.dataset.dipIdx);
        const cur = String(this._getParams(proto.id)[key] || "00000")
          .padEnd(5, "0")
          .slice(0, 5)
          .split("");
        cur[idx] = cur[idx] === "1" ? "0" : "1";
        this._getParams(proto.id)[key] = cur.join("");
        this._render();
        this._requestPreview(true);
      });
    });

    // Rotary16 (Intertechno code wheel)
    const setRotaryValue = (key, newVal) => {
      if (!proto) return;
      this._getParams(proto.id)[key] = newVal;
      this._render();
      this._requestPreview(true);
    };

    const stepRotary = (key, delta) => {
      if (!proto) return;
      const field = proto.fields.find((f) => f.key === key);
      const options = Array.isArray(field?.options) && field.options.length > 0
        ? field.options
        : Array.from({ length: 16 }, (_, i) => ({ value: String.fromCharCode(65 + i) }));
      const cur = String(this._getParams(proto.id)[key] || options[0].value).toUpperCase();
      const idx = Math.max(
        0,
        options.findIndex((o) => String(o.value).toUpperCase() === cur)
      );
      const nextIdx = (idx + delta + options.length) % options.length;
      setRotaryValue(key, options[nextIdx].value);
    };

    root.querySelectorAll("[data-rotary-key]").forEach((el) => {
      el.addEventListener("click", () => {
        setRotaryValue(el.dataset.rotaryKey, el.dataset.rotaryVal);
      });
      el.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          setRotaryValue(el.dataset.rotaryKey, el.dataset.rotaryVal);
        }
      });
    });

    root.querySelectorAll("[data-rotary-step]").forEach((btn) => {
      btn.addEventListener("click", () => {
        stepRotary(btn.dataset.rotaryStep, Number(btn.dataset.step));
      });
    });

    root.querySelectorAll("[data-rotary-wheel]").forEach((wrap) => {
      wrap.addEventListener(
        "wheel",
        (ev) => {
          ev.preventDefault();
          stepRotary(wrap.dataset.rotaryWheel, ev.deltaY > 0 ? 1 : -1);
        },
        { passive: false }
      );
    });

    // Tristate12 symbol cells
    root.querySelectorAll("[data-tri-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!proto) return;
        const key = btn.dataset.triKey;
        const idx = Number(btn.dataset.triIdx);
        const cur = String(this._getParams(proto.id)[key] || "00000000000F")
          .toUpperCase()
          .padEnd(12, "0")
          .slice(0, 12)
          .split("");
        const nextIdx = (TRISTATE_CYCLE.indexOf(cur[idx]) + 1) % TRISTATE_CYCLE.length;
        cur[idx] = TRISTATE_CYCLE[nextIdx];
        this._getParams(proto.id)[key] = cur.join("");
        this._render();
        this._requestPreview(true);
      });
    });

    // History load / resend
    root.querySelectorAll("[data-history-load]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = this._history[Number(btn.dataset.historyLoad)];
        if (!item) return;
        this._selectedProtocolId = item.protocolId;
        this._selectedTransmitter = item.transmitterId;
        this._paramStore[item.protocolId] = { ...item.params };
        this._render();
        this._requestPreview(true);
      });
    });

    root.querySelectorAll("[data-history-resend]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = this._history[Number(btn.dataset.historyResend)];
        if (!item) return;
        this._selectedProtocolId = item.protocolId;
        this._selectedTransmitter = item.transmitterId;
        this._paramStore[item.protocolId] = { ...item.params };
        this._sendCommand();
      });
    });
  }
}

if (!customElements.get("radio-tools-panel")) {
  customElements.define("radio-tools-panel", RadioToolsPanel);
}
