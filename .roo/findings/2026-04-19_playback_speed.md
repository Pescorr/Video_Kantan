# 再生速度調整機能 分析レポート

## 概要

VideoKantanには、スライダーによる再生速度調整機能（0.10x〜3.00x）が実装されている。
現在の仕様ではスライダーのみで速度調整が可能だが、細かい値の入力が難しいため、
手入力による速度調整機能の追加が検討されている。

## 関連ファイル

| ファイル | 役割 |
|---------|------|
| [`gui/player_widget.py`](gui/player_widget.py:192) | 速度UI（ラベル+スライダー） |
| [`core/player_engine.py`](core/player_engine.py:52) | 速度管理・適用エンジン |
| [`gui/app.py`](gui/app.py:254) | UIとエンジンの接続 |
| [`core/audio_bridge.py`](core/audio_bridge.py:82) | 音声再生速度設定 |
| [`core/audio_scrubber.py`](core/audio_scrubber.py:39) | AUDIOSTRETCHモード用速度管理 |
| [`gui/seekbar_widget.py`](gui/seekbar_widget.py:44) | スクラブ速度追跡 |

## Mermaid フロー図

```mermaid
flowchart TD
    A[GUI: PlayerWidget] -->|valueChanged| B[_on_speed_changed value:int]
    B --> C[speed = value / 100.0]
    C --> D[lbl_speed.setText x1.00形式]
    D --> E[speed_changed.emit speed:float]
    E --> F[App: _on_speed_changed]
    F --> G[engine.set_speed speed:float]
    G --> H{AUDIOSTRETCHモード?}
    H -->|Yes| I[AudioScrubber.update_continuous_speed]
    H -->|No| J{音声有効?}
    J -->|Yes| K[AudioBridge.set_playback_rate]
    J -->|No| I
    I --> L[内部_speed更新]
    K --> L
    L --> M[_playback_loopでsleep_interval反映]
```

## 速度データフロー

```mermaid
flowchart LR
    A[slider_speed: QSlider] -->|10-300| B[_on_speed_changed]
    B --> C[値/100.0]
    C --> D[lbl_speed: QLabel]
    C --> E[speed_changed Signal]
    E --> F[_on_speed_changed in App]
    F --> G[engine.set_speed]
    G --> H{モード}
    H -->|AUDIOSTRETCH| I[AudioScrubber._scrub_speed]
    H -->|通常| J[AudioBridge._player.setPlaybackRate]
    J --> K[QMediaPlayerネイティブ]
    I --> L[_playback_loop sleep反映]
    K --> L
```

## 変数解説

### PlayerWidget (gui/player_widget.py)

| 変数名 | 型 | 用途 | 定義箇所 |
|--------|-----|------|---------|
| `lbl_speed` | QLabel | 現在速度表示（"x1.00"形式） | [`player_widget.py:195`](gui/player_widget.py:195) |
| `slider_speed` | QSlider | 速度スライダー（10-300範囲） | [`player_widget.py:204`](gui/player_widget.py:204) |

### PlayerEngine (core/player_engine.py)

| 変数名 | 型 | 用途 | 定義箇所 |
|--------|-----|------|---------|
| `_speed` | float | 現在設定された再生速度 | [`player_engine.py:53`](core/player_engine.py:53) |
| `_audiostretch_mode` | bool | AUDIOSTRETCHモード有効フラグ | [`player_engine.py:59`](core/player_engine.py:59) |
| `_playback_mode` | PlaybackMode | 再生モード（normal/reverse/boomerang） | [`player_engine.py:56`](core/player_engine.py:56) |

### AudioScrubber (core/audio_scrubber.py)

| 変数名 | 型 | 用途 | 定義箇所 |
|--------|-----|------|---------|
| `_scrub_speed` | float | サンプル/出力サンプル比率 | [`audio_scrubber.py:39`](core/audio_scrubber.py:39) |
| `_current_pos` | float | サンプル位置（浮動小数点） | [`audio_scrubber.py:38`](core/audio_scrubber.py:38) |

## 関数一覧

### PlayerWidget

| 関数名 | 引数 | 戻り値 | 説明 |
|--------|------|--------|------|
| [`_on_speed_changed()`](gui/player_widget.py:326) | `value: int` | None | スライダー値変更時、速度を計算してSignal発行 |
| [`_reset_speed()`](gui/player_widget.py:331) | なし | None | スライダーを100（x1.00）にリセット（ダブルクリック） |

### PlayerEngine

| 関数名 | 引数 | 戻り値 | 説明 |
|--------|------|--------|------|
| [`set_speed()`](core/player_engine.py:89) | `speed: float` | None | 再生速度を設定（0.10〜3.00にクリップ） |
| [`speed` property](core/player_engine.py:86) | なし | `float` | 現在の再生速度を取得 |

### AudioBridge

| 関数名 | 引数 | 戻り値 | 説明 |
|--------|------|--------|------|
| [`set_playback_rate()`](core/audio_bridge.py:82) | `rate: float` | None | QMediaPlayerの再生速度を設定 |

### AudioScrubber

| 関数名 | 引数 | 戻り値 | 説明 |
|--------|------|--------|------|
| [`update_continuous_speed()`](core/audio_scrubber.py:168) | `speed: float` | None | 連続再生中の速度を更新 |
| [`start_continuous()`](core/audio_scrubber.py:128) | `time_sec: float, speed: float` | None | 連続再生を開始（負値で逆再生） |

## 現在の速度調整仕様

| 要素 | 値 |
|------|-----|
| スライダー範囲 | 10 〜 300 |
| 実際の速度範囲 | 0.10x 〜 3.00x |
| デフォルト値 | 100 (x1.00) |
| ステップ値 | 5 (0.05刻み) |
| 表示形式 | "x{速度:.2f}" （例: x1.25） |

## 手入力機能追加の提案

現在のスライダーのみでは以下の課題がある:

1. **刻みが粗い**: ステップ5（0.05刻み）のため、x1.125のような細かい値が入力できない
2. **正確な値の設定が困難**: x1.333など、特定の値に正確に合わせるのが難しい

### 提案1: 入力フィールドの追加

```
[ x1.00 ] [____] ▶
   表示   入力フィールド
```

- QLabelの隣にQLineEditを追加
- 入力値を即時反映
- 範囲チェック（0.10〜3.00）
- Enterキーで適用、Escでキャンセル

### 提案2: スライダーの解像度向上

- スライダーの内部範囲を拡大（例: 1000-30000、0.001刻み）
- 表示は従来通り

### 提案3: 両方の実装

- 高精度スライダー + 手入力フィールド
- ユーザーの好みに応じて選択可能
