"""
Investor-level reporting for new financing round scenarios.

Compares one investor's exit payouts on today's cap table ("before") with the
cap table after a hypothetical new round ("after"), and renders the comparison
as text, CSV, an SVG chart or a standalone HTML page.
"""

import csv
import difflib
import html
import io
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .core import WaterfallCalculator
from .scenario import NewRoundTerms, RoundResult, apply_new_round, fully_diluted_shares


@dataclass
class ExitRow:
    """One investor's before/after payouts at a single exit value."""
    exit_value: float
    before_payout: float
    after_payout: float
    delta: float                       # after - before
    before_by_class: Dict[str, float]  # investor's payout per class (only classes they hold)
    after_by_class: Dict[str, float]
    before_moic: Optional[float]       # payout / invested; None if invested == 0
    after_moic: Optional[float]
    before_pct: float                  # investor payout / exit_value, as a fraction (0 if exit is 0)
    after_pct: float


@dataclass
class InvestorScenario:
    """One investor's view of a new round across several exit values."""
    investor: str
    round_terms: NewRoundTerms
    round_result: RoundResult
    before_invested: float
    after_invested: float              # includes their allocation in the new round
    before_shares: int                 # investor's total shares (as-converted) before
    after_shares: int                  # after AD adjustments + new-round shares
    before_fd_pct: float               # before_shares / FD shares before, as a fraction
    after_fd_pct: float                # after_shares / FD shares after, as a fraction
    rows: List[ExitRow]


def investor_payout_by_class(calculator: WaterfallCalculator, investor: str, exit_value: float,
                             algo: str = "nash") -> Dict[str, float]:
    """Investor's payout from each class they hold: class payout * holding shares / class shares."""
    distribution = calculator.calculate_distribution(exit_value, algo)
    payouts: Dict[str, float] = {}
    for share_class in calculator.share_classes:
        for holding in _holdings_of(share_class, investor):
            fraction = holding.shares / share_class.shares if share_class.shares > 0 else 0.0
            payouts[share_class.name] = (payouts.get(share_class.name, 0.0)
                                         + distribution.get(share_class.name, 0.0) * fraction)
    return payouts


def _holdings_of(share_class, investor: str):
    if not share_class.has_investor_data():
        return []
    return [h for h in share_class.investor_holdings if h.investor_name == investor]


def build_investor_scenario(calculator: WaterfallCalculator, terms: NewRoundTerms, investor: str,
                            exit_values: List[float], algo: str = "nash") -> InvestorScenario:
    """Run the round and compare the investor's payouts before and after at each exit value."""
    if not _holds_anything(calculator, investor) and investor not in terms.allocations:
        raise ValueError(_unknown_investor_message(calculator, investor))

    result = apply_new_round(calculator, terms)
    after = result.calculator
    before_invested = investor_invested(calculator, investor)
    after_invested = investor_invested(after, investor)
    before_shares = _investor_shares(calculator, investor)
    after_shares = _investor_shares(after, investor)

    rows = [_exit_row(calculator, after, investor, exit_value, before_invested, after_invested, algo)
            for exit_value in exit_values]

    return InvestorScenario(
        investor=investor,
        round_terms=terms,
        round_result=result,
        before_invested=before_invested,
        after_invested=after_invested,
        before_shares=before_shares,
        after_shares=after_shares,
        before_fd_pct=_fraction(before_shares, fully_diluted_shares(calculator)),
        after_fd_pct=_fraction(after_shares, fully_diluted_shares(after)),
        rows=rows,
    )


def _exit_row(before: WaterfallCalculator, after: WaterfallCalculator, investor: str, exit_value: float,
              before_invested: float, after_invested: float, algo: str) -> ExitRow:
    before_by_class = investor_payout_by_class(before, investor, exit_value, algo)
    after_by_class = investor_payout_by_class(after, investor, exit_value, algo)
    before_payout = sum(before_by_class.values())
    after_payout = sum(after_by_class.values())
    return ExitRow(
        exit_value=exit_value,
        before_payout=before_payout,
        after_payout=after_payout,
        delta=after_payout - before_payout,
        before_by_class=before_by_class,
        after_by_class=after_by_class,
        before_moic=_moic(before_payout, before_invested),
        after_moic=_moic(after_payout, after_invested),
        before_pct=_fraction(before_payout, exit_value),
        after_pct=_fraction(after_payout, exit_value),
    )


def _all_holdings(calculator: WaterfallCalculator, investor: str):
    return [h for sc in calculator.share_classes for h in _holdings_of(sc, investor)]


def _holds_anything(calculator: WaterfallCalculator, investor: str) -> bool:
    return bool(_all_holdings(calculator, investor))


def _investor_shares(calculator: WaterfallCalculator, investor: str) -> int:
    return sum(h.shares for h in _all_holdings(calculator, investor))


def investor_invested(calculator: WaterfallCalculator, investor: str) -> float:
    """Sum of `invested` over all of the investor's holdings."""
    return sum(h.invested for h in _all_holdings(calculator, investor))


def investor_names(calculator: WaterfallCalculator) -> List[str]:
    """Distinct investor names in the cap table, in first-seen order."""
    names: List[str] = []
    for share_class in calculator.share_classes:
        if share_class.has_investor_data():
            for holding in share_class.investor_holdings:
                if holding.investor_name not in names:
                    names.append(holding.investor_name)
    return names


def _unknown_investor_message(calculator: WaterfallCalculator, investor: str) -> str:
    message = f"Investor {investor!r} holds no shares in the cap table and has no allocation in the round"
    names = investor_names(calculator)
    if not names:
        return message + " (the cap table has no investor-level data)"
    matches = difflib.get_close_matches(investor, names, n=3, cutoff=0.6)
    if matches:
        return message + ". Did you mean: " + ", ".join(repr(m) for m in matches) + "?"
    return message


def _moic(payout: float, invested: float) -> Optional[float]:
    return payout / invested if invested > 0 else None


def _fraction(part: float, whole: float) -> float:
    return part / whole if whole else 0.0


NA = "n/a"


def format_money(value: float) -> str:
    """$12.35M at or above one million, $950.0K below it, with a leading minus for negatives."""
    sign = "-" if value < 0 else ""
    amount = abs(value)
    if amount >= 1_000_000:
        return f"{sign}${amount / 1_000_000:,.2f}M"
    return f"{sign}${amount / 1_000:,.1f}K"


def format_price(value: float) -> str:
    return f"${value:,.4f}"


def format_pct(fraction: float) -> str:
    return f"{fraction * 100:.2f}%"


def format_moic(moic: Optional[float]) -> str:
    return NA if moic is None else f"{moic:.2f}x"


def format_delta_pct(row: ExitRow) -> str:
    if row.before_payout == 0:
        return NA
    return f"{row.delta / row.before_payout * 100:+.1f}%"


def header_items(s: InvestorScenario) -> List[Tuple[str, str]]:
    """Label/value pairs describing the investor and the round, shared by text and HTML."""
    terms = s.round_terms
    result = s.round_result
    allocation = terms.allocations.get(s.investor, 0.0)
    return [
        ("Investor", s.investor),
        ("Round", terms.class_name),
        ("Amount", format_money(terms.amount)),
        ("Price/share", format_price(result.price)),
        ("Pre-money", format_money(result.price * result.pre_money_fd_shares)),
        ("Post-money", format_money(result.post_money)),
        ("New shares", f"{result.new_shares:,}"),
        ("Seniority", _seniority_label(s)),
        ("Terms", _terms_label(terms)),
        ("Investor allocation", format_money(allocation)),
        ("Invested before / after", f"{format_money(s.before_invested)} / {format_money(s.after_invested)}"),
        ("Shares before / after", f"{s.before_shares:,} / {s.after_shares:,}"),
        ("FD ownership before / after", f"{format_pct(s.before_fd_pct)} / {format_pct(s.after_fd_pct)}"),
    ]


def _seniority_label(s: InvestorScenario) -> str:
    new_class = next(sc for sc in s.round_result.calculator.share_classes
                     if sc.name == s.round_terms.class_name)
    if s.round_terms.seniority is None:
        return f"{new_class.priority} (senior to all)"
    return str(new_class.priority)


def _terms_label(terms: NewRoundTerms) -> str:
    kind = "participating" if terms.participating else "non-participating"
    label = f"{terms.preference_multiple:g}x {kind}"
    if terms.participating and terms.participation_cap:
        label += f", cap {terms.participation_cap:g}x"
    return label + f", anti-dilution {terms.anti_dilution_type.value}"


AD_HEADERS = ["Class", "Type", "CP before", "CP after", "Shares before", "Shares after"]
MAIN_HEADERS = ["Exit Value", "Before", "After", "\u0394", "\u0394%",
                "MOIC before", "MOIC after", "% of exit after"]


def ad_rows(s: InvestorScenario) -> List[List[str]]:
    return [[a.class_name, a.ad_type.value, format_price(a.original_price), format_price(a.adjusted_price),
             f"{a.shares_before:,}", f"{a.shares_after:,}"]
            for a in s.round_result.adjustments]


def main_rows(s: InvestorScenario) -> List[List[str]]:
    return [[format_money(r.exit_value), format_money(r.before_payout), format_money(r.after_payout),
             format_money(r.delta), format_delta_pct(r), format_moic(r.before_moic),
             format_moic(r.after_moic), format_pct(r.after_pct)]
            for r in s.rows]


def class_headers(s: InvestorScenario) -> List[str]:
    return ["Exit Value"] + after_classes(s)


def class_rows(s: InvestorScenario) -> List[List[str]]:
    classes = after_classes(s)
    return [[format_money(r.exit_value)] + [format_money(r.after_by_class.get(name, 0.0)) for name in classes]
            for r in s.rows]


def text_table(headers: Sequence[str], rows: Sequence[Sequence[str]], left_columns: int = 1) -> List[str]:
    """Fixed-width table: every cell padded to its column width, columns two spaces apart."""
    widths = [max(len(cell) for cell in column) for column in zip(headers, *rows)]

    def line(cells):
        return "  ".join(cell.ljust(width) if i < left_columns else cell.rjust(width)
                         for i, (cell, width) in enumerate(zip(cells, widths)))

    return [line(headers), "  ".join("-" * width for width in widths)] + [line(row) for row in rows]


def render_text(s: InvestorScenario) -> str:
    """Plain-text report: round summary, anti-dilution adjustments, payout and per-class tables."""
    items = header_items(s)
    label_width = max(len(label) for label, _ in items)
    lines = [f"New Round Scenario: {s.investor}", "=" * (20 + len(s.investor)), ""]
    lines += [f"{label + ':':<{label_width + 1}}  {value}" for label, value in items]
    lines.append("")
    adjustments = ad_rows(s)
    if adjustments:
        lines += ["Anti-dilution adjustments"] + text_table(AD_HEADERS, adjustments, left_columns=2)
    else:
        lines.append("Anti-dilution adjustments: none")
    lines += ["", f"Payout to {s.investor}"] + text_table(MAIN_HEADERS, main_rows(s))
    lines += ["", "After-round payout by class"] + text_table(class_headers(s), class_rows(s))
    return "\n".join(lines) + "\n"


CSV_FIELDS = ["exit_value", "before_payout", "after_payout", "delta",
              "before_moic", "after_moic", "before_pct", "after_pct"]


def render_csv(s: InvestorScenario) -> str:
    """One row per exit value with raw numbers; a MOIC of None is written as an empty cell."""
    classes = after_classes(s)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_FIELDS + [f"after:{name}" for name in classes])
    for row in s.rows:
        writer.writerow([
            row.exit_value, row.before_payout, row.after_payout, row.delta,
            _blank_if_none(row.before_moic), _blank_if_none(row.after_moic),
            row.before_pct, row.after_pct,
        ] + [row.after_by_class.get(name, 0.0) for name in classes])
    return buffer.getvalue()


def after_classes(s: InvestorScenario) -> List[str]:
    """Classes the investor holds after the round, in cap-table order."""
    return investor_classes(s.round_result.calculator, s.investor)


def investor_classes(calculator: WaterfallCalculator, investor: str) -> List[str]:
    """Names of the classes in which the investor has a holding, in cap-table order."""
    return [sc.name for sc in calculator.share_classes if _holdings_of(sc, investor)]


def _blank_if_none(value: Optional[float]):
    return "" if value is None else value


SVG_NS = "http://www.w3.org/2000/svg"
SERIES_COLORS = {"Before": "#8a8f98", "After": "#2563eb"}
_MARGIN_LEFT, _MARGIN_RIGHT, _MARGIN_TOP, _MARGIN_BOTTOM = 80, 30, 60, 60
_Y_TICKS = 5


def format_axis_money(value: float) -> str:
    """Axis tick label in millions, e.g. $25M or $2.5M."""
    return f"${value / 1_000_000:,.6g}M"


def _nice_step(raw: float) -> float:
    magnitude = 10 ** math.floor(math.log10(raw))
    return next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)


def render_svg(s: InvestorScenario, width: int = 800, height: int = 450) -> str:
    """Standalone SVG line chart of the investor's payout before and after the round."""
    plot_w = width - _MARGIN_LEFT - _MARGIN_RIGHT
    plot_h = height - _MARGIN_TOP - _MARGIN_BOTTOM
    exits = [r.exit_value for r in s.rows]
    x_min, x_max = (min(exits), max(exits)) if exits else (0.0, 0.0)
    peak = max([r.before_payout for r in s.rows] + [r.after_payout for r in s.rows] + [0.0])
    y_step = _nice_step(peak / _Y_TICKS) if peak > 0 else 1_000_000 / _Y_TICKS
    y_max = y_step * math.ceil(peak / y_step) if peak > 0 else y_step * _Y_TICKS

    def x_of(value: float) -> float:
        if x_max == x_min:
            return _MARGIN_LEFT + plot_w / 2
        return _MARGIN_LEFT + (value - x_min) / (x_max - x_min) * plot_w

    def y_of(value: float) -> float:
        return _MARGIN_TOP + plot_h - value / y_max * plot_h

    bottom = _MARGIN_TOP + plot_h
    title = f"Payout to {s.investor}: before vs after {s.round_terms.class_name}"
    parts = [
        f'<svg xmlns="{SVG_NS}" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'font-family="sans-serif" font-size="12">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{width / 2:.1f}" y="24" text-anchor="middle" font-size="15" '
        f'font-weight="bold">{html.escape(title)}</text>',
    ]
    for i in range(int(round(y_max / y_step)) + 1):
        value = i * y_step
        y = y_of(value)
        parts.append(f'<line x1="{_MARGIN_LEFT}" y1="{y:.1f}" x2="{_MARGIN_LEFT + plot_w}" y2="{y:.1f}" '
                     f'stroke="#e5e7eb"/>')
        parts.append(f'<text x="{_MARGIN_LEFT - 8}" y="{y + 4:.1f}" text-anchor="end">'
                     f'{format_axis_money(value)}</text>')
    for value in sorted(set(exits)):
        x = x_of(value)
        parts.append(f'<line x1="{x:.1f}" y1="{bottom}" x2="{x:.1f}" y2="{bottom + 5}" stroke="#374151"/>')
        parts.append(f'<text x="{x:.1f}" y="{bottom + 20}" text-anchor="middle">'
                     f'{format_axis_money(value)}</text>')
    parts += [
        f'<line x1="{_MARGIN_LEFT}" y1="{bottom}" x2="{_MARGIN_LEFT + plot_w}" y2="{bottom}" stroke="#374151"/>',
        f'<line x1="{_MARGIN_LEFT}" y1="{_MARGIN_TOP}" x2="{_MARGIN_LEFT}" y2="{bottom}" stroke="#374151"/>',
        f'<text x="{_MARGIN_LEFT + plot_w / 2:.1f}" y="{height - 15}" text-anchor="middle">Exit value</text>',
        f'<text x="18" y="{_MARGIN_TOP + plot_h / 2:.1f}" text-anchor="middle" '
        f'transform="rotate(-90 18 {_MARGIN_TOP + plot_h / 2:.1f})">Investor payout</text>',
    ]
    rows = sorted(s.rows, key=lambda r: r.exit_value)
    exits = [r.exit_value for r in rows]
    series = {"Before": [r.before_payout for r in rows], "After": [r.after_payout for r in rows]}
    for name, payouts in series.items():
        color = SERIES_COLORS[name]
        points = " ".join(f"{x_of(e):.1f},{y_of(p):.1f}" for e, p in zip(exits, payouts))
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{points}"/>')
        parts += [f'<circle cx="{x_of(e):.1f}" cy="{y_of(p):.1f}" r="3.5" fill="{color}"/>'
                  for e, p in zip(exits, payouts)]
    y = _MARGIN_TOP - 18
    for i, name in enumerate(series):
        x = _MARGIN_LEFT + 10 + i * 90
        parts.append(f'<line x1="{x}" y1="{y}" x2="{x + 20}" y2="{y}" stroke="{SERIES_COLORS[name]}" '
                     f'stroke-width="2"/>')
        parts.append(f'<text x="{x + 26}" y="{y + 4}">{name}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


_HTML_STYLE = """
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 2rem; color: #111827; }
table { border-collapse: collapse; margin: 0.5rem 0 1.5rem; }
th, td { padding: 0.3rem 0.8rem; border-bottom: 1px solid #e5e7eb; }
th { text-align: left; background: #f3f4f6; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
dl { display: grid; grid-template-columns: max-content auto; gap: 0.2rem 1rem; }
dt { font-weight: 600; }
dd { margin: 0; }
"""


def _html_table(headers: Sequence[str], rows: Sequence[Sequence[str]], left_columns: int = 1) -> str:
    def cell(tag: str, i: int, text: str) -> str:
        css = "" if i < left_columns else ' class="num"'
        return f"<{tag}{css}>{html.escape(text)}</{tag}>"

    head = "".join(cell("th", i, h) for i, h in enumerate(headers))
    body = "\n".join("<tr>" + "".join(cell("td", i, c) for i, c in enumerate(row)) + "</tr>" for row in rows)
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>"


def render_html(s: InvestorScenario) -> str:
    """Complete HTML page: round summary, anti-dilution table, payout tables and the SVG chart."""
    title = html.escape(f"New round scenario: {s.investor}")
    details = "\n".join(f"<dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd>"
                        for label, value in header_items(s))
    adjustments = ad_rows(s)
    ad_section = (_html_table(AD_HEADERS, adjustments, left_columns=2) if adjustments
                  else "<p>None.</p>")
    return "\n".join([
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{title}</title>",
        f"<style>{_HTML_STYLE}</style>",
        "</head>",
        "<body>",
        f"<h1>{title}</h1>",
        f"<dl>\n{details}\n</dl>",
        "<h2>Anti-dilution adjustments</h2>",
        ad_section,
        f"<h2>Payout to {html.escape(s.investor)}</h2>",
        _html_table(MAIN_HEADERS, main_rows(s)),
        render_svg(s),
        "<h2>After-round payout by class</h2>",
        _html_table(class_headers(s), class_rows(s)),
        "</body>",
        "</html>",
    ]) + "\n"
