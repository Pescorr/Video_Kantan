# otokantan 設計ドキュメント

## 1. 概要

### 目的
音声ファイルから任意の区間（A-B地点）を簡単かつ正確に指定し、ループ再生および切り出し（エクスポート）を行うための軽量ツール。`video_kantan` の直感的な操作感を音声向けに最適化する。

### 背景
- `video_kantan` の A-B指定・ループ再生UXを音声データに適用したい。
- 音楽のサンプリングや、特定の音声箇所の精査を効率化したい。

### 制約条件
- **ベース技術**: Python + PySide6 + FFmpeg を使用。
- **視認性**: 映像の代わりに「波形表示（Waveform）」を導入し、視覚的な位置指定を可能にする。
- **低遅延**: ループ再生時の継ぎ目のなさを重視する。

---

## 2. アーキテクチャ

### 構造図
```mermaid
graph TD
    subgraph GUI_Layer [GUI Layer - PySide6]
        App[OtoKantanApp] --> WaveformWidget[WaveformWidget / Seekbar]
        App --> OptionsPanel[OptionsPanel]
        App --> PlayerControl[PlayerControl]
    end

    subgraph Core_Layer [Core Layer - Logic]
        App --> AudioEngine[AudioEngine]
        AudioEngine --> AudioBridge[AudioBridge / playback]
        AudioEngine --> AudioScrubber[AudioScrubber / reverse/scrub]
        AudioEngine --> AudioMetadata[AudioMetadata]
    end

    subgraph OS_Layer [OS / Tool Layer]
        AudioEngine --> FFmpeg[FFmpegWrapper]
        FFmpeg --> AudioFile[(Audio Files)]
    end

    WaveformWidget -- "A/B Point Change" --> AudioEngine
    PlayerControl -- "Play/Mode/Speed" --> AudioEngine
    OptionsPanel -- "Export Request" --> FFmpeg
```

### 主要コンポーネントの変更点
- **`PlayerWidget` $\rightarrow$ `WaveformWidget`**: 
    - 映像表示エリアを音声波形描画エリアに変更。
    - 波形に基づいた A/B マーカーのドラッグ操作を実現。
- **`PlayerEngine` $\rightarrow$ `AudioEngine`**: 
    - 映像フレームのデコード処理を削除し、音声ストリーム管理に特化。
    - `AudioBridge` (通常再生) と `AudioScrubber` (逆再生・シーク) の連携を継承。
- **`operations.py`**:
    - 映像フィルタ（crop等）を削除し、音声向けエクスポート設定（ビットレート、フォーマット等）を実装。

---

## 3. 実装計画

### ステップ1：基盤構築（Core）
- [ ] `FFmpegWrapper` の移植と音声向け最適化。
- [ ] `AudioMetadata` クラスの作成（サンプリングレート、チャンネル数、再生時間の取得）。
- [ ] `AudioEngine` の実装（A-Bループ、速度変更、逆再生ロジックの移植）。

### ステップ2：波形表示UIの実装（GUI）
- [ ] `WaveformWidget` の作成。
    - FFmpeg を使用して音声データを抽出し、描画用にダウンサンプリング。
    - 波形上の A/B マーカーによる範囲指定機能。
- [ ] `OtoKantanApp` メインウィンドウの構築（`video_kantan` のレイアウトをベースに最適化）。

### ステップ3：再生・エクスポート機能の完成
- [ ] A-B区間のシームレスなループ再生の実装。
- [ ] 逆再生・ブーメラン再生の音声版実装。
- [ ] 指定区間の切り出しエクスポート機能（MP3, WAV, FLAC 等）。

### リスクと対策
- **リスク**: 波形表示時のメモリ消費と負荷。
    - **対策**: ピークデータ（最大振幅）のみを抽出して保持し、描画負荷を軽減する。
- **リスク**: ループ境界でのクリックノイズ。
    - **対策**: ループ端に極小のクロスフェードを適用することを検討。

---

## 4. ディレクトリ構成（提案）

```text
otokantan/
├── main.py               # エントリポイント
├── requirements.txt       # 必要ライブラリ
├── core/
│   ├── __init__.py
│   ├── ffmpeg_wrapper.py  # FFmpeg操作
│   ├── audio_engine.py    # 再生ロジック
│   ├── audio_bridge.py    # 通常再生用
│   ├── audio_scrubber.py  # 逆再生/シーク用
│   ├── metadata.py        # 音声メタデータ
│   ├── operations.py      # 切り出しコマンド構築
│   └── i18n.py            # 多言語対応
└── gui/
    ├── __init__.py
    ├── app.py            # メインウィンドウ
    ├── waveform_widget.py # 波形表示・シークバー
    └── options_panel.py  # エクスポート設定
```
