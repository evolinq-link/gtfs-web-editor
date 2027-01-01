# 設計ドキュメント

GTFS 管理・閲覧・編集 Web システムの設計書。実装より先に合意を取るための文書で、実装が進んだら**実装に合わせて更新する**（要件51-15）。

| # | ドキュメント | 内容 | 状態 |
|---|---|---|---|
| 01 | [architecture-and-database](01-architecture-and-database.md) | 要件整理 / アーキテクチャ / 技術選定 / GTFS-JP 準拠方針 / DB 設計 / Import・Export / Shape・経路探索 / セキュリティ / ロードマップ | レビュー待ち |
| 02 | [api-design](02-api-design.md) | REST API（エンドポイント / 権限 / Request / Response / Error） | レビュー待ち |
| 03 | [ui-design](03-ui-design.md) | 画面一覧 / 遷移 / 主要画面の詳細 / 状態管理方針 / GTFS-JP 移行フロー | レビュー待ち |

Phase 5（実装計画）は 01 の J 章（Milestone 一覧）+ 03 の 22 章（UI 側の成果物）に記載。次は Phase 6 以降の実装。

## 準拠仕様

**公共交通運行情報標準データ仕様（GTFS-JP）第 4.0 版**（令和8年3月19日・国土交通省総合政策局）+ GTFS 国際標準。

現在のリリースの対応範囲は **GTFS Static の基本17ファイル**（基本15 + Pathways 2）と旧版 JP 4ファイルの Import です。Fares V2・Flex は原本保持のみ、GTFS Realtime は未対応（M9）、GBFS は対象外です。最新の範囲は [README](../../README.md) を正とします。

手元データは版が混在するため、Parser は全版の和集合を受け入れ、**版依存の分岐は Validation と Export の 2 箇所のみ**に閉じる（01 の A-5-6）。

## 確定済みの設計判断

| 論点 | 決定 | 参照 |
|---|---|---|
| GTFS-JP | 一級対応。旧版（初版〜第3版）も Import 可 | 01 A-5 |
| データの版 | 混在。Dataset 単位のプロファイルで制御 | 01 A-5-6 |
| 編集対象 | Import した Dataset を直接編集 | 01 E-7, E-8 |
| 経路探索 | `RoutingAdapter` で engine 非依存。既定は Valhalla（bus costing） | 01 H-1 |
| Flex 拡張 | Tier D（原本保持のみ）。専用テーブルを作らない | 01 D-13 |
| Fares V2 | 今回は Tier D（原本保持のみ）。正規化・編集は実需が出たら Tier C へ昇格 | 01 D-13, J-4 |
| リソース指定 | 内部 PK。GTFS 文字列 ID はパスに使わない | 02 1-1 |
| 認証 | HttpOnly Cookie セッション + CSRF トークン | 01 I-1, 02 1-4 |
| 保存モデル | 明示保存が基本。表は行単位、Shape は編集セッション、読み仮名のみ即時保存 | 03 1-2, 1-3, 1-4 |
| 汎用テーブル UI | `/api/spec/tables` 駆動。19 テーブルを1コンポーネントで描く | 02 6-10, 03 6章 |
| 経路生成の Preview | 生成結果・下書き・サーバ状態を3層に分離し、保存まで2段階 | 03 9-1 |

## 実装着手前にやること

**J-4 ファイル出現調査**（01 の J-4）。手元の全 GTFS ZIP を取り込んで `dataset_files` を集計し、任意ファイルの実在状況と版の分布を確認する。Tier 表と Milestone 8.5 の可否をここで確定させる。判断基準は「仕様にあるから作る」ではなく**「データにあるから作る」**。
