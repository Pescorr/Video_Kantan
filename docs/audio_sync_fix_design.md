# Video_Kantan 音合わせOFF時の音声再生バグ修正設計

- 作成日: 2026-08-31
- 対象: バグ1「AUDIOSTRETCH（音合わせ）OFF時、seekしても音声が0秒目から再生される」、バグ2「同条件下でA-Bループ時に音声が再生されない」、副次事項「再生中のON/OFF切替で AudioScrubber ストリームが継続する可能性」
- 制約: 音合わせON時の動作（[`AudioScrubber`](../core/audio_scrubber.py:32) 経路）は正常のため影響を与えない。BOOMERANG のパス切替処理 [`_start_pass_audio()`](../core/player_engine.py:312) との整合性を保つ。本ドキュメントは設計のみで、コード変更は包含しない。
- 関連ドキュメント: [`docs/output_mp4_fix_design.md`](output_mp4_fix_design.md) の B3（`_check_loop` 先回りシーク）は同一関数に対する「低優先度・ジッター緩和」案。本設計は根本原因（StoppedState での再開不能）を修正するため、B3 は本修正の**任意の追加補強**に降格する（§6.3）。

---

## 1. 概要

### 1.1 目的

AUDIOSTRETCH OFF（既定の OFF 経路 = [`AudioBridge`](../core/audio_bridge.py:11) / QMediaPlayer）において、「動画の再生位置に音声が追従する」ことを保証する。

- バグ1: seek 先の時刻から音声を再生する（現状は0秒目から）
- バグ2: ループ起点（A点）の時刻から音声を再生し続ける（現状は1パス目以降無音）
- 副次事項: 再生中の ON/OFF 切替で音声経路が壊れない・二重再生しない

### 1.2 背景（確定した根本原因）

**バグ1: 読み込み中（LoadingMedia）の seek が破棄される**

- [`AudioBridge.play()`](../core/audio_bridge.py:38) は `setPosition()` → `play()` を直列に呼び、`setSource()` の非同期読み込み完了（LoadedMedia）を待たない。
- 呼び出し元 [`PlayerEngine.play()`](../core/player_engine.py:174) は [`load_if_needed()`](../core/audio_bridge.py:33)（= `setSource`）の直後に `play(start_time)` を呼ぶ（[player_engine.py:186-191](../core/player_engine.py:186)）。
- QMediaPlayer は LoadingMedia 状態中の `setPosition` を無視するため、読み込み完了後に**0秒目から**再生が始まる。
- 検証済み事実: LoadedMedia 待機後の setPosition+play は正常。Stopped 状態での setPosition 後 play も正常。**壊れるのは「読み込み中」の seek のみ**。
- 実ユーザー経路: アプリ起動直後（ファイル初回）にシークバーで非0位置へ移動 → 再生開始。`load_if_needed` が `setSource` を発火した直後の `play(start_time)` がバグ1。2回目以降の再生はソースが既に LoadedMedia のため症状が出にくい（`stop()` はソースを保持する）。

**バグ2: StoppedState（EndOfMedia）からの setPosition だけでは再開されない**

- NORMAL モードのループ処理 [`_playback_loop()`](../core/player_engine.py:387) が `self._audio.seek(self._a_point)`（= `setPosition` のみ、[player_engine.py:389](../core/player_engine.py:389)）を呼び、`play()`/`resume()` を伴わない。
- QMediaPlayer は媒体末尾到達で自動的に StoppedState（EndOfMedia）になる。この状態では setPosition だけでは再生が再開されない → 2パス目以降無音。
- 助長要因: [`AudioBridge._check_loop()`](../core/audio_bridge.py:65) も `setPosition(self._a_ms)` のみで `play()` を呼ばない（[audio_bridge.py:71](../core/audio_bridge.py:71)）。B点 == 動画末尾では EndOfMedia 到達と競合する。
- 対照（正しい実装例）: BOOMERANG の [`_start_pass_audio()`](../core/player_engine.py:333) は seek → set_playback_rate → **resume()** の順で再開している（[player_engine.py:337-340](../core/player_engine.py:337)）。

**副次事項: 再生中の AUDIOSTRETCH 切替**

- [`_on_audiostretch_toggled()`](../gui/app.py:281) は OFF 切替時に `self._audio_scrubber.stop_scrub()` のみで、音声経路の再構築を行わない。
- OFF 切替時: AudioScrubber の continuous ストリームは [`stop_scrub()`](../core/audio_scrubber.py:199) が共有する `_stream` を閉じるため停止されるが、**AudioBridge は未ロード・未開始のまま**（ON 経路では [`play()`](../core/player_engine.py:177) が bridge を使わない）→ 以降のループで [`seek_and_play`](#32-変更2) が呼ばれてもソースなしで音声が復帰しない。
- ON 切替時（逆方向）: 再生中の AudioBridge は**停止されない**。次のループ点で [player_engine.py:378-385](../core/player_engine.py:378) が Scrubber を起動するため、bridge と scrubber の**二重再生**が発生する。

### 1.3 制約条件

- 音合わせON経路（`_audiostretch_mode == True` の分岐）のコードは変更しない。
- BOOMERANG のパス切替 [`_start_pass_audio()`](../core/player_engine.py:312) の既存挙動（seek→rate→resume）と整合させる。
- QMediaPlayer / AudioScrubber のスレッドモデルは現状維持（§6.4 を参照）。
- 変更対象は `core/audio_bridge.py` / `core/player_engine.py` / `gui/app.py` の3ファイルのみ。

---

## 2. アーキテクチャ（現状と変更箇所）

```mermaid
graph TD
    subgraph GUI [GUI Layer]
        App["gui/app.py"] -->|"再生開始/seek/切替"| Engine
        App -.->|"③ _on_audiostretch_toggled()<br/>再生中は stop→play で再起動（新）"| Engine
    end

    subgraph Engine [PlayerEngine core/player_engine.py]
        Play["play() :151"] -->|"OFF経路 :186-191<br/>load_if_needed → set_ab → play(start)"| Bridge
        Loop["_playback_loop() :342"] -->|"NORMALループ :387-389<br/>seek(a_point) ← バグ2"| Bridge
        Pass["_start_pass_audio() :312"] -->|"BOOMERANG順パス :337-340<br/>seek→rate→resume（正しい実装例）"| Bridge
        Play -->|"ON経路 :177-183（不変）"| Scrub
    end

    subgraph AudioOff [AUDIOSTRETCH OFF 経路]
        Bridge["AudioBridge core/audio_bridge.py"]
        Bridge -->|"play() :38<br/>setPosition 即実行 ← バグ1"| QMP["QMediaPlayer<br/>(非同期読み込み)"]
        Bridge -->|"_check_loop() :65<br/>B到達で setPosition のみ ← バグ2助長"| QMP
        Bridge -.->|"① mediaStatusChanged → LoadedMedia 待機（新）"| QMP
    end

    subgraph AudioOn [AUDIOSTRETCH ON 経路（不変）]
        Scrub["AudioScrubber core/audio_scrubber.py:32<br/>sounddevice continuous"]
    end
```

変更箇所サマリ:

| # | ファイル・関数 | バグ | 内容 |
|---|---|---|---|
| 1 | [`core/audio_bridge.py` `play()` / 新規 `seek_and_play()` / 新規 `_on_media_status()`](../core/audio_bridge.py:38) | 1 | LoadedMedia 待機ロジック追加。未ロード時は seek+play を保留し、読み込み完了後に実行 |
| 2 | [`core/player_engine.py` `_playback_loop()`](../core/player_engine.py:387) | 2 | NORMAL ループの `seek(a_point)` → `seek_and_play(a_point)` |
| 3 | [`core/audio_bridge.py` `_check_loop()`](../core/audio_bridge.py:65) | 2 | B 到達時の `setPosition(A)` に続けて、非再生状態なら `play()` |
| 4 | [`gui/app.py` `_on_audiostretch_toggled()`](../gui/app.py:281) | 副次 | 再生/一時停止中の切替は `_on_playback_mode_changed()` と同型の「stop → play 再起動」で音声経路を再構築 |
| 5（任意） | [`core/player_engine.py` `_start_pass_audio()`](../core/player_engine.py:337) | 整合性 | BOOMERANG 順パスの `seek→rate→resume` を `set_playback_rate → seek_and_play` に統一（挙動等価） |

---

## 3. 修正内容（コード前後対比）

### 3.1 変更1: AudioBridge に LoadedMedia 待機ロジック（バグ1）

対象: [`core/audio_bridge.py`](../core/audio_bridge.py)

**方針**: `play()` / `seek_and_play()` が呼び出された時点で媒体が LoadedMedia でなければ、開始位置を `_pending_start` に保存して保留する。`mediaStatusChanged` シグナルで LoadedMedia を受信したときに、保留中の seek+play を実行する。`stop()` 時は保留を破棄する（停止後に突然再生が始まるのを防止）。

**新規メソッド `seek_and_play()`**: 「指定位置に seek し、かつ再生状態を確立する」の単一操作として新設。バグ2のループ処理と `_check_loop()` で共用する。未ロード時は変更1の保留機構に乗る（ループが初回読み込み完了前に回った極端なケースでも0秒目からの再生を防げる）。

```python
# ===== 修正前（現状） =====

    def __init__(self):
        self._player = QMediaPlayer()
        self._audio_output = QAudioOutput()
        self._player.setAudioOutput(self._audio_output)
        self._audio_output.setVolume(1.0)

        self._filepath: str | None = None
        self._a_ms: int = 0
        self._b_ms: int = 0
        self._looping: bool = False
        self._loop_guard: bool = False

        self._player.positionChanged.connect(self._check_loop)

    def play(self, start_sec: float):
        """指定位置から再生開始"""
        self._player.setPosition(int(start_sec * 1000))
        self._player.play()

    def stop(self):
        """停止"""
        self._player.stop()

# ===== 修正後 =====

    def __init__(self):
        self._player = QMediaPlayer()
        self._audio_output = QAudioOutput()
        self._player.setAudioOutput(self._audio_output)
        self._audio_output.setVolume(1.0)

        self._filepath: str | None = None
        self._a_ms: int = 0
        self._b_ms: int = 0
        self._looping: bool = False
        self._loop_guard: bool = False
        self._pending_start: float | None = None  # NEW: 読み込み完了待ちの開始位置

        self._player.positionChanged.connect(self._check_loop)
        self._player.mediaStatusChanged.connect(self._on_media_status)  # NEW

    def _is_loaded(self) -> bool:
        """媒体の読み込み完了 여부"""
        return self._player.mediaStatus() == QMediaPlayer.MediaStatus.LoadedMedia

    def play(self, start_sec: float):
        """指定位置から再生開始（未ロード時は LoadedMedia 待ち）"""
        self.seek_and_play(start_sec)

    def seek_and_play(self, time_sec: float):
        """指定位置にシークし、かつ再生状態を確立する（NEW）

        - LoadedMedia: setPosition + 非再生なら play()
        - それ以外（LoadingMedia/NoMedia）: 保留し _on_media_status() で実行
        """
        if self._is_loaded():
            self._player.setPosition(int(time_sec * 1000))
            if self._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self._player.play()
        else:
            self._pending_start = time_sec

    def _on_media_status(self, status):
        """読み込み完了（LoadedMedia）時に保留中の seek+play を実行（NEW）"""
        if status != QMediaPlayer.MediaStatus.LoadedMedia:
            return
        if self._pending_start is None:
            return
        start = self._pending_start
        self._pending_start = None
        self._player.setPosition(int(start * 1000))
        self._player.play()

    def stop(self):
        """停止"""
        self._pending_start = None  # NEW: 保留中の開始を破棄（停止後に再生が始まるのを防止）
        self._player.stop()
```

補足:

- `seek()`（[audio_bridge.py:55](../core/audio_bridge.py:55)）は**現状維持**。一時停止状態でのフレームシーク（[`PlayerEngine.seek()`](../core/player_engine.py:465) → `self._audio.seek(timestamp)`）は「位置のみ移動し再生しない」のが正しい挙動のため、`seek_and_play` に置き換えない。
- `set_playback_rate()` は QMediaPlayer のプロパティ設定であり読み込み状態に依存しないため変更不要。ただし [`play()`](../core/player_engine.py:190) の呼び出し順（`play(start_time)` の**後**に `set_playback_rate(self._speed)`）では、保留実行時に速度が 1.0 の瞬間が生じる可能性がある。実装上は [`PlayerEngine.play()`](../core/player_engine.py:186) 側で **`set_playback_rate` を `play(start_time)` より前に呼ぶ**よう1行の順序変更を推奨（§3.4）。
- NoMedia（ソース未設定）で `seek_and_play` が呼ばれた場合は保留が永久に残るが、エンジン側は常に `load_if_needed()` 後に呼ぶため到達不能（§6.2 R2）。

### 3.2 変更2: NORMAL ループ処理に resume を追加（バグ2・エンジン側）

対象: [`core/player_engine.py` `_playback_loop()`](../core/player_engine.py:387)

```python
# ===== 修正前（現状 :387-389） =====
            elif self._audio_enabled:
                if mode == PlaybackMode.NORMAL and self._audio:
                    self._audio.seek(self._a_point)

# ===== 修正後 =====
            elif self._audio_enabled:
                if mode == PlaybackMode.NORMAL and self._audio:
                    self._audio.seek_and_play(self._a_point)  # seek + 再生再開
```

- EndOfMedia 到達で StoppedState になっている場合、`seek_and_play` 内の `play()` が A 点からの再生を再開する。
- B < 動画末尾（媒体末尾に達していない）の場合、状態は Playing のままで `play()` は no-op → 既存動作と等価。
- BOOMERANG はこの分岐に入らない（[player_engine.py:386](../core/player_engine.py:386) のコメント通り `_start_pass_audio` が担当）ため影響なし。

### 3.3 変更3: `_check_loop()` に再生再開を追加（バグ2・bridge側）

対象: [`core/audio_bridge.py` `_check_loop()`](../core/audio_bridge.py:65)

```python
# ===== 修正前（現状 :65-72） =====
    def _check_loop(self, position_ms: int):
        """positionChanged シグナルで B 地点超過を検出 → A に戻る"""
        if self._loop_guard:
            return
        if self._looping and self._b_ms > 0 and position_ms >= self._b_ms:
            self._loop_guard = True
            self._player.setPosition(self._a_ms)
            QTimer.singleShot(200, self._reset_loop_guard)

# ===== 修正後 =====
    def _check_loop(self, position_ms: int):
        """positionChanged シグナルで B 地点超過を検出 → A に戻る（再生再開付き）"""
        if self._loop_guard:
            return
        if self._looping and self._b_ms > 0 and position_ms >= self._b_ms:
            self._loop_guard = True
            self._player.setPosition(self._a_ms)
            # NEW: B==動画末尾では EndOfMedia で StoppedState になるため、
            # setPosition のみでは再開されない。非再生なら play() を補う。
            if self._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self._player.play()
            QTimer.singleShot(200, self._reset_loop_guard)
```

- 変更2（エンジン側）と変更3（bridge側）は**両方とも必要**。FFmpeg 映像パスの終了検出（`_playback_loop` のループ処理）と QMediaPlayer の B 到達検出（`_check_loop`）は独立したタイミングであり、どちらか一方だけが seek を行っても、もう一方の状態遷移（StoppedState）を覆せないケースがある。両方が「seek + 再生確立」を行うことで、どちらが先に検出しても正しくループする。
- 二重実行（両者がほぼ同時に setPosition(A)+play()）は同一位置への seek のため聴覚上無害（§6.2 R4）。

### 3.4 変更4: 再生中の AUDIOSTRETCH 切替で再生を再起動（副次事項）

対象: [`gui/app.py` `_on_audiostretch_toggled()`](../gui/app.py:281)

**方針**: 既存の [`_on_playback_mode_changed()`](../gui/app.py:268) が「再生中のモード変更は stop → play で再起動する」パターンを持っている。AUDIOSTRETCH 切替も音声経路を根本から切り替える操作であるため、**同一パターンを再利用**する。これにより:

- OFF 切替時: `engine.stop()` が [`AudioBridge.stop()`](../core/player_engine.py:442) + [`stop_continuous()`](../core/player_engine.py:445) で両経路をクリーン停止 → `play()` が OFF 経路（bridge）で音声を**現在位置から**開始（変更1により seek も正しく効く）。
- ON 切替時: 同様に bridge を停止し、`play()` が ON 経路（scrubber）を開始。二重再生が構造的に不可能になる。

```python
# ===== 修正前（現状 :281-286） =====
    def _on_audiostretch_toggled(self, enabled: bool):
        self._audiostretch_enabled = enabled
        self._engine.set_audiostretch_mode(enabled)
        self._player.seekbar.set_audiostretch_active(enabled)
        if not enabled:
            self._audio_scrubber.stop_scrub()

# ===== 修正後 =====
    def _on_audiostretch_toggled(self, enabled: bool):
        self._audiostretch_enabled = enabled
        self._engine.set_audiostretch_mode(enabled)
        self._player.seekbar.set_audiostretch_active(enabled)
        if not enabled:
            self._audio_scrubber.stop_scrub()
        # NEW: 再生/一時停止中の切替は音声経路を再構築するため再生を再起動。
        # _on_playback_mode_changed()（gui/app.py:268）と同型。
        if self._engine.is_playing or self._engine.is_paused:
            saved_time = self._engine.current_time
            self._engine.stop()
            self._engine._current_time = saved_time
            a = self._player.seekbar.get_a_time()
            b = self._player.seekbar.get_b_time()
            self._engine.set_ab(a, b)
            self._engine.play(
                on_frame=self._on_frame_received,
                on_loop=self._on_loop,
            )
            self._player.update_play_state(True)
```

- `if not enabled: stop_scrub()` は再起動の `stop()`（→ `stop_continuous()`）と重複するが、**一時停止中でない・再生していない**ケース（停止状態で切替）でも scrub ストリームを確実に閉じるため維持する。
- 再起動による映像の再シーク（FFmpeg `-ss saved_time`）は、モード変更時（[gui/app.py:268-279](../gui/app.py:268)）と同等の既存挙動であり、ユーザー体験上は「一瞬の再読み込み」にとどまる。

### 3.5 変更5（任意・整合性）: BOOMERANG 順パスの統一

対象: [`core/player_engine.py` `_start_pass_audio()`](../core/player_engine.py:337)

```python
# ===== 修正前（現状 :334-340） =====
        else:
            # AudioScrubber停止 → AudioBridgeで順再生
            if self._audio_scrubber:
                self._audio_scrubber.stop_continuous()
            if self._audio:
                self._audio.seek(self._a_point)
                self._audio.set_playback_rate(self._speed)
                self._audio.resume()

# ===== 修正後（任意） =====
        else:
            # AudioScrubber停止 → AudioBridgeで順再生
            if self._audio_scrubber:
                self._audio_scrubber.stop_continuous()
            if self._audio:
                self._audio.set_playback_rate(self._speed)
                self._audio.seek_and_play(self._a_point)
```

- この時点では媒体は必ず LoadedMedia（初回順パスが完了している）のため、**挙動は等価**（`resume()` = `play()` で Playing 時は no-op）。
- 採用の利点: 「seek の後に必ず再生確立を行う」パターンが `seek_and_play` に集約され、将来の同型バグ（seek のみで忘れる）を構造的に防げる。速度設定を seek の前に移すことで、変更1の保留実行との順序不整合もなくなる。
- **非採用でもバグ修正には影響しない**（BOOMERANG は現状正常動作）。リスク最小化を優先するなら第2段から外してよい。

### 3.6 推奨の追従変更: `play()` 内の速度設定順序

対象: [`core/player_engine.py` `play()`](../core/player_engine.py:186)

```python
# ===== 修正前（現状 :186-191） =====
                if mode in (PlaybackMode.NORMAL, PlaybackMode.BOOMERANG):
                    if self._audio:
                        self._audio.load_if_needed(self._filepath)
                        self._audio.set_ab(self._a_point, self._b_point)
                        self._audio.play(start_time)
                        self._audio.set_playback_rate(self._speed)

# ===== 修正後 =====
                if mode in (PlaybackMode.NORMAL, PlaybackMode.BOOMERANG):
                    if self._audio:
                        self._audio.load_if_needed(self._filepath)
                        self._audio.set_ab(self._a_point, self._b_point)
                        self._audio.set_playback_rate(self._speed)  # ← play の前に移動
                        self._audio.play(start_time)
```

- 変更1により `play()` が保留実行される場合、`set_playback_rate` が後から呼ばれると、LoadedMedia 到達→再生開始→速度設定の間に 1.0x の瞬間（速度 ≠ 1.0 のとき）が生じる。順序を逆にするだけで解消する。

---

## 4. 影響範囲

| 経路 | 影響 | 根拠 |
|---|---|---|
| AUDIOSTRETCH **ON**（既定）: [`play()` :177-183](../core/player_engine.py:177), [`_start_pass_audio()` :317-325](../core/player_engine.py:317), ループ処理 [player_engine.py:378-386](../core/player_engine.py:378) | **なし** | 変更2〜5はいずれも `_audiostretch_mode` が False の分岐（またはその切替ハンドラ）のみ。AudioScrubber のコードは不変 |
| AUDIOSTRETCH OFF・NORMAL | 修正対象 | 変更1/2/3/6 |
| AUDIOSTRETCH OFF・BOOMERANG | 軽微（改善方向） | 初回順パスが変更1で seek 正しく効くように。以降のパス切替は変更5（任意）で等価統一 |
| AUDIOSTRETCH OFF・REVERSE | **なし** | REVERSE は OFF でも [`AudioScrubber` を使用](../core/player_engine.py:192)（bridge 不使用）。ループ処理 [player_engine.py:390-392](../core/player_engine.py:390) も scrubber 担当 |
| 一時停止/再開 [`pause()`/`resume()`](../core/player_engine.py:398) | **なし** | OFF 経路の `pause()` は `bridge.pause()`、`resume()` は `bridge.resume()`（=play()）。Playing/Paused 状態遷移のみで LoadedMedia 問題に抵触しない |
| 停止状態でのシーク [`PlayerEngine.seek()`](../core/player_engine.py:459) | **なし** | `bridge.seek()`（位置のみ）を維持。再生開始時の追従は変更1が担当 |
| 速度変更 [`set_speed()`](../core/player_engine.py:89) | **なし** | OFF 経路は `bridge.set_playback_rate()` のみ（プロパティ設定、読み込み状態非依存） |

---

## 5. リスクと対策

### 5.1 リスク一覧

| # | リスク | 確度 | 影響 | 対策 |
|---|---|---|---|---|
| R1 | 初回再生で LoadedMedia 到達まで音声が遅れる（動画は即再生） | 高（必ず発生） | 数秒以内の音声開始遅延。ファイルサイズ・ディスク性能に依存 | **許容**。`load_if_needed` が同一ファイルを再ロードしないため初回のみ。映像が先に始まるのは現状の FFmpeg パイプ起動時間との兼ね合いで既に同様。必要なら将来「pre-load（ファイル読み込み時に `load()` する）」を追加検討（本設計のスコープ外） |
| R2 | NoMedia 状態で `seek_and_play` が呼ばれ `_pending_start` が永久残留 → 音声無音 | 極めて低 | 音声が出ない | エンジンは常に `load_if_needed()` 後に呼ぶため到達不能。防御として `_on_media_status()` は NoMedia で何もしない（現状コード通り）。デバッグ時は `mediaStatus()` のログ出力で確認可能 |
| R3 | `_check_loop`（GUIスレッド）と `_playback_loop`（バックグラウンドスレッド）が同時に setPosition(A)+play() を実行する競合 | 中（毎ループでほぼ同時） | 同一位置への二重 seek。最悪で数十 ms の重複再生開始 | 聴覚上無害と判断し**許容**。`_loop_guard`（200ms）が bridge 側の自己二重実行は既に防止。エンジン側と bridge 側の競合は同一座標への収束操作であり、破損しない |
| R4 | QMediaPlayer メソッドのスレッド間呼び出し（既存パターン） | 既存 | PySide6/Qt のガイドライン上、QMediaPlayer は作成スレッド（GUI）で操作するのが推奨。現状 [`play()`](../core/player_engine.py:190) は GUI スレッド、[`seek`](../core/player_engine.py:389)/`seek_and_play` はバックグラウンドスレッドから呼ばれており、本修正はこのパターンを**維持・拡大**する | 既存コードが同パターンで動作している事実（BOOMERANG の `resume()` もバックグラウンド呼び出し）から実害は確認されていない。本スコープではモデルを変えず、将来改善として「シグナル/`QMetaObject.invokeMethod` での GUI スレッド経由マーシャリング」を別タスク化することを推奨 |
| R5 | 変更4の再起動で、切替時に映像が `saved_time` へ再シークされ一瞬止まる | 高（必ず発生） | 数百 ms の映像フリーズ + 音声開始遅延（R1 と重なる） | **許容**。[`_on_playback_mode_changed()`](../gui/app.py:268) で既に同じ体験が存在し、ユーザーに既知の挙動。切替は低頻度操作 |
| R6 | A-B 区間が極めて短い（例: 0.1秒）ループで、FFmpeg パス完了が LoadedMedia 到達より早くループ処理が回る | 低 | `seek_and_play` が保留 → 読み込み完了後に A 点から再生開始 | 変更1の保留機構がそのまま正しく動作する（0秒目からの再生にはならない）。許容 |
| R7 | `set_ab()` が [`_looping = True`](../core/audio_bridge.py:63) を一度設定すると解除されないため、`_check_loop` が常時有効 | 既存 | B < 末尾のループでも毎 B 到達で setPosition(A)（現状と同じ） | 現状挙動と等価のため変更不要。B==動画末尾では EndOfMedia が先に発生し `_check_loop` はほぼ発火しない（ループはエンジン側が担当）→ 変更2が主役、変更3は保険 |

### 5.2 音合わせON経路への非影響の保証

- 変更1〜3は `AudioBridge` 内部と OFF 分岐のみ。`AudioScrubber` のコード・シグナル・ロック機構に一切触れない。
- 変更4は切替ハンドラ内で `engine.play()` を再呼び出しするだけであり、ON 経路の [`start_continuous`](../core/audio_scrubber.py:138) 呼び出し自体は不変。
- 既定動作（非GIF動画で音声ON + AUDIOSTRETCH ON の自動有効化、[`gui/app.py` `_load_file()`](../gui/app.py:366)）は変更しない。

### 5.3 既存設計ドキュメントとの関係

- [`docs/output_mp4_fix_design.md`](output_mp4_fix_design.md) §4 B3（`_check_loop` の100ms先回りシーク）は、本設計の変更3で「ループ無音」という根本原因が解消されたため**優先度を失う**。ジッター（B 到達検出の遅れによる数十 ms のオーバーラン）をさらに潰したい場合のみ、変更3と**併用可能**（`position_ms >= self._b_ms - 100` に閾値を上げるだけで両立）。既定は入れない。
- 同ドキュメント B1/B2（AUDIOSTRETCH ON 経路のドリフト補正・実経過タイムスタンプ）とは独立。適用順序に依存しない。

---

## 6. テスト方法（手動確認手順）

### 6.1 事前準備

- テスト動画: 音声付きで、音のタイミングが視認可能なもの。生成例:
  `ffmpeg -f lavfi -i testsrc2=duration=30:rate=30 -f lavfi -i "sine=frequency=440:duration=30" -c:v libx264 -pix_fmt yuv420p -c:a aac test_30s.mp4`
  （毎秒ピッチが変わる音なら追従確認がより明確: `sine` を複数周波数で `amix`/区間拼接亦可）
- A=5s, B=15s（B < 末尾）、および B=30s（B == 末尾）の2パターンで確認する。

### 6.2 バグ1 の確認（seek 後の再生位置追従）

1. アプリ起動 → `test_30s.mp4` を開く。AUDIOSTRETCH を **OFF**、音声を **ON** にする。
2. シークバーを **8秒** までドラッグ（エンジン停止状態での seek）。
3. 再生ボタンを押す。
   - **期待**: 映像も音声も 8秒目から始まる。
   - **修正前**: 映像は8秒目、音声が0秒目から（ズレが進行する）。
4. 再生中に停止 → シークバーを 20秒 に移動 → 再生。同様に 20秒目から音声が開始されることを確認（このケースは LoadedMedia 済みなので修正前後とも正常のはず = 回帰チェック）。

### 6.3 バグ2 の確認（ループ時の音声継続）

1. AUDIOSTRETCH **OFF**、音声 **ON**。
2. **パターンA**: B == 動画末尾（デフォルトの A=0, B=30s）。再生を 3 ループ分以上（90秒以上）継続。
   - **期待**: 各ループで音声が途切れることなく A 点から再開される。
   - **修正前**: 1パス目（媒体末尾到達で EndOfMedia）以降、無音。
3. **パターンB**: A=5s, B=15s（B < 末尾）。同様に 3 ループ以上継続。
   - **期待**: 各ループで音声が 5秒目から再開される（現状でも setPosition が効くケースだが、変更2/3適用後も等価であることの回帰確認）。
4. BOOMERANG + OFF で A=5s, B=15s を再生し、順→逆→順のパス切替で音声が正しく切り替わることを確認（[`_start_pass_audio`](../core/player_engine.py:312) の回帰チェック）。

### 6.4 副次事項の確認（再生中の切替）

1. AUDIOSTRETCH **ON**・音声 ON で A=5s, B=15s を再生開始。
2. 再生中に AUDIOSTRETCH を **OFF** に切替。
   - **期待**: 二重音声がなく、切替直後から AudioBridge（QMediaPlayer）で現在位置付近の音声が再生される。映像は一瞬再シークされる（許容挙動）。
   - **修正前**: ストリーム停止後に bridge 未起動のため、以降ループで音声が出ない。
3. 同様に OFF 再生中に **ON** に切替。
   - **期待**: AudioScrubber で現在位置から再生。bridge が残ったまま二重再生しない。
   - **修正前**: 次のループ点で bridge + scrubber の二重再生。
4. 一時停止状態での ON/OFF 切替（再生中ではないケース）で、再起動が起きず UI が固まらないことを確認。

### 6.5 回帰チェック一覧（ON 経路・既定動作）

| # | 操作 | 期待 |
|---|---|---|
| 1 | AUDIOSTRETCH ON（既定）で A-B ループを 5分継続 | 音飛び/巻き戻しなし（[`output_mp4_fix_design.md`](output_mp4_fix_design.md) B1/B2 適用済みならその状態維持） |
| 2 | シークバードラッグスクラブ（ON） | テープスクラブ音声正常 |
| 3 | 逆再生（OFF・ON 両方） | OFF は scrubber で逆再生音声、ON も同様 |
| 4 | 一時停止/再開（OFF） | 音声が停止位置から再開 |
| 5 | 速度スライダー 0.5x / 2.0x での OFF 再生 | 音声が `set_playback_rate` で速度追従（変更3.6 の順序変更で速度が 1.0 に一瞬戻らない） |
| 6 | 音声 OFF（AUDIOSTRETCH 無関係）→ ON | 音が開始される（[`set_audio_enabled`](../core/player_engine.py:135) 経路不変） |
| 7 | ファイル切替（別動画を開く）→ OFF 再生 | `load_if_needed` が再 `setSource` → 変更1の保留機構で seek 正しく効く（バグ1の初回ケースと同一） |

---

## 7. 実装計画（ステップ・対象ファイル・着手順）

| ステップ | 内容 | 対象ファイル | 依存 |
|---|---|---|---|
| S1 | 変更1: AudioBridge の LoadedMedia 待機 + `seek_and_play()` 新設 + `stop()` の保留破棄 | [`core/audio_bridge.py`](../core/audio_bridge.py) | なし |
| S2 | 変更2: NORMAL ループの `seek` → `seek_and_play` | [`core/player_engine.py`](../core/player_engine.py:389) | S1 |
| S3 | 変更3: `_check_loop()` に play() 補完 | [`core/audio_bridge.py`](../core/audio_bridge.py:65) | なし（S1 と同ファイル。S1 と一括commit推奨） |
| S4 | 変更3.6: `play()` 内の速度設定順序変更 | [`core/player_engine.py`](../core/player_engine.py:186) | S1 |
| S5 | 変更4: `_on_audiostretch_toggled()` の再起動ブロック追加 | [`gui/app.py`](../gui/app.py:281) | S1（OFF 経路の seek 正解が前提） |
| S6（任意） | 変更5: BOOMERANG 順パスの `seek_and_play` 統一 | [`core/player_engine.py`](../core/player_engine.py:337) | S1 |

- **推奨着手順**: S1+S3+S4（audio_bridge + engine の OFF 経路）→ §6.2/6.3 でバグ1・2検証 → S5 → §6.4 検証 → S6（任意）→ §6.5 回帰全項目。
- S1〜S4 を適用した時点でバグ1・2は独立に解消する。S5 は副次事項のみの修正。各ステップ後に該当する §6 の手動確認を実施し、問題がなければ次へ進む。
- バックアップ: 実装時は安全ルールに従い `_backups\<YYYYMMDD>\` に対象3ファイルを退避すること（実行モードで実施）。

---

## 8. 実装時の注意（実行モード向け）

1. `QMediaPlayer.MediaStatus.LoadedMedia` / `QMediaPlayer.PlaybackState.PlayingState` は [`core/audio_bridge.py`](../core/audio_bridge.py:7) の import に `QMediaPlayer` が既にあるため追加 import は不要（`from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput` で参照可能）。
2. `_pending_start` は GUI スレッド（シグナル）とバックグラウンドスレッド（`seek_and_play`）で共有されるが、Python の float 代入はアトミックであり、競合しても最悪ケースは「1回だけ seek が遅れる」程度（R3/R4 と同様許容）。ロック追加は本スコープでは不要。
3. `play()` を `seek_and_play()` に委譲する場合は、既存呼び出し（[player_engine.py:190](../core/player_engine.py:190)）のシグネチャ互換（`play(start_sec: float)`）を維持すること。
4. 変更4の再起動ブロックは [`_on_playback_mode_changed()`](../gui/app.py:268-279) と**同一の5行パターン**（saved_time 保存 → stop → 復元 → set_ab → play → update_play_state）を正確に複製すること。`self._engine._current_time` のプライベートアクセスも既存コードと同様。
5. テストは §6 の順序で実施し、特に §6.3 パターンA（B==末尾）が本修正の核心確認項目。
