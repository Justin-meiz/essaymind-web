#!/usr/bin/env python3
"""
Compiles EssayMind categories + sample JSON packs into a single zero-dependency index.html
at the repository root (ready for GitHub Pages and offline viewing).
"""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, "src", "template.html")
CAT_FILE = os.path.join(ROOT, "data", "categories.json")
SAMPLES_DIR = os.path.join(ROOT, "data", "samples")
OUT_HTML = os.path.join(ROOT, "index.html")

catalog = json.load(open(CAT_FILE, encoding="utf-8"))
samples = {}
for fname in sorted(os.listdir(SAMPLES_DIR)):
    if fname.endswith(".json"):
        d = json.load(open(os.path.join(SAMPLES_DIR, fname), encoding="utf-8"))
        samples[d["id"]] = d

embed_js = (
    "const CATALOG = " + json.dumps(catalog, ensure_ascii=False) + ";\n"
    "const SAMPLES = " + json.dumps(samples, ensure_ascii=False) + ";"
)
embed_js = embed_js.replace("</script>", "<\\/script>")

tpl = open(TEMPLATE, encoding="utf-8").read()
assert "/* __EMBEDDED_DATA__ */" in tpl, "Placeholder not found in template.html"
out_html = tpl.replace("/* __EMBEDDED_DATA__ */", embed_js)

with open(OUT_HTML, "w", encoding="utf-8") as f:
    f.write(out_html)

print(f"Built {OUT_HTML} ({len(out_html):,} bytes, {len(samples)} interactive samples embedded).")
