# Tonverk Sample Manager — 日本語ユーザーマニュアル・操作ガイド

🌐 [English](USER_MANUAL.md) | [繁體中文操作手冊](USER_MANUAL.zh-TW.md) | **日本語** | [README.ja.md に戻る](../README.ja.md)

> **対応ハードウェア**: Elektron Tonverk (OS 1.3 – OS 1.5.2+)  
> **動作環境**: macOS / Windows / Linux · Python 3.11+（CLI は外部依存ゼロ、GUI は `PySide6`、Grainer/Single の 48 kHz 変換のみ `ffmpeg` を使用）

---

## 1. 安全に関する4つの鉄則（最初に必ずお読みください）

実際の Elektron Tonverk SD カードを操作する前に、以下の4点を必ず守ってください：

1. **最初に SD カード全体をローカルへバックアップ**：特に `User/Projects/` と `User/Presets/` は必ず事前にオフラインバックアップを取ってください。
2. **必ず `--dry-run`（読取専用プレビュー）を先に実行**：書き込みを行う全コマンドに `--dry-run` または専用の読取専用コマンド（`preview` / `wt-audit` / `multi-audit`）があります。
3. **`Elektron/` と `.system/` には一切触れません**：本ツールは `User/` 配下のみを整理し、元のサンプルライブラリ（`Samples/`）は **100% 読取専用**として扱います。
4. **作業後はゴミファイル掃除と安全な取り外し**：macOS が exFAT SD カード上に生成する `._*` や `.DS_Store` を削除するため、作業終了時に `python3 run.py clean-sd --all --eject` を実行してください（macOS / Windows / Linux すべてで安全な取り外しに対応）。

---

## 2. クイックスタート

### 2.1 インストール（開発者・CLI 利用者）

```bash
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager

# 任意: tonverk-mgr コマンドとして登録
pip install -e .

# 任意: デスクトップ GUI (PySide6) を有効化
pip install -e ".[gui]"
```

Grainer / Single Player の 48 kHz 変換を使う場合のみ `ffmpeg` を導入してください：
- **macOS**: `brew install ffmpeg`
- **Windows**: `winget install Gyan.FFmpeg`
- **Linux**: `sudo apt install ffmpeg`

### 2.2 30秒・ノーリスク体験（SD カード不要）

実機 SD カードを接続せずに、内蔵の仮想サンドボックスで全診断機能を安全に試せます：

```bash
python3 run.py --lang ja demo
```

`./sandbox_tonverk/` にテスト用のドラム単音・ループ・256フレーム波表・NFD文字化け `.elmulti` を自動生成して読取専用プレビューを実行します（確認後はフォルダごと削除して問題ありません）。

### 2.3 実機 SD カードの初回セットアップ（読取専用）

```bash
# 1. マウント済みの Tonverk SD カードを自動検出し config.toml を生成
python3 run.py init
# （ドライブ文字を手動指定する場合の例: python3 run.py init --sd-root E:/）

# 2. 環境・SDカード・ffmpeg・GUI の状態を一括チェック
python3 run.py doctor

# 3. 100% 読取専用の事前診断
python3 run.py --lang ja multi-audit --show-issues
python3 run.py --lang ja wt-audit
python3 run.py --lang ja preview
```

> **デスクトップ GUI のゼロ設定起動**：`python3 app.py` を初回起動すると、Tonverk SD カードが挿さっていれば自動で `config.toml` を作成して開きます。未接続の場合もエラー終了せず、「SDカードフォルダを選択」または「デモ・サンドボックスを起動」を選べる案内ダイアログが表示されます。

---

## 3. マシン別・基本操作ガイド

### 3.1 Subtracks ドラムキット（`.eldrum`）
- 4重シグナル（フォルダ/BPM語彙・ACID/SMPLチャンク・カテゴリ別再生時間・PCM波形解析）でループを自動隔離し、SHA-256 で重複を排除して 8スロットの `.eldrum` を自動生成します。
```bash
python3 run.py --lang ja preview --show-files --show-sample-toml
python3 run.py --lang ja build --dry-run
python3 run.py --lang ja build --save-catalog
python3 run.py --lang ja validate
```

### 3.2 Wavefinder / Waveswarmer ウェーブテーブル
- **ゼロ SRC（サンプルレート変換なし）**で位相周期を保ったまま、最大 64 フレーム・48 kHz ヘッダ・32-bit float へ正規化し、`clm ` チャンク削除・DCオフセット除去・`_wt512r` 自動付与を行います。`User/Projects/*.sst` と `User/Presets/*.tvpst` をスキャンする **Ref-Lock** により使用中の波表は移動しません。
```bash
python3 run.py --lang ja wt-audit --show-files
python3 run.py --lang ja wt-organize --dry-run
python3 run.py --lang ja wt-organize
# やり直す場合（ワンクリック復元）
python3 run.py --lang ja wt-rollback --dry-run
```

### 3.3 Multi Player（`.elmulti`）診断・修復・整理
- macOS の NFD 濁点/アクセント分解（`Å`/`Ä`/`Ö`）による Tonverk Linux 上での「File not found」エラー、32-bit float の `+0 dBFS` 超えクリッピング、および **OS 1.5.2 のマルチサンプル RAM 消費量トップ10** を診断・修復します。
```bash
python3 run.py --lang ja multi-audit --show-issues
python3 run.py --lang ja multi-fix --dry-run
python3 run.py --lang ja multi-fix
python3 run.py --lang ja multi-organize --dry-run
python3 run.py --lang ja multi-rollback --dry-run
```

### 3.4 Grainer & Single Player / OS 1.5 Stretcher
- 読取専用のソースライブラリから厳選・48 kHz 正規化して `User/Single Samples/` に出力します（SHA-256 重複排除・ロールバック対応）。
```bash
python3 run.py --lang ja grainer-curate --dry-run
python3 run.py --lang ja single-curate --dry-run
python3 run.py --lang ja single-rollback --dry-run
```

### 3.5 SD カード全体のゴミファイル掃除 & 安全な取り外し
```bash
# 読取専用の調査
python3 run.py --lang ja clean-sd --all --dry-run

# 全カード掃除（.system/ は厳格に保護）＋ 0件検証 ＋ 安全に取り外し
python3 run.py --lang ja clean-sd --all --eject
```

---

## 4. トラブルシューティング

| 症状 | 原因と対処法 |
| :--- | :--- |
| **読み取り専用エラー (`Read-only file system`)** | SD カード側面の物理ロックスイッチ（Lock）が ON になっています。解除して挿し直してください。 |
| **アクセス権限エラー (`Permission denied`)** | macOS は「システム設定 → プライバシーとセキュリティ → ファイルとフォルダ（リムーバブルボリューム）」で許可を ON にしてください。Windows はエクスプローラーや他アプリがファイルを開いていないか確認してください。 |
| **空き容量不足エラー** | ローカルの `./backups/` または SD カードの空き容量を確認してください（本ツールは書き込み前に空き容量を事前検証して安全停止します）。 |
| **表示言語を日本語に固定したい** | 環境変数 `TONVERK_LANG=ja` を設定するか、コマンドに `--lang ja` を付けて実行してください。GUI 右上の言語ボタンからも `English → 繁體中文 → 日本語` を即時切り替えできます。 |
