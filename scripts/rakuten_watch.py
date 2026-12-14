"""楽天市場に、まだ写真のない商品が「希望小売価格以下」で出ていないかを調べる。

- 調べる商品：data/rakuten_watch.csv（id, name, keyword, max_price, ng_keyword, reason）
- すでに data/rakuten/<id>.thumb.html がある商品は調べない
- 使うもの：楽天ウェブサービスの「楽天市場商品検索API」（公式。検索ページの読み取りはしない）
- 鍵は環境変数で渡す（ファイルに書かない）：RAKUTEN_APP_ID, RAKUTEN_ACCESS_KEY
- 見つかった商品は out/rakuten_watch/<id>.md に書く（ワークフローがそれを GitHub の通知にする）

【未確認】接続先・必須項目は 2026年の仕様変更後の公式ページで未確認（2026-12-08、公式サイトが 503）。
確認できたら RAKUTEN_ENDPOINT の既定値とこの注記を直す。
"""
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "out" / "rakuten_watch"
ENDPOINT = os.environ.get(
    "RAKUTEN_ENDPOINT",
    "https://openapi.rakuten.co.jp/ichibams/api/IchibaItem/Search/20220601",
)
TODO = "https://claude.ai/artifact/WvZsMKxyRtsJnvFF5a61qB"


def search(row, app_id, access_key, referer):
    q = {
        "applicationId": app_id,
        "format": "json",
        "formatVersion": "2",
        "keyword": row["keyword"],
        "maxPrice": row["max_price"],
        "availability": "1",
        "hits": "10",
        "sort": "+itemPrice",
    }
    if access_key:
        q["accessKey"] = access_key
    if row.get("ng_keyword"):
        q["NGKeyword"] = row["ng_keyword"]
    req = urllib.request.Request(ENDPOINT + "?" + urllib.parse.urlencode(q))
    if referer:
        req.add_header("Referer", referer)
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.load(res).get("Items", [])


def main():
    app_id = os.environ.get("RAKUTEN_APP_ID", "")
    if not app_id:
        print("RAKUTEN_APP_ID がないので、何もしません")
        return 0
    access_key = os.environ.get("RAKUTEN_ACCESS_KEY", "")
    site = json.loads((DATA / "site.json").read_text(encoding="utf-8"))
    referer = site.get("base_url", "")
    OUT.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader((DATA / "rakuten_watch.csv").open(encoding="utf-8-sig")))
    errors = 0
    for row in rows:
        if (DATA / "rakuten" / f'{row["id"]}.thumb.html').exists():
            continue
        try:
            items = search(row, app_id, access_key, referer)
        except urllib.error.HTTPError as err:
            # 鍵が画面に出ないよう、URL は表示しない
            print(f'{row["id"]}: 調べられませんでした（HTTP {err.code}）{err.read()[:300].decode("utf-8", "replace")}')
            errors += 1
            continue
        except Exception as err:  # 通信の失敗など
            print(f'{row["id"]}: 調べられませんでした（{type(err).__name__}）')
            errors += 1
            continue
        finally:
            time.sleep(1.5)
        limit = int(row["max_price"])
        hits = [i for i in items if int(i.get("itemPrice", limit + 1)) <= limit]
        print(f'{row["id"]}: {len(hits)}件')
        if not hits:
            continue
        lines = [
            f'「{row["name"]}」が、希望小売価格（{limit:,}円）以下で楽天市場に出ています。',
            "",
            "| 店 | 値段 | 商品名 |",
            "|---|---|---|",
        ]
        for i in hits[:5]:
            name = str(i.get("itemName", "")).replace("|", "／")[:60]
            lines.append(f'| {i.get("shopName", "")} | {int(i["itemPrice"]):,}円 | [{name}]({i.get("itemUrl", "")}) |')
        lines += [
            "",
            "値段は送料を含まないことがあります。セット品・別の商品でないかも見てください。",
            "",
            f"写真をつける：[作業リスト]({TODO}) の ①楽天で探す → ②貼り付け先",
            f'（ファイル名：`{row["id"]}.thumb.html`）。ファイルを足すと、この商品は次から調べなくなります。',
        ]
        (OUT / f'{row["id"]}.md').write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if errors == len(rows) and rows else 0


if __name__ == "__main__":
    sys.exit(main())
