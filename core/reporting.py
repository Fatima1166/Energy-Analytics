"""Executive PDF Report & Filtered CSV Data Export engine."""

from __future__ import annotations

import copy
import csv
import datetime as dt
import hashlib
import html as _html
import io
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
import plotly.graph_objects as go
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    HRFlowable,
    Image as RLImage,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
import streamlit as st

from core.units import DOMAINS, unit_for

REPORTABLE_KEYS = {
    "home", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9", "q10",
}

_STATE_KEY = "_energy_report_ctx"
_PDF_CACHE_KEY = "_energy_report_pdf_cache"
_FALLBACK_CTX: Optional["ReportContext"] = None

_LIGHT_TEXT_HEX = {
    "#ffffff", "#fff", "#f8fafc", "#e2e8f0", "#cbd5e1",
    "#c8cdd6", "#94a3b8", "#8b95a7", "#d7dee8", "white",
}


@dataclass
class ReportContext:
    """Mutable per-render container holding all exportable artefacts."""

    dashboard_key: str
    title: str
    subtitle: str = ""
    units: Dict[str, str] = field(default_factory=dict)
    unit_domains: List[str] = field(default_factory=list)
    year_filter: Optional[Tuple[int, int]] = None
    filters: Dict[str, str] = field(default_factory=dict)
    kpis: List[Dict[str, str]] = field(default_factory=list)
    charts: List[Dict[str, Any]] = field(default_factory=list)
    tables: List[Dict[str, Any]] = field(default_factory=list)
    insights: List[str] = field(default_factory=list)

    def active_unit_items(self) -> List[Tuple[str, str]]:
        """Return [(domain_label, active_unit), ...] for domains used here."""
        domains = self.unit_domains or list(self.units.keys())
        items: List[Tuple[str, str]] = []
        for dom in domains:
            if dom in DOMAINS:
                items.append((DOMAINS[dom]["label"], unit_for(self.units, dom)))
        return items

    def signature(self) -> str:
        """Stable fingerprint of dashboard + filters + units + KPIs + chart count."""
        parts = [
            self.dashboard_key,
            str(self.year_filter),
            str(sorted(self.filters.items())),
            str(self.active_unit_items()),
            str([(k["label"], k["value"], k["unit"]) for k in self.kpis]),
            str([c["title"] for c in self.charts]),
            str([(t["name"], len(t["df"])) for t in self.tables]),
            str(self.insights),
        ]
        return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


# Context lifecycle & recording helpers

def _has_streamlit_session() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx() is not None
    except Exception:
        return False


def begin_report(
    dashboard_meta: Dict[str, Any],
    units: Optional[Dict[str, str]] = None,
    year_filter: Optional[Tuple[int, int]] = None,
) -> ReportContext:
    """Initialise a fresh ReportContext before rendering a dashboard."""
    global _FALLBACK_CTX
    ctx = ReportContext(
        dashboard_key=str(dashboard_meta.get("key", "dashboard")),
        title=str(dashboard_meta.get("title", "Energy Dashboard")),
        subtitle=str(dashboard_meta.get("subtitle", "")),
        units=dict(units or {}),
        unit_domains=list(dashboard_meta.get("units") or []),
        year_filter=year_filter,
    )
    if _has_streamlit_session():
        st.session_state[_STATE_KEY] = ctx
    else:
        _FALLBACK_CTX = ctx
    return ctx


def get_report_context() -> Optional[ReportContext]:
    """Return the active ReportContext for the current render pass."""
    if _has_streamlit_session():
        ctx = st.session_state.get(_STATE_KEY)
        if isinstance(ctx, ReportContext):
            return ctx
    return _FALLBACK_CTX


def record_filters(filters: Optional[Dict[str, Any]] = None, **kwargs: Any) -> None:
    """Record active dashboard slicer values for report metadata."""
    ctx = get_report_context()
    if ctx is None:
        return
    merged: Dict[str, Any] = {}
    if filters:
        merged.update(filters)
    merged.update(kwargs)
    for k, v in merged.items():
        if v is None or v == "":
            continue
        if isinstance(v, (list, tuple)):
            txt = " - ".join(str(x) for x in v) if len(v) == 2 and all(isinstance(x, (int, float)) for x in v) else ", ".join(str(x) for x in v)
        else:
            txt = str(v)
        ctx.filters[str(k)] = txt


def record_kpi(label: str, value: Any, unit: str = "", note: str = "") -> None:
    """Record one KPI metric displayed on the dashboard."""
    ctx = get_report_context()
    if ctx is None:
        return
    ctx.kpis.append({
        "label": str(label).strip(),
        "value": str(value).strip(),
        "unit": str(unit or "").strip(),
        "note": str(note or "").strip(),
    })


def record_chart(title: str, fig: Any, caption: str = "") -> None:
    """Record a Plotly Figure reference for on-demand PDF rendering."""
    ctx = get_report_context()
    if ctx is None or fig is None:
        return
    ctx.charts.append({
        "title": str(title).strip(),
        "fig": fig,
        "caption": str(caption or "").strip(),
    })


def record_table(name: str, df: Optional[pd.DataFrame], unit_note: str = "") -> None:
    """Record a filtered, unit-converted DataFrame for CSV / Excel / PDF export."""
    ctx = get_report_context()
    if ctx is None or df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return
    cleaned = df.copy()
    cleaned = cleaned.dropna(how="all")
    if cleaned.empty:
        return
    ctx.tables.append({
        "name": str(name).strip(),
        "df": cleaned,
        "unit_note": str(unit_note or "").strip(),
    })


def record_insights(lines: Sequence[str] | str) -> None:
    """Record policy takeaways / conclusion lines (deduplicated)."""
    ctx = get_report_context()
    if ctx is None or not lines:
        return
    seq = [lines] if isinstance(lines, str) else list(lines)
    for line in seq:
        clean = str(line or "").strip()
        if clean and clean not in ctx.insights:
            ctx.insights.append(clean)


def scale_frame(
    df: Optional[pd.DataFrame],
    rename_scale: Dict[str, Tuple[str, float]],
    passthrough: Optional[Dict[str, str]] = None,
    keep_only_mapped: bool = True,
) -> pd.DataFrame:
    """Return a clean export DataFrame with selected columns renamed and scaled."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(index=df.index)
    if passthrough:
        for src, dst in passthrough.items():
            if src in df.columns:
                out[dst] = df[src]
    for src, (dst, factor) in rename_scale.items():
        if src in df.columns:
            out[dst] = pd.to_numeric(df[src], errors="coerce") * float(factor)
    if not keep_only_mapped:
        mapped_src = set(rename_scale.keys()) | set((passthrough or {}).keys())
        for col in df.columns:
            if col not in mapped_src and col not in out.columns:
                out[col] = df[col]
    return out.reset_index(drop=True)


# Text sanitisation & formatting helpers

_PLAIN_SUB = str.maketrans({
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "—": "-", "–": "-", "−": "-", "•": "|", "·": "|",
    "×": "x", "≥": ">=", "≤": "<=", "→": "->", "’": "'",
    "‘": "'", "“": '"', "”": '"', "≈": "~",
})


def _pdf_plain(text: Any) -> str:
    """Normalise text for ReportLab Helvetica table cells (Latin-1 safe)."""
    s = str(text or "").translate(_PLAIN_SUB)
    # Strip any residual HTML tags that may slip in from UI labels
    s = re.sub(r"<[^>]+>", "", s)
    return s.encode("latin-1", "replace").decode("latin-1")


def _pdf_para(text: Any) -> str:
    """Escape XML entities and preserve CO2 subscripts cleanly for Paragraphs."""
    raw = str(text or "")
    raw = re.sub(r"<[^>]+>", "", raw)
    # Convert Unicode subscript 2 after escaping
    raw = raw.replace("—", "-").replace("–", "-").replace("−", "-")
    raw = raw.replace("•", "|").replace("·", "|").replace("×", "x")
    raw = raw.replace("≥", "&gt;=").replace("≤", "&lt;=").replace("→", "-&gt;")
    raw = raw.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    escaped = _html.escape(raw, quote=False)
    # Re-apply escaped >= / <= tokens cleanly and turn ₂ into <sub>2</sub>
    escaped = escaped.replace("&amp;gt;=", "&gt;=").replace("&amp;lt;=", "&lt;=")
    escaped = escaped.replace("&amp;-&gt;", "-&gt;")
    escaped = escaped.replace("₂", "<sub>2</sub>")
    return escaped.encode("latin-1", "replace").decode("latin-1")


def _safe_slug(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return slug or "export"


# 1. CSV Export

def build_csv_bytes(df: pd.DataFrame) -> bytes:
    """Serialise one filtered DataFrame to UTF-8-SIG CSV for Windows Excel."""
    return df.to_csv(index=False).encode("utf-8-sig")


def build_complete_csv_bytes(ctx: ReportContext) -> bytes:
    """Serialise the complete live dashboard (metadata, KPIs, insights, and all."""
    buf = io.StringIO()
    writer = csv.writer(buf)

    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    unit_str = ", ".join(f"{lbl}: {u}" for lbl, u in ctx.active_unit_items()) or "Fixed / Dimensionless"
    filter_parts = []
    if ctx.year_filter:
        filter_parts.append(f"Global Years: {ctx.year_filter[0]}-{ctx.year_filter[1]}")
    for k, v in ctx.filters.items():
        filter_parts.append(f"{k}: {v}")
    filter_str = " | ".join(filter_parts) if filter_parts else "Default"

    writer.writerow(["Dashboard", ctx.title])
    if ctx.subtitle:
        writer.writerow(["Scope", ctx.subtitle])
    writer.writerow(["Generated At", now_str])
    writer.writerow(["Active Units", unit_str])
    writer.writerow(["Active Filters", filter_str])
    writer.writerow([])

    if ctx.kpis:
        writer.writerow(["Key Performance Indicators"])
        writer.writerow(["Indicator", "Value", "Unit", "Context / Note"])
        for kpi in ctx.kpis:
            writer.writerow([kpi["label"], kpi["value"], kpi["unit"], kpi["note"]])
        writer.writerow([])

    if ctx.insights:
        writer.writerow(["Policy Insights"])
        for idx, line in enumerate(ctx.insights, start=1):
            writer.writerow([f"Insight {idx}", line])
        writer.writerow([])

    for tbl in ctx.tables:
        df = tbl["df"]
        unit_hint = f" ({tbl['unit_note']})" if tbl["unit_note"] else ""
        writer.writerow([f"{tbl['name']}{unit_hint}"])
        writer.writerow([str(c) for c in df.columns])
        for row_vals in df.itertuples(index=False, name=None):
            writer.writerow([
                "" if (v is None or (isinstance(v, float) and not math.isfinite(v))) else v
                for v in row_vals
            ])
        writer.writerow([])

    return buf.getvalue().encode("utf-8-sig")


# 2. Executive Summary PDF Export (ReportLab + Kaleido)

def _is_light_color(col: Any) -> bool:
    if not col or not isinstance(col, str):
        return False
    return col.strip().lower() in _LIGHT_TEXT_HEX


def _restyle_figure_for_print(fig: go.Figure) -> go.Figure:
    """Clone a dark-theme Plotly figure and restyle it for crisp white-paper PDF."""
    fig_p = go.Figure(copy.deepcopy(fig.to_dict()))
    fig_p.update_layout(
        template="plotly_white",
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#F8FAFC",
        font=dict(color="#1E293B", family="Arial, Helvetica, sans-serif", size=12),
        hoverlabel=None,
    )

    layout_dict = fig_p.layout.to_plotly_json()

    # Restyle title & legend
    if "title" in layout_dict and isinstance(layout_dict["title"], dict):
        fig_p.update_layout(title_font=dict(color="#0F172A", size=14))
    fig_p.update_layout(
        legend=dict(
            font=dict(color="#1E293B", size=10.5),
            bgcolor="rgba(255,255,255,0.88)",
            bordercolor="#E2E8F0",
        )
    )

    # Restyle all x/y axes (including secondary/subplot axes)
    for key in list(layout_dict.keys()):
        if key.startswith("xaxis") or key.startswith("yaxis"):
            ax = dict(layout_dict[key])
            ax["gridcolor"] = "#E2E8F0"
            ax["zerolinecolor"] = "#CBD5E1"
            ax["linecolor"] = "#94A3B8"
            tickfont = dict(ax.get("tickfont") or {})
            tickfont["color"] = "#334155"
            ax["tickfont"] = tickfont
            if isinstance(ax.get("title"), dict):
                tfont = dict(ax["title"].get("font") or {})
                tfont["color"] = "#0F172A"
                ax["title"] = {**ax["title"], "font": tfont}
            fig_p.update_layout(**{key: ax})

    # Restyle polar axes if present (Q8 / Q10 radar charts)
    if "polar" in layout_dict and isinstance(layout_dict["polar"], dict):
        polar = copy.deepcopy(layout_dict["polar"])
        polar["bgcolor"] = "#F8FAFC"
        for sub in ("angularaxis", "radialaxis"):
            if sub in polar and isinstance(polar[sub], dict):
                polar[sub]["gridcolor"] = "#CBD5E1"
                polar[sub]["linecolor"] = "#94A3B8"
                tf = dict(polar[sub].get("tickfont") or {})
                tf["color"] = "#334155"
                polar[sub]["tickfont"] = tf
        fig_p.update_layout(polar=polar)

    # Restyle annotations so light-on-dark labels remain readable on light paper
    if getattr(fig_p.layout, "annotations", None):
        for ann in fig_p.layout.annotations:
            fnt = getattr(ann, "font", None)
            col = getattr(fnt, "color", None) if fnt else None
            bg = getattr(ann, "bgcolor", None)
            if _is_light_color(col) and (not bg or _is_light_color(bg) or "0.0" in str(bg)):
                ann.font.color = "#1E293B"
            if bg and ("#1" in str(bg).lower() or "#2" in str(bg).lower() or "rgba(15," in str(bg) or "rgba(13," in str(bg)):
                ann.bgcolor = "rgba(241,245,249,0.92)"
                if fnt and _is_light_color(getattr(fnt, "color", None)):
                    ann.font.color = "#0F172A"

    # Restyle colorbars if present (e.g.
    for tr in fig_p.data:
        cb = getattr(tr, "colorbar", None)
        if cb is not None:
            if getattr(cb, "tickfont", None):
                cb.tickfont.color = "#334155"
            if getattr(cb, "title", None) and getattr(cb.title, "font", None):
                cb.title.font.color = "#0F172A"

    return fig_p


def _figure_to_print_png(fig: go.Figure, width: int = 900, height: int = 440) -> Optional[bytes]:
    """Render a Plotly figure to crisp print-DPI PNG bytes via Kaleido."""
    try:
        fig_p = _restyle_figure_for_print(fig)
        # Respect taller figures (like correlation matrix) while keeping aspect clean
        orig_h = getattr(fig.layout, "height", None)
        if isinstance(orig_h, (int, float)) and orig_h > 460:
            height = min(int(orig_h * 1.05), 680)
        return fig_p.to_image(format="png", width=width, height=height, scale=1.5)
    except Exception:
        return None


def _fit_text(text: str, font_name: str, font_size: float, max_width: float) -> str:
    """Truncate `text` with '...' so its rendered width never exceeds `max_width`."""
    if max_width <= 0 or stringWidth(text, font_name, font_size) <= max_width:
        return text
    ellipsis = "..."
    ell_w = stringWidth(ellipsis, font_name, font_size)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if stringWidth(text[:mid], font_name, font_size) + ell_w <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + ellipsis) if lo > 0 else ""


def _draw_page_chrome(canvas, doc, header_title: str, footer_meta: str) -> None:
    """Draw consistent executive header & footer on every A4 PDF page."""
    canvas.saveState()
    page_w, page_h = A4
    margin_x = 16 * mm
    usable_w = page_w - 2 * margin_x

    # Top accent bar + header text
    canvas.setFillColor(colors.HexColor("#0F766E"))
    canvas.rect(0, page_h - 6 * mm, page_w, 6 * mm, fill=1, stroke=0)

    left_hdr = "PAKISTAN ENERGY ANALYTICS  |  EXECUTIVE BRIEF"
    canvas.setFont("Helvetica-Bold", 7.5)
    canvas.setFillColor(colors.HexColor("#475569"))
    canvas.drawString(margin_x, page_h - 12 * mm, left_hdr)

    left_w = stringWidth(left_hdr, "Helvetica-Bold", 7.5)
    max_right_w = max(usable_w - left_w - 10 * mm, 30 * mm)
    right_hdr = _fit_text(_pdf_plain(header_title), "Helvetica", 7.5, max_right_w)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawRightString(page_w - margin_x, page_h - 12 * mm, right_hdr)

    canvas.setStrokeColor(colors.HexColor("#CBD5E1"))
    canvas.setLineWidth(0.5)
    canvas.line(margin_x, page_h - 14.5 * mm, page_w - margin_x, page_h - 14.5 * mm)

    # Footer
    canvas.line(margin_x, 14 * mm, page_w - margin_x, 14 * mm)
    page_lbl = f"Page {doc.page}"
    page_lbl_w = stringWidth(page_lbl, "Helvetica", 7.5)
    max_foot_w = max(usable_w - page_lbl_w - 10 * mm, 40 * mm)
    foot_txt = _fit_text(_pdf_plain(footer_meta), "Helvetica", 7.5, max_foot_w)
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(colors.HexColor("#64748B"))
    canvas.drawString(margin_x, 9.5 * mm, foot_txt)
    canvas.drawRightString(page_w - margin_x, 9.5 * mm, page_lbl)
    canvas.restoreState()


def build_pdf_bytes(ctx: ReportContext) -> bytes:
    """Compile a print-ready Executive Summary PDF using ReportLab & Kaleido."""
    buf = io.BytesIO()
    page_w, _ = A4
    usable_w = page_w - 32 * mm

    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    unit_str = ", ".join(f"{lbl}: {u}" for lbl, u in ctx.active_unit_items()) or "Fixed / Dimensionless"
    footer_meta = f"Generated {now_str} | Units: {unit_str} | Internal Admin Briefing"

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=19 * mm,
        bottomMargin=18 * mm,
        title=_pdf_plain(ctx.title),
        author="Pakistan National Energy Analytics Platform",
    )

    base_styles = getSampleStyleSheet()
    s_banner_title = ParagraphStyle(
        "BannerTitle", parent=base_styles["Title"],
        fontName="Helvetica-Bold", fontSize=16, leading=20,
        textColor=colors.white, spaceAfter=4, alignment=0,
    )
    s_banner_sub = ParagraphStyle(
        "BannerSub", parent=base_styles["Normal"],
        fontName="Helvetica", fontSize=9.5, leading=13,
        textColor=colors.HexColor("#CBD5E1"), spaceAfter=0,
    )
    s_section = ParagraphStyle(
        "ExecSection", parent=base_styles["Heading2"],
        fontName="Helvetica-Bold", fontSize=11.5, leading=15,
        textColor=colors.HexColor("#0F172A"), spaceBefore=10, spaceAfter=5,
    )
    s_chart_title = ParagraphStyle(
        "ChartTitle", parent=base_styles["Heading3"],
        fontName="Helvetica-Bold", fontSize=10.5, leading=13.5,
        textColor=colors.HexColor("#0F172A"), spaceBefore=6, spaceAfter=2,
    )
    s_caption = ParagraphStyle(
        "ChartCap", parent=base_styles["Normal"],
        fontName="Helvetica", fontSize=8.5, leading=11.5,
        textColor=colors.HexColor("#475569"), spaceAfter=4,
    )
    s_body = ParagraphStyle(
        "ExecBody", parent=base_styles["Normal"],
        fontName="Helvetica", fontSize=9, leading=12.5,
        textColor=colors.HexColor("#1E293B"),
    )
    s_meta_lbl = ParagraphStyle(
        "MetaLbl", parent=base_styles["Normal"],
        fontName="Helvetica-Bold", fontSize=8.5, leading=11,
        textColor=colors.HexColor("#334155"),
    )

    story: List[Any] = []

    # 1. Executive Header Card
    banner_tbl = Table(
        [[Paragraph(_pdf_para(ctx.title), s_banner_title)],
         [Paragraph(_pdf_para(ctx.subtitle or "National Energy Analytics Executive Summary"), s_banner_sub)]],
        colWidths=[usable_w],
    )
    banner_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0F172A")),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (0, 0), 10),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 10),
    ]))
    story.append(banner_tbl)
    story.append(Spacer(1, 5))

    # Active Filter & Unit Metadata Strip
    filter_parts = []
    if ctx.year_filter:
        filter_parts.append(f"Global Years: {ctx.year_filter[0]}-{ctx.year_filter[1]}")
    for k, v in ctx.filters.items():
        filter_parts.append(f"{k}: {v}")
    filter_str = " | ".join(filter_parts) if filter_parts else "Default dashboard settings"

    meta_tbl = Table(
        [
            [Paragraph("<b>Generated:</b>", s_meta_lbl), Paragraph(_pdf_para(now_str), s_body),
             Paragraph("<b>Active Units:</b>", s_meta_lbl), Paragraph(_pdf_para(unit_str), s_body)],
            [Paragraph("<b>Active Filters:</b>", s_meta_lbl), Paragraph(_pdf_para(filter_str), s_body), "", ""],
        ],
        colWidths=[24 * mm, 56 * mm, 25 * mm, usable_w - 105 * mm],
    )
    meta_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F5F9")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("SPAN", (1, 1), (3, 1)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(meta_tbl)

    # 2. Key Performance Indicators
    if ctx.kpis:
        story.append(Paragraph("Key Performance Indicators", s_section))
        kpi_rows = [[
            Paragraph("<b>Indicator</b>", ParagraphStyle("kh", parent=s_body, textColor=colors.white, fontName="Helvetica-Bold")),
            Paragraph("<b>Value</b>", ParagraphStyle("kh2", parent=s_body, textColor=colors.white, fontName="Helvetica-Bold")),
            Paragraph("<b>Unit</b>", ParagraphStyle("kh3", parent=s_body, textColor=colors.white, fontName="Helvetica-Bold")),
            Paragraph("<b>Context / Delta</b>", ParagraphStyle("kh4", parent=s_body, textColor=colors.white, fontName="Helvetica-Bold")),
        ]]
        for kpi in ctx.kpis:
            kpi_rows.append([
                Paragraph(_pdf_para(kpi["label"]), s_body),
                Paragraph(f"<b>{_pdf_para(kpi['value'])}</b>", s_body),
                Paragraph(_pdf_para(kpi["unit"] or "-"), s_body),
                Paragraph(_pdf_para(kpi["note"] or "-"), s_body),
            ])
        kpi_tbl = Table(
            kpi_rows,
            colWidths=[usable_w * 0.34, usable_w * 0.16, usable_w * 0.18, usable_w * 0.32],
            repeatRows=1,
        )
        kpi_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F766E")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(kpi_tbl)

    # 3. Policy Insights & Takeaways
    if ctx.insights:
        story.append(Paragraph("Policy Insights & Executive Takeaways", s_section))
        insight_rows = [
            [Paragraph(f"<b>&#8226;</b>  {_pdf_para(line)}", s_body)]
            for line in ctx.insights
        ]
        ins_tbl = Table(insight_rows, colWidths=[usable_w])
        ins_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ECFDF5")),
            ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor("#0F766E")),
            ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#A7F3D0")),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(ins_tbl)

    # 4. Active Analytical Charts (via Kaleido)
    if ctx.charts:
        story.append(Paragraph("Analytical Visualisations", s_section))
        for ch in ctx.charts:
            png_bytes = _figure_to_print_png(ch["fig"])
            if not png_bytes:
                continue
            from PIL import Image as PILImage
            with PILImage.open(io.BytesIO(png_bytes)) as pim:
                pw, ph = pim.size
            img_w = usable_w
            img_h = min(img_w * (ph / max(pw, 1)), 96 * mm)
            img_w = img_h * (pw / max(ph, 1))
            rl_img = RLImage(io.BytesIO(png_bytes), width=img_w, height=img_h)

            block: List[Any] = [Paragraph(_pdf_para(ch["title"]), s_chart_title)]
            if ch["caption"]:
                block.append(Paragraph(_pdf_para(ch["caption"]), s_caption))
            block.append(rl_img)
            block.append(Spacer(1, 5))
            story.append(KeepTogether(block))

    # 5. Complete Supporting Data Tables
    if ctx.tables:
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CBD5E1"), spaceBefore=4, spaceAfter=4))
        hdr_style = ParagraphStyle("th", parent=s_body, fontSize=7.2, leading=9.2, textColor=colors.white, fontName="Helvetica-Bold")
        cell_style = ParagraphStyle("td", parent=s_body, fontSize=7.2, leading=9.2)
        max_cols_per_block = 7

        for tbl in ctx.tables:
            df = tbl["df"]
            unit_hint = f" ({tbl['unit_note']})" if tbl["unit_note"] else ""
            story.append(Paragraph(
                _pdf_para(f"{tbl['name']}{unit_hint}"),
                s_section,
            ))

            all_cols = list(df.columns)
            if len(all_cols) <= max_cols_per_block:
                col_chunks = [all_cols]
            else:
                anchor_col = all_cols[0]
                rest_cols = all_cols[1:]
                step = max_cols_per_block - 1
                col_chunks = [[anchor_col] + rest_cols[i:i + step] for i in range(0, len(rest_cols), step)]

            for chunk_idx, cols in enumerate(col_chunks):
                if len(col_chunks) > 1:
                    story.append(Paragraph(
                        _pdf_para(f"Part {chunk_idx + 1} of {len(col_chunks)}"),
                        s_caption,
                    ))
                sub_df = df[cols]
                tbl_rows = [[Paragraph(_pdf_para(str(c)), hdr_style) for c in sub_df.columns]]
                for row_vals in sub_df.itertuples(index=False, name=None):
                    formatted_row = []
                    for v in row_vals:
                        if isinstance(v, float):
                            txt = "-" if not math.isfinite(v) else (f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.2f}")
                        elif v is None:
                            txt = "-"
                        else:
                            txt = str(v)
                        formatted_row.append(Paragraph(_pdf_para(txt), cell_style))
                    tbl_rows.append(formatted_row)

                col_w = usable_w / max(len(sub_df.columns), 1)
                data_tbl = Table(tbl_rows, colWidths=[col_w] * len(sub_df.columns), repeatRows=1)
                data_tbl.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]))
                story.append(data_tbl)
                story.append(Spacer(1, 6))

    on_page = lambda c, d: _draw_page_chrome(c, d, ctx.title, footer_meta)  # noqa: E731
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


# 3. Shared Streamlit Export Bar UI (neat buttons only, zero extra text)

_EXPORT_CSS = """
<style>
.st-key-export_bar_row {
    margin-top: 12px;
    margin-bottom: 4px;
}
.st-key-export_bar_row div.stDownloadButton {
    width: auto !important;
    display: inline-block !important;
    margin: 0 !important;
    padding: 0 !important;
}
.st-key-export_bar_row div.stDownloadButton > button,
.st-key-export_bar_row [data-testid="stBaseButton-secondary"] {
    width: auto !important;
    min-width: 112px !important;
    height: 34px !important;
    min-height: 34px !important;
    max-height: 34px !important;
    margin: 0 !important;
    padding: 0 16px !important;
    border-radius: 6px !important;
    background: transparent !important;
    color: #E2E8F0 !important;
    border: 1px solid rgba(148, 163, 184, 0.35) !important;
    box-shadow: none !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    box-sizing: border-box !important;
    transition: all 0.2s ease !important;
}
.st-key-export_bar_row div.stDownloadButton > button:hover,
.st-key-export_bar_row [data-testid="stBaseButton-secondary"]:hover {
    background: rgba(255, 255, 255, 0.08) !important;
    border-color: rgba(226, 232, 240, 0.65) !important;
    color: #FFFFFF !important;
    box-shadow: none !important;
    transform: translateY(-1px) !important;
}
.st-key-export_bar_row .stDownloadButton > button div[data-testid="stMarkdownContainer"] {
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    margin: 0 !important;
    padding: 0 !important;
}
.st-key-export_bar_row .stDownloadButton > button p {
    color: #E2E8F0 !important;
    font-size: 12.5px !important;
    font-weight: 600 !important;
    line-height: 1.2 !important;
    margin: 0 !important;
    padding: 0 !important;
    letter-spacing: 0.2px !important;
    white-space: nowrap !important;
}
.st-key-export_bar_row .stDownloadButton > button:hover p {
    color: #FFFFFF !important;
}
</style>
"""


@st.cache_data(ttl=900, max_entries=24, show_spinner=False)
def _build_pdf_cached(sig: str, _ctx: ReportContext) -> bytes:
    """Cache compiled PDF bytes per dashboard/filter/unit signature."""
    return build_pdf_bytes(_ctx)


def render_export_bar() -> None:
    """Render a compact, single-click transparent Export PDF button."""
    ctx = get_report_context()
    if ctx is None or ctx.dashboard_key not in REPORTABLE_KEYS:
        return
    if not (ctx.tables or ctx.charts or ctx.kpis):
        return

    st.markdown(_EXPORT_CSS, unsafe_allow_html=True)

    sig = ctx.signature()
    stamp = dt.datetime.now().strftime("%Y%m%d")
    slug = _safe_slug(ctx.dashboard_key)
    pdf_bytes = _build_pdf_cached(sig, ctx)

    with st.container(key="export_bar_row"):
        st.download_button(
            label="Export PDF",
            data=pdf_bytes,
            file_name=f"{slug}_report_{stamp}.pdf",
            mime="application/pdf",
            key=f"dl_pdf_{slug}",
            use_container_width=False,
            type="secondary",
        )
