"""The site's templates, found one way, for the CSS source tests.

Several tests read ``static/css`` and the templates to keep a rule defined once
or a convention kept: the stacked-card tables, the shared utilities, the page
widths, the row forms. They read the sheets through :mod:`common.stylesheets`,
the reader the contrast audit uses too (#280), and find the templates here.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_ROOTS = [ROOT / "templates", *ROOT.glob("*/templates")]
