"""Helper CLI to download the 13 held-out sample Markdown drafts from Google Drive."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HELDOUT_DRIVE_MAP: dict[str, tuple[str, str, str]] = {
    "sample_06": ("cat_01", "学生版_样本6_深圳二模59分.md", "1b798KjaF9Q4rW8d6dV9CVQuINYTkINb2"),
    "sample_08": ("cat_01", "学生版_样本8_湖衢丽联考名师示范.md", "1bJRMgXeTW7JKwaxxL87sSPTIw6o3lAPw"),
    "sample_05": ("cat_01", "学生版_样本5_上海高考名师示范.md", "1Lx5N-yLNpOuunqM4mcpj2jy-dbDnVz2K"),
    "sample_15": ("cat_01", "学生版_样本15_广东综测58分.md", "1M6Gkvcs-q7Zl1p_bNgWAR_pJRTbW4eFQ"),
    "sample_11": ("cat_02", "学生版_样本11_宝安一模58分.md", "1qmyLhkNb88LD9vyfRT5f3rBlnrsvPQKL"),
    "sample_12": ("cat_02", "学生版_样本12_佛山二模1号标杆.md", "1Zmo7liUrlANsFAuR8gcTO2gK3HEdsg-D"),
    "sample_13": ("cat_02", "学生版_样本13_广州一模58分.md", "1Gaui8F3ysiJuCvX14Ec7bc5KA8cr1JR-"),
    "sample_16": ("cat_02", "学生版_样本16_广州调研58分.md", "1-dzbocmCi7vrnJ-WTFA5RogY6Q4AKSmS"),
    "sample_14": ("cat_03", "学生版_样本14_南京盐城1号标杆.md", "1_8CRDDOFmvE_aHpZ5GmhcKeI3FbjoOud"),
    "sample_17": ("cat_03", "学生版_样本17_广州二模1号标杆.md", "1fYfSpK7qHt-hcUObfXvYoqPV3uvGxP8L"),
    "sample_04": ("cat_04", "学生版_样本4_全国一卷名师示范.md", "1cSBIVGAC_UBqvOKO7OfUpC8XS29ZIkih"),
    "sample_10": ("cat_04", "学生版_样本10_广州十校55分.md", "1BlFgq9eWYmD7J9ju6wjVUOntVr_chuze"),
    "sample_01": ("cat_05", "学生版_样本1_广东高考60分.md", "1DAQ31x-y0Vnkaf3bzePn8NqJvWHliV94"),
}


def download_heldout_samples(sample_ids: list[str], out_dir: Path) -> dict[str, str]:
    """Download specified held-out markdown files using `gdrive readonly download`, handling rate limits gracefully."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, str] = {}
    for sid in sample_ids:
        if sid not in HELDOUT_DRIVE_MAP:
            results[sid] = "UNKNOWN_ID"
            continue
        _, fname, file_id = HELDOUT_DRIVE_MAP[sid]
        dest = out_dir / f"{sid}.md"
        if dest.exists() and dest.stat().st_size > 200:
            results[sid] = f"CACHED:{dest.name}"
            continue
        proc = subprocess.run(
            ["gdrive", "readonly", "download", file_id, "--out", str(dest)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and dest.exists():
            results[sid] = f"DOWNLOADED:{dest.name}"
        else:
            err = (proc.stderr or proc.stdout).strip()
            if "RATE_LIMIT_EXCEEDED" in err or "403" in err:
                results[sid] = "RATE_LIMITED_403"
            else:
                results[sid] = f"FAILED:{err[:120]}"
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch held-out EssayMind markdown samples from Google Drive.")
    parser.add_argument("--ids", nargs="*", default=list(HELDOUT_DRIVE_MAP.keys()))
    parser.add_argument("--out-dir", default="data/heldout_md")
    args = parser.parse_args()

    res = download_heldout_samples(args.ids, Path(args.out_dir))
    for sid, status in res.items():
        print(f"[{sid}] {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
