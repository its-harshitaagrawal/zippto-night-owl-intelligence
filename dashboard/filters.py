"""Shared filters (sidebar). They keep their values when you move between sections.

Each section says which filters it uses. Values live in st.session_state["f_*"]; the
widgets ("w_*") are rebuilt from them whenever a section shows the filter again."""
from dataclasses import dataclass
from datetime import timedelta

import streamlit as st

from data import CITIES, FIRST, GROUP_LABEL, GROUPS, HOUR_BANDS, LAST, LAUNCH

PERIODS = ["Since launch", "All 16 weeks", "Weeks", "Dates"]
SLOT_LABEL = {"night": "Night (00–04 IST)", "day": "Day"}
BANDS = HOUR_BANDS          # IST hour the order was placed; 00–02 and 02–04 are the two halves of the night slot
DEFAULTS = {"cities": CITIES, "period": "Since launch", "weeks": (9, 16), "dates": (LAUNCH, LAST),
            "slots": ["night", "day"], "groups": GROUPS, "bands": list(BANDS)}


@dataclass
class Filters:
    cities: list
    d0: object
    d1: object
    slots: list
    groups: list
    period_label: str
    bands: list = None

    @property
    def hours(self):
        """The IST hours inside the selected hour bands."""
        return sorted(h for b in (self.bands or list(BANDS)) for h in BANDS[b])

    @property
    def is_default(self):
        return (set(self.cities) == set(CITIES) and (self.d0, self.d1) == (LAUNCH, LAST)
                and set(self.groups) == set(GROUPS))


def week_start(w):
    return FIRST + timedelta(days=7 * (w - 1))


def _restore(name, force=False):
    st.session_state.setdefault(f"f_{name}", DEFAULTS[name])
    if force or f"w_{name}" not in st.session_state:
        st.session_state[f"w_{name}"] = st.session_state[f"f_{name}"]


def _save(name, value):
    st.session_state[f"f_{name}"] = value


def reset():
    for k in DEFAULTS:
        st.session_state[f"f_{k}"] = DEFAULTS[k]
        st.session_state.pop(f"w_{k}", None)


def sidebar(uses=("city", "period", "slot", "group"), note=None):
    """Draw the filters this section uses and return the current selection."""
    for k in DEFAULTS:
        st.session_state.setdefault(f"f_{k}", DEFAULTS[k])
    # Streamlit treats a widget on a new page as a new widget, so after a page change the
    # widgets are re-filled from the saved selection (f_*) instead of starting empty.
    page = st.session_state.get("_nav_page")
    force = st.session_state.get("_filters_page") != page
    st.session_state["_filters_page"] = page
    sb = st.sidebar
    sb.html('<div class="no-kicker" style="margin-top:0">Filters</div>')
    if "city" in uses:
        _restore("cities", force)
        v = sb.pills("City", CITIES, selection_mode="multi", key="w_cities")
        _save("cities", list(v))
    if "period" in uses:
        _restore("period", force)
        p = sb.segmented_control("Period", PERIODS, key="w_period") or "Since launch"
        _save("period", p)
        if p == "Weeks":
            _restore("weeks", force)
            w = sb.select_slider("Weeks (week 1 starts Mon 3 Aug 2026; night launched in week 9)",
                                 options=list(range(1, 17)), key="w_weeks")
            _save("weeks", tuple(w))
        elif p == "Dates":
            _restore("dates", force)
            d = sb.date_input("Dates", min_value=FIRST, max_value=LAST, key="w_dates", format="DD/MM/YYYY")
            if isinstance(d, (tuple, list)) and len(d) == 2:
                _save("dates", tuple(d))
    if "slot" in uses:
        _restore("slots", force)
        v = sb.pills("Time of day", list(SLOT_LABEL), selection_mode="multi", key="w_slots",
                     format_func=SLOT_LABEL.get)
        _save("slots", list(v))
    if "group" in uses:
        _restore("groups", force)
        v = sb.pills("Experiment group", GROUPS, selection_mode="multi", key="w_groups",
                     format_func=GROUP_LABEL.get)
        _save("groups", list(v))
    if "band" in uses:
        _restore("bands", force)
        v = sb.pills("Hour band (IST)", list(BANDS), selection_mode="multi", key="w_bands")
        _save("bands", [b for b in BANDS if b in v])
    if note:
        sb.html(f'<div class="no-note">{note}</div>')
    sb.button("Reset filters", on_click=reset, type="tertiary")
    return current()


def current():
    s = st.session_state
    for k in DEFAULTS:
        s.setdefault(f"f_{k}", DEFAULTS[k])
    p = s.f_period
    if p == "Since launch":
        d0, d1, label = LAUNCH, LAST, "since launch (28 Sep – 22 Nov 2026)"
    elif p == "All 16 weeks":
        d0, d1, label = FIRST, LAST, "all 16 weeks (3 Aug – 22 Nov 2026)"
    elif p == "Weeks":
        w0, w1 = s.f_weeks
        d0, d1 = week_start(w0), week_start(w1) + timedelta(days=6)
        label = f"weeks {w0}–{w1} ({d0:%d %b} – {d1:%d %b %Y})"
    else:
        d0, d1 = s.f_dates
        label = f"{d0:%d %b} – {d1:%d %b %Y}"
    return Filters(list(s.f_cities), d0, d1, list(s.f_slots), list(s.f_groups), label, list(s.f_bands))


def require(f, need=("cities", "slots", "groups")):
    """Stop the section politely if a filter has nothing selected."""
    empty = [n for n, label in [("cities", "a city"), ("slots", "a time of day"), ("groups", "an experiment group"),
                                ("bands", "an hour band")]
             if n in need and not getattr(f, n)]
    if empty:
        st.info("Pick at least " + " and ".join(
            {"cities": "one city", "slots": "one time of day", "groups": "one experiment group",
             "bands": "one hour band"}[n] for n in empty)
            + " in the filters on the left.")
        st.stop()
