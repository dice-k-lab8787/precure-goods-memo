"""まとめページを data/ と content/ から docs/ に生成する（標準ライブラリのみ）。

使い方:
    python build.py                    # 今日（日本時間）を基準に生成し、続けて点検する
    python build.py --today 2026-12-12 # 基準の日を変えて試す（締切を過ぎた行が「終了」に回るかの確認用）

content/*.html の書き方:
    先頭に「key: value」の行（title / description / slug / type / order）を書き、
    「---」の行のあとに HTML の本文を書く。本文では次の差し込みが使える。
      {{calendar}}          予約締切カレンダー（全行。締切が近い順／締切なし／終了）
      {{calendar:vol1}}     issues 列に vol1 を含む行だけのカレンダー
      {{toys:henshin}}      toys.csv の category が henshin の表
      {{status:ID}}         calendar.csv の行の受付状況（例：受付中・あと4日）
      {{deadline:ID}}       calendar.csv の行の締切（例：12/11（金）24時まで（クリスマス予約））
      {{buy:ID}}            購入先リンク。buy_url が空なら <!-- PR リンク予定 -->、pr=1 なら横に「PR」
      {{site:KEY}}          data/site.json の値
      {{updated}}           最終更新日（生成した日）
      {{checked_range}}     calendar.csv の確認日の範囲
      {{x_link}}            X のアカウントへのリンク
"""

import argparse
import csv
import html
import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CONTENT = ROOT / "content"
STATIC = ROOT / "static"
OUT = ROOT / "docs"

WEEKDAYS = "月火水木金土日"
JST = timezone(timedelta(hours=9))
PR_PLACEHOLDER = "<!-- PR リンク予定 -->"

e = html.escape


# ---------------------------------------------------------------- データ読み込み

def read_csv(name):
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for i, r in enumerate(rows, start=2):
        for k, v in list(r.items()):
            r[k] = (v or "").strip()
        r["_line"] = i
    return rows


def parse_date(s, where):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        sys.exit(f"日付の形が違います（YYYY-MM-DD にする）：{where} → {s!r}")


def md(d):
    return f"{d.month}/{d.day}（{WEEKDAYS[d.weekday()]}）"


def ymd(d):
    return f"{d.year}年{d.month}月{d.day}日（{WEEKDAYS[d.weekday()]}）"


# ---------------------------------------------------------------- 部品

class Ctx:
    """1ページを作る間の状態（PR リンクを使ったかどうか）。"""

    def __init__(self):
        self.has_pr = False


def buy_link(row, ctx):
    url = row.get("buy_url", "")
    if not url:
        return PR_PLACEHOLDER
    is_pr = row.get("pr", "0") == "1"
    rel = "sponsored noopener" if is_pr else "noopener"
    out = f'<a class="buy" href="{e(url)}" rel="{rel}" target="_blank">購入先を見る</a>'
    if is_pr:
        ctx.has_pr = True
        out += ' <span class="pr" title="広告（アフィリエイトのリンク）">PR</span>'
    return out


def rakuten_box(item_id, ctx):
    """楽天アフィリエイトの「商品リンク作成」でコピーしたソースを、手を加えずにそのまま差し込む。
    置き場所：data/rakuten/<id>.html（ファイルがなければ何も出さない）。
    楽天のガイドラインで HTML の変更・画像の加工は禁止なので、中身は書き換えない。"""
    f = DATA / "rakuten" / f"{item_id}.html"
    if not f.exists():
        # 「画像とテキスト」がなければ、カード用の「画像のみ」（<id>.thumb.html）を使う
        f = DATA / "rakuten" / f"{item_id}.thumb.html"
    if not f.exists():
        return ""
    src = f.read_text(encoding="utf-8-sig").strip()
    if not src:
        return ""
    if "rakuten.co.jp" not in src:
        sys.exit(f"{f.name}: 楽天アフィリエイトのリンクのソースではないようです")
    ctx.has_pr = True
    return ('<div class="rakuten"><p class="rakuten-head"><span class="pr" title="広告（アフィリエイトのリンク）">PR</span>'
            ' 楽天市場で見る</p>\n' + src +
            '\n<p class="small">楽天市場の商品ページへのリンクです（楽天アフィリエイト）。'
            '値段・在庫は変わるので、リンク先で確かめてください。</p></div>')


def rakuten_thumb(item_id, ctx):
    """カレンダーのカードに出す小さな写真。楽天アフィリエイトの「画像のみ」のソースを書き換えずに差し込む。
    置き場所：data/rakuten/<id>.thumb.html（なければ何も出さない）。"""
    f = DATA / "rakuten" / f"{item_id}.thumb.html"
    if not f.exists():
        return ""
    src = f.read_text(encoding="utf-8-sig").strip()
    if not src:
        return ""
    if "rakuten.co.jp" not in src:
        sys.exit(f"{f.name}: 楽天アフィリエイトのリンクのソースではないようです")
    ctx.has_pr = True
    return ('<div class="thumb"><span class="pr" title="広告（アフィリエイトのリンク）。押すと楽天市場の商品ページが開きます">PR 楽天</span>\n'
            + src + "\n</div>")


def status_of(row, today):
    d = row["_deadline"]
    if d is None:
        return "nodate", "締切日なし"
    left = (d - today).days
    if left < 0:
        return "ended", "受付終了"
    if left == 0:
        return "open", "受付中・今日まで"
    return "open", f"受付中・あと{left}日"


def deadline_text(row):
    d = row["_deadline"]
    note = row["deadline_note"]
    if d is None:
        return note
    return f"{md(d)}" + (f" {note}" if note else "")


# 種類の札（calendar.csv の tag 列）。色は style.css の .tag.t-〇〇 で決める
TAGS = {"スイーツ": "sweets", "ファッション": "fashion", "雑貨": "goods", "コスメ": "cosme", "くじ": "kuji", "その他": "other"}


def tag_of(row):
    t = row.get("tag", "") or "その他"
    if t not in TAGS:
        sys.exit(f'calendar.csv {row["_line"]}行目：tag は {"・".join(TAGS)} のどれか（今は {t!r}）')
    return t


def date_tile(row, kind):
    d = row["_deadline"]
    if d is None:
        return '<div class="date none"><span class="day">—</span><span class="wd">締切日なし</span></div>'
    return (f'<div class="date {kind}"><span class="mon">{d.month}月</span>'
            f'<span class="day">{d.day}</span><span class="wd">{WEEKDAYS[d.weekday()]}曜</span></div>')


def card(row, today, ctx):
    kind, label = status_of(row, today)
    soon = kind == "open" and (row["_deadline"] - today).days <= 3
    cls = "card" + (" soon" if soon else "") + (" ended" if kind == "ended" else "")
    price = e(row["price"]) if row["price"] else '<span class="unconf">未確認</span>'
    if "（" in row["price"]:  # かっこの補足は小さく見せる
        main, _, rest = row["price"].partition("（")
        price = f'{e(main)}<small>（{e(rest)}</small>'
    tag = tag_of(row)
    unconf_chip = '<span class="chip-unconf">一部未確認</span>' if row.get("unconfirmed") else ""
    parts = [
        f'<article class="{cls}" id="{e(row["id"])}" data-tag="{e(tag)}"'
        + (f' data-deadline="{row["_deadline"].isoformat()}" data-md="{e(md(row["_deadline"]))}"' if row["_deadline"] else "")
        + ">",
        rakuten_thumb(row["id"], ctx),
        date_tile(row, "soon" if soon else kind),
        '<div class="cbody">',
        f'<p class="meta"><span class="tag t-{TAGS[tag]}">{e(tag)}</span> '
        f'<span class="badge {kind}">{e(label)}</span> {unconf_chip}</p>',
        f'<h3>{e(row["name"])}</h3>',
        f'<p class="series">{e(row["series"])}</p>',
        f'<p class="price">{price}</p>',
        f'<p class="dltext"><span class="k">締切</span>{e(deadline_text(row))}</p>',
        f'<p class="shop"><span class="k">売る店</span>{e(row["shop"])}</p>',
        '<details class="more"><summary>くわしく</summary>',
        '<dl>',
        f'<dt>発売・お届け</dt><dd>{e(row["delivery"]) or "記載なし"}</dd>',
    ]
    if row.get("memo"):
        parts.append(f'<dt>メモ</dt><dd>{e(row["memo"])}</dd>')
    if row.get("unconfirmed"):
        parts.append(f'<dt>未確認</dt><dd class="unconf">{e(row["unconfirmed"])}</dd>')
    parts.append(f'<dt>確認日</dt><dd>{e(row["checked"])}</dd>')
    parts.append("</dl></details>")
    note = f'<span class="urlnote">{e(row["url_note"])}</span>' if row.get("url_note") else ""
    rec = (f'<a class="reclink" href="i-{e(row["id"])}.html">どんな人におすすめ？</a>'
           if row.get("_rec") else "")
    parts.append(
        f'<p class="links"><a href="{e(row["url"])}" rel="noopener" target="_blank">公式ページ</a>{rec}{note}</p>'
    )
    parts.append(f'<p class="buyrow">{buy_link(row, ctx)}</p>')
    parts.append("</div></article>")
    return "\n".join(parts)


def split_rows(rows, today):
    opened = sorted([r for r in rows if status_of(r, today)[0] == "open"], key=lambda r: r["_deadline"])
    nodate = [r for r in rows if status_of(r, today)[0] == "nodate"]
    ended = sorted([r for r in rows if status_of(r, today)[0] == "ended"], key=lambda r: r["_deadline"], reverse=True)
    return opened, nodate, ended


def calendar(rows, today, ctx):
    opened, nodate, ended = split_rows(rows, today)
    out = []
    tags = [t for t in TAGS if any(tag_of(r) == t for r in opened + nodate)]
    if len(tags) > 1:
        # 絞り込みのボタン。JavaScript が動くときだけ表示する（hidden を外す）
        out.append('<div class="chips" hidden><button type="button" data-tag="" aria-pressed="true">すべて</button>'
                   + "".join(f'<button type="button" data-tag="{e(t)}" aria-pressed="false">{e(t)}</button>' for t in tags)
                   + "</div>")
    out.append('<section class="cal"><h2 id="open">締切が近い順</h2>')
    if opened:
        out.append('<div class="grid">')
        out.extend(card(r, today, ctx) for r in opened)
        out.append("</div>")
    else:
        out.append("<p>いま受付中で締切日が分かっているものはありません。</p>")
    out.append("</section>")
    if nodate:
        out.append('<section class="cal"><h2 id="nodate">締切日の記載がないもの</h2>')
        out.append("<p class=\"note\">上限数や在庫がなくなり次第終わるもの、発売日だけ発表されているものです。</p>")
        out.append('<div class="grid">')
        out.extend(card(r, today, ctx) for r in nodate)
        out.append("</div></section>")
    if ended:
        out.append('<section class="cal"><details class="endedbox"><summary>')
        out.append(f'<h2 id="ended">受付が終わったもの（{len(ended)}件）</h2></summary>')
        out.append('<div class="grid">')
        out.extend(card(r, today, ctx) for r in ended)
        out.append("</div></details></section>")
    return "\n".join(out)


def item_page(row, today, ctx):
    """商品ごとのページ（i-<id>.html）：どんな人におすすめか、選ぶポイント、気をつけること。
    体験談は書かない。公式ページで確かめた事実から言えることだけを書く。"""
    rec = row["_rec"]
    kind, label = status_of(row, today)
    tag = tag_of(row)
    price = e(row["price"]) if row["price"] else '<span class="unconf">未確認</span>'
    who = "".join(f"<li>{e(w)}</li>" for w in rec["who"].split("|") if w)
    out = [
        '<p class="back"><a href="index.html">← 締切カレンダーにもどる</a></p>',
        '<div class="item-head"' + (f' data-deadline="{row["_deadline"].isoformat()}"' if row["_deadline"] else "") + ">",
        date_tile(row, kind), "<div>",
        f'<p class="meta"><span class="tag t-{TAGS[tag]}">{e(tag)}</span> <span class="badge {kind}">{e(label)}</span></p>',
        f'<h1>{e(row["name"])}</h1>',
        f'<p class="series">{e(row["series"])}</p>',
        "</div></div>",
        '<div class="item-top">',
        rakuten_box(row["id"], ctx) or "<!-- 商品の画像（楽天アフィリエイトの画像つきリンク）予定 -->",
        '<section class="recbox"><h2>こんな人におすすめ</h2>', f"<ul>{who}</ul></section>",
        "</div>",
        f'<h2>選ぶときのポイント</h2><p>{e(rec["point"])}</p>' if rec["point"] else "",
        f'<h2>気をつけたいこと</h2><p>{e(rec["caution"])}</p>' if rec["caution"] else "",
        '<h2>基本の情報</h2>', '<dl class="facts">',
        f'<dt>値段（税込）</dt><dd>{price}</dd>',
        f'<dt>締切</dt><dd>{e(deadline_text(row))}</dd>',
        f'<dt>売る店</dt><dd>{e(row["shop"])}</dd>',
        f'<dt>発売・お届け</dt><dd>{e(row["delivery"]) or "記載なし"}</dd>',
    ]
    if row.get("memo"):
        out.append(f'<dt>メモ</dt><dd>{e(row["memo"])}</dd>')
    if row.get("unconfirmed"):
        out.append(f'<dt>未確認</dt><dd class="unconf">{e(row["unconfirmed"])}</dd>')
    out.append(f'<dt>確認日</dt><dd>{e(row["checked"])}</dd></dl>')
    note = f'<span class="urlnote">{e(row["url_note"])}</span>' if row.get("url_note") else ""
    out.append(f'<p class="links"><a href="{e(row["url"])}" rel="noopener" target="_blank">公式ページ</a>{note}</p>')
    out.append(f'<p class="buyrow">{buy_link(row, ctx)}</p>')
    out.append('<p class="notice">「おすすめ」は、公式ページに書かれた値段・大きさ・素材・日程から運営者がまとめたものです。'
               '実際に買って使った感想ではありません。値段や日程は変わることがあるので、買う前に公式ページで確かめてください。</p>')
    return "\n".join(x for x in out if x)


def hero(rows, today, site, updated):
    """トップの大きな見出し：次の締切までの日数、件数、3週間ぶんの日めくり。"""
    opened, nodate, _ = split_rows(rows, today)
    out = ['<section class="hero">', '<div class="hero-text">',
           '<p class="eyebrow">UNOFFICIAL FAN SITE<span>非公式</span></p>',
           '<h1><span>プリキュアの</span><span>グッズ・コラボ</span><br><span><em>予約締切</em>カレンダー</span></h1>',
           '<p class="lead">大人のファン向けに、あちこちの店に散らばる予約の締切を、近い順に1枚にまとめています。</p>',
           f'<p class="updated">最終更新 {e(updated)}　次の更新 {e(site["next_update"])}</p>',
           "</div>"]
    if opened:
        first = opened[0]
        d = first["_deadline"]
        left = (d - today).days
        same = [r for r in opened if r["_deadline"] == d]
        more = f" ほか{len(same) - 1}件" if len(same) > 1 else ""
        num = '<span class="next-num"><b>今日</b>まで</span>' if left == 0 else f'<span class="next-num">あと<b>{left}</b>日</span>'
        out.append(f'<a class="next" href="#{e(first["id"])}"><span class="next-label">次の締切まで</span>{num}'
                   f'<span class="next-date">{e(md(d))}</span>'
                   f'<span class="next-name">{e(first["name"])}{e(more)}</span></a>')
    week = sum(1 for r in opened if (r["_deadline"] - today).days <= 7)
    out.append('<ul class="stats">'
               f'<li><b>{len(opened)}</b><span>締切日あり・受付中</span></li>'
               f'<li><b>{week}</b><span>7日以内に締切</span></li>'
               f'<li><b>{len(nodate)}</b><span>締切日なし・発売予定</span></li></ul>')
    out.append('<div class="timeline" aria-label="今日から3週間の締切"><p class="tl-title">今日から3週間</p><ol>')
    for i in range(21):
        day = today + timedelta(days=i)
        hits = [r for r in opened if r["_deadline"] == day]
        wd = day.weekday()
        cls = "d" + (" sat" if wd == 5 else " sun" if wd == 6 else "") + (" today" if i == 0 else "")
        label = (f"{day.month}/" if i == 0 or day.day == 1 else "") + str(day.day)
        inner = f'<span class="w">{WEEKDAYS[wd]}</span><span class="n">{label}</span>'
        if hits:
            inner += f'<span class="c">{len(hits)}件</span>'
            out.append(f'<li data-date="{day.isoformat()}"><a class="{cls} has" href="#{e(hits[0]["id"])}" title="{e(hits[0]["name"])}">{inner}</a></li>')
        else:
            out.append(f'<li data-date="{day.isoformat()}"><span class="{cls}">{inner}</span></li>')
    out.append("</ol></div></section>")
    return "\n".join(out)


TOY_COLS = [("name", "商品名"), ("price", "希望小売価格（税込）"), ("age", "対象年齢"),
            ("release", "発売日"), ("extra", "電池・サイズ")]


def toys_table(rows, cat, ctx):
    """おもちゃの一覧。1商品＝1枚のカード（写真 → 名前 → 値段 → 項目を1行ずつ）。"""
    sel = [r for r in rows if r["category"] == cat]
    if not sel:
        sys.exit(f"toys.csv に category={cat} の行がありません")
    out = ['<div class="toygrid">']
    for r in sel:
        out.append(f'<article class="toy" id="{e(r["id"])}">')
        out.append(rakuten_thumb(r["id"], ctx))
        out.append(f'<h4>{e(r["name"])}</h4>')
        out.append(f'<p class="toyprice">{e(r["price"])}<small>希望小売価格（税込）</small></p>')
        out.append('<dl class="toyfacts">')
        for k, h in TOY_COLS:
            if k in ("name", "price"):
                continue
            out.append(f'<div><dt>{e(h)}</dt><dd>{e(r[k]) or "—"}</dd></div>')
        out.append("</dl>")
        if r.get("memo"):
            out.append(f'<p class="memo">{e(r["memo"])}</p>')
        out.append(
            f'<p class="links"><a href="{e(r["url"])}" rel="noopener" target="_blank">公式ページ</a>'
            f'<span class="checked">{e(r["checked"])} 確認</span></p>'
        )
        out.append(f'<p class="buyrow">{buy_link(r, ctx)}</p>')
        out.append("</article>")
    out.append("</div>")
    return "\n".join(x for x in out if x)


# ---------------------------------------------------------------- ページ

def read_page(path):
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    head, sep, body = text.partition("\n---\n")
    if not sep:
        sys.exit(f"{path.name}: 先頭の設定と本文の間に --- の行がありません")
    meta = {}
    for line in head.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    for k in ("title", "description", "slug"):
        if k not in meta:
            sys.exit(f"{path.name}: {k} がありません")
    meta.setdefault("type", "article")
    meta.setdefault("order", "9")
    meta.setdefault("nav", meta["title"])
    return meta, body


def layout(site, meta, body, pages, ctx, updated):
    title = meta["title"] if meta["slug"] == "index" else f'{meta["title"]}｜{site["site_name"]}'
    ogurl = ""
    card = "summary"
    if site.get("base_url"):
        base = site["base_url"].rstrip("/") + "/"
        path = "" if meta["slug"] == "index" else f'{meta["slug"]}.html'
        ogurl = f'<meta property="og:url" content="{e(base + path)}">\n<link rel="canonical" href="{e(base + path)}">'
        # 共有されたときの画像（static/og.png。元は assets/og.html）。絶対 URL が要るので base_url があるときだけ出す
        if (STATIC / "og.png").exists():
            card = "summary_large_image"
            ogurl += (f'\n<meta property="og:image" content="{e(base + "og.png")}">'
                      '\n<meta property="og:image:width" content="1200">'
                      '\n<meta property="og:image:height" content="630">')
    nav = " ".join(
        f'<a href="{"index" if p["slug"] == "index" else p["slug"]}.html"'
        + (' aria-current="page"' if p["slug"] == meta["slug"] else "")
        + f'>{e(p["nav"])}</a>'
        for p in pages if p["nav"] != "-"  # nav: - のページはメニューに出さない（過去の回など）
    )
    # 広告の表示：ページの頭には短い1行（景品表示法のステマ規制では、末尾だけの表示は「分かりにくい表示」の例）。
    # くわしい説明はページの下（#ad）に置く。
    pr_notice = (
        '<p class="prline"><span class="pr">PR</span> 広告を含みます　<a href="#ad">くわしく</a></p>'
        if ctx.has_pr else ""
    )
    pr_foot = (
        '<p id="ad"><span class="pr">PR</span> このページには広告（アフィリエイトのリンク）を含みます。'
        '「PR」と付いたリンクから買い物があると、運営者に紹介料が入ることがあります。</p>'
        if ctx.has_pr else ""
    )
    amazon = site.get("amazon_associate_text", "")
    amazon_html = (f"<p>{e(amazon)}</p>" if amazon
                   else "<!-- Amazon アソシエイトの表示文（登録後に data/site.json の amazon_associate_text に入れる） -->")
    analytics = site.get("analytics_html", "")
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{'<meta name="robots" content="noindex, nofollow">' if site.get("noindex") else ""}
{f'<meta name="google-site-verification" content="{e(site["google_site_verification"])}">' if site.get("google_site_verification") else ""}
<title>{e(title)}</title>
<meta name="description" content="{e(meta["description"])}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(meta["description"])}">
<meta property="og:type" content="{"website" if meta["slug"] == "index" else "article"}">
<meta property="og:site_name" content="{e(site["site_name"])}">
<meta property="og:locale" content="ja_JP">
<meta name="twitter:card" content="{card}">
{ogurl}
<link rel="stylesheet" href="style.css">
<!-- アクセス解析タグ予定（README の「アクセス数の測り方」。data/site.json の analytics_html に入れると、ここに出る） -->
{analytics}
</head>
<body>
<header class="site"><div class="bar">
<p class="sitename"><a href="index.html"><img src="mark.svg" alt="" width="34" height="34">{e(site["site_name"])}</a></p>
<nav>{nav}</nav>
</div></header>
<main>
{pr_notice}
{body}
</main>
<footer class="site">
{pr_foot}
<p>このサイトは個人が運営する<strong>非公式</strong>のまとめです。東映アニメーション・各メーカー・各店とは関係ありません。値段や日程は変わることがあるので、買う前に必ず公式ページで確かめてください。</p>
<p>運営：{e(site["operator"])}（X：<a href="https://x.com/{e(site["x_account"])}" rel="noopener" target="_blank">@{e(site["x_account"])}</a>）｜<a href="about.html">このサイトについて・プライバシーポリシー</a></p>
{amazon_html}
<p class="small">最終更新日：{e(updated)}</p>
</footer>
<script>
/* 種類での絞り込み。動かなくても全部のカードが見える */
(function () {{
  var box = document.querySelector(".chips");
  if (!box) return;
  box.hidden = false;
  var btns = box.querySelectorAll("button");
  btns.forEach(function (b) {{
    b.addEventListener("click", function () {{
      var t = b.dataset.tag;
      btns.forEach(function (x) {{ x.setAttribute("aria-pressed", x === b ? "true" : "false"); }});
      document.querySelectorAll(".card[data-tag]").forEach(function (c) {{ c.hidden = !!t && c.dataset.tag !== t; }});
    }});
  }});
}})();
/* 「あと◯日」・受付終了を、見た日の日付（日本時間）で判定し直す。
   ページの作り直し（GitHub Actions）が遅れても、0時を過ぎたらすぐ切り替わる */
(function () {{
  var now = new Date(Date.now() + 9 * 3600 * 1000);
  var today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  function daysTo(iso) {{ var p = iso.split("-"); return Math.round((Date.UTC(+p[0], p[1] - 1, +p[2]) - today) / 86400000); }}
  /* 締切を過ぎたカードを「受付が終わったもの」へ移す */
  function moveEnded(c) {{
    var openSec = document.getElementById("open");
    if (!openSec || !c.closest(".cal") || c.closest(".endedbox")) return;
    var box = document.querySelector(".endedbox");
    if (!box) {{
      var sec = document.createElement("section"); sec.className = "cal";
      sec.innerHTML = '<details class="endedbox"><summary><h2 id="ended">受付が終わったもの</h2></summary><div class="grid"></div></details>';
      document.querySelector("main").appendChild(sec); box = sec.querySelector(".endedbox");
    }}
    var grid = box.querySelector(".grid"); grid.insertBefore(c, grid.firstChild);
    var h = box.querySelector("h2"); h.textContent = "受付が終わったもの（" + grid.querySelectorAll(".card").length + "件）";
  }}
  /* 商品ごとのページのバッジ */
  var head = document.querySelector(".item-head[data-deadline]");
  if (head) {{
    var l = daysTo(head.dataset.deadline), b = head.querySelector(".badge"), t = head.querySelector(".date");
    if (b) {{
      if (l < 0) {{ b.className = "badge ended"; b.textContent = "受付終了"; if (t) t.className = "date ended"; }}
      else b.textContent = l === 0 ? "受付中・今日まで" : "受付中・あと" + l + "日";
    }}
  }}
  /* 日めくり：きのう以前の日を消し、今日に印を付ける */
  document.querySelectorAll(".timeline li[data-date]").forEach(function (li) {{
    var l = daysTo(li.dataset.date), d = li.firstElementChild;
    if (l < 0) {{ li.hidden = true; return; }}
    if (d) d.classList.toggle("today", l === 0);
  }});
  var first = null, open = 0, week = 0;
  document.querySelectorAll(".card[data-deadline]").forEach(function (c) {{
    var left = daysTo(c.dataset.deadline);
    var badge = c.querySelector(".badge"), tile = c.querySelector(".date");
    if (!badge) return;
    c.classList.toggle("soon", left >= 0 && left <= 3);
    if (tile) tile.classList.toggle("soon", left >= 0 && left <= 3);
    if (left < 0) {{
      c.classList.add("ended"); badge.className = "badge ended"; badge.textContent = "受付終了";
      if (tile) tile.className = "date ended";
      moveEnded(c);
      return;
    }}
    badge.textContent = left === 0 ? "受付中・今日まで" : "受付中・あと" + left + "日";
    open++; if (left <= 7) week++;
    if (!first || left < first.left) first = {{ left: left, card: c }};
  }});
  var next = document.querySelector(".next");
  if (!next) return;
  if (!first) {{ next.hidden = true; return; }}
  next.href = "#" + first.card.id;
  next.querySelector(".next-num").innerHTML = first.left === 0 ? "<b>今日</b>まで" : "あと<b>" + first.left + "</b>日";
  next.querySelector(".next-date").textContent = first.card.dataset.md;
  var same = document.querySelectorAll('.card[data-deadline="' + first.card.dataset.deadline + '"]:not(.ended)').length;
  next.querySelector(".next-name").textContent = first.card.querySelector("h3").textContent + (same > 1 ? " ほか" + (same - 1) + "件" : "");
  var s = document.querySelectorAll(".stats b");
  if (s.length === 3) {{ s[0].textContent = open; s[1].textContent = week; }}
}})();
</script>
</body>
</html>
"""


def render(body, cal_rows, toys, site, today, ctx, updated):
    by_id = {r["id"]: r for r in cal_rows}
    by_id.update({r["id"]: r for r in toys})
    checked = sorted({r["checked"] for r in cal_rows if r["checked"]})
    checked_range = checked[0] if len(checked) == 1 else (f"{checked[0]}〜{checked[-1]}" if checked else "—")

    def row(key):
        if key not in by_id:
            sys.exit(f"差し込みの ID が見つかりません：{key}")
        return by_id[key]

    def sub(m):
        name, _, arg = m.group(1).partition(":")
        if name == "calendar":
            rows = [r for r in cal_rows if not arg or arg in r["issues"].split()]
            return calendar(rows, today, ctx)
        if name == "hero":
            return hero(cal_rows, today, site, updated)
        if name == "toys":
            return toys_table(toys, arg, ctx)
        if name == "status":
            return e(status_of(row(arg), today)[1])
        if name == "deadline":
            return e(deadline_text(row(arg)))
        if name == "buy":
            return buy_link(row(arg), ctx)
        if name == "site":
            return e(site[arg])
        if name == "updated":
            return e(updated)
        if name == "checked_range":
            return e(checked_range)
        if name == "x_link":
            a = e(site["x_account"])
            return f'<a href="https://x.com/{a}" rel="noopener" target="_blank">@{a}</a>'
        sys.exit(f"知らない差し込みです：{{{{{m.group(1)}}}}}")

    return re.sub(r"\{\{([a-z_]+(?::[A-Za-z0-9_\-]+)?)\}\}", sub, body)


# ---------------------------------------------------------------- 点検

class LinkCollector(HTMLParser):
    VOID = {"meta", "link", "br", "img", "input", "hr", "wbr", "source", "area", "base", "col", "embed", "track"}

    def __init__(self):
        super().__init__()
        self.links, self.ids, self.stack, self.errors = [], set(), [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        for k in ("href", "src"):
            if a.get(k):
                self.links.append(a[k])
        if tag not in self.VOID:
            self.stack.append((tag, self.getpos()))

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            self.errors.append(f"閉じタグの対応がずれています：</{tag}> 行{self.getpos()[0]}")
            # 回復：同じタグまで戻る
            while self.stack and self.stack[-1][0] != tag:
                self.stack.pop()
        if self.stack:
            self.stack.pop()


def check(out_dir):
    problems, external = [], set()
    pages = {}
    for f in sorted(out_dir.glob("*.html")):
        raw = f.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as ex:
            problems.append(f"{f.name}: UTF-8 で読めません（{ex}）")
            continue
        if "�" in text:
            problems.append(f"{f.name}: 文字化けの記号（U+FFFD）があります")
        if "{{" in text or "}}" in text:
            problems.append(f"{f.name}: 差し込みが残っています")
        p = LinkCollector()
        p.feed(text)
        if p.stack:
            problems.append(f"{f.name}: 閉じていないタグ {[t for t, _ in p.stack]}")
        problems += [f"{f.name}: {x}" for x in p.errors]
        pages[f.name] = p
    for name, p in pages.items():
        for link in p.links:
            if link.startswith(("http://", "https://")):
                external.add(link)
                continue
            if link.startswith(("mailto:", "data:", "javascript:")):
                problems.append(f"{name}: 使わない形式のリンク {link}")
                continue
            target, _, frag = link.partition("#")
            target = target or name
            if not (out_dir / target).exists():
                problems.append(f"{name}: リンク先のファイルがありません → {link}")
            elif frag and target.endswith(".html") and frag not in pages.get(target, LinkCollector()).ids:
                problems.append(f"{name}: ページ内の場所が見つかりません → {link}")
    return problems, external


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="まとめページを docs/ に生成する")
    ap.add_argument("--today", help="基準の日（YYYY-MM-DD）。省略すると日本時間の今日")
    args = ap.parse_args()
    today = parse_date(args.today, "--today") if args.today else datetime.now(JST).date()
    updated = ymd(today)

    site = json.loads((DATA / "site.json").read_text(encoding="utf-8-sig"))
    cal_rows = read_csv("calendar.csv")
    for r in cal_rows:
        r["_deadline"] = parse_date(r["deadline"], f'calendar.csv {r["_line"]}行目')
        for k in ("id", "name", "url", "checked"):
            if not r.get(k):
                sys.exit(f'calendar.csv {r["_line"]}行目：{k} が空です')
        parse_date(r["checked"], f'calendar.csv {r["_line"]}行目 checked')
        if r["pr"] not in ("0", "1", ""):
            sys.exit(f'calendar.csv {r["_line"]}行目：pr は 0 か 1')
    toys = read_csv("toys.csv")
    # 「最終更新日」は情報を確かめた最後の日。毎日自動で作り直しても、日付だけが進まないようにする
    updated = ymd(max(parse_date(r["checked"], "checked") for r in cal_rows))
    recs ={r["id"]: r for r in read_csv("recommend.csv")} if (DATA / "recommend.csv").exists() else {}
    unknown = set(recs) - {r["id"] for r in cal_rows}
    if unknown:
        sys.exit(f"recommend.csv の id が calendar.csv にありません：{unknown}")
    for r in cal_rows:
        r["_rec"] = recs.get(r["id"])
    ids =[r["id"] for r in cal_rows + toys]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        sys.exit(f"id が重なっています：{dup}")

    pages = []
    for f in sorted(CONTENT.glob("*.html")):
        meta, body = read_page(f)
        pages.append({**meta, "_body": body})
    pages.sort(key=lambda p: (int(p["order"]), p["slug"]))

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for f in STATIC.iterdir():
        shutil.copy(f, OUT / f.name)
    (OUT / ".nojekyll").write_text("", encoding="utf-8")

    for p in pages:
        ctx = Ctx()
        body = render(p["_body"], cal_rows, toys, site, today, ctx, updated)
        page = layout(site, p, body, pages, ctx, updated)
        name = "index.html" if p["slug"] == "index" else f'{p["slug"]}.html'
        (OUT / name).write_text(page, encoding="utf-8", newline="\n")
        print(f"作成：docs/{name}" + ("（PR 表記あり）" if ctx.has_pr else ""))

    n = 0
    for r in cal_rows:
        if not r["_rec"]:
            continue
        ctx = Ctx()
        meta = {"slug": f'i-{r["id"]}', "title": f'{r["name"]}は、どんな人におすすめ？',
                "description": f'{r["name"]}（{r["series"]}）が向いている人、選ぶときのポイント、気をつけたいことを、公式ページの情報からまとめました（非公式）。'}
        page = layout(site, meta, item_page(r, today, ctx), pages, ctx, updated)
        (OUT / f'i-{r["id"]}.html').write_text(page, encoding="utf-8", newline="\n")
        n += 1
    print(f"作成：商品ごとのページ {n}件（docs/i-*.html）")

    # 検索エンジン向けのページ一覧（公開先の URL が決まっていて、検索に出す設定のときだけ）
    base = (site.get("base_url") or "").rstrip("/")
    if base and not site.get("noindex"):
        names = sorted(f.name for f in OUT.glob("*.html"))
        locs = [base + "/" + ("" if x == "index.html" else x) for x in names]
        xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
        last = max(parse_date(r["checked"], "checked") for r in cal_rows).isoformat()
        xml += [f"<url><loc>{e(u)}</loc><lastmod>{last}</lastmod></url>" for u in locs]
        xml.append("</urlset>")
        (OUT / "sitemap.xml").write_text("\n".join(xml) + "\n", encoding="utf-8", newline="\n")
        print(f"作成：docs/sitemap.xml（{len(locs)}ページ）")

    problems, external = check(OUT)
    print(f"基準の日：{today}　外部リンク：{len(external)}件（公式ページ。開けるかは手で確認）")
    if problems:
        print("\n点検で見つかった問題：")
        for x in problems:
            print("  - " + x)
        sys.exit(1)
    print("点検：内部リンク・文字コード・タグの対応に問題なし")


if __name__ == "__main__":
    main()
