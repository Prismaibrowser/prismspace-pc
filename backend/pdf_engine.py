# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Deterministic Editorial PDF Generation, Vector Charts & Quality Inspection Engine
================================================================================
Generates publication-grade PDF documents via ReportLab Platypus across 5 clean
templates (`minimal_editorial`, `academic`, `business_report`, `technical_docs`,
`modern_report`), renders vector charts & diagrams strictly from real data, injects
audited inline citations + references, and inspects every rendered page with
`pypdf` + `pypdfium2` + `Pillow` for clipping, blank pages, or overflow.
"""

from __future__ import annotations

import base64
import html
import io
import pathlib
import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

PdfTemplateName = Literal[
    "minimal_editorial",
    "academic",
    "business_report",
    "technical_docs",
    "modern_report",
]


class PdfKpiItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str
    value: str
    delta: str = ""


class PdfTableSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    caption: str = ""
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    footnote: str = ""


class PdfChartSeries(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = "Series"
    values: list[float] = Field(default_factory=list)


class PdfChartSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    chart_type: Literal["bar", "line", "pie", "comparison_bar"] = "bar"
    title: str = "Chart"
    categories: list[str] = Field(default_factory=list)
    series: list[PdfChartSeries] = Field(default_factory=list)
    unit: str = ""
    caption: str = ""
    source_ids: list[str] = Field(default_factory=list)


class PdfDiagramNode(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str
    sublabel: str = ""


class PdfDiagramSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str = ""
    nodes: list[PdfDiagramNode] = Field(default_factory=list)
    caption: str = ""


class PdfCodeBlockSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    language: str = "text"
    code: str = ""
    caption: str = ""


class PdfSectionSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    heading: str
    level: int = Field(default=1, ge=1, le=3)
    paragraphs: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    callout: str = ""
    table: Optional[PdfTableSpec] = None
    chart: Optional[PdfChartSpec] = None
    diagram: Optional[PdfDiagramSpec] = None
    code_block: Optional[PdfCodeBlockSpec] = None
    source_ids: list[str] = Field(default_factory=list)


class PdfReferenceSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    source_id: str
    title: str
    url: str
    domain: str = ""
    author: Optional[str] = None
    organization: Optional[str] = None
    publication_date: Optional[str] = None
    access_date: Optional[str] = None
    source_type: str = "secondary"
    verification_status: str = "verified"


class PdfDocumentSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str
    subtitle: str = ""
    author: str = "PrismSpace Document Intelligence"
    date_label: str = Field(default_factory=lambda: datetime.now(timezone.utc).strftime("%B %d, %Y"))
    document_type: str = "technical_report"
    template: PdfTemplateName = "modern_report"
    executive_summary: str = ""
    kpis: list[PdfKpiItem] = Field(default_factory=list)
    sections: list[PdfSectionSpec] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    references: list[PdfReferenceSpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Template Design Tokens (Clean Editorial Typography & Restrained Palettes)
# ---------------------------------------------------------------------------

_TEMPLATE_TOKENS: dict[str, dict[str, Any]] = {
    "minimal_editorial": {
        "primary": colors.HexColor("#111827"),
        "accent": colors.HexColor("#0F766E"),
        "muted": colors.HexColor("#4B5563"),
        "rule": colors.HexColor("#E5E7EB"),
        "tint": colors.HexColor("#F8FAFC"),
        "table_head_bg": colors.HexColor("#F1F5F9"),
        "table_head_fg": colors.HexColor("#0F172A"),
        "font_body": "Helvetica",
        "font_head": "Helvetica-Bold",
        "series_colors": ["#0F766E", "#334155", "#0284C7", "#64748B"],
    },
    "academic": {
        "primary": colors.HexColor("#0F172A"),
        "accent": colors.HexColor("#1E3A8A"),
        "muted": colors.HexColor("#475569"),
        "rule": colors.HexColor("#CBD5E1"),
        "tint": colors.HexColor("#F8FAFC"),
        "table_head_bg": colors.HexColor("#1E293B"),
        "table_head_fg": colors.white,
        "font_body": "Times-Roman",
        "font_head": "Times-Bold",
        "series_colors": ["#1E3A8A", "#0F766E", "#475569", "#B45309"],
    },
    "business_report": {
        "primary": colors.HexColor("#0F172A"),
        "accent": colors.HexColor("#059669"),
        "muted": colors.HexColor("#475569"),
        "rule": colors.HexColor("#E2E8F0"),
        "tint": colors.HexColor("#F1F5F9"),
        "table_head_bg": colors.HexColor("#0F172A"),
        "table_head_fg": colors.white,
        "font_body": "Helvetica",
        "font_head": "Helvetica-Bold",
        "series_colors": ["#059669", "#0F172A", "#0284C7", "#D97706"],
    },
    "technical_docs": {
        "primary": colors.HexColor("#090C12"),
        "accent": colors.HexColor("#047857"),
        "muted": colors.HexColor("#334155"),
        "rule": colors.HexColor("#CBD5E1"),
        "tint": colors.HexColor("#F8FAFC"),
        "table_head_bg": colors.HexColor("#0F172A"),
        "table_head_fg": colors.white,
        "font_body": "Helvetica",
        "font_head": "Helvetica-Bold",
        "series_colors": ["#047857", "#0369A1", "#334155", "#6D28D9"],
    },
    "modern_report": {
        "primary": colors.HexColor("#0B1220"),
        "accent": colors.HexColor("#059669"),
        "muted": colors.HexColor("#475569"),
        "rule": colors.HexColor("#E2E8F0"),
        "tint": colors.HexColor("#F8FAFC"),
        "table_head_bg": colors.HexColor("#111827"),
        "table_head_fg": colors.white,
        "font_body": "Helvetica",
        "font_head": "Helvetica-Bold",
        "series_colors": ["#059669", "#2563EB", "#334155", "#D97706"],
    },
}


def select_pdf_template(objective: str, requested_template: Optional[str] = None) -> PdfTemplateName:
    if requested_template in _TEMPLATE_TOKENS:
        return requested_template  # type: ignore[return-value]
    low = (objective or "").lower()
    if any(k in low for k in ("research paper", "academic", "literature review", "thesis", "journal", "study guide")):
        return "academic"
    if any(k in low for k in ("technical", "architecture", "specification", "api doc", "engineering", "system doc")):
        return "technical_docs"
    if any(k in low for k in ("executive", "business report", "kpi", "revenue", "financial", "proposal", "invoice", "quarterly")):
        return "business_report"
    if any(k in low for k in ("minimal", "essay", "memo", "brief", "notes")):
        return "minimal_editorial"
    return "modern_report"


# ---------------------------------------------------------------------------
# Custom Canvas for Total Page Numbers & Clean Running Header/Footer
# ---------------------------------------------------------------------------

class _NumberedCanvas(canvas.Canvas):
    def __init__(self, *args: Any, header_title: str = "", accent_color: Any = None, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []
        self._header_title = header_title[:72]
        self._accent_color = accent_color or colors.HexColor("#059669")

    def showPage(self) -> None:
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total)
            super().showPage()
        super().save()

    def _draw_chrome(self, total_pages: int) -> None:
        page_num = self._pageNumber
        width, height = LETTER
        margin = 0.72 * inch

        self.saveState()
        # Running header on pages 2+
        if page_num > 1 and self._header_title:
            self.setStrokeColor(colors.HexColor("#E2E8F0"))
            self.setLineWidth(0.5)
            self.line(margin, height - 0.52 * inch, width - margin, height - 0.52 * inch)
            self.setFont("Helvetica", 8)
            self.setFillColor(colors.HexColor("#64748B"))
            self.drawString(margin, height - 0.44 * inch, self._header_title)
            self.drawRightString(width - margin, height - 0.44 * inch, "Evidence-Grounded Report")

        # Running footer on every page
        self.setStrokeColor(colors.HexColor("#E2E8F0"))
        self.setLineWidth(0.5)
        self.line(margin, 0.54 * inch, width - margin, 0.54 * inch)
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))
        self.drawString(margin, 0.39 * inch, "PrismSpace Document Intelligence")
        self.drawRightString(width - margin, 0.39 * inch, f"Page {page_num} of {total_pages}")
        self.restoreState()


def _inline_markup(text: str, *, accent_hex: str = "#059669") -> str:
    """Convert minimal markdown emphasis and [S#] citations into safe ReportLab XML markup."""
    escaped = html.escape(text or "")
    # **bold** -> <b>bold</b>
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
    # `code` -> <font name="Courier">code</font>
    escaped = re.sub(r"`([^`]+)`", r'<font name="Courier" size="9">\1</font>', escaped)
    # [S1], [S2] citations highlighted crisply
    escaped = re.sub(
        r"\[(S\d+(?:,\s*S\d+)*)\]",
        rf'<font color="{accent_hex}"><b>[\1]</b></font>',
        escaped,
    )
    return escaped


def _build_chart_drawing(chart: PdfChartSpec, tokens: dict[str, Any], content_width: float) -> Optional[Drawing]:
    """Render a deterministic vector chart from real numeric data."""
    valid_series = [s for s in chart.series if s.values]
    if not valid_series or not chart.categories:
        return None

    palette = [colors.HexColor(c) for c in tokens["series_colors"]]
    d_w = min(content_width, 460.0)
    d_h = 205.0
    d = Drawing(d_w, d_h)
    d.add(Rect(0, 0, d_w, d_h, fillColor=colors.HexColor("#FAFAFA"), strokeColor=colors.HexColor("#E2E8F0"), strokeWidth=0.6))
    d.add(String(14, d_h - 18, chart.title[:68], fontName="Helvetica-Bold", fontSize=9.5, fillColor=tokens["primary"]))
    if chart.unit:
        d.add(String(d_w - 14, d_h - 18, f"Unit: {chart.unit}", textAnchor="end", fontName="Helvetica", fontSize=8, fillColor=tokens["muted"]))

    cats = [c[:16] for c in chart.categories[:8]]
    n_cats = len(cats)
    data = [list(s.values[:n_cats]) + [0.0] * max(0, n_cats - len(s.values)) for s in valid_series[:4]]

    if chart.chart_type == "pie":
        pie = Pie()
        pie.x = d_w * 0.22
        pie.y = 22
        pie.width = 130
        pie.height = 130
        pie.data = [max(0.0, float(v)) for v in data[0]]
        pie.labels = cats
        pie.slices.strokeWidth = 0.6
        pie.slices.strokeColor = colors.white
        for idx in range(len(cats)):
            pie.slices[idx].fillColor = palette[idx % len(palette)]
        d.add(pie)
        # Compact right-side legend
        for idx, c_label in enumerate(cats[:6]):
            ly = d_h - 46 - idx * 18
            d.add(Rect(d_w * 0.62, ly, 9, 9, fillColor=palette[idx % len(palette)], strokeWidth=0))
            val = data[0][idx]
            d.add(String(d_w * 0.62 + 14, ly + 1, f"{c_label}: {val:g}", fontName="Helvetica", fontSize=8, fillColor=tokens["primary"]))
        return d

    if chart.chart_type == "line":
        lc = HorizontalLineChart()
        lc.x = 46
        lc.y = 34
        lc.width = d_w - 72
        lc.height = d_h - 68
        lc.data = data
        lc.categoryAxis.categoryNames = cats
        lc.categoryAxis.labels.fontSize = 7.5
        lc.valueAxis.labels.fontSize = 7.5
        lc.valueAxis.visibleGrid = 1
        lc.valueAxis.gridStrokeColor = colors.HexColor("#E5E7EB")
        for idx in range(len(data)):
            lc.lines[idx].strokeColor = palette[idx % len(palette)]
            lc.lines[idx].strokeWidth = 1.8
        d.add(lc)
    else:
        bc = VerticalBarChart()
        bc.x = 46
        bc.y = 34
        bc.width = d_w - 72
        bc.height = d_h - 68
        bc.data = data
        bc.categoryAxis.categoryNames = cats
        bc.categoryAxis.labels.fontSize = 7.5
        bc.valueAxis.valueMin = 0
        bc.valueAxis.labels.fontSize = 7.5
        bc.valueAxis.visibleGrid = 1
        bc.valueAxis.gridStrokeColor = colors.HexColor("#E5E7EB")
        bc.groupSpacing = 12
        bc.barSpacing = 2
        for idx in range(len(data)):
            bc.bars[idx].fillColor = palette[idx % len(palette)]
            bc.bars[idx].strokeWidth = 0
        d.add(bc)

    # Compact legend strip at bottom
    lx = 46
    for idx, s in enumerate(valid_series[:4]):
        d.add(Rect(lx, 10, 8, 8, fillColor=palette[idx % len(palette)], strokeWidth=0))
        d.add(String(lx + 12, 11, s.name[:22], fontName="Helvetica", fontSize=7.5, fillColor=tokens["muted"]))
        lx += 96
    return d


def _build_diagram_drawing(diagram: PdfDiagramSpec, tokens: dict[str, Any], content_width: float) -> Optional[Drawing]:
    """Render a crisp vector flow / architecture diagram."""
    nodes = diagram.nodes[:6]
    if not nodes:
        return None
    n = len(nodes)
    d_w = min(content_width, 468.0)
    d_h = 92.0
    d = Drawing(d_w, d_h)
    pad = 10.0
    gap = 14.0
    box_w = (d_w - 2 * pad - gap * (n - 1)) / n
    box_h = 46.0
    y0 = 20.0

    if diagram.title:
        d.add(String(pad, d_h - 14, diagram.title[:70], fontName="Helvetica-Bold", fontSize=9, fillColor=tokens["primary"]))

    for idx, node in enumerate(nodes):
        x0 = pad + idx * (box_w + gap)
        d.add(
            Rect(
                x0,
                y0,
                box_w,
                box_h,
                rx=4,
                ry=4,
                fillColor=colors.HexColor("#F8FAFC"),
                strokeColor=tokens["accent"] if idx == 0 or idx == n - 1 else colors.HexColor("#CBD5E1"),
                strokeWidth=1.0,
            )
        )
        d.add(
            String(
                x0 + box_w / 2,
                y0 + 27,
                node.label[:18],
                textAnchor="middle",
                fontName="Helvetica-Bold",
                fontSize=8,
                fillColor=tokens["primary"],
            )
        )
        if node.sublabel:
            d.add(
                String(
                    x0 + box_w / 2,
                    y0 + 13,
                    node.sublabel[:20],
                    textAnchor="middle",
                    fontName="Helvetica",
                    fontSize=6.8,
                    fillColor=tokens["muted"],
                )
            )
        if idx < n - 1:
            ax1 = x0 + box_w + 2
            ax2 = x0 + box_w + gap - 2
            ay = y0 + box_h / 2
            d.add(Line(ax1, ay, ax2, ay, strokeColor=tokens["accent"], strokeWidth=1.1))
    return d


def _render_pdf_bytes_once(
    spec: PdfDocumentSpec,
    *,
    font_scale: float = 1.0,
    table_pad: float = 5.5,
) -> bytes:
    tokens = _TEMPLATE_TOKENS.get(spec.template, _TEMPLATE_TOKENS["modern_report"])
    accent_hex = f"#{tokens['accent'].hexval()[2:]}"
    body_font = tokens["font_body"]
    head_font = tokens["font_head"]

    buf = io.BytesIO()
    margin = 0.72 * inch
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=0.72 * inch,
        bottomMargin=0.72 * inch,
        title=spec.title,
        author=spec.author,
    )
    content_width = LETTER[0] - 2 * margin

    styles = {
        "kicker": ParagraphStyle(
            "Kicker",
            fontName="Helvetica-Bold",
            fontSize=8.5 * font_scale,
            textColor=tokens["accent"],
            leading=11,
            spaceAfter=4,
        ),
        "title": ParagraphStyle(
            "Title",
            fontName=head_font,
            fontSize=21 * font_scale,
            textColor=tokens["primary"],
            leading=25 * font_scale,
            spaceAfter=6,
        ),
        "subtitle": ParagraphStyle(
            "Subtitle",
            fontName=body_font,
            fontSize=11 * font_scale,
            textColor=tokens["muted"],
            leading=15 * font_scale,
            spaceAfter=10,
        ),
        "meta": ParagraphStyle(
            "Meta",
            fontName="Helvetica",
            fontSize=8.5 * font_scale,
            textColor=tokens["muted"],
            leading=12,
            spaceAfter=12,
        ),
        "h1": ParagraphStyle(
            "H1",
            fontName=head_font,
            fontSize=13.5 * font_scale,
            textColor=tokens["primary"],
            leading=17.5 * font_scale,
            spaceBefore=12,
            spaceAfter=5,
            keepWithNext=True,
        ),
        "h2": ParagraphStyle(
            "H2",
            fontName=head_font,
            fontSize=11.2 * font_scale,
            textColor=tokens["accent"],
            leading=15 * font_scale,
            spaceBefore=8,
            spaceAfter=4,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "Body",
            fontName=body_font,
            fontSize=9.8 * font_scale,
            textColor=colors.HexColor("#1F2937"),
            leading=14.4 * font_scale,
            spaceAfter=6,
        ),
        "callout": ParagraphStyle(
            "Callout",
            fontName=body_font,
            fontSize=9.4 * font_scale,
            textColor=tokens["primary"],
            leading=13.8 * font_scale,
        ),
        "code": ParagraphStyle(
            "Code",
            fontName="Courier",
            fontSize=8.2 * font_scale,
            textColor=colors.HexColor("#111827"),
            leading=11.2 * font_scale,
        ),
        "caption": ParagraphStyle(
            "Caption",
            fontName="Helvetica-Oblique",
            fontSize=8.2 * font_scale,
            textColor=tokens["muted"],
            leading=11,
            spaceBefore=3,
            spaceAfter=8,
        ),
        "th": ParagraphStyle(
            "TH",
            fontName="Helvetica-Bold",
            fontSize=8.5 * font_scale,
            textColor=tokens["table_head_fg"],
            leading=11,
        ),
        "td": ParagraphStyle(
            "TD",
            fontName=body_font,
            fontSize=8.4 * font_scale,
            textColor=colors.HexColor("#1F2937"),
            leading=11.4 * font_scale,
        ),
        "ref": ParagraphStyle(
            "Ref",
            fontName="Helvetica",
            fontSize=8.3 * font_scale,
            textColor=colors.HexColor("#334155"),
            leading=11.8 * font_scale,
            leftIndent=14,
            firstLineIndent=-14,
            spaceAfter=4,
        ),
    }

    story: list[Any] = []
    # Editorial Title Header (clean top rule, zero oversized cover box)
    doc_label = spec.document_type.replace("_", " ").upper()
    story.append(Paragraph(html.escape(doc_label), styles["kicker"]))
    story.append(Paragraph(html.escape(spec.title), styles["title"]))
    if spec.subtitle:
        story.append(Paragraph(html.escape(spec.subtitle), styles["subtitle"]))
    story.append(
        Paragraph(
            html.escape(f"{spec.author}  ·  {spec.date_label}"),
            styles["meta"],
        )
    )
    story.append(HRFlowable(width="100%", thickness=1.2, color=tokens["accent"], spaceAfter=12))

    # Optional KPI strip
    if spec.kpis:
        kpi_items = spec.kpis[:4]
        col_w = content_width / len(kpi_items)
        cells = []
        for kpi in kpi_items:
            cell_html = (
                f'<font size="7.5" color="#64748B">{html.escape(kpi.label.upper())}</font><br/>'
                f'<font size="13" name="Helvetica-Bold" color="#0F172A">{html.escape(kpi.value)}</font>'
            )
            if kpi.delta:
                cell_html += f'<br/><font size="8" color="{accent_hex}">{html.escape(kpi.delta)}</font>'
            cells.append(Paragraph(cell_html, styles["td"]))
        kpi_tbl = Table([cells], colWidths=[col_w] * len(kpi_items))
        kpi_tbl.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), tokens["tint"]),
                ("BOX", (0, 0), (-1, -1), 0.6, tokens["rule"]),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, tokens["rule"]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ])
        )
        story.append(kpi_tbl)
        story.append(Spacer(1, 10))

    if spec.executive_summary:
        story.append(Paragraph("Executive Summary", styles["h1"]))
        story.append(Paragraph(_inline_markup(spec.executive_summary, accent_hex=accent_hex), styles["body"]))

    # Sections
    for sec in spec.sections:
        h_style = styles["h1"] if sec.level == 1 else styles["h2"]
        heading_block: list[Any] = [Paragraph(html.escape(sec.heading), h_style)]
        if sec.paragraphs:
            heading_block.append(
                Paragraph(_inline_markup(sec.paragraphs[0], accent_hex=accent_hex), styles["body"])
            )
            story.append(KeepTogether(heading_block))
            for para in sec.paragraphs[1:]:
                story.append(Paragraph(_inline_markup(para, accent_hex=accent_hex), styles["body"]))
        else:
            story.append(Paragraph(html.escape(sec.heading), h_style))

        if sec.bullets:
            items = [
                ListItem(Paragraph(_inline_markup(b, accent_hex=accent_hex), styles["body"]), leftIndent=12)
                for b in sec.bullets
                if (b or "").strip()
            ]
            if items:
                story.append(ListFlowable(items, bulletType="bullet", start="circle", leftIndent=14, spaceAfter=6))

        if sec.callout:
            callout_tbl = Table(
                [[Paragraph(_inline_markup(sec.callout, accent_hex=accent_hex), styles["callout"])]],
                colWidths=[content_width],
            )
            callout_tbl.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), tokens["tint"]),
                    ("LINEBEFORE", (0, 0), (0, -1), 2.5, tokens["accent"]),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ])
            )
            story.append(KeepTogether([callout_tbl, Spacer(1, 7)]))

        if sec.code_block and sec.code_block.code.strip():
            code_text = html.escape(sec.code_block.code.strip()).replace("\n", "<br/>").replace("  ", "&nbsp;&nbsp;")
            code_tbl = Table(
                [[Paragraph(code_text, styles["code"])]],
                colWidths=[content_width],
            )
            code_tbl.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F5F9")),
                    ("BOX", (0, 0), (-1, -1), 0.5, tokens["rule"]),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                    ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ])
            )
            story.append(KeepTogether([code_tbl, Spacer(1, 6)]))

        if sec.table and (sec.table.headers or sec.table.rows):
            headers = sec.table.headers[:8]
            n_cols = max(len(headers), max((len(r[:8]) for r in sec.table.rows), default=1))
            if not headers:
                headers = [f"Column {i + 1}" for i in range(n_cols)]
            t_rows: list[list[Any]] = [[Paragraph(html.escape(str(h)), styles["th"]) for h in headers]]
            for row in sec.table.rows[:40]:
                padded = (list(row) + [""] * n_cols)[:n_cols]
                t_rows.append([Paragraph(_inline_markup(str(c), accent_hex=accent_hex), styles["td"]) for c in padded])

            # Balanced proportional column widths based on max text length
            col_scores = []
            for ci in range(n_cols):
                lens = [len(str(headers[ci]))] + [len(str((r[ci] if ci < len(r) else ""))) for r in sec.table.rows[:20]]
                col_scores.append(max(6, min(38, max(lens))))
            total_score = sum(col_scores) or n_cols
            col_widths = [content_width * (s / total_score) for s in col_scores]

            pdf_tbl = Table(t_rows, colWidths=col_widths, repeatRows=1)
            tbl_style = [
                ("BACKGROUND", (0, 0), (-1, 0), tokens["table_head_bg"]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, tokens["rule"]),
                ("TOPPADDING", (0, 0), (-1, -1), table_pad),
                ("BOTTOMPADDING", (0, 0), (-1, -1), table_pad),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
            for ri in range(1, len(t_rows)):
                if ri % 2 == 0:
                    tbl_style.append(("BACKGROUND", (0, ri), (-1, ri), colors.HexColor("#F8FAFC")))
            pdf_tbl.setStyle(TableStyle(tbl_style))
            story.append(pdf_tbl)
            cap_text = sec.table.caption
            if sec.table.footnote:
                cap_text = f"{cap_text} — {sec.table.footnote}".strip(" —")
            if cap_text:
                story.append(Paragraph(html.escape(cap_text), styles["caption"]))
            else:
                story.append(Spacer(1, 6))

        if sec.diagram:
            drawing = _build_diagram_drawing(sec.diagram, tokens, content_width)
            if drawing is not None:
                block: list[Any] = [drawing]
                if sec.diagram.caption:
                    block.append(Paragraph(html.escape(sec.diagram.caption), styles["caption"]))
                else:
                    block.append(Spacer(1, 6))
                story.append(KeepTogether(block))

        if sec.chart:
            drawing = _build_chart_drawing(sec.chart, tokens, content_width)
            if drawing is not None:
                c_block: list[Any] = [drawing]
                if sec.chart.caption:
                    c_block.append(Paragraph(html.escape(sec.chart.caption), styles["caption"]))
                else:
                    c_block.append(Spacer(1, 6))
                story.append(KeepTogether(c_block))

    # Evidence Limitations & Scope Notes
    if spec.limitations:
        story.append(Paragraph("Scope & Evidence Limitations", styles["h1"]))
        lim_items = [
            ListItem(Paragraph(_inline_markup(lim, accent_hex=accent_hex), styles["body"]), leftIndent=12)
            for lim in spec.limitations[:10]
        ]
        story.append(ListFlowable(lim_items, bulletType="bullet", leftIndent=14, spaceAfter=8))

    # Audited References Section
    if spec.references:
        story.append(HRFlowable(width="100%", thickness=0.6, color=tokens["rule"], spaceBefore=6, spaceAfter=8))
        story.append(Paragraph("References & Sources", styles["h1"]))
        for ref in spec.references:
            byline = ref.author or ref.organization or ref.domain
            meta_bits = [b for b in [byline, ref.publication_date, f"accessed {ref.access_date[:10]}" if ref.access_date else None, ref.source_type] if b]
            meta_str = f" ({', '.join(meta_bits)})" if meta_bits else ""
            ref_line = (
                f'<b>[{html.escape(ref.source_id)}]</b> {html.escape(ref.title)}'
                f'{html.escape(meta_str)} — '
                f'<link href="{html.escape(ref.url)}" color="{accent_hex}">{html.escape(ref.url)}</link>'
            )
            story.append(Paragraph(ref_line, styles["ref"]))

    doc.build(
        story,
        canvasmaker=lambda *a, **kw: _NumberedCanvas(
            *a, header_title=spec.title, accent_color=tokens["accent"], **kw
        ),
    )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Post-Render PDF Quality Inspection & Raster Preview Rendering
# ---------------------------------------------------------------------------

def render_and_inspect_pdf(
    spec: PdfDocumentSpec,
    *,
    output_path: pathlib.Path,
    preview_dir: pathlib.Path,
) -> dict[str, Any]:
    """
    Build PDF bytes, inspect every rendered page programmatically + visually
    (`pypdf` + `pypdfium2` + `Pillow`), auto-repair clipping/blank anomalies once
    if detected, write final `.pdf`, and render crisp PNG preview pages.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    preview_dir.mkdir(parents=True, exist_ok=True)

    pdf_bytes = _render_pdf_bytes_once(spec)
    report = inspect_pdf_bytes(pdf_bytes)
    auto_repaired = False

    if report["clipped_pages"] or report["empty_pages"]:
        # Tighter scale/padding auto-repair pass when margin clipping or near-empty overflow occurred
        pdf_bytes = _render_pdf_bytes_once(spec, font_scale=0.93, table_pad=4.0)
        report = inspect_pdf_bytes(pdf_bytes)
        auto_repaired = True

    output_path.write_bytes(pdf_bytes)
    preview_pages = render_pdf_preview_images(pdf_bytes, preview_dir=preview_dir)

    return {
        "ok": True,
        "file_path": str(output_path),
        "file_name": output_path.name,
        "file_size": len(pdf_bytes),
        "template": spec.template,
        "page_count": report["page_count"],
        "clipped_pages": report["clipped_pages"],
        "empty_pages": report["empty_pages"],
        "auto_repaired": auto_repaired,
        "warnings": report["warnings"],
        "checks": report["checks"],
        "preview_pages": preview_pages,
    }


def inspect_pdf_bytes(pdf_bytes: bytes) -> dict[str, Any]:
    """Programmatic text + visual raster inspection of every page in a PDF."""
    from pypdf import PdfReader
    import pypdfium2 as pdfium

    reader = PdfReader(io.BytesIO(pdf_bytes))
    page_count = len(reader.pages)
    empty_pages: list[int] = []
    clipped_pages: list[int] = []
    warnings: list[str] = []

    for idx, page in enumerate(reader.pages, 1):
        txt = (page.extract_text() or "").strip()
        # Filter header/footer only content
        if len(txt) < 40 and page_count > 1:
            empty_pages.append(idx)

    pdf_doc = pdfium.PdfDocument(pdf_bytes)
    try:
        for idx in range(len(pdf_doc)):
            page = pdf_doc[idx]
            bitmap = page.render(scale=1.2)
            pil_img = bitmap.to_pil().convert("RGB")
            w, h = pil_img.size
            px = pil_img.load()
            # Check extreme left/right 8px border columns for ink clipping
            clipped = False
            for x in list(range(0, 6)) + list(range(max(0, w - 6), w)):
                dark_count = 0
                for y in range(20, h - 20, 4):
                    r, g, b = px[x, y]
                    if r < 225 or g < 225 or b < 225:
                        dark_count += 1
                if dark_count > 12:
                    clipped = True
                    break
            if clipped:
                clipped_pages.append(idx + 1)
    finally:
        pdf_doc.close()

    if empty_pages:
        warnings.append(f"Near-empty or sparse page(s) detected: {empty_pages}")
    if clipped_pages:
        warnings.append(f"Content near edge margin detected on page(s): {clipped_pages}")

    checks = [
        {"name": "PDF structure & readable pages", "passed": page_count >= 1, "detail": f"{page_count} page(s)"},
        {"name": "No empty/blank overflow pages", "passed": len(empty_pages) == 0, "detail": "All pages populated" if not empty_pages else f"Sparse: {empty_pages}"},
        {"name": "No edge clipping across margins", "passed": len(clipped_pages) == 0, "detail": "Margins verified" if not clipped_pages else f"Clipped: {clipped_pages}"},
    ]
    return {
        "page_count": page_count,
        "empty_pages": empty_pages,
        "clipped_pages": clipped_pages,
        "warnings": warnings,
        "checks": checks,
    }


def render_pdf_preview_images(
    pdf_bytes: bytes,
    *,
    preview_dir: pathlib.Path,
    max_pages: int = 24,
) -> list[dict[str, Any]]:
    """Render PDF pages cleanly to PNG files (and compact metadata) via PDFium."""
    import pypdfium2 as pdfium

    preview_dir.mkdir(parents=True, exist_ok=True)
    pages_meta: list[dict[str, Any]] = []
    pdf_doc = pdfium.PdfDocument(pdf_bytes)
    try:
        total = min(len(pdf_doc), max_pages)
        for idx in range(total):
            page = pdf_doc[idx]
            bitmap = page.render(scale=1.6)
            pil_img = bitmap.to_pil()
            img_path = preview_dir / f"page_{idx + 1}.png"
            pil_img.save(img_path, format="PNG", optimize=True)
            pages_meta.append({
                "page": idx + 1,
                "width": pil_img.width,
                "height": pil_img.height,
                "file_name": img_path.name,
            })
    finally:
        pdf_doc.close()
    return pages_meta
