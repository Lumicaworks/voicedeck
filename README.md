# VoiceDeck

Discord通話で使える **リアルタイム音声エフェクト（リバーブ・エコー・ラジオ・電話・ロボット・低音）** ＋ **効果音サンプラー（放送禁止ピー音・カスタム音声追加可）** アプリです。  
**Stream Deck** からは「ホットキー」または「ローカルHTTP API（URLをバックグラウンドで開く）」のどちらでもボタン操作できます。

## ダウンロード（Windows用・インストール不要）

- 最新版: **[VoiceDeck.exe をダウンロード](https://github.com/Lumicaworks/voicedeck/releases/latest/download/VoiceDeck.exe)**
- リリース一覧: https://github.com/Lumicaworks/voicedeck/releases
- Python のインストールは不要です。ダウンロードした `VoiceDeck.exe` をダブルクリックで起動してください（初回はWindowsの警告が出ることがあります。「詳細情報」→「実行」）。

## 1. 事前準備（Discordに音を載せるため）

Discordのマイクに加工後の音声＋効果音を送るため、仮想オーディオケーブル（無料）をインストールしてください。

- **VB-Audio Virtual Cable**: https://vb-audio.com/Cable/
  - ダウンロードして `VBCABLE_Setup_x64.exe` を管理者として実行 → PC再起動（またはオーディオ再認識）

## 2. VoiceDeck と Discord の設定

1. `VoiceDeck.exe`（または `run.bat`）を起動
2. VoiceDeck上部の設定：
   - **マイク入力**: 普段使っているマイク
   - **Discordへ送る出力(仮想マイク)**: `CABLE Input (VB-Audio Virtual Cable)`
   - **自分用モニター(任意)**: 効果音を自分も聴きたい場合はヘッドホン等を選択（「効果音を自分にも返す」にチェック）
3. **「▶ 音声エンジン開始」** をクリック
4. **Discord** の「ユーザー設定 → 音声・ビデオ」：
   - **入力デバイス** を **`CABLE Output (VB-Audio Virtual Cable)`** に変更

## 3. Stream Deck での連携方法（2通り）

### 方法A：Webサイトアクション（他アプリとキー競合しない・おすすめ）
1. VoiceDeckの各エフェクト・効果音右横にある **`URL`** ボタンをクリック（URLがコピーされます）
2. Stream Deck で **「システム → Webサイト」** をボタンに配置
3. コピーしたURL（例: `http://127.0.0.1:48920/api/effect/reverb/toggle`）を貼り付け
4. **「バックグラウンドで開く（Open in background）」** にチェックを入れる

### 方法B：ホットキーアクション
1. VoiceDeckの各項目横にあるキー表示ボタン（例：`Ctrl+Alt+F1`）をクリックして好きなキーを設定（`F13`〜`F24` も使えます）
2. Stream Deck で **「システム → ホットキー」** に同じキーを設定

## 主なローカルAPI一覧 (`http://127.0.0.1:48920`)

- `GET /api/effect/reverb/toggle`（`on` / `off` も可。`echo`, `radio`, `phone`, `robot`, `low_voice` も同様）
- `GET /api/effect/clear`（全エフェクトOFF）
- `GET /api/sfx/beep/play`（`?duration=1.0` で秒数指定可）
- `GET /api/sfx/beep/hold_toggle`（ピー音ON/OFFトグル）
- `GET /api/sfx/pinpon/play`, `bubu/play`, `chime/play`, `custom_.../play`
- `GET /api/sfx/stop`（効果音全停止）
