#!/usr/bin/env python3
"""
YouTube急成長チャンネル調査スクリプト
Social Blade から過去30日間で最も登録者が増えた YouTube チャンネルを取得し、
Claude API で成長理由を分析してレポートを生成します。

実行: python scripts/youtube_growth_scraper.py
必要な環境変数: ANTHROPIC_API_KEY
"""

import os
import sys
import re
import json
import datetime
import time

import cloudscraper
from bs4 import BeautifulSoup
import anthropic

# ─────────────────────────────────────────────────
SOCIALBLADE_URL = "https://socialblade.com/youtube/top/100/mostgained"
REPORT_DIR = "レポート/youtube-growth"
JST = datetime.timezone(datetime.timedelta(hours=9))
# ─────────────────────────────────────────────────


def fetch_socialblade() -> str:
    """Social Blade のトップゲイナーページを取得（Cloudflare 対策済み）"""
    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "mobile": False}
    )
    for attempt in range(3):
        try:
            print(f"[INFO] 取得試行 {attempt + 1}/3: {SOCIALBLADE_URL}")
            resp = scraper.get(SOCIALBLADE_URL, timeout=30)
            resp.raise_for_status()
            print(f"[INFO] 取得成功: {len(resp.text):,} 文字")
            return resp.text
        except Exception as e:
            print(f"[WARN] 試行 {attempt + 1} 失敗: {e}")
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
    return ""


def extract_channels(html: str) -> list[dict]:
    """HTML からチャンネルリストを抽出（複数セレクタ対応）"""
    soup = BeautifulSoup(html, "html.parser")
    channels = []

    # アプローチ 1: Social Blade の標準リスト構造
    container = (
        soup.find("div", id="socialblade-user-list-redir")
        or soup.find("div", id="socialblade-user-list")
        or soup.find("div", {"class": re.compile(r"top.*list|list.*top", re.I)})
    )

    if container:
        rows = container.find_all("div", recursive=False)
        for i, row in enumerate(rows[:15]):
            a_tags = row.find_all("a", href=re.compile(r"/youtube/"))
            spans = row.find_all("span")
            if a_tags:
                name = a_tags[0].get_text(strip=True)
                href = a_tags[0].get("href", "")
                nums = [s.get_text(strip=True) for s in spans if s.get_text(strip=True)]
                if name and len(name) > 1:
                    channel = {
                        "rank": i + 1,
                        "name": name,
                        "url": f"https://socialblade.com{href}" if href.startswith("/") else href,
                        "subscribers": nums[-4] if len(nums) >= 4 else "N/A",
                        "gained": nums[-3] if len(nums) >= 3 else "N/A",
                        "raw_data": nums[:8],
                    }
                    channels.append(channel)

    # アプローチ 2: テーブル形式
    if not channels:
        table = soup.find("table")
        if table:
            for i, row in enumerate(table.find_all("tr")[1:11]):
                cells = row.find_all(["td", "th"])
                a_tag = row.find("a", href=re.compile(r"/youtube/"))
                if a_tag and len(cells) >= 3:
                    channels.append({
                        "rank": i + 1,
                        "name": a_tag.get_text(strip=True),
                        "url": f"https://socialblade.com{a_tag.get('href', '')}",
                        "subscribers": cells[2].get_text(strip=True),
                        "gained": cells[3].get_text(strip=True) if len(cells) > 3 else "N/A",
                        "raw_data": [c.get_text(strip=True) for c in cells],
                    })

    # アプローチ 3: 正規表現フォールバック（c/u/channel/user すべてに対応）
    if not channels:
        print("[WARN] 標準セレクタ失敗。正規表現フォールバックを使用")
        pattern = re.compile(
            r'href="(/youtube/(?:c|u|channel|user)/[^"]+)"[^>]*>\s*([^\s<][^<]{1,60})\s*</a>'
        )
        matches = pattern.findall(html)
        seen = set()
        for href, name in matches[:20]:
            name = name.strip()
            if name and name not in seen and len(name) > 1:
                seen.add(name)
                channels.append({
                    "rank": len(channels) + 1,
                    "name": name,
                    "url": f"https://socialblade.com{href}",
                    "subscribers": "N/A",
                    "gained": "N/A",
                    "raw_data": [],
                })

    return channels


def analyze_growth(channel: dict, api_key: str) -> str:
    """Claude API でチャンネルの急成長理由を分析"""
    client = anthropic.Anthropic(api_key=api_key)
    today = datetime.datetime.now(JST).strftime("%Y年%m月%d日")

    prompt = f"""今日（{today}）のSocial Bladeデータによると、以下のYouTubeチャンネルが
過去30日間で全世界で最も多く登録者を増やしました。

チャンネル情報:
- チャンネル名: {channel.get("name", "不明")}
- 現在の登録者数: {channel.get("subscribers", "不明")}
- 30日間の増加数: {channel.get("gained", "不明")}
- Social Blade URL: {channel.get("url", "不明")}

このチャンネルがなぜ急成長したのか、あなたの知識に基づいて分析してください。

以下の観点で説明してください：
1. チャンネルのジャンル・コンテンツの特徴
2. この時期に急成長した主な理由（バイラル動画、コラボ、社会的トレンド、アルゴリズムなど）
3. どんな層に刺さったのか
4. 他のクリエイターや企業が参考にできる点

250〜400文字の日本語で、分かりやすく具体的にまとめてください。"""

    resp = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}]
    )
    return resp.content[0].text.strip()


def save_report(channel: dict, analysis: str, html: str) -> str:
    """レポートを Markdown ファイルに保存"""
    now = datetime.datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    now_str = now.strftime("%Y-%m-%d %H:%M JST")

    os.makedirs(REPORT_DIR, exist_ok=True)
    path = f"{REPORT_DIR}/{today}.md"

    raw_data_str = " / ".join(channel.get("raw_data", [])) or "N/A"

    content = f"""# YouTube急成長チャンネル日報 {today}

## 今日の世界1位：{channel.get("name", "N/A")}

| 項目 | データ |
|------|--------|
| 現在の登録者数 | {channel.get("subscribers", "N/A")} |
| 30日間の増加数 | {channel.get("gained", "N/A")} |
| Social Bladeリンク | [{channel.get("name", "N/A")}]({channel.get("url", "#")}) |
| 生データ（参考） | {raw_data_str} |

## なぜ伸びたのか

{analysis}

---
*出典: [Social Blade - YouTube Top 100 Most Gained]({SOCIALBLADE_URL})*
*調査日時: {now_str}*
"""

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

    # デバッグ用 HTML スニペット（最新取得分）
    debug_path = f"{REPORT_DIR}/.debug-last-html.txt"
    with open(debug_path, "w", encoding="utf-8") as f:
        f.write(html[:6000])

    print(f"[INFO] レポート保存: {path}")
    return path


def main():
    print("=" * 60)
    print("  YouTube急成長チャンネル調査 - Social Blade Scraper")
    print(f"  実行日時: {datetime.datetime.now(JST).strftime('%Y-%m-%d %H:%M JST')}")
    print("=" * 60)

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("[ERROR] ANTHROPIC_API_KEY が設定されていません")
        sys.exit(1)

    # 1. Social Blade 取得
    html = fetch_socialblade()
    if not html:
        print("[ERROR] Social Blade の取得に全試行が失敗しました")
        sys.exit(1)

    # 2. チャンネルリスト抽出
    channels = extract_channels(html)
    if not channels:
        print("[ERROR] チャンネルデータを抽出できませんでした")
        print("[DEBUG] HTMLスニペット（先頭3000文字）:")
        print(html[:3000])
        sys.exit(1)

    top = channels[0]
    print(f"\n[INFO] 1位チャンネル検出:")
    print(f"  名前: {top['name']}")
    print(f"  登録者数: {top.get('subscribers', 'N/A')}")
    print(f"  30日増加: {top.get('gained', 'N/A')}")
    print(f"  URL: {top.get('url', 'N/A')}")

    # 3. Claude API で分析
    print("\n[INFO] Claude API で成長理由を分析中...")
    analysis = analyze_growth(top, api_key)
    print(f"[INFO] 分析完了:\n{analysis[:120]}...")

    # 4. レポート保存
    report_path = save_report(top, analysis, html)

    print("\n" + "=" * 60)
    print(f"[SUCCESS] 完了: {report_path}")
    print("=" * 60)
    return report_path


if __name__ == "__main__":
    main()
