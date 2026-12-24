"""Design system for the Night Owl dashboard: colours, chart template, number formats and
small HTML building blocks. Every page uses these, so the look stays consistent."""
import math

import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

# ----------------------------------------------------------------------------- colours
PAPER = "#F6F4EF"      # page background (warm off-white)
PANEL = "#EDE9E0"      # quiet fills (bands, table headers)
RULE = "#D8D2C5"       # hairlines and gridlines
INK = "#1E2A32"        # primary text
MUTED = "#5E6870"      # secondary text
ACCENT = "#1F5C4F"     # the one brand accent (forest teal)
LOSS = "#B4473A"       # negative money only
WARN = "#B07A1A"       # caution notes
NIGHT = "#23395B"      # night series
DAY = "#A9A397"        # day series (context)
FREE = "#00826B"       # free-delivery group
CONTROL = "#8C8579"    # control group
# Fixed city colours: validated together (light mode, this background) for colour-blind separation.
CITY = {"Bengaluru": "#00826B", "Mumbai": "#3A5FB0", "Gurugram": "#BD7A10", "Hyderabad": "#A5478A"}
CITIES = list(CITY)
# Diverging scale for profit/loss: brick red -> neutral -> teal.
DIVERGING = [[0, "#9E3B30"], [0.25, "#D99A8E"], [0.5, "#EDE9E0"], [0.75, "#8FC1B3"], [1, "#1F6B5C"]]

FONT = "'IBM Plex Sans', 'Segoe UI', Helvetica, Arial, sans-serif"
SERIF = "'Source Serif 4', Georgia, serif"

pio.templates["nightowl"] = go.layout.Template(layout=go.Layout(
    font=dict(family=FONT, size=13, color=INK),
    paper_bgcolor=PAPER, plot_bgcolor=PAPER,
    colorway=list(CITY.values()),
    margin=dict(l=8, r=16, t=36, b=8),
    title=dict(font=dict(family=FONT, size=14, color=INK), x=0, xanchor="left", y=0.98, yanchor="top"),
    xaxis=dict(showgrid=False, linecolor=RULE, tickcolor=RULE, ticks="outside", ticklen=4,
               title=dict(font=dict(size=12, color=MUTED)), tickfont=dict(color=MUTED), zeroline=False),
    yaxis=dict(gridcolor="#E4DFD4", gridwidth=1, linecolor=RULE, zeroline=False,
               title=dict(font=dict(size=12, color=MUTED)), tickfont=dict(color=MUTED)),
    legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="left", x=0, font=dict(size=12, color=MUTED),
                bgcolor="rgba(0,0,0,0)", title=dict(text="")),
    hoverlabel=dict(bgcolor="white", bordercolor=RULE, font=dict(family=FONT, size=12, color=INK)),
    separators=".,",
))
pio.templates.default = "nightowl"


# ----------------------------------------------------------------------------- numbers
def indian(v, d=0):
    """1234567.8 -> '12,34,568' (Indian digit grouping)."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "n/a"
    neg = v < 0 and round(abs(v), d) != 0
    s = f"{abs(v):.{d}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("−" if neg else "") + whole + (f".{frac}" if frac else "")


def inr(v, d=0, sign=False):
    """Rupees with Indian grouping and a true minus sign."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "n/a"
    s = indian(v, d)
    if s.startswith("−"):
        return "−₹" + s[1:]
    return ("+" if sign and round(v, d) > 0 else "") + "₹" + s


def lakh(v, d=2, sign=False):
    """Rupees in lakh: 714893 -> '₹7.15 lakh'."""
    if v is None or v != v:
        return "n/a"
    x = v / 1e5
    s = f"{abs(x):.{d}f}"
    pre = "−" if x < 0 and float(s) != 0 else ("+" if sign and x > 0 else "")
    return f"{pre}₹{s} lakh"


def pct(v, d=1, sign=False):
    if v is None or v != v:
        return "n/a"
    s = f"{abs(v) * 100:.{d}f}%"
    return ("−" if v < 0 and float(s[:-1]) != 0 else ("+" if sign and v > 0 else "")) + s


def num(v, d=0):
    return indian(v, d)


# ----------------------------------------------------------------------------- page CSS
CSS = f"""
<style>
@font-face {{ font-family: "Source Serif 4"; src: url("/app/static/fonts/SourceSerif4.woff2") format("woff2");
             font-weight: 200 900; font-style: normal; font-display: swap; }}
@font-face {{ font-family: "IBM Plex Sans"; src: url("/app/static/fonts/IBMPlexSans.woff2") format("woff2");
             font-weight: 100 700; font-style: normal; font-display: swap; }}
.block-container {{ padding-top: 4.6rem; padding-bottom: 3rem; max-width: 1240px; }}
h1, h2, h3, h1 *, h2 *, h3 * {{ font-family: {SERIF} !important; font-weight: 600 !important; letter-spacing: -0.01em; color: {INK}; }}
h1 {{ font-size: 2.0rem !important; }}
h2 {{ font-size: 1.45rem !important; margin-top: 0.6rem !important; }}
h3 {{ font-size: 1.12rem !important; }}
.no-masthead {{ display:flex; justify-content:space-between; align-items:baseline;
               border-bottom: 1px solid {RULE}; padding-bottom: 0.55rem; margin-bottom: 0.2rem; }}
.no-brand {{ font-family: {SERIF}; font-size: 1.05rem; font-weight: 600; color: {INK}; letter-spacing: 0.02em; }}
.no-brand span {{ color: {ACCENT}; }}
.no-meta {{ font-size: 0.8rem; color: {MUTED}; }}
.no-kicker {{ font-size: 0.74rem; letter-spacing: 0.12em; text-transform: uppercase; color: {ACCENT};
             font-weight: 600; margin: 0.9rem 0 0.1rem; }}
.no-lede {{ font-family: {SERIF}; font-size: 1.28rem; line-height: 1.45; color: {INK}; max-width: 62rem;
           margin: 0.2rem 0 1.1rem; }}
.no-lede b {{ font-weight: 600; }}
.no-neg {{ color: {LOSS}; }}
.no-pos {{ color: {ACCENT}; }}
.no-figs {{ display: grid; grid-template-columns: repeat(var(--n), minmax(0, 1fr)); border-top: 1px solid {INK};
           border-bottom: 1px solid {RULE}; margin: 0.4rem 0 1.4rem; }}
.no-fig {{ padding: 0.7rem 0.9rem 0.75rem 0; border-right: 1px solid {RULE}; }}
.no-fig + .no-fig {{ padding-left: 0.9rem; }}
.no-fig:last-child {{ border-right: none; }}
.no-fig .l {{ font-size: 0.76rem; color: {MUTED}; line-height: 1.25; min-height: 1.9em; }}
.no-fig .v {{ font-size: 1.55rem; font-weight: 500; font-variant-numeric: tabular-nums; color: {INK};
             margin-top: 0.15rem; white-space: nowrap; }}
.no-fig .s {{ font-size: 0.76rem; color: {MUTED}; margin-top: 0.1rem; }}
@media (max-width: 900px) {{ .no-figs {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .no-fig {{ border-bottom: 1px solid {RULE}; padding-left: 0 !important; }} }}
.no-note {{ font-size: 0.82rem; color: {MUTED}; line-height: 1.45; margin: 0.2rem 0 0.8rem; max-width: 60rem; }}
.no-take {{ border-left: 3px solid {ACCENT}; padding: 0.15rem 0 0.15rem 0.9rem; margin: 0.4rem 0 1rem;
           font-size: 0.98rem; line-height: 1.5; max-width: 60rem; }}
.no-take.loss {{ border-left-color: {LOSS}; }}
.no-band {{ display:inline-block; font-size: 0.7rem; letter-spacing: 0.1em; text-transform: uppercase;
           font-weight: 600; padding: 0.12rem 0.5rem; margin: 0.2rem 0 0.4rem; border: 1px solid; }}
.no-band.actual {{ color: {INK}; border-color: {INK}; }}
.no-band.assume {{ color: {WARN}; border-color: {WARN}; }}
.no-band.sim {{ color: {ACCENT}; border-color: {ACCENT}; background: #E6EFEC; }}
.no-table {{ width: 100%; border-collapse: collapse; font-size: 0.86rem; font-variant-numeric: tabular-nums;
            margin: 0.3rem 0 1rem; }}
.no-table th {{ text-align: left; font-weight: 500; color: {MUTED}; border-bottom: 1px solid {INK};
               padding: 0.35rem 0.6rem 0.35rem 0; font-size: 0.78rem; }}
.no-table td {{ border-bottom: 1px solid {RULE}; padding: 0.42rem 0.6rem 0.42rem 0; vertical-align: top; }}
.no-table td.n, .no-table th.n {{ text-align: right; }}
.no-table td.n {{ white-space: nowrap; }}
.no-tablewrap {{ width: 100%; overflow-x: auto; }}
.no-lede b, .no-take b {{ white-space: nowrap; }}
@media (max-width: 700px) {{ .no-fig .v {{ font-size: 1.15rem; white-space: normal; }} .no-fig {{ padding-right: 0.6rem; }} }}
@media (max-width: 700px) {{ .no-table {{ min-width: 640px; }} .no-lede {{ font-size: 1.1rem; }}
  .no-masthead {{ flex-direction: column; gap: 0.2rem; }} h1 {{ font-size: 1.6rem !important; }} }}
.no-label {{ font-size: 0.72rem; font-weight: 600; letter-spacing: 0.08em; }}
.no-footer a, .no-table a {{ color: {ACCENT}; }}
.no-footer {{ border-top: 1px solid {RULE}; margin-top: 2.2rem; padding-top: 0.6rem; font-size: 0.76rem;
             color: {MUTED}; }}
div[data-testid="stPlotlyChart"] {{ margin-bottom: 0.4rem; }}
div[data-testid="stExpander"] details {{ border: none; border-top: 1px solid {RULE}; border-radius: 0; }}
</style>
"""


def inject_css():
    st.html(CSS)


# ----------------------------------------------------------------------------- blocks
def masthead(meta):
    st.html(f'<div class="no-masthead"><div class="no-brand">ZIPPTO <span>|</span> NIGHT OWL INTELLIGENCE</div>'
            f'<div class="no-meta">{meta}</div></div>')


def kicker(text):
    st.html(f'<div class="no-kicker">{text}</div>')


def lede(html):
    st.html(f'<div class="no-lede">{html}</div>')


def figures(items):
    """A typographic row of headline numbers: [(label, value, sub), ...]."""
    cells = "".join(f'<div class="no-fig"><div class="l">{l}</div><div class="v">{v}</div>'
                    f'<div class="s">{s or "&nbsp;"}</div></div>' for l, v, s in items)
    st.html(f'<div class="no-figs" style="--n:{len(items)}">{cells}</div>')


def note(html):
    st.html(f'<div class="no-note">{html}</div>')


def takeaway(html, loss=False):
    st.html(f'<div class="no-take{" loss" if loss else ""}">{html}</div>')


def band(kind, text):
    st.html(f'<span class="no-band {kind}">{text}</span>')


def table(rows, header, numeric=()):
    """A quiet HTML table. rows: list of lists of already-formatted strings."""
    th = "".join(f'<th class="{"n" if i in numeric else ""}">{h}</th>' for i, h in enumerate(header))
    body = "".join("<tr>" + "".join(f'<td class="{"n" if i in numeric else ""}">{c}</td>' for i, c in enumerate(r))
                   + "</tr>" for r in rows)
    st.html(f'<div class="no-tablewrap"><table class="no-table"><thead><tr>{th}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def money_class(v):
    return "no-neg" if v < 0 else ""


def chart(fig, height=340, **layout):
    fig.update_layout(height=height, **layout)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "displaylogo": False})


def signed(v, d=2):
    """+0.031 / −0.026 with a true minus sign."""
    return ("−" if v < 0 else "+") + f"{abs(v):.{d}f}"


def crore(v, d=2):
    """Rupees in crore: 95121024 -> '₹9.51 crore'."""
    x = v / 1e7
    return ("−" if x < 0 else "") + f"₹{abs(x):.{d}f} crore"


def legend_off(fig):
    fig.update_layout(showlegend=False)
    return fig


REPO = "https://github.com/its-harshitaagrawal/zippto-night-owl-intelligence"


def footer():
    st.html(f'<div class="no-footer">Analysis and dashboard by Harshita Agrawal. Built from the aggregated, '
            f'privacy-checked files in <code>data/public/</code> and the verified stage reports; no customer, '
            f'rider or order identifiers are used. Code, CFO memo and full report: '
            f'<a href="{REPO}" target="_blank">GitHub repository</a>.</div>')


def bridge(steps, height=320, ytitle="₹ per order", text_d=2):
    """A waterfall drawn with plain bars, so each bar's colour follows its meaning.
    steps: [(label, value, kind)] with kind 'start' (from 0), 'step' (change) or 'total' (from 0)."""
    run, xs, base, ys, cols, txt = 0.0, [], [], [], [], []
    for label, v, kind in steps:
        if kind == "step":
            b0 = run if v >= 0 else run + v
            run += v
            cols.append(ACCENT if v >= 0 else "#C98B80")
        else:
            b0 = min(0, v)
            run = v if kind == "start" else run
            cols.append((LOSS if v < 0 else ACCENT))
        xs.append(label); base.append(b0); ys.append(abs(v))
        txt.append(inr(v, text_d, sign=(kind == "step")))
    fig = go.Figure(go.Bar(x=xs, y=ys, base=base, marker_color=cols, text=txt, textposition="outside",
                           textfont=dict(size=12, color=INK), cliponaxis=False,
                           hovertemplate="%{x}<br>%{text}<extra></extra>"))
    fig.add_hline(y=0, line_width=1, line_color=INK, opacity=0.55)
    lo = min(min(b for b in base), 0)
    hi = max(b + y for b, y in zip(base, ys))
    pad = (hi - lo) * 0.14
    chart(fig, height, showlegend=False, bargap=0.35, yaxis=dict(title=ytitle, tickprefix="₹", range=[lo - pad, hi + pad]),
          xaxis=dict(tickfont=dict(color=INK)), margin=dict(l=8, r=8, t=24, b=8))
