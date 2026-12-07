# プリキュアグッズ予約メモ（非公式）

大人のプリキュアファン向けに、グッズ・コラボの予約締切を近い順にまとめる、個人運営の非公式サイトです。東映アニメーション・各メーカー・各店とは関係ありません。

- サイト：https://dice-k-lab8787.github.io/precure-goods-memo/
- 公式の画像・ロゴ・キャラクターの絵は使っていません。値段や日程は公式ページで確かめたものだけを載せ、確かめられなかった項目は「未確認」と書いています

## 仕組み

`data/`（表）と `content/`（本文）から、`python build.py` が `docs/` に HTML を作ります。Python の標準ライブラリだけで動きます（3.10 以上）。`docs/` を GitHub Pages で公開しています。

- `data/calendar.csv`：締切カレンダー（1行＝1商品）
- `data/recommend.csv`：商品ごとの「どんな人におすすめか」
- `data/toys.csv`：おもちゃの表
- `data/site.json`：サイト名などの設定
- `static/`：見た目（CSS・自作の図）
