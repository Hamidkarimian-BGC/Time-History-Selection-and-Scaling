"""Assemble a single self-contained HTML page (browser-only demo) from the
real front end in web/ plus the JavaScript engine port in demo/.

Usage:  python demo/build_demo.py [output.html]
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import thss  # noqa: E402
from thss.database import REGIMES  # noqa: E402
from thss.selection import CRITERIA, MEASURES  # noqa: E402

PLOTLY = ROOT / "demo" / "vendor" / "plotly-basic.min.js"  # inlined: no CDN dependency
EXTRA_CSS = """
.demo-banner { background: var(--accent-soft); color: var(--ink); border-bottom: 1px solid var(--line);
  font-size: 13px; padding-block: 8px; padding-left: max(16px, env(safe-area-inset-left, 0px));
  padding-right: max(16px, env(safe-area-inset-right, 0px)); }
"""


def build(out: Path) -> Path:
    html = (ROOT / "web" / "index.html").read_text()
    body = html[html.index("<body>") + 6: html.index("</body>")]
    body = re.sub(r'\s*<script src="/static/app.js"></script>', "", body)
    cfg = {"version": thss.__version__,
           "config": {"criteria": CRITERIA, "regimes": list(REGIMES), "measures": MEASURES}}
    parts = [
        "<title>Time History Selection &amp; Scaling</title>",
        '<meta name="claude:viewport-fit-sides" content="cover">',
        f"<style>\n{(ROOT / 'web' / 'style.css').read_text()}\n{EXTRA_CSS}</style>",
        "<script>\n" + PLOTLY.read_text().replace("</script", "<\\/script") + "\n</script>",
        body,
        f"<script>window.THSS_CONFIG = {json.dumps(cfg)};</script>",
        f"<script>\n{(ROOT / 'demo' / 'engine.js').read_text()}\n</script>",
        f"<script>\n{(ROOT / 'demo' / 'demo_shim.js').read_text()}\n</script>",
        f"<script>\n{(ROOT / 'web' / 'app.js').read_text()}\n</script>",
        f"<script>\n{(ROOT / 'demo' / 'demo_after.js').read_text()}\n</script>",
    ]
    out.write_text("\n".join(parts))
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "demo" / "dist" / "thss_demo.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    print(build(target))
