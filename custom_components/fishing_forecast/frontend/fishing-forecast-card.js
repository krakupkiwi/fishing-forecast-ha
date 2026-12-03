/**
 * Fishing Forecast Card
 *
 *   type: custom:fishing-forecast-card
 *   entity: sensor.mindarie_best_fishing_day
 *
 * Reads the summary the integration publishes on each spot's `…_best_fishing_day`
 * sensor (next session, best in forecast, remaining-window daily rows, tide and
 * sun/moon summaries, forecast status) and pulls the hourly series on demand
 * through the `fishing_forecast/hourly` websocket command when a day is opened.
 * The card never picks windows itself: it shows what the sensors say, so the two
 * always agree.
 *
 * Every time and date is shown in the fishing spot's own time zone (the
 * `timezone` attribute), whatever time zone the browser is in.
 *
 * Plain custom element, no build step. Written to run equally as an ES module or
 * a classic <script> (no import/export) so `fishing-forecast-loader.js` can pull
 * it in as a classic script on browsers where HA's dynamic import() of the card
 * module leaves the element unregistered (seen on Firefox).
 *
 * The whole file is wrapped in an IIFE so it is safe to evaluate more than once
 * in the same scope. On a page the card can arrive several ways at once — HA's
 * module import, the loader's classic <script>, a leftover manual dashboard
 * resource — and a bare top-level `class`/`const` throws "redeclaration of let
 * FishingForecastCard" on the second evaluation. That is a parse-time error, so
 * it fires before any `customElements.get` guard and also kills the loader's
 * retry (each retry is a fresh <script> that never gets past the class). Inside
 * the IIFE nothing leaks to global scope and the early return makes re-entry a
 * cheap no-op.
 *
 * Rendering: real DOM nodes only — no innerHTML string assembly, no outerHTML
 * round-trip of the SVG chart. The card re-renders only when the selected spot's
 * data, the open day, the window-list toggle or the hourly cache change.
 */

(function () {
if (customElements.get("fishing-forecast-card")) return;

const CARD_VERSION = "0.3.1";

const RATING_CLASS = {
  exceptional: "r-exceptional",
  excellent: "r-excellent",
  good: "r-good",
  fair: "r-fair",
  marginal: "r-marginal",
  poor: "r-poor",
  unknown: "r-unknown",
};

const RATING_LABEL = {
  exceptional: "Exceptional",
  excellent: "Excellent",
  good: "Good",
  fair: "Fair",
  marginal: "Marginal",
  poor: "Poor",
  unknown: "No data",
};

const COVERAGE_LABEL = { full: "Full forecast", outlook: "Outlook" };

const HEALTH_LABEL = {
  weather: "Weather forecast",
  marine_fine: "Fine marine forecast",
  marine_extended: "Extended (16-day) marine forecast",
  astronomy: "Sun and moon calculation",
};

const DAY_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const DAY_LONG = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const DAY_INITIAL = ["S", "M", "T", "W", "T", "F", "S"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTHS_LONG = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

const SVG_NS = "http://www.w3.org/2000/svg";
const NA = "unavailable";
const MAX_CACHED_FORECASTS = 4;

// ---- tiny DOM builders ---------------------------------------------------

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k === "dataset") Object.assign(el.dataset, v);
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : String(v));
    }
  }
  appendKids(el, kids);
  return el;
}

function svgEl(tag, attrs, ...kids) {
  const el = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "text") el.textContent = v;
      else el.setAttribute(k, String(v)); // setAttribute keeps case: viewBox, preserveAspectRatio
    }
  }
  appendKids(el, kids);
  return el;
}

function appendKids(el, kids) {
  for (const kid of kids) {
    if (kid === null || kid === undefined || kid === false) continue;
    if (Array.isArray(kid)) appendKids(el, kid);
    else el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
}

// ---- values -------------------------------------------------------------

function has(v) {
  // A real zero is a value; only null/undefined/NaN are "missing".
  return v !== null && v !== undefined && !(typeof v === "number" && Number.isNaN(v));
}

function round(v, digits = 0) {
  if (!has(v)) return null;
  const f = 10 ** digits;
  return Math.round(v * f) / f;
}

function compass(deg) {
  if (!has(deg)) return "";
  return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(deg / 45) % 8];
}

function minMax(values) {
  const vs = values.filter(has);
  if (!vs.length) return null;
  return [Math.min(...vs), Math.max(...vs)];
}

function span(values, digits, unit) {
  const mm = minMax(values);
  if (!mm) return null;
  const [lo, hi] = mm.map((v) => round(v, digits));
  return lo === hi ? `${lo}${unit}` : `${lo}–${hi}${unit}`;
}

function mostCommon(values) {
  const counts = new Map();
  for (const v of values.filter(has)) counts.set(v, (counts.get(v) || 0) + 1);
  let best = null;
  for (const [v, n] of counts) if (best === null || n > counts.get(best)) best = v;
  return best;
}

function circularMean(degs) {
  const vs = degs.filter(has);
  if (!vs.length) return null;
  let x = 0;
  let y = 0;
  for (const d of vs) {
    x += Math.cos((d * Math.PI) / 180);
    y += Math.sin((d * Math.PI) / 180);
  }
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

// ---- time: always in the fishing spot's time zone ------------------------

const FORMATTERS = new Map();

function formatter(tz) {
  const key = tz || "";
  let f = FORMATTERS.get(key);
  if (!f) {
    const opts = {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    };
    try {
      f = new Intl.DateTimeFormat("en-US", { ...opts, timeZone: tz || undefined });
    } catch (_err) {
      f = new Intl.DateTimeFormat("en-US", opts); // unknown zone: fall back to the browser's
    }
    FORMATTERS.set(key, f);
  }
  return f;
}

/** Wall-clock parts of an instant in `tz`: { date: "YYYY-MM-DD", h, m }. */
function local(iso, tz) {
  const d = iso instanceof Date ? iso : new Date(iso);
  const p = {};
  for (const part of formatter(tz).formatToParts(d)) p[part.type] = part.value;
  return { date: `${p.year}-${p.month}-${p.day}`, h: Number(p.hour) % 24, m: Number(p.minute) };
}

function utcDay(dateStr) {
  const [y, m, d] = dateStr.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

function dayDiff(a, b) {
  return Math.round((utcDay(a) - utcDay(b)) / 86400000);
}

/** Hours from local midnight of `dateStr` to the instant (may exceed 24). */
function hoursInto(dateStr, iso, tz) {
  const l = local(iso, tz);
  return dayDiff(l.date, dateStr) * 24 + l.h + l.m / 60;
}

function clock(hh, mm) {
  const ampm = hh >= 12 ? "PM" : "AM";
  const hr = hh % 12 || 12;
  return `${hr}:${String(mm).padStart(2, "0")} ${ampm}`;
}

function clockOf(iso, tz) {
  if (!iso) return "";
  const l = local(iso, tz);
  return clock(l.h, l.m);
}

function clockHM(hhmm) {
  if (!hhmm) return null;
  const [hh, mm] = hhmm.split(":").map(Number);
  return clock(hh, mm);
}

function shortDay(dateStr) {
  return DAY_SHORT[utcDay(dateStr).getUTCDay()];
}

function initialDay(dateStr) {
  return DAY_INITIAL[utcDay(dateStr).getUTCDay()];
}

function dayAndDate(dateStr) {
  const d = utcDay(dateStr);
  return `${DAY_SHORT[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
}

function longDay(dateStr) {
  const d = utcDay(dateStr);
  return `${DAY_LONG[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS_LONG[d.getUTCMonth()]}`;
}

function relativeDay(dateStr, todayStr) {
  if (!todayStr) return dayAndDate(dateStr);
  const diff = dayDiff(dateStr, todayStr);
  if (diff === 0) return `Today, ${dayAndDate(dateStr)}`;
  if (diff === 1) return `Tomorrow, ${dayAndDate(dateStr)}`;
  return dayAndDate(dateStr);
}

/** "5:00 PM – 8:00 PM", or "11:00 PM – 2:00 AM Fri" when the session ends next day. */
function windowRange(w, tz) {
  if (!w) return "";
  const s = local(w.start, tz);
  const e = local(w.end, tz);
  const next = w.ends_next_day ?? e.date > s.date;
  const endDay = next ? ` ${shortDay(e.date)}` : "";
  return `${clock(s.h, s.m)} – ${clock(e.h, e.m)}${endDay}`;
}

function ago(iso) {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (!Number.isFinite(mins)) return "";
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs} h ago`;
  return `${Math.round(hrs / 24)} days ago`;
}

function browserZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch (_err) {
    return null;
  }
}

function zoneLabel(tz) {
  if (!tz) return "";
  const city = tz.split("/").pop().replace(/_/g, " ");
  return `${city} time`;
}

function moonPhaseName(f) {
  if (!has(f)) return null;
  if (f < 0.03 || f > 0.97) return "New moon";
  if (f < 0.22) return "Waxing crescent";
  if (f < 0.28) return "First quarter";
  if (f < 0.47) return "Waxing gibbous";
  if (f < 0.53) return "Full moon";
  if (f < 0.72) return "Waning gibbous";
  if (f < 0.78) return "Last quarter";
  return "Waning crescent";
}

function ratingText(rating) {
  return RATING_LABEL[rating] || RATING_LABEL.unknown;
}

function coverageText(c) {
  return COVERAGE_LABEL[c] || "";
}

// ---- element ----------------------------------------------------------

class FishingForecastCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._spot = null;
    this._openDate = null;
    this._showAll = false;
    this._hourly = new Map(); // "entry_id|generated" -> payload
    this._pendingKey = null;
    this._fetchedFor = null;
    this._hourlyError = null; // { key, msg }
    this._listOpen = false;
    this._built = false;
    this._sig = null;
  }

  setConfig(config) {
    if (!config || !config.entity) {
      throw new Error(
        "fishing-forecast-card: `entity` is required (the …_best_fishing_day sensor)"
      );
    }
    this._config = {
      collapsed_days: 7,
      detail_start_hour: 4,
      detail_end_hour: 22,
      ...config,
    };
    if (!this._spot) this._spot = this._config.entity;
    this._sig = null;
    if (this._built) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) this._build();
    if (this._signature() === this._sig) return;
    this._render();
  }

  getCardSize() {
    return this._openDate ? 14 : 7;
  }

  static getStubConfig(hass) {
    const match = Object.keys(hass.states || {}).find((e) => e.endsWith("_best_fishing_day"));
    return { entity: match || "sensor.fishing_best_fishing_day" };
  }

  // ---- spots -----------------------------------------------------------

  /** Configured `entities`, else every fishing-forecast summary sensor. */
  _spots() {
    const states = (this._hass && this._hass.states) || {};
    let ids;
    if (Array.isArray(this._config.entities) && this._config.entities.length) {
      ids = [...this._config.entities];
    } else {
      ids = Object.keys(states)
        .filter((id) => {
          const a = states[id] && states[id].attributes;
          return (
            id.startsWith("sensor.") &&
            a &&
            typeof a.entry_id === "string" &&
            Array.isArray(a.days) &&
            "next_session" in a
          );
        })
        .sort();
    }
    const main = this._config.entity;
    if (main && !ids.includes(main)) ids.unshift(main);
    return ids;
  }

  _spotName(id) {
    const st = this._hass && this._hass.states[id];
    const a = (st && st.attributes) || {};
    if (a.location) return a.location;
    if (a.friendly_name) return a.friendly_name.replace(/\s*Best fishing day$/i, "").trim();
    return id;
  }

  get _state() {
    return this._hass && this._spot ? this._hass.states[this._spot] : null;
  }

  get _attrs() {
    return this._state ? this._state.attributes : {};
  }

  get _tz() {
    return this._attrs.timezone || null;
  }

  _signature() {
    const st = this._state;
    const key = this._hourlyKey(this._attrs);
    return [
      this._spot,
      st ? st.last_updated || st.last_changed || st.state : "none",
      this._spots().join(","),
      this._openDate,
      this._showAll,
      key && this._hourly.has(key) ? "h" : "",
      this._hourlyError ? this._hourlyError.key : "",
    ].join("|");
  }

  _selectSpot(id) {
    if (id === this._spot) return;
    this._spot = id;
    const days = Array.isArray(this._attrs.days) ? this._attrs.days : [];
    if (!days.some((d) => d.date === this._openDate)) this._openDate = null;
    this._render();
  }

  // ---- hourly data: keyed by spot + forecast generation ------------------

  _hourlyKey(a) {
    return a && a.entry_id && a.generated ? `${a.entry_id}|${a.generated}` : null;
  }

  _currentHourly() {
    const key = this._hourlyKey(this._attrs);
    return key ? this._hourly.get(key) || null : null;
  }

  _ensureHourly() {
    const a = this._attrs;
    const key = this._hourlyKey(a);
    if (!this._openDate || !key || !this._hass) return;
    if (this._hourly.has(key) || this._pendingKey === key || this._fetchedFor === key) return;
    if (this._hourlyError && this._hourlyError.key === key) return;
    this._pendingKey = key;
    this._hass
      .callWS({ type: "fishing_forecast/hourly", entry_id: a.entry_id })
      .then((data) => {
        if (this._pendingKey === key) this._pendingKey = null;
        this._fetchedFor = key;
        // Store under the forecast the response actually belongs to. A late
        // response for another spot or an older forecast never matches the
        // current key, so it is never drawn against the wrong summary.
        const got = `${data.entry_id || a.entry_id}|${data.generated}`;
        this._hourly.delete(got);
        this._hourly.set(got, data);
        while (this._hourly.size > MAX_CACHED_FORECASTS) {
          this._hourly.delete(this._hourly.keys().next().value);
        }
        this._render();
      })
      .catch((err) => {
        if (this._pendingKey === key) this._pendingKey = null;
        this._hourlyError = { key, msg: String(err && err.message ? err.message : err) };
        // eslint-disable-next-line no-console
        console.error("fishing-forecast-card: hourly fetch failed", err);
        this._render();
      });
  }

  _toggleDay(dateStr) {
    this._openDate = this._openDate === dateStr ? null : dateStr;
    this._render();
  }

  // ---- rendering -----------------------------------------------------

  _build() {
    this.shadowRoot.replaceChildren(
      h("style", { text: STYLE }),
      h("ha-card", null, (this._root = h("div", { class: "root" })))
    );
    this._built = true;
  }

  _render() {
    if (!this._root) return;
    const spots = this._spots();
    if (!spots.includes(this._spot)) this._spot = spots[0] || this._config.entity;

    // Keep keyboard focus on the same control across a re-render.
    const active = this.shadowRoot.activeElement;
    const focusKey = active && active.dataset ? active.dataset.fk : null;

    const st = this._state;
    const a = this._attrs;
    const days = Array.isArray(a.days) ? a.days : [];
    if (this._openDate && !days.some((d) => d.date === this._openDate)) this._openDate = null;
    this._ensureHourly();
    this._sig = this._signature();

    const nodes = [this._header(spots)];
    if (!st) {
      nodes.push(
        h(
          "div",
          { class: "warn" },
          h("ha-icon", { icon: "mdi:alert-circle-outline" }),
          h("span", null, "Entity ", h("code", { text: this._spot || "?" }), " not found.")
        )
      );
    } else if (days.length && !("next_session" in a)) {
      // The integration (Python, loaded at Home Assistant start-up) is older than
      // this card (served fresh from disk): typical right after a HACS update
      // without a restart. Its sensor lacks the v0.3 fields, so anything shown
      // here would be wrong, e.g. "no upcoming window" on a good fortnight.
      nodes.push(
        h(
          "div",
          { class: "warn" },
          h("ha-icon", { icon: "mdi:alert-circle-outline" }),
          h(
            "span",
            null,
            `This card is v${CARD_VERSION} but the Fishing Forecast integration running in ` +
              "Home Assistant is older. Restart Home Assistant to finish updating, then " +
              "refresh this page."
          )
        )
      );
    } else if (st.state === "unavailable" || !days.length) {
      nodes.push(h("div", { class: "msg" }, "No forecast data yet."));
      nodes.push(this._status(a));
    } else {
      const tz = this._tz;
      const today = a.as_of ? local(a.as_of, tz).date : null;
      nodes.push(this._next(a, tz, today));
      const best = this._bestRow(a, tz, today);
      if (best) nodes.push(best);
      nodes.push(this._strip(days, a, tz));
      if (this._openDate) nodes.push(this._detail(this._openDate, days, a, tz));
      nodes.push(this._windowList(days, a, tz));
      nodes.push(this._status(a));
    }

    this._root.replaceChildren(...nodes);

    if (focusKey) {
      const el = this.shadowRoot.querySelector(`[data-fk="${CSS.escape(focusKey)}"]`);
      if (el) el.focus();
    }
  }

  _header(spots) {
    const children = [
      h(
        "div",
        { class: "brand" },
        h("ha-icon", { icon: "mdi:fish" }),
        h("span", { text: this._config.title || "Fishing Forecast" })
      ),
    ];
    if (spots.length > 1) {
      children.push(
        h(
          "div",
          { class: "spots", role: "group", "aria-label": "Fishing spot" },
          spots.map((id) =>
            h("button", {
              type: "button",
              class: `spot${id === this._spot ? " is-on" : ""}`,
              "aria-pressed": String(id === this._spot),
              dataset: { fk: `spot:${id}` },
              text: this._spotName(id),
              onclick: () => this._selectSpot(id),
            })
          )
        )
      );
    } else if (this._state) {
      children.push(h("div", { class: "loc", text: this._spotName(this._spot) }));
    }
    return h("div", { class: "hdr" }, children);
  }

  _ratingPill(rating, coverage) {
    return h(
      "span",
      { class: `pill ${RATING_CLASS[rating] || "r-unknown"}` },
      h("span", { class: "dot", "aria-hidden": "true" }),
      h("span", { text: ratingText(rating) }),
      coverage
        ? h("span", { class: `cov cov-${coverage}`, text: coverageText(coverage) })
        : null
    );
  }

  _next(a, tz, today) {
    const rec = a.next_session;
    const underway = a.underway;
    const kids = [];

    if (underway) {
      kids.push(
        h(
          "div",
          { class: "underway" },
          h("b", { text: "Underway" }),
          ` · ${windowRange(underway, tz)} · ends ${clockOf(underway.end, tz)}`
        )
      );
    }

    if (!rec) {
      kids.push(h("div", { class: "eyebrow", text: "Next session" }));
      kids.push(
        h("div", {
          class: "none",
          text: a.next_session_message || "No upcoming window rated Fair or better",
        })
      );
      return h("div", { class: "hero r-unknown" }, kids);
    }

    const why = Array.isArray(rec.highlights) ? rec.highlights.slice(0, 2) : [];
    const notes = Array.isArray(rec.coverage_notes) ? rec.coverage_notes : [];
    const isOpen = this._openDate === rec.date;
    kids.push(
      h("div", { class: "eyebrow", text: "Next session" }),
      h("div", { class: "when", text: relativeDay(rec.date, today) }),
      h("div", { class: "win", text: windowRange(rec, tz) }),
      h("div", { class: "rate" }, this._ratingPill(rec.rating, rec.confidence)),
      why.length ? h("div", { class: "why", text: why.join(" · ") }) : null,
      notes.length ? h("div", { class: "notes", text: notes.join(" · ") }) : null,
      h("div", { class: "secondary", text: `Score ${round(rec.score)} / 100` })
    );
    return h(
      "button",
      {
        type: "button",
        class: `hero ${RATING_CLASS[rec.rating] || "r-unknown"}${isOpen ? " is-open" : ""}`,
        "aria-expanded": String(isOpen),
        dataset: { fk: "hero" },
        onclick: () => this._toggleDay(rec.date),
      },
      kids
    );
  }

  _bestRow(a, tz, today) {
    const best = a.best_in_forecast;
    if (!best) return null;
    const nxt = a.next_session;
    if (nxt && nxt.start === best.start) return null; // same session: nothing to add
    return h(
      "button",
      {
        type: "button",
        class: `bestrow ${RATING_CLASS[best.rating] || "r-unknown"}`,
        dataset: { fk: "best" },
        onclick: () => this._toggleDay(best.date),
      },
      h("span", { class: "lbl", text: "Best in forecast" }),
      h("span", { class: "bw", text: `${relativeDay(best.date, today)} · ${windowRange(best, tz)}` }),
      this._ratingPill(best.rating, best.confidence)
    );
  }

  _strip(days, a, tz) {
    const max = Math.max(60, ...days.map((d) => d.score || 0));
    const firstOutlook = days.findIndex((d) => d.best_window && d.best_window.confidence === "outlook");
    const bestDate = a.best_in_forecast ? a.best_in_forecast.date : null;

    const cols = days.map((d, i) => {
      const w = d.best_window;
      const cls = RATING_CLASS[d.rating] || "r-unknown";
      const scored = has(d.score);
      const barH = scored ? Math.max(4, Math.round((d.score / max) * 44)) : 3;
      const isOpen = this._openDate === d.date;
      const outlook = w && w.confidence === "outlook";
      const label = [
        longDay(d.date),
        w
          ? `best remaining ${windowRange(w, tz)}, ${ratingText(d.rating)}, ${coverageText(w.confidence)}`
          : d.no_remaining_window
            ? "no windows left today"
            : "no window",
        d.date === bestDate ? "best in forecast" : null,
      ]
        .filter(Boolean)
        .join(", ");
      return h(
        "button",
        {
          type: "button",
          class:
            `day ${cls}` +
            (isOpen ? " is-open" : "") +
            (outlook ? " outlook" : "") +
            (i === firstOutlook && firstOutlook > 0 ? " boundary" : ""),
          "aria-pressed": String(isOpen),
          "aria-label": label,
          title: label,
          dataset: { fk: `day:${d.date}` },
          onclick: () => this._toggleDay(d.date),
        },
        d.date === bestDate ? h("span", { class: "star", text: "★", "aria-hidden": "true" }) : null,
        h("span", { class: "d-score", text: scored ? round(d.score) : "–" }),
        h("span", { class: "d-bar-wrap" }, h("span", { class: "d-bar", style: `height:${barH}px` })),
        h("span", { class: "d-name", text: initialDay(d.date) }),
        h("span", { class: "d-date", text: String(utcDay(d.date).getUTCDate()) })
      );
    });

    const notes = [];
    if (days[0] && days[0].no_remaining_window) {
      notes.push(h("span", { text: "No windows left today" }));
    }
    if (firstOutlook > 0) {
      notes.push(
        h(
          "span",
          { class: "outlook-note" },
          h("span", { class: "tick" }),
          `Outlook from ${dayAndDate(days[firstOutlook].date)} (faded, dashed)`
        )
      );
    }

    return h(
      "div",
      { class: "tl" },
      h("div", { class: "sec-h", text: "Days · best remaining window" }),
      h("div", { class: "tl-scroll" }, h("div", { class: "tl-row" }, cols)),
      notes.length ? h("div", { class: "tl-note" }, notes) : null
    );
  }

  _windowList(days, a, tz) {
    const shown = this._showAll ? days : days.slice(0, this._config.collapsed_days);
    const rows = shown.map((d) => {
      const w = d.best_window;
      const isOpen = this._openDate === d.date;
      return h(
        "button",
        {
          type: "button",
          class: `wrow ${RATING_CLASS[d.rating] || "r-unknown"}${isOpen ? " is-open" : ""}`,
          dataset: { fk: `row:${d.date}` },
          onclick: () => this._toggleDay(d.date),
        },
        h("span", { class: "w-day", text: dayAndDate(d.date) }),
        h("span", {
          class: "w-time",
          text: w ? windowRange(w, tz) : d.no_remaining_window ? "No windows left today" : "No window",
        }),
        w ? this._ratingPill(d.rating, w.confidence) : h("span"),
        h("span", { class: "w-score", text: w ? round(w.score) : "–" })
      );
    });
    const more =
      days.length > this._config.collapsed_days
        ? h("button", {
            class: "more",
            type: "button",
            dataset: { fk: "more" },
            text: this._showAll ? "Show fewer days" : `Show all ${days.length} days`,
            onclick: () => {
              this._showAll = !this._showAll;
              this._render();
            },
          })
        : null;
    const details = h(
      "details",
      { class: "win-sec", open: this._listOpen ? true : null },
      h("summary", { dataset: { fk: "windows" }, text: "All windows" }),
      rows,
      more
    );
    details.addEventListener("toggle", () => {
      this._listOpen = details.open;
    });
    return details;
  }

  // ---- day detail --------------------------------------------------------

  _detail(dateStr, days, a, tz) {
    const day = days.find((d) => d.date === dateStr);
    if (!day) return null;
    const w = day.best_window;
    const hourly = this._currentHourly();
    const key = this._hourlyKey(a);

    const head = h(
      "div",
      { class: "detail-h" },
      h("b", { text: longDay(dateStr) }),
      w
        ? h(
            "span",
            { class: "meta" },
            `${windowRange(w, tz)} · `,
            this._ratingPill(day.rating, w.confidence),
            ` · ${round(w.score)}`
          )
        : h("span", {
            class: "meta",
            text: day.no_remaining_window ? "No windows left today" : "No window this day",
          })
    );

    const why = [];
    if (w && day.highlights && day.highlights.length) {
      why.push(h("div", { class: "why" }, h("b", { text: "Why this window: " }), day.highlights.join(" · ")));
    }
    if (w && w.coverage_notes && w.coverage_notes.length) {
      why.push(h("div", { class: "notes", text: w.coverage_notes.join(" · ") }));
    }

    let body;
    if (hourly) {
      body = this._dayPanels(day, hourly, a, tz);
    } else if (this._hourlyError && this._hourlyError.key === key) {
      body = [
        h("div", { class: "loading", text: `Couldn't load the hourly detail (${this._hourlyError.msg}).` }),
        this._sunMoon(day, null, tz),
      ];
    } else {
      body = h("div", { class: "loading", text: "Loading hourly…" });
    }

    return h("div", { class: `detail ${RATING_CLASS[day.rating] || "r-unknown"}` }, head, why, body);
  }

  /** Local-hour range for the chart: config span, widened to the whole window. */
  _range(day, tz) {
    let lo = Number(this._config.detail_start_hour);
    let hi = Number(this._config.detail_end_hour);
    const w = day.best_window;
    if (w) {
      lo = Math.min(lo, Math.floor(hoursInto(day.date, w.start, tz)));
      hi = Math.max(hi, Math.ceil(hoursInto(day.date, w.end, tz)));
    }
    return [lo, hi];
  }

  _dayPanels(day, hourly, a, tz) {
    const [lo, hi] = this._range(day, tz);
    const rows = (hourly.hourly || []).filter((r) => {
      const x = hoursInto(day.date, r.time, tz);
      return x >= lo && x <= hi;
    });
    if (!rows.length) return h("div", { class: "loading", text: "No hourly detail for this day." });

    const w = day.best_window;
    const ws = w ? new Date(w.start).getTime() : 0;
    const we = w ? new Date(w.end).getTime() : 0;
    const inWin = w
      ? rows.filter((r) => {
          const t = new Date(r.time).getTime();
          return t >= ws && t < we;
        })
      : [];
    const focus = inWin.length ? inWin : rows;

    return [
      this._chart(day, hourly, rows, lo, hi, tz),
      this._conditions(focus, inWin.length > 0),
      this._tides(day, hourly, focus, a, tz),
      this._sunMoon(day, hourly, tz),
    ];
  }

  _chart(day, hourly, rows, lo, hi, tz) {
    const W = 480;
    const H = 222;
    const padL = 26;
    const padR = 10;
    const top = 14; // score panel
    const topH = 100;
    const tideTop = top + topH + 16;
    const tideH = 52;
    const axisY = tideTop + tideH + 22;
    const innerW = W - padL - padR;
    const at = (hrs) => padL + ((hrs - lo) / (hi - lo)) * innerW;
    const x = (iso) => at(hoursInto(day.date, iso, tz));
    const yScore = (s) => top + (1 - s / 100) * topH;
    const yWind = (kmh) => top + (1 - Math.min(kmh, 40) / 40) * topH;
    const clampX = (v) => Math.max(padL, Math.min(W - padR, v));

    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      class: "chart",
      preserveAspectRatio: "none",
      role: "img",
      "aria-label": `Hourly score, wind and tide for ${longDay(day.date)}`,
    });

    // recommended interval: outlined box over both panels
    const w = day.best_window;
    if (w) {
      const x1 = clampX(x(w.start));
      const x2 = clampX(x(w.end));
      if (x2 > x1) {
        svg.append(
          svgEl("rect", {
            x: x1,
            y: top - 10,
            width: x2 - x1,
            height: tideTop + tideH - top + 10,
            class: "session",
          }),
          svgEl("text", { x: (x1 + x2) / 2, y: top - 2, class: "session-t", text: "session" })
        );
      }
    }

    // solunar periods: shaded bands in the score panel only, labelled
    for (const p of hourly.solunar_periods || []) {
      const x1 = clampX(x(p.start));
      const x2 = clampX(x(p.end));
      if (x2 <= x1) continue;
      svg.append(
        svgEl("rect", { x: x1, y: top, width: x2 - x1, height: topH, class: `band ${p.kind}` }),
        svgEl("text", {
          x: (x1 + x2) / 2,
          y: top + topH - 3,
          class: "band-t",
          text: p.kind === "major" ? "major" : "minor",
        })
      );
    }

    for (const g of [25, 50, 75]) {
      svg.append(svgEl("line", { x1: padL, x2: W - padR, y1: yScore(g), y2: yScore(g), class: "grid" }));
    }

    // sun: sunrise/sunset solid, nautical twilight dotted
    for (const [key, cls] of [
      ["nautical_dawn", "twi"],
      ["sunrise", "sun"],
      ["sunset", "sun"],
      ["nautical_dusk", "twi"],
    ]) {
      const hm = day[key];
      if (!hm) continue;
      const [hh, mm] = hm.split(":").map(Number);
      const hrs = hh + mm / 60;
      if (hrs < lo || hrs > hi) continue;
      svg.append(svgEl("line", { x1: at(hrs), x2: at(hrs), y1: top, y2: tideTop + tideH, class: cls }));
    }

    // score area + line
    const scored = rows.filter((r) => has(r.score));
    if (scored.length) {
      const pts = scored.map((r) => `${x(r.time).toFixed(1)},${yScore(r.score).toFixed(1)}`);
      const x0 = x(scored[0].time).toFixed(1);
      const xn = x(scored[scored.length - 1].time).toFixed(1);
      svg.append(
        svgEl("polygon", { points: `${x0},${top + topH} ${pts.join(" ")} ${xn},${top + topH}`, class: "area" }),
        svgEl("polyline", { points: pts.join(" "), class: "line" })
      );
    }

    const windPts = rows
      .filter((r) => has(r.wind_speed_kmh))
      .map((r) => `${x(r.time).toFixed(1)},${yWind(r.wind_speed_kmh).toFixed(1)}`);
    if (windPts.length > 1) svg.append(svgEl("polyline", { points: windPts.join(" "), class: "wind" }));

    // tide curve (own panel) + turning points
    const tideRows = rows.filter((r) => has(r.tide_height_m));
    const ext = (hourly.tide_extremes || []).filter((e) => {
      const hrs = hoursInto(day.date, e.time, tz);
      return hrs >= lo && hrs <= hi;
    });
    const heights = [...tideRows.map((r) => r.tide_height_m), ...ext.map((e) => e.height_m)];
    if (heights.length) {
      const tMin = Math.min(...heights);
      const tMax = Math.max(...heights);
      const tSpan = tMax - tMin || 1;
      const yTide = (m) => tideTop + (1 - (m - tMin) / tSpan) * tideH;
      if (tideRows.length > 1) {
        svg.append(
          svgEl("polyline", {
            points: tideRows.map((r) => `${x(r.time).toFixed(1)},${yTide(r.tide_height_m).toFixed(1)}`).join(" "),
            class: "tidecurve",
          })
        );
      }
      for (const e of ext) {
        const px = x(e.time);
        const py = yTide(e.height_m);
        svg.append(
          svgEl("circle", { cx: px, cy: py, r: 2.6, class: `tide ${e.kind}` }),
          svgEl("text", {
            x: px,
            y: e.kind === "high" ? py - 5 : py + 11,
            class: "tide-t",
            text: `${e.kind === "high" ? "H" : "L"} ${clockOf(e.time, tz).replace(":00", "").replace(/\s/g, "")}`,
          })
        );
      }
    }
    svg.append(svgEl("text", { x: 2, y: tideTop + 9, class: "panel-t", text: "tide" }));

    // x axis every 3 h, local to the spot (wraps past midnight)
    const first = Math.ceil(lo / 3) * 3;
    for (let hr = first; hr <= hi; hr += 3) {
      const hh = ((hr % 24) + 24) % 24;
      const label = hh === 0 ? "12a" : hh === 12 ? "12p" : hh < 12 ? `${hh}a` : `${hh - 12}p`;
      svg.append(svgEl("text", { x: at(hr), y: axisY, class: "axis", text: label }));
    }

    const legend = h(
      "div",
      { class: "legend" },
      h("i", { class: "k-score", text: "score" }),
      h("i", { class: "k-wind", text: "wind (0–40 km/h)" }),
      h("i", { class: "k-session", text: "recommended session" }),
      h("i", { class: "k-band", text: "solunar major/minor" }),
      h("i", { class: "k-sun", text: "sunrise/sunset" }),
      h("i", { class: "k-twi", text: "nautical twilight" })
    );

    return h("div", { class: "chart-wrap" }, svg, legend);
  }

  _kv(label, value, extra) {
    return h(
      "div",
      { class: "kv" },
      h("span", { class: "k", text: label }),
      h("span", { class: has(value) && value !== "" ? "v" : "v na", text: has(value) && value !== "" ? value : NA }),
      extra || null
    );
  }

  _conditions(rows, isWindow) {
    const pick = (k) => rows.map((r) => r[k]);
    const wind = span(pick("wind_speed_kmh"), 0, " km/h");
    const gusts = minMax(pick("wind_gust_kmh"));
    const dir = compass(circularMean(pick("wind_direction_deg")));
    const windText = wind
      ? `${wind}${gusts ? `, gusts to ${round(gusts[1])}` : ""}${dir ? ` from ${dir}` : ""}`
      : null;
    const precip = pick("precip_mm_h").filter(has);
    const rain = precip.length ? `${round(precip.reduce((s, v) => s + v, 0), 1)} mm` : null;
    const pressure = span(pick("pressure_hpa"), 0, " hPa");
    const trend = mostCommon(pick("pressure_trend"));
    const swellH = span(pick("swell_height_m"), 1, " m");
    const period = span(pick("swell_period_s"), 0, " s");
    const swellDir = compass(circularMean(pick("swell_direction_deg")));
    const swellText = swellH
      ? `${swellH}${period ? ` @ ${period}` : ""}${swellDir ? ` from ${swellDir}` : ""}`
      : null;
    const currents = span(pick("current_kmh"), 1, " km/h");
    const curDir = compass(circularMean(pick("current_direction_deg")));
    const visibility = minMax(pick("visibility_m"));
    const marine = mostCommon(pick("marine_source"));

    const main = [
      this._kv("Wind", windText),
      this._kv("Rain", rain),
      this._kv("Pressure", pressure ? `${pressure}${trend ? `, ${trend.replace(/_/g, " ")}` : ""}` : null),
      this._kv("Air", span(pick("air_temp_c"), 0, " °C")),
      this._kv("Cloud", span(pick("cloud_cover_pct"), 0, "%")),
      this._kv("Waves", span(pick("wave_height_m"), 1, " m")),
      this._kv("Swell", swellText),
      this._kv("Sea temp", span(pick("sst_c"), 1, " °C")),
    ];
    const more = h(
      "details",
      { class: "more-d" },
      h("summary", { text: "More conditions" }),
      this._kv("Humidity", span(pick("humidity_pct"), 0, "%")),
      this._kv(
        "Visibility",
        visibility ? `${round(visibility[0] / 1000, 1)}–${round(visibility[1] / 1000, 1)} km` : null
      ),
      this._kv("UV index", span(pick("uv_index"), 0, "")),
      this._kv("Current (model)", currents ? `${currents}${curDir ? ` towards ${curDir}` : ""}` : null),
      this._kv(
        "Marine source",
        marine === "fine" ? "Fine model" : marine === "coarse" ? "Coarse 16-day model" : null
      )
    );
    return h(
      "div",
      { class: "panel" },
      h("div", { class: "sec-h", text: isWindow ? "Weather and marine · during the session" : "Weather and marine · this day" }),
      h("div", { class: "grid2" }, main),
      more
    );
  }

  _tides(day, hourly, focus, a, tz) {
    const ext = (hourly.tide_extremes || []).filter((e) => local(e.time, tz).date === day.date);
    const states = focus.map((r) => r.tide_state).filter(has);
    let state = null;
    if (states.length) {
      const first = states[0];
      const last = states[states.length - 1];
      state = first === last ? first : `${first}, turning ${last}`;
    }
    const src = mostCommon(focus.map((r) => r.tide_source));
    const station = mostCommon(focus.map((r) => r.tide_station));
    const info = a.tide || hourly.tide || {};
    const srcText =
      src === "modelled"
        ? "Open-Meteo tide model"
        : src === "harmonic"
          ? `Harmonic prediction from ${station || info.station || "station"}`
          : null;
    return h(
      "div",
      { class: "panel" },
      h("div", { class: "sec-h", text: "Tides" }),
      ext.length
        ? h(
            "div",
            { class: "tides" },
            ext.map((e) =>
              h(
                "span",
                { class: `tchip ${e.kind}` },
                h("b", { text: e.kind === "high" ? "High" : "Low" }),
                ` ${clockOf(e.time, tz)} · ${round(e.height_m, 2)} m`
              )
            )
          )
        : this._kv("High / low", null),
      h(
        "div",
        { class: "grid2" },
        this._kv("Range (day)", has(day.tide_range_m) ? `${round(day.tide_range_m, 2)} m` : null),
        this._kv("State", state)
      ),
      this._kv("Source", srcText),
      info.datum ? h("div", { class: "fine", text: `Heights: ${info.datum}.` }) : null
    );
  }

  _sunMoon(day, hourly, tz) {
    const illum = has(day.moon_illumination) ? `${round(day.moon_illumination * 100)}% lit` : null;
    const phase = moonPhaseName(day.moon_phase);
    const periods = hourly
      ? (hourly.solunar_periods || []).filter((p) => local(p.centre, tz).date === day.date)
      : [];
    return h(
      "div",
      { class: "panel" },
      h("div", { class: "sec-h", text: "Sun, moon and solunar" }),
      h(
        "div",
        { class: "grid2" },
        this._kv("Nautical dawn", clockHM(day.nautical_dawn)),
        this._kv("Sunrise", clockHM(day.sunrise)),
        this._kv("Sunset", clockHM(day.sunset)),
        this._kv("Nautical dusk", clockHM(day.nautical_dusk)),
        this._kv("Moonrise", clockHM(day.moonrise)),
        this._kv("Moonset", clockHM(day.moonset)),
        this._kv("Moon", phase ? `${phase}${illum ? `, ${illum}` : ""}` : illum)
      ),
      hourly
        ? h(
            "div",
            { class: "solunar" },
            h("span", { class: "k", text: "Solunar periods (not fishing windows)" }),
            periods.length
              ? periods.map((p) =>
                  h("span", {
                    class: `schip ${p.kind}`,
                    text: `${p.kind === "major" ? "Major" : "Minor"} ${clockOf(p.start, tz)} – ${clockOf(p.end, tz)}`,
                  })
                )
              : h("span", { class: "v na", text: "none this day" })
          )
        : null
    );
  }

  // ---- forecast status ---------------------------------------------------

  _status(a) {
    const tz = this._tz;
    const lines = [];
    if (a.generated) {
      const zone = browserZone();
      const zoneNote = tz && zone && zone !== tz ? ` · times in ${zoneLabel(tz)}` : "";
      lines.push(
        h("span", { text: `Forecast updated ${clockOf(a.generated, tz)} (${ago(a.generated)})${zoneNote}` })
      );
      const interval = Number(a.update_interval_minutes) || 30;
      const ageMin = (Date.now() - new Date(a.generated).getTime()) / 60000;
      if (ageMin > interval * 2 + 5) {
        lines.push(h("span", { class: "bad", text: `Forecast is ${ago(a.generated).replace(" ago", "")} old: refreshes are failing or delayed.` }));
      }
    }
    if (a.update_ok === false) {
      lines.push(
        h("span", {
          class: "bad",
          text: `Last refresh failed${a.update_error ? `: ${a.update_error}` : ""}. Showing the last good forecast; started windows still drop out.`,
        })
      );
    }
    const health = a.health || {};
    for (const [k, v] of Object.entries(health)) {
      if (v && v !== "ok") {
        lines.push(h("span", { class: "bad", text: `${HEALTH_LABEL[k] || k}: ${v}.` }));
      }
    }
    const key = this._hourlyKey(a);
    if (this._hourlyError && this._hourlyError.key === key) {
      lines.push(h("span", { class: "bad", text: `Hourly detail couldn't load (${this._hourlyError.msg}).` }));
    }
    return h("div", { class: "status", role: "status" }, lines);
  }
}

const STYLE = `
  :host { display: block; }
  ha-card { padding: 16px; overflow: hidden; }
  .root { display: flex; flex-direction: column; color: var(--primary-text-color); }
  button { font: inherit; color: inherit; }
  button:focus-visible, summary:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }

  .hdr { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
  .brand { display: flex; align-items: center; gap: 8px; font-weight: 600; font-size: 1rem; }
  .brand ha-icon { --mdc-icon-size: 20px; color: var(--state-icon-color, var(--primary-color)); }
  .loc { color: var(--secondary-text-color); font-size: 0.85rem; text-align: right; }
  .spots { display: flex; flex-wrap: wrap; gap: 4px; }
  .spot { border: 1px solid var(--divider-color); background: none; border-radius: 999px; padding: 3px 10px;
          font-size: 0.8rem; cursor: pointer; color: var(--secondary-text-color); }
  .spot.is-on { border-color: var(--primary-color); color: var(--primary-text-color); font-weight: 600;
                box-shadow: inset 0 0 0 1px var(--primary-color); }

  .msg { color: var(--secondary-text-color); font-size: 0.88rem; padding: 8px 0; }
  .warn { color: var(--warning-color); font-size: 0.84rem; padding: 8px 0 2px; display: flex; align-items: center; gap: 6px; }
  .warn ha-icon { --mdc-icon-size: 16px; flex: none; }
  code { background: var(--secondary-background-color); padding: 1px 4px; border-radius: 4px; }
  .sec-h { font-size: 0.68rem; letter-spacing: 0.09em; text-transform: uppercase; color: var(--secondary-text-color); margin-bottom: 6px; }

  /* rating pill: colour dot + words, so it reads without colour */
  .pill { display: inline-flex; align-items: center; gap: 6px; font-size: 0.8rem; flex-wrap: wrap; }
  .pill .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--rc, var(--disabled-text-color)); flex: none; }
  .cov { font-size: 0.66rem; text-transform: uppercase; letter-spacing: 0.05em; border-radius: 999px; padding: 1px 6px;
         border: 1px solid var(--divider-color); color: var(--secondary-text-color); }
  .cov-outlook { border-style: dashed; }

  /* next session */
  .hero { position: relative; width: 100%; text-align: left; display: flex; flex-direction: column; gap: 3px;
          padding: 14px; border: 1px solid var(--divider-color); border-left: 4px solid var(--rc, var(--primary-color));
          border-radius: 12px; background: var(--card-background-color); color: var(--primary-text-color); }
  button.hero { cursor: pointer; }
  button.hero:hover, .hero.is-open { background: var(--secondary-background-color); }
  .hero .eyebrow { font-size: 0.68rem; letter-spacing: 0.09em; text-transform: uppercase; color: var(--secondary-text-color); }
  .hero .when { font-size: 1.15rem; font-weight: 700; }
  .hero .win { font-size: 1rem; }
  .hero .rate { margin-top: 2px; }
  .hero .why { font-size: 0.84rem; margin-top: 6px; }
  .hero .none { font-size: 0.95rem; color: var(--secondary-text-color); }
  .notes { font-size: 0.76rem; color: var(--secondary-text-color); font-style: italic; }
  .secondary { font-size: 0.76rem; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
  .underway { font-size: 0.82rem; padding: 4px 8px; border-radius: 6px; background: var(--secondary-background-color);
              margin-bottom: 6px; align-self: flex-start; }

  .bestrow { width: 100%; text-align: left; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px;
             margin-top: 8px; padding: 8px 12px; border: 1px solid var(--divider-color); border-radius: 10px;
             background: none; cursor: pointer; font-size: 0.85rem; }
  .bestrow:hover { background: var(--secondary-background-color); }
  .bestrow .lbl { font-size: 0.68rem; letter-spacing: 0.08em; text-transform: uppercase; color: var(--secondary-text-color); }
  .bestrow .bw { font-weight: 600; }

  /* day strip */
  .tl { margin-top: 16px; }
  .tl-scroll { overflow-x: auto; overflow-y: hidden; }
  .tl-row { display: flex; gap: 2px; align-items: flex-end; }
  .day { flex: 1 1 0; min-width: 21px; background: none; border: 1px solid transparent; padding: 8px 1px 4px;
         display: flex; flex-direction: column; align-items: center; gap: 4px; border-radius: 7px; cursor: pointer;
         position: relative; }
  .day:hover { background: var(--secondary-background-color); }
  .day.is-open { background: var(--secondary-background-color); border-color: var(--primary-color); }
  .day.is-open .d-name, .day.is-open .d-date { color: var(--primary-text-color); font-weight: 700; }
  .day.outlook .d-bar { opacity: 0.55; background: transparent; border: 1px dashed var(--rc, var(--divider-color)); border-bottom: 0; }
  .day.boundary { margin-left: 5px; }
  .day.boundary::before { content: ""; position: absolute; left: -5px; top: 6px; bottom: 6px; border-left: 1px dashed var(--secondary-text-color); }
  .day .star { position: absolute; top: -3px; font-size: 0.62rem; color: var(--primary-text-color); }
  .day .d-score { font-size: 0.72rem; font-weight: 700; font-variant-numeric: tabular-nums; }
  .day .d-bar-wrap { height: 44px; width: 100%; display: flex; align-items: flex-end; justify-content: center; border-bottom: 1px solid var(--divider-color); }
  .day .d-bar { width: 60%; max-width: 13px; min-height: 3px; border-radius: 3px 3px 0 0; background: var(--rc, var(--divider-color)); }
  .day .d-name { font-size: 0.68rem; color: var(--secondary-text-color); }
  .day .d-date { font-size: 0.62rem; color: var(--secondary-text-color); }
  .tl-note { font-size: 0.72rem; color: var(--secondary-text-color); margin-top: 6px; display: flex; flex-wrap: wrap; gap: 4px 14px; }
  .tl-note .outlook-note { display: inline-flex; align-items: center; gap: 6px; }
  .tl-note .tick { border-left: 1px dashed var(--secondary-text-color); height: 10px; }

  /* window list */
  .win-sec { margin-top: 16px; }
  .win-sec > summary { cursor: pointer; font-size: 0.68rem; letter-spacing: 0.09em; text-transform: uppercase;
                       color: var(--secondary-text-color); padding: 4px 0; }
  .wrow { width: 100%; display: grid; grid-template-columns: 5.6em 1fr auto 2.2em; gap: 8px; align-items: center;
          background: none; border: 0; border-bottom: 1px solid var(--divider-color); padding: 8px 2px; cursor: pointer;
          font-size: 0.84rem; text-align: left; }
  .wrow:hover, .wrow.is-open { background: var(--secondary-background-color); }
  .wrow .w-day { color: var(--secondary-text-color); }
  .wrow .w-score { font-weight: 700; text-align: right; font-variant-numeric: tabular-nums; }
  .more { margin-top: 8px; background: none; border: 0; color: var(--primary-color); cursor: pointer; font-size: 0.8rem; padding: 2px 0; }

  /* detail */
  .detail { margin-top: 12px; border-top: 1px solid var(--divider-color); padding-top: 12px; display: flex; flex-direction: column; gap: 6px; }
  .detail-h { display: flex; justify-content: space-between; align-items: baseline; gap: 6px 10px; font-size: 0.92rem; flex-wrap: wrap; }
  .detail-h .meta { color: var(--secondary-text-color); font-size: 0.8rem; display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
  .detail .why { font-size: 0.82rem; }
  .loading { color: var(--secondary-text-color); font-size: 0.85rem; text-align: center; padding: 18px 0; }
  .panel { margin-top: 10px; }
  .grid2 { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 2px 14px; }
  .kv { display: flex; justify-content: space-between; gap: 8px; font-size: 0.8rem; padding: 2px 0; border-bottom: 1px dotted var(--divider-color); }
  .kv .k { color: var(--secondary-text-color); }
  .kv .v { text-align: right; font-variant-numeric: tabular-nums; }
  .na { color: var(--disabled-text-color, var(--secondary-text-color)); font-style: italic; }
  .more-d { margin-top: 6px; font-size: 0.8rem; }
  .more-d > summary { cursor: pointer; color: var(--primary-color); font-size: 0.78rem; padding: 2px 0; }
  .fine { font-size: 0.7rem; color: var(--secondary-text-color); margin-top: 4px; }
  .tides, .solunar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 0.8rem; margin-bottom: 4px; }
  .solunar { margin-top: 6px; }
  .solunar .k { color: var(--secondary-text-color); width: 100%; font-size: 0.74rem; }
  .tchip, .schip { border: 1px solid var(--divider-color); border-radius: 6px; padding: 2px 7px; }
  .schip.minor { border-style: dashed; }

  .chart-wrap { margin-top: 4px; }
  .chart { width: 100%; height: 208px; display: block; }
  .chart .grid { stroke: var(--divider-color); stroke-width: 1; opacity: 0.5; }
  .chart .session { fill: var(--rc, var(--primary-color)); fill-opacity: 0.08; stroke: var(--primary-text-color); stroke-width: 1.4; stroke-opacity: 0.7; }
  .chart .session-t { fill: var(--primary-text-color); font-size: 8px; text-anchor: middle; }
  .chart .band.major { fill: var(--info-color, #0288d1); opacity: 0.16; }
  .chart .band.minor { fill: var(--info-color, #0288d1); opacity: 0.08; }
  .chart .band-t { fill: var(--secondary-text-color); font-size: 7px; text-anchor: middle; }
  .chart .sun { stroke: var(--warning-color, #ffb300); stroke-width: 1; opacity: 0.9; }
  .chart .twi { stroke: var(--secondary-text-color); stroke-width: 1; stroke-dasharray: 1 2; opacity: 0.8; }
  .chart .area { fill: var(--rc, var(--primary-color)); opacity: 0.18; }
  .chart .line { fill: none; stroke: var(--rc, var(--primary-color)); stroke-width: 2; stroke-linejoin: round; }
  .chart .wind { fill: none; stroke: var(--secondary-text-color); stroke-width: 1.2; stroke-dasharray: 3 2; opacity: 0.75; }
  .chart .tidecurve { fill: none; stroke: var(--info-color, #0288d1); stroke-width: 1.6; }
  .chart .tide { fill: var(--info-color, #0288d1); }
  .chart .tide.low { fill: var(--card-background-color); stroke: var(--info-color, #0288d1); stroke-width: 1.2; }
  .chart .tide-t, .chart .panel-t { fill: var(--secondary-text-color); font-size: 7.5px; text-anchor: middle; }
  .chart .panel-t { text-anchor: start; }
  .chart .axis { fill: var(--secondary-text-color); font-size: 9px; text-anchor: middle; }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 0.7rem; color: var(--secondary-text-color); margin-top: 4px; }
  .legend i { font-style: normal; display: inline-flex; align-items: center; gap: 4px; }
  .legend i::before { content: ""; width: 12px; height: 3px; border-radius: 2px; display: inline-block; background: currentColor; }
  .legend .k-score::before { background: var(--rc, var(--primary-color)); }
  .legend .k-session::before { height: 8px; background: none; border: 1.4px solid var(--primary-text-color); border-radius: 1px; }
  .legend .k-band::before { height: 8px; background: var(--info-color, #0288d1); opacity: 0.3; }
  .legend .k-sun::before { width: 2px; height: 10px; background: var(--warning-color, #ffb300); }
  .legend .k-twi::before { width: 0; height: 10px; border-left: 1px dotted var(--secondary-text-color); background: none; }

  .status { margin-top: 14px; display: flex; flex-direction: column; gap: 2px; font-size: 0.74rem; color: var(--secondary-text-color); }
  .status .bad { color: var(--warning-color); }

  /* rating -> accent colour (always paired with a text label) */
  .r-exceptional { --rc: var(--success-color, #2e7d32); }
  .r-excellent   { --rc: #43a047; }
  .r-good        { --rc: #7cb342; }
  .r-fair        { --rc: var(--warning-color, #f9a825); }
  .r-marginal    { --rc: #fb8c00; }
  .r-poor        { --rc: var(--error-color, #e53935); }
  .r-unknown     { --rc: var(--disabled-text-color, #9e9e9e); }
  .day.r-unknown .d-bar { background: var(--divider-color); }
`;

// The early return at the top of the IIFE already guarantees the element is not
// yet defined, so no second guard is needed here.
customElements.define("fishing-forecast-card", FishingForecastCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "fishing-forecast-card",
  name: "Fishing Forecast Card",
  description: "Next fishing session, best window in the forecast, and hourly weather, swell, tide and solunar detail.",
  preview: false,
  documentation: "https://github.com/krakupkiwi/fishing-forecast-ha",
});

// eslint-disable-next-line no-console
console.info(
  `%c fishing-forecast-card %c v${CARD_VERSION} `,
  "background:#03a9f4;color:#fff;border-radius:3px 0 0 3px;padding:1px 4px",
  "background:#555;color:#fff;border-radius:0 3px 3px 0;padding:1px 4px"
);
})();
