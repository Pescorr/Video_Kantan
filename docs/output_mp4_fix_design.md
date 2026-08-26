# Video_Kantan 出力MP4不具合2件の修正設計

- 作成日: 2026-07-11
- 対象: 不具合A「出力MP4の総時間が切除前のまま」、不具合B「音あり同期再生で一定間隔の音飛び/巻き戻し」
- 制約: 既存UI・操作感・既定動作（非GIF動画で音声ON + AUDIOSTRETCH ONが自動有効化される挙動）を維持。変更は最小限。本ドキュメントは設計のみであり、コード変更は包含しない。

---

## 1. 概要

### 1.1 目的
- 不具合A: エクスポートしたMP4の総時間が「切除前（元の動画）の長さ」のままである問題。一部のプレイヤーで破損して見える原因を解消する。
- 不具合B: AUDIOSTRETCH 音あり同期再生中、一定間隔で「一瞬の音飛び + 少し巻き戻して再生」が発生する問題を解消する。

### 1.2 背景（確定診断）
- 出力パイプライン: [`_save()`](../gui/app.py:575) → [`ExportOptions`](../core/operations.py:9) → [`build_export_args()`](../core/operations.py:54) → [`FFmpegWrapper.run()`](../core/ffmpeg_wrapper.py:63)（stderr の `time=...` をパースして進捗表示）。
- 再生パイプライン: [`PlayerEngine.play()`](../core/player_engine.py:151) → `_playback_loop` スレッド → [`_run_single_pass()`](../core/player_engine.py:199)。音声は AUDIOSTRETCH ON 時 [`AudioScrubber`](../core/audio_scrubber.py:28)、OFF 時 [`AudioBridge`](../core/audio_bridge.py:11)。
- 既定値: [`_load_file()`](../gui/app.py:394) が非GIF動画で `set_audio_on(True)` / `set_audiostretch_on(True)` を自動実行する。

### 1.3 制約条件
- UI・進捗表示（stderrパース）・ファイル出力形式（MP4/GIF）は変更しない。
- 既定動作（音声ON + AUDIOSTRETCH ON の自動有効化）を変更しない。
- ffmpeg バイナリは配布環境のものが正であり、[`core/ffmpeg_downloader.py:14`](../core/ffmpeg_downloader.py:14) は gyan.dev の **release-essentials rolling build**（バージョン固定なし）。したがって引数解釈の実測は配布環境で行う必要がある。

---

## 2. アーキテクチャ（現状と変更箇所）

```mermaid
graph TD
    subgraph GUI [GUI Layer]
        App["_save() gui/app.py:575"] --> Build["build_export_args() core/operations.py:54"]
        App --> Engine["PlayerEngine.play() core/player_engine.py:151"]
    end

    subgraph Export [エクスポート経路]
        Build --> Trim["_build_trim_lossless() :95<br/>-ss/-to 入力側 ← 不具合A"]
        Build --> MP4["_build_mp4_export() :110<br/>-ss/-to 入力側 ← 不具合A<br/>(Free版 watermark=True は必ずこちら)"]
        Build --> GIF["_build_gif_export() :188<br/>-ss/-to 入力側 ← 不具合A(同型)"]
        Trim --> FF["FFmpegWrapper.run() core/ffmpeg_wrapper.py:63<br/>stderr time= パース → 進捗"]
        MP4 --> FF
        GIF --> FF
    end

    subgraph Playback [再生経路]
        Engine --> Pass["_run_single_pass() :199<br/>理想タイムスタンプ :270 ← 不具合B要因②"]
        Pass -->|"sync_to_timestamp(timestamp)"| Scrub["AudioScrubber core/audio_scrubber.py:28<br/>ハードスナップ :173-183 ← 不具合B要因①<br/>コールバック :216-260 ← xrun要因③"]
        Engine -->|"AUDIOSTRETCH OFF時"| Bridge["AudioBridge core/audio_bridge.py:11<br/>_check_loop() :65-72 ← 不具合B要因④"]
    end
```

変更箇所サマリ:

| # | ファイル・関数 | 不具合 | 内容 |
|---|---|---|---|
| A1 | [`core/operations.py` `_build_trim_lossless()`](../core/operations.py:95) | A | `-to` → `-t {end-start}`（入力側維持） |
| A2 | [`core/operations.py` `_build_mp4_export()`](../core/operations.py:110) | A | 同上 |
| A3 | [`core/operations.py` `_build_gif_export()`](../core/operations.py:188) | A | 同上（同型コードのため併せて） |
| B1 | [`core/audio_scrubber.py` `sync_to_timestamp()`](../core/audio_scrubber.py:173) | B | ハードスナップ → ターゲット更新のみ + コールバック側で微小速度補正 |
| B2 | [`core/player_engine.py` `_run_single_pass()`](../core/player_engine.py:255) | B | 理想タイムスタンプ → 実経過時間ベース（キャッチアップ内蔵） |
| B3 | [`core/audio_bridge.py` `_check_loop()`](../core/audio_bridge.py:65) | B | B到達時のハードシークを先回りシークに（OFF経路、低優先度） |
| B4 | [`core/audio_scrubber.py` `_audio_callback()`](../core/audio_scrubber.py:216) | B | 逐サンプルPythonループのnumpy化（xrun対策、任意） |

---

## 3. 不具合Aの修正プラン

### 3.1 原因
`-ss {start} -to {end}` が**両方入力オプション（`-i` の前）**に置かれている構成が3箇所にある。

- [`_build_trim_lossless()`](../core/operations.py:100): `-ss start -to end -i input -c copy -avoid_negative_ts make_zero`
- [`_build_mp4_export()`](../core/operations.py:120): `-ss start -to end -i input`（Free版は `watermark=True` であり [`gui/app.py:587`](../gui/app.py:587) で必ずこのパス）
- [`_build_gif_export()`](../core/operations.py:198): 同型

ffmpeg の入力側 `-to` は `-ss` との組合せ時に「seek 開始点からの読み取り量（相対）」ではなく「絶対時刻での停止」に解釈され、`-ss` による入力シークとの関係で意図した A〜B 区間抽出にならない。結果として A>0 の切り出しで出力が想定より長くなる（報告の「総時間が切除前のまま」）。

### 3.2 修正方針: 「入力側 `-ss` + 入力側 `-t {end-start}`」に統一

```
-ss {start:.3f} -t {(end-start):.3f} -i input ...
```

**なぜ `-t`（入力側）か:**
1. 入力側 `-t` は「seek 開始点からこの長さだけ読み込む」という明確な意味を持つ。`-ss` と同じ入力側に置くことで解釈の揺れがなくなる。
2. **出力側 `-t` にする方案は採用しない。** 出力側 `-t` はフィルタ**後**の出力時間に効くため、boomerang（`concat` で出力が2倍長になる、[`core/operations.py:146-150`](../core/operations.py:146)）では出力が半分だけになり既存仕様に影響する。入力側 `-t` はフィルタ前（ソース読み取り量）に効くため、boomerang/reverse/GIF のいずれでも「A〜B区間を正しく読み込む」動作になる。
3. 再生側 [`_run_single_pass()`](../core/player_engine.py:221) は既に `-ss start -t ab_duration`（入力側）構成で正常に動作しており、エクスポート側も同じパターンに揃えることで挙動の予測可能性が上がる。

**キーフレーム境界問題への対策:**
- `-c copy`（losslessパス）は、開始点が A より前のキーフレームから始まる（最大1 GOP 分だけ先頭が長い）。これはストリームコピーの本質であり、`-ss` を出力側にして再エンコードにすると処理時間・品質特性が大きく変わるため**許容する**。ユーザーに「lossless 切り出しはキーフレーム境界で数フレームずれる」ことは README/ヘルプへの明記を推奨（コード変更なし）。
- [`-avoid_negative_ts make_zero`](../core/operations.py:105) は**維持する**。seek 後の負タイムスタンプを 0 にシフトしコンテナ整合性を保つ役割があり、プレイヤー依存の破損表示の一因を緩和している。
- `+faststart`（`-movflags +faststart`）は**任意の追加検討項**。moov アトミアをファイル先頭へ移動し、一部のプレイヤーが duration を正しく読み取れないケースを改善する可能性がある。lossless パスに追加する場合、ffmpeg が一時ファイルで書き直すが引数1行分の追加にとどまる。実測で必要と判断した場合のみ第3段で採用する（既定は入れない）。

### 3.3 変更内容の概要（各関数）

**(a) 変更箇所**

| 関数 | 現状（行） | 修正後 |
|---|---|---|
| `_build_trim_lossless` ([operations.py:100-107](../core/operations.py:100)) | `["-ss", s, "-to", e, "-i", in, "-c", "copy", "-avoid_negative_ts", "make_zero", out]` | `["-ss", s, "-t", dur, "-i", in, "-c", "copy", "-avoid_negative_ts", "make_zero", out]`（`dur = end - start`） |
| `_build_mp4_export` ([operations.py:120-122](../core/operations.py:120)) | `if start > 0 or end > 0: args.extend(["-ss", s, "-to", e])` | `if start > 0 or end > 0: args.extend(["-ss", s, "-t", dur])`（`dur = end - start`） |
| `_build_gif_export` ([operations.py:198-200](../core/operations.py:198)) | 同上 | 同上 |

**(b) 変更内容**
- `end - start` を各関数内で計算し、`f"{dur:.3f}"` 形式で `-t` に渡す。`end <= start` のガードは [`build_export_args()`](../core/operations.py:66) 上流（UI の A<B 制約）で保証済みだが、防御的に `max(0.001, end - start)` を取ることを推奨。
- `-avoid_negative_ts make_zero` は lossless パスのみ維持（再エンコードパスには現に存在しないため追加しない）。

**(c) 既存仕様に与える影響とリスク**
- **進捗表示**: [`FFmpegWrapper.run()`](../core/ffmpeg_wrapper.py:98) は stderr の `time=` を [`_export_worker`](../gui/app.py:654) が渡す `ab_duration`（[`gui/app.py:615`](../gui/app.py:615)）で割って 0〜1.0 に正規化する。修正後は出力長が `ab_duration ± 1 GOP` に収まるため、進捗は現状より正しく 1.0 に到達する（現状の「2倍長」では 1.0 に届かない/異常終了の可能性）。UI 変更なしで整合する。
- **boomerang/reverse/GIF**: 入力側 `-t` はソース読み取り量に効くため、フィルタ後の出力長は従来通り（boomerang=2×区間長、reverse=区間長）。既存仕様に影響しない。
- **リスク1（低）**: 入力側 `-ss`+`-t` の組合せでも ffmpeg バージョン間で微差が出る可能性。rolling build のため実測必須（§5.2）。
- **リスク2（低）**: lossless パスで先頭キーフレーム由来の「数フレーム長い」出力が残る。仕様として許容（§3.2）。
- **リスク3（極めて低）**: `dur` が 0 以下になる異常入力のガード追加で、極端な A=B のエクスポートがエラーになる挙動に変更される可能性。現状 UI では A<B が保証されているため実影響なし。

**(d) 検証方法**
1. テスト動画（GOP=1秒程度の H.264 MP4、例: `ffmpeg -f lavfi -i testsrc2=duration=30:rate=30 -g 30 -c:v libx264 -pix_fmt yuv420p test.mp4`）を用意。
2. アプリで A=10s, B=20s を設定し、MP4 エクスポート（Free版のウォーターマーク経路と lossless 経路の両方）。
3. `ffprobe -v error -show_entries format=duration -of csv=p=0 out.mp4` で duration を確認。**期待値: 10.0 ± 1 GOP（lossless）/ 10.0 ± 0.1s（再エンコード）**。現状は ~30s になるはず。
4. 出力を VLC / Windows Media Player / MPV の複数プレイヤーで再生し、総時間表示と破損表示がないことを確認。
5. boomerang ON でエクスポートし、出力が区間長の2倍であること（回帰チェック）。
6. GIF エクスポートで同様に duration が区間長になっていることを確認。

---

## 4. 不具合Bの修正プラン

### 4.1 原因モデル（AUDIOSTRETCH ON 経路・既定）
1. [`_run_single_pass()`](../core/player_engine.py:270) のタイムスタンプは `start_time + frame_index * original_frame_interval` の**理想値**。`time.sleep`（Windows のスレッドスケジューリングで ~15.6ms 粒度）と GUI フレーム描画負荷で映像ループが実時間より遅れると、遅れは自己補正されず単調に蓄積する。
2. [`AudioScrubber.sync_to_timestamp()`](../core/audio_scrubber.py:173) が `abs(current - target) > 0.1s` の瞬間に `_current_pos = target_pos` で**即時ハードスナップ**。音声が実時間基準で進んでいるため、スナップの瞬間に音声だけが巻き戻される → 「一瞬の音飛び + 少し巻き戻して再生」。遅れ率が一定なら定周期で発生する。
3. [`_audio_callback()`](../core/audio_scrubber.py:240) が 512 サンプル × Python 逐サンプルループ + ロック取得を ~11.6ms 毎に実行。負荷時に xrun（`status` フラグは [audio_scrubber.py:216-217](../core/audio_scrubber.py:216) で未使用）→ 無音ブロック → 音飛び。
4. AUDIOSTRETCH **OFF** 経路では [`AudioBridge._check_loop()`](../core/audio_bridge.py:65) が B 到達で `setPosition(A)` のハードシーク（QMediaPlayer の非同期シークによる数十〜数百 ms の無音/ジッター）。「A-B 区間長毎」に発生するならこちらが主犯。

### 4.2 修正方針

#### B1: ハードスナップ廃止 → 微小速度補正（drift correction）【核心・AUDIOSTRETCH ON】
- [`sync_to_timestamp()`](../core/audio_scrubber.py:173) の役割を「位置のハード書き換え」から**「ターゲット位置の更新のみ」**に変更する。`_target_pos` を新設し、ロック内で書き込むだけ。
- [`_audio_callback()`](../core/audio_scrubber.py:216) で、毎ブロック `drift = target_pos - current_pos`（サンプル）を計算し、再生速度に微小補正を掛ける:
  - `effective_speed = base_speed * (1.0 + clamp(drift / window, -MAX_ADJ, +MAX_ADJ))`
  - `window ≈ SAMPLE_RATE * 2.0`（2秒窓）。`drift=+100ms` 時、`100/2000 = +5%` → `MAX_ADJ = 0.03`（±3%）にクランプ。
  - ±3% のピッチ変化は聴覚上ほぼ無害（rubberband 的な「少し速くして追いつく」挙動）。
- 効果: ドリフトが蓄積しても音声が**滑らかに速度調整**して追いつくため、ハードスナップの瞬間的な巻き戻しが消える。100ms 閾値（`SAMPLE_RATE * 0.1`）は削除する（補正機構が常時有効になるため不要）。
- `update_scrub()`（シークバードラッグ用、[audio_scrubber.py:199](../core/audio_scrubber.py:199)）は `_current_pos` を直接書き換える既存挙動を維持（スクラブ中は速度補正を無効化するのが望ましいため、`_target_pos` は continuous 再生時のみ有効とする）。

#### B2: 映像ループのタイムスタンプを実経過時間ベースに【核心・AUDIOSTRETCH ON】
- [`_run_single_pass()`](../core/player_engine.py:255) のフレームループで、パス開始時 `pass_start_wall = time.perf_counter()` を取得し、毎フレーム `elapsed = (time.perf_counter() - pass_start_wall) * self._speed` を計算。
- 順再生: `timestamp = start_time + elapsed`（上限は `self._b_point` にクランプ）。逆再生: `timestamp = self._b_point - elapsed`（下限は `self._a_point` にクランプ）。
- 効果:
  - タイムスタンプが**実経過を反映**するため、B1 の `sync_to_timestamp` が受ける target が実時間基準になり、ドリフト自体が小さくなる。
  - 映像ループが遅れてもタイムスタンプは「実際に再生した時間」を示すため、seekbar 表示も実進捗と一致する（現状の理想値より正確）。
  - キャッチアップ機構は不要（B1 の速度補正が吸収）。ただし `time.sleep` によるペース配分自体は維持し、フレームレートは従来通り。
- **注意**: `frame_index` ベースの逆再生タイムスタンプ（[player_engine.py:267](../core/player_engine.py:267)）も同様に実経過ベースへ変更する。BOOMERANG のパス切替（`_start_pass_audio`、[player_engine.py:302](../core/player_engine.py:302)）やループ時の `_current_time = self._a_point` リセット（[player_engine.py:367](../core/player_engine.py:367)）はそのまま有効。

#### B3: AudioBridge のループシーク先回し【AUDIOSTRETCH OFF・低優先度】
- [`_check_loop()`](../core/audio_bridge.py:65) の `position_ms >= self._b_ms` 検出時点で既に B を超過しており、その後の `setPosition(A)` は非同期で数十 ms〜数百 ms の無音/ジッターを生む。
- 最小修正案: 検出閾値を `self._b_ms - 100`（B の 100ms 前）に先回しし、再生が B に到達する前に A へシークを開始する。200ms の `_loop_guard` は維持。
- 既定は AUDIOSTRETCH ON であるため優先度は低い。OFF 経路で「区間長毎の音飛び」が確認された場合のみ適用。

#### B4: コールバック負荷低減（xrun対策・任意）
- [`_audio_callback()`](../core/audio_scrubber.py:240) の `for i in range(frames)` 逐サンプルループを numpy ベクトル化に置き換え:
  - `idx = np.floor(pos_arr).astype(int)`、`frac = pos_arr - idx`、境界チェック（`np.clip`）後、`outdata[:] = data[idx]*(1-frac)+data[idx+1]*frac`（`data` はメモリマップド配列なのでインデックスアクセスは高速）。
  - 512 サンプルの Python ループ（~0.3-1ms）が数 µs 級になり、オーディオスレッドの xrun 余裕が增大。
- [`status`](../core/audio_scrubber.py:216) フラグの利用: `status.input_overflow`/`output_overflows` が立った回数をカウンターに蓄積し、デバッグログ（または将来の UI 表示）に出力できるようにする。挙動変更なし。

### 4.3 既存仕様に与える影響とリスク（B 全体）
- **既定動作**: 音声ON + AUDIOSTRETCH ON の自動有効化（[`gui/app.py:394-396`](../gui/app.py:394)）は変更しない。B1/B2 は AUDIOSTRETCH ON 経路内部の同期機構のみを変えるため、UI・操作感・速度スライダー（0.10〜3.00、[`set_speed()`](../core/player_engine.py:89)）の挙動は維持される。
- **B1 のリスク**: 速度補正が ±3% 以内なので、ピッチ変化は感知しにくい範囲。ただし速度スライダーで 0.1x 再生中は `base_speed` が小さいため補正量の絶対値も小さく、追いつくのが遅くなる可能性 → 許容（低速再生での完全同期は元々難しい）。
- **B2 のリスク**: タイムスタンプが実経過ベースになることで、seekbar の表示が「理想の等間隔」ではなく実進捗を反映する。これは**より正確な方向**の変更だが、高負荷時に seekbar がわずかに遅れて見える可能性。逆再生・BOOMERANG のクランプ処理を実装時に注意（`_current_time` は [player_engine.py:272](../core/player_engine.py:272) で更新され、[`seek()`](../core/player_engine.py:454) や A/B 設定に使用される）。
- **B3 のリスク**: 先回りシークの 100ms は QMediaPlayer のシーク遅延に対する経験値。環境依存で調整が必要な可能性（定数化して調整容易にする）。
- **B4 のリスク**: numpy 化で境界条件（`pos` が負、または `n_total` 超過）の扱いを誤るとクリップノイズが出る。現状の3分岐（内側/端/外側）を numpy 版でも等価に再現する。

### 4.4 検証方法
1. **AUDIOSTRETCH ON 経路**:
   - 音あり動画で A-B ループ再生を 5分以上継続し、音飛び/巻き戻しの有無を聴覚確認（現状は定周期で発生）。
   - 速度スライダー 0.5x / 1.0x / 2.0x で同様に確認。
   - seekbar の表示が実再生位置と一致することを確認。
2. **AUDIOSTRETCH OFF 経路**（B3 適用時）: A-B ループで区間長毎に無音/ジッターが発生しないことを確認。
3. **回帰チェック**: スイークバードラッグスクラブ（[`update_scrub()`](../core/audio_scrubber.py:199)）、逆再生、BOOMERANG、一時停止/再開（[`pause()`](../core/player_engine.py:388)/[`resume()`](../core/player_engine.py:401)）で音声同期が壊れないこと。
4. **xrun 監視**（B4 適用時）: 負荷の高い環境（CPU 使用率高い状態）で再生し、xrun カウンタの増加が軽減されることを確認。

---

## 5. 優先度・段階的導入案

| 段階 | 内容 | 確度 | 影響範囲 | 理由 |
|---|---|---|---|---|
| **第1段** | A1-A3: ffmpeg 引数修正（`-to` → `-t`） | 高 | `core/operations.py` の3関数・引数文字列のみ | 最小変更で不具合Aの主要因を解消。UI/進捗表示に依存なし |
| **第2段** | B1+B2: AUDIOSTRETCH ON 経路の同期機構（速度補正 + 実経過タイムスタンプ） | 高 | `core/audio_scrubber.py`, `core/player_engine.py` | 既定経路の不具合Bの主要因。B1 と B2 はセットで有効（片方だけでも部分改善） |
| **第3段** | B3: AudioBridge ループ先回し（OFF経路） / B4: コールバック numpy 化 / faststart 検討 | 中・低 | `core/audio_bridge.py`, `core/audio_scrubber.py` | OFF経路は既定外。xrun は補助的要因。faststart は実測結果次第 |

各段階は独立して適用・検証可能。第1段と第2段は別ファイル中心なので並行作業も可。

---

## 6. ユーザー確認事項（不確定点への対応）

| # | 確認事項 | 影響する判断 |
|---|---|---|
| 1 | **不具合B発生時の AUDIOSTRETCH 状態**（既定は ON。OFF で発生した場合は B3 が主犯候補に昇格） | B1/B2 と B3 の優先度 |
| 2 | **音飛びの発生周期**（数秒毎 → B1/B2 のドリフト補正対象、A-B 区間長毎 → B3/ループ境界シークの対象） | 同上 |
| 3 | **配布環境の ffmpeg 実バージョン**（[`core/ffmpeg_downloader.py:14`](../core/ffmpeg_downloader.py:14) は rolling build で固定なし。`%LOCALAPPDATA%/VideoKantan/ffmpeg/ffmpeg.exe -version` で確認） | §5.2 の実測は配布環境の実バイナリで実施必須 |
| 4 | **不具合Aの「一部のプレイヤー」の特定**（VLC / Windows Media Player / MPV など） | キーフレーム境界問題（§3.2）と faststart の重要度判断 |

---

## 7. 実装時の注意（実行モード向け）
- 変更は `core/operations.py` / `core/audio_scrubber.py` / `core/player_engine.py` / `core/audio_bridge.py` の4ファイルに限定。GUI ファイルは変更しない。
- B1 の `_target_pos` は `_lock` 内で読み書き（[`_audio_callback`](../core/audio_scrubber.py:216) と `sync_to_timestamp` がスレッド間で共有）。
- B2 は `reverse=True` パスと BOOMERANG のパス切替（[`_start_pass_audio`](../core/player_engine.py:302)）での `_current_time` リセットとの整合性を確認すること。
- 各段階適用後に §3.3(d) / §4.4 の検証手順を実施し、回帰がないことを確認してから次段へ進む。
