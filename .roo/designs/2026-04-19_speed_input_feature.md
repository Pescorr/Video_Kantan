# 再生速度手入力機能 設計ドキュメント

## 1. 概要

### 1.1 目的
VideoKantanの再生速度調整機能に手入力フィールドを追加し、スライダーだけでは難しい細かい速度値の正確な入力を可能にする。

### 1.2 背景
現在の再生速度調整はQSliderのみで実装されており、以下の課題がある:
- ステップ値が5（0.05刻み）のため、x1.125やx1.333のような細かい値が入力できない
- 特定の速度値に正確に合わせる際に、スライダーの微調整が困難

### 1.3 制約条件
- Qt(PySide6)の標準ウィジェットを使用
- 既存のスライダー機能との双方向同期を維持
- 速度範囲は既存の仕様（0.10x〜3.00x）を維持
- GUIスタイルは既存のダークテーマ（#333333背景、#ffffff文字）に統一

## 2. アーキテクチャ

### 2.1 コンポーネント構造

```mermaid
flowchart TD
    subgraph GUI
        A[lbl_speed: QLabel]
        B[speed_input: QLineEdit 新設]
        C[slider_speed: QSlider]
    end

    subgraph Logic
        D[_on_speed_input_changed: 新設]
        E[_on_speed_changed: 既存]
        F[_sync_slider_from_speed: 新設]
    end

    subgraph Signal
        G[speed_changed Signal]
    end

    A -->|表示のみ| D
    B -->|Enter/Return| D
    C -->|valueChanged| E
    D -->|値更新| G
    E -->|値更新| G
    G -->|スライダー同期| F
    F -->|setValue| C
```

### 2.2 データフロー

```mermaid
sequenceDiagram
    participant U as ユーザー
    participant I as speed_input (QLineEdit)
    participant M as _on_speed_input_changed
    participant S as slider_speed (QSlider)
    participant E as _on_speed_changed
    participant App as App

    U->>I: 値を入力 (例: 1.25)
    I->>M: returnPressed
    M->>M: 値を検証 (0.10-3.00)
    M->>M: lbl_speed更新
    M->>S: _sync_slider_from_speed
    S->>E: valueChanged
    E->>App: speed_changed.emit

    App->>E: (信号受信)
    E->>M: lbl_speed更新
    M->>I: 値を更新
```

### 2.3 UIレイアウト

```
┌─────────────────────────────────────────────────────────┐
│  [x1.00] │ 1.00 │ [====|====]  │  ◄◄  │  ◄►  │
│   ラベル   │ 入力  │    スライダー   │ 逆再生 │ ボomerang│
└─────────────────────────────────────────────────────────┘
```

- `lbl_speed`: 既存（"x1.00"形式）
- `speed_input`: 新設（"1.00"形式、幅60px）
- `slider_speed`: 既存（幅100px）

## 3. 実装計画

### 3.1 ステップ1: QLineEditの追加

**対象ファイル**: [`gui/player_widget.py`](gui/player_widget.py:192)

**変更内容**:
1. `speed_input` (QLineEdit) を新設
2. `lbl_speed` の隣に配置
3. スタイル設定（既存UIに統一）
4. ツールチップ設定

**実装イメージ**:
```python
# lbl_speed の後に追加
self.speed_input = QLineEdit()
self.speed_input.setText("1.00")
self.speed_input.setFixedWidth(60)
self.speed_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
self.speed_input.setValidator(QDoubleValidator(0.10, 3.00, 3, self))
self.speed_input.returnPressed.connect(self._on_speed_input_changed)
self.speed_input.setToolTip(tr("tooltip_speed_input"))
btn_layout.addWidget(self.speed_input)
```

### 3.2 ステップ2: 入力ハンドラの追加

**対象ファイル**: [`gui/player_widget.py`](gui/player_widget.py:326)

**変更内容**:
1. `_on_speed_input_changed()` メソッドを新設
2. `_reset_speed()` メソッドを修正（入力フィールドもリセット）

**実装イメージ**:
```python
def _on_speed_input_changed(self):
    """手入力フィールドから速度を設定"""
    text = self.speed_input.text()
    try:
        speed = float(text)
        speed = max(0.10, min(speed, 3.00))  # 範囲クリップ
        # スライダーとラベルを更新
        self.slider_speed.setValue(int(speed * 100))
        self.lbl_speed.setText(f"x{speed:.2f}")
        self.speed_changed.emit(speed)
    except ValueError:
        pass  # 無効な入力は無視

def _reset_speed(self):
    self.slider_speed.setValue(100)
    self.speed_input.setText("1.00")
```

### 3.3 ステップ3: スライダー同期の修正

**対象ファイル**: [`gui/player_widget.py`](gui/player_widget.py:326)

**変更内容**:
1. `_on_speed_changed()` メソッドを修正（入力フィールドも更新）
2. `_sync_slider_from_speed()` メソッドを新設（スライダー値から入力フィールドを更新）

**実装イメージ**:
```python
def _on_speed_changed(self, value: int):
    speed = value / 100.0
    self.lbl_speed.setText(f"x{speed:.2f}")
    self.speed_input.setText(f"{speed:.2f}")  # 追加
    self.speed_changed.emit(speed)
```

### 3.4 ステップ4: 国際化（i18n）

**対象ファイル**: [`core/i18n.py`](core/i18n.py:236)

**変更内容**:
1. `tooltip_speed_input` の翻訳エントリを追加

**実装イメージ**:
```python
"tooltip_speed_input": {
    "ja": "再生速度を手入力（0.10〜3.00）",
    "en": "Enter playback speed (0.10-3.00)",
},
```

### 3.5 リスクと対策

| リスク | 影響度 | 対策 |
|--------|--------|------|
| 無効な入力（文字列等） | 低 | QDoubleValidatorで数値範囲を制限 |
| 入力中のスライダー値の不一致 | 低 | 入力完了時に両方を同期 |
| 範囲外入力（0.10未満、3.00超） | 低 | validatorで範囲制限、クリップ処理 |
| 既存機能との干渉 | 中 | テストでスライダー・入力・リセットの同期を確認 |

## 4. 変更予定ファイル一覧

| ファイル | 変更内容 |
|---------|---------|
| [`gui/player_widget.py`](gui/player_widget.py:192) | QLineEdit追加、ハンドラ追加・修正 |
| [`core/i18n.py`](core/i18n.py:236) | 翻訳エントリ追加 |

## 5. テスト項目

| テスト項目 | 期待動作 |
|-----------|---------|
| 正常入力（1.25） | x1.25に設定、スライダーが125に移動 |
| 範囲内最小（0.10） | x0.10に設定 |
| 範囲内最大（3.00） | x3.00に設定 |
| 範囲外入力（0.05） | x0.10にクリップ |
| 範囲外入力（5.00） | x3.00にクリップ |
| 文字列入力（abc） | 無視、変更なし |
| スライダー操作 | 入力フィールドが連動して更新 |
| リセット（ダブルクリック） | x1.00にリセット、入力フィールドも"1.00" |
| Enterキー | 入力が適用 |
| Escキー | 入力キャンセル（元の値に戻す） |
