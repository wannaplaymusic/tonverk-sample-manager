# Tonverk Sample Manager（日本語ガイド）

🌐 [English](README.md) | [繁體中文](README.zh-TW.md) | **日本語** | 📖 **[日本語マニュアル](docs/USER_MANUAL.ja.md)** | 📖 **[User Manual (EN)](docs/USER_MANUAL.md)**

**Elektron Tonverk の SD カード音源ライブラリを、既存プロジェクトを壊さずに整理・監査・修復・正規化するためのローカル完結型 Python CLI / PySide6 GUI ツールキット（MIT ライセンス）。**

> **安全上のご注意・免責事項**
> - 書き込みコマンドを実行する前に、必ず Tonverk SD カード全体（特に `User/Projects/`）の**オフラインバックアップ**を行ってください。
> - 必ず最初に `--dry-run` でプレビューしてください。
> - **非公式ツールに関する免責**：本リポジトリは独立した非公式コミュニティ製ソフトウェアであり、**Elektron Music Machines MAV AB との提携・公認・スポンサー関係は一切ありません**。すべての商標は各権利者に帰属します。**本リポジトリにはコードのみが含まれており、商用・個人を問わずオーディオサンプル音源は一切含まれていません。**

---

## 主な機能（実機運用の5大トラブルを解決）

| Tonverk 実機の悩み | Tonverk Sample Manager での解決 |
|---|---|
| **macOS の `._*` 幽霊ファイル問題** | `clean-sd` の高速 `scandir` 走査で `._*`・`.DS_Store`・`__MACOSX` を一括削除（`--dry-run` と事後検証付き） |
| **`.elmulti` 読み込みエラー＆RAM圧迫診断** | macOS（NFD）と実機 Linux（NFC）の差異を自動検出（単一・複数WAV対応）、OS 1.5.2 の RAM 消費ランキング表示、`User/Projects/*.sst` を **Ref-Lock** 保護しつつ修復・`-1.0 dBFS` 正規化 |
| **Wavefinder ウェーブテーブルのピッチズレ** | ゼロSRCで ≤64フレーム / 48 kHz / 32-bit float 正規化・`WAVE_FORMAT_EXTENSIBLE` 対応・`_wt512r` 自動付与（2オクターブ高く再生される問題を防止） |
| **Overlook / elmconv / Modwerk との協調** | 書き込み・変換ツールの前後で使う「読み取り専用監査（`--json`対応）・幽霊ファイル削除・非破壊正規化」特化の相棒ツール |
| **大量のドラム単発WAVの手動整理** | 4信号 One-Shot / Loop 判定＋SHA-256重複排除で `.eldrum` 8スロットキットを自動生成 |
| **exFAT SDカード書き込み時の破損リスク** | アトミック書込（`fsync`＋リトライ置換）とローカルバックアップ＋ワンクリック Rollback に対応 |

---

## 30秒・ノーリスク体験（ローカル Web ワークベンチ / CLI）

**Python 不要のスタンドアロン版**：[GitHub Releases](https://github.com/wannaplaymusic/tonverk-sample-manager/releases) から macOS / Windows / Linux 版（**FFmpeg 同梱**）をダウンロードして解凍・実行するだけで、ブラウザ上に 100% オフラインの日本語ワークベンチ（`127.0.0.1`・全5マシン対応・16/24/32-bit WAV試聴対応・デモサンドボックス内蔵）が自動起動します。

ソースコードから外部依存ゼロで直接起動する場合：

```bash
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager

# ローカル Web ワークベンチを起動（ブラウザ自動起動・日本語対応）
python3 run.py --lang ja web

# または CLI で仮想サンドボックスを体験（SDカード不要）
python3 run.py --lang ja demo
```

実機 SD カードを接続した後の読み取り専用診断：

```bash
python3 run.py init         # SDカードを自動検出し config.toml を作成
python3 run.py doctor       # Python・パス・ffmpeg・GUI環境チェック
python3 run.py multi-audit  # .elmulti 健全性診断（読み取り専用）
python3 run.py wt-audit     # ウェーブテーブル診断（読み取り専用）
python3 run.py clean-sd --dry-run
```

---

## 詳細ドキュメント・関連リンク

- 詳細マニュアル（日本語）：[docs/USER_MANUAL.ja.md](docs/USER_MANUAL.ja.md)
- 詳細マニュアル（英語）：[docs/USER_MANUAL.md](docs/USER_MANUAL.md)
- 詳細マニュアル（繁体字中国語）：[docs/USER_MANUAL.zh-TW.md](docs/USER_MANUAL.zh-TW.md)
- 作者（Uncler M）日本語公式ページ：[wannaplaymusic.github.io/unclerm-sync/ja/](https://wannaplaymusic.github.io/unclerm-sync/ja/)
- 4K ハードウェア実演アーカイブ：[youtube.com/@unclerm](https://www.youtube.com/@unclerm)
