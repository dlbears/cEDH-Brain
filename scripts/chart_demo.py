"""Write an HTML page of the chart data for one deck's rating report, to look at the charts before the page exists.

The deck is a deck link, a path to a text file, or - for text on standard input. The charts are the card-rating
forest, the mana curve against the field's middle half, and the card types and lands against the field. Each has its
SVG and the text table the chat shows. Open the written file in a browser.
"""

from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

from cedh_brain.cards.store import CardDataError, CardStore
from cedh_brain.charts.data import composition_curve, composition_type_bars, ratings_forest
from cedh_brain.charts.svg import to_svg
from cedh_brain.cli import SourceError, read_source
from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.field.rating_report import rating_report
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.snapshot import Snapshot
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.windows import positive_int

FETCH = default_fetch


def make_store() -> CardStore:
    return CardStore(data_dir() / "cards", FETCH)


NO_COMPOSITION = "the field has no composition to chart"
DEFAULT_OUT = "chart-demo.html"
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:sans-serif;margin:24px}}section{{margin-bottom:32px}}
table{{border-collapse:collapse;font-size:13px}}td,th{{border:1px solid #ccc;padding:3px 6px;text-align:left}}</style>
</head><body><h1>{title}</h1>{body}</body></html>
"""


def _cells(row: list[str], tag: str) -> str:
    return "".join(f"<{tag}>{html.escape(cell)}</{tag}>" for cell in row)


def _section(chart: dict) -> str:
    head, *body = chart["table"]
    rows = "".join(f"<tr>{_cells(row, 'td')}</tr>" for row in body)
    return f"<section>{to_svg(chart, 720, 420)}<table><tr>{_cells(head, 'th')}</tr>{rows}</table></section>"


def page(report_dict: dict) -> str:
    """The HTML page of the charts of one rating report's data; the composition charts only when it has rows."""
    charts = [ratings_forest(report_dict["ratings"])]
    composition = report_dict["composition"]
    if composition is None or not composition["rows"]:
        reason = NO_COMPOSITION if composition is None else composition["reason"] or NO_COMPOSITION
        body = f"<p>{html.escape(reason)}</p>"
    else:
        charts += [composition_curve(composition), composition_type_bars(composition)]
        body = ""
    body += "".join(_section(chart) for chart in charts)
    return PAGE.format(title=html.escape("Chart demo: " + report_dict["commander"]), body=body)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="a deck link, a path to a text file, or - for text on standard input")
    parser.add_argument("--since-days", type=positive_int, default=180, help="field window before the newest saved tournament")
    parser.add_argument("--out", type=Path, default=data_dir() / "charts" / DEFAULT_OUT, help="the HTML file to write")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        source = read_source(args.source)
    except SourceError as error:
        print(error, file=sys.stderr)
        return 1
    path = resolve_snapshot()
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    try:
        report = rating_report(
            source,
            Snapshot(path),
            make_store(),
            data_dir() / "combos",
            FETCH,
            since_days=args.since_days,
        )
    except (ImportFailed, CardDataError) as error:
        print(f"cannot load the deck: {error}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page(report.to_dict()), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
