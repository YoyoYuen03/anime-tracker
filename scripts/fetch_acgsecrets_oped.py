#!/usr/bin/env python3
"""Fetch anime OP/ED theme song index from https://acgsecrets.hk/bangumi/list/."""
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html import unescape

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
SEASON_MAP = {
    "01": "Q1 冬",
    "04": "Q2 春",
    "07": "Q3 夏",
    "10": "Q4 秋",
}


def fetch_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-HK,zh-TW;q=0.9,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def strip_tags(html_frag: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html_frag)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def slug_to_season(slug: str) -> str:
    m = re.match(r"^(\d{4})(\d{2})$", slug)
    if not m:
        return slug
    suffix = SEASON_MAP.get(m.group(2), "")
    return f"{m.group(1)} {suffix}".strip()


def parse_season_page(slug: str) -> list[dict]:
    url = f"https://acgsecrets.hk/bangumi/{slug}/"
    html = fetch_text(url)
    season = slug_to_season(slug)
    blocks = re.split(r'(?=<div class="clear-both acgs-anime-block\b)', html)
    songs: list[dict] = []

    for block in blocks[1:]:
        if "anime_music" not in block:
            continue

        # Localized (HK Traditional Chinese) and Original Japanese titles
        cn_m = re.search(r'<h3 class="entity_localized_name"[^>]*>(.*?)</h3>', block, re.S)
        if not cn_m:
            cn_m = re.search(r'<div class="entity_localized_name"[^>]*>(.*?)</div>', block, re.S)
        jp_m = re.search(r'<div class="notranslate entity_original_name"[^>]*>(.*?)</div>', block, re.S)

        anime_title = strip_tags(cn_m.group(1)) if cn_m else ""
        jp_title = strip_tags(jp_m.group(1)) if jp_m else ""
        if not anime_title and not jp_title:
            continue

        # Cover image inside anime_cover
        cover = ""
        cov_m = re.search(r'<div class="anime_cover[^>]*>.*?<img[^>]+src="([^"]+)"', block, re.S)
        if cov_m:
            cover = unescape(cov_m.group(1)).strip()

        # Other names (helpful for search e.g. 藥屋少女 vs 藥師少女)
        alias_m = re.search(r'其他名稱：([^<]+)', block)
        aliases = unescape(alias_m.group(1)).strip() if alias_m else ""

        # Parse each anime_music block
        music_chunks = re.split(r'(?=<div class="anime_music">)', block)
        for mchunk in music_chunks[1:]:
            # Limit chunk up to next major section
            type_m = re.search(r'<div class="song_type"[^>]*>(.*?)</div>', mchunk, re.S)
            name_m = re.search(r'<div class="song_name"[^>]*>(.*?)</div>', mchunk, re.S)
            singer_m = re.search(r'<div class="singer"[^>]*>(.*?)</div>\s*</div>', mchunk, re.S)
            if not singer_m:
                singer_m = re.search(r'<div class="singer"[^>]*>(.*?)</div>', mchunk, re.S)

            song_type = strip_tags(type_m.group(1)) if type_m else ""
            song_name = strip_tags(name_m.group(1)) if name_m else ""
            singer = strip_tags(singer_m.group(1)) if singer_m else ""

            # Optional YouTube link within this song entry
            yt_m = re.search(r'href="(https://www\.youtube\.com/watch\?v=[^"]+)"', mchunk[:1500])
            yt_url = unescape(yt_m.group(1)) if yt_m else ""

            if not song_name and not singer:
                continue

            songs.append({
                "s": season,
                "a": anime_title or jp_title,
                "j": jp_title,
                "al": aliases[:160],
                "c": cover,
                "t": song_type or "OP",
                "n": song_name,
                "g": singer,
                "y": yt_url,
            })
    return songs


def main():
    max_seasons = int(sys.argv[1]) if len(sys.argv) > 1 else 16
    out_path = sys.argv[2] if len(sys.argv) > 2 else "data/oped-index.json"

    list_html = fetch_text("https://acgsecrets.hk/bangumi/list/")
    slugs = sorted(set(re.findall(r"/bangumi/(\d{6})/", list_html)), reverse=True)
    target_slugs = slugs[:max_seasons]
    print(f"Found {len(slugs)} seasons on acgsecrets.hk; fetching latest {len(target_slugs)}: {target_slugs}")

    all_songs: list[dict] = []
    by_slug: dict[str, list[dict]] = {}

    with ThreadPoolExecutor(max_workers=4) as ex:
        fut_map = {ex.submit(parse_season_page, slug): slug for slug in target_slugs}
        for fut in as_completed(fut_map):
            slug = fut_map[fut]
            try:
                rows = fut.result()
                by_slug[slug] = rows
                print(f"  {slug}: {len(rows)} songs")
            except Exception as exc:
                print(f"  {slug}: ERROR {exc}", file=sys.stderr)

    for slug in target_slugs:
        all_songs.extend(by_slug.get(slug, []))

    payload = {
        "source": "https://acgsecrets.hk/bangumi/list/",
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "seasons": [slug_to_season(s) for s in target_slugs],
        "count": len(all_songs),
        "songs": all_songs,
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(raw_json)
    js_path = re.sub(r"\.json$", ".js", out_path)
    if js_path != out_path:
        with open(js_path, "w", encoding="utf-8") as f:
            f.write("window.__OPED_INDEX_DATA__=" + raw_json + ";\n")
    size_kb = os.path.getsize(out_path) / 1024
    print(f"Wrote {len(all_songs)} songs to {out_path} ({size_kb:.1f} KB) and {js_path}")


if __name__ == "__main__":
    main()
