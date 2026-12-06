"""テープスクラブ方式のリアルタイム音声出力エンジン

シークバーのドラッグ速度・方向に応じて音声をリアルタイム再生する。
- ゆっくり前方 → スロー再生（ピッチ低下）
- 速く前方 → 高速再生（ピッチ上昇）
- 後方 → 逆再生
- 停止 → 無音
"""

import subprocess
import sys
import threading
from typing import Optional

import numpy as np

try:
    import sounddevice as sd
except ImportError:
    sd = None


SAMPLE_RATE = 44100
CHANNELS = 2
BLOCK_SIZE = 512  # ~11.6ms @ 44100Hz

# B1: ドリフト微小速度補正のパラメータ（旧「100ms閾値のハードスナップ」の代替）
MAX_DRIFT_ADJ = 0.03             # 速度補正の上限（±3%）
DRIFT_WINDOW = SAMPLE_RATE * 2.0  # 平滑化窓: 2秒（サンプル数）
# ±3%の速度補正では現実的な時間内に戻せないほど大きなズレの復帰用セーフティ。
# 通常再生では到達しない（到達する場合はシーク・デコード停止などの異常系）。
MAX_DRIFT_SNAP = SAMPLE_RATE * 1.0  # 1秒


class AudioScrubber:
    """AUDIOSTRETCH: テープスクラブ音声エンジン"""

    def __init__(self):
        self._audio_data: Optional[np.ndarray] = None  # (n_samples, 2) float32
        self._duration: float = 0.0
        self._loaded: bool = False

        # スクラブ状態（オーディオコールバックスレッドとGUIスレッド間で共有）
        self._lock = threading.Lock()
        self._current_pos: float = 0.0    # サンプル位置（浮動小数点）
        self._scrub_speed: float = 0.0    # サンプル/出力サンプル比率
        self._active: bool = False
        self._volume: float = 1.0

        # B1: ドリフト補正状態（continuous再生時のみ有効）
        self._target_pos: float = 0.0          # sync_to_timestamp() が更新する目標位置
        self._drift_correction: bool = False   # True のときコールバックで±3%速度補正を行う
        self._sync_primed: bool = False        # 再生開始直後の初回同期を済ませたか

        self._stream: Optional[object] = None  # sd.OutputStream

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self, filepath: str, ffmpeg_path: str) -> bool:
        """FFmpegで音声全体をPCM float32として抽出

        Args:
            filepath: 動画ファイルパス
            ffmpeg_path: ffmpegバイナリパス

        Returns:
            True: 抽出成功, False: 失敗（音声なし等）
        """
        if sd is None:
            return False

        args = [
            ffmpeg_path,
            "-i", filepath,
            "-vn",                  # 映像除外
            "-f", "f32le",          # raw float32 little-endian
            "-acodec", "pcm_f32le",
            "-ac", str(CHANNELS),   # ステレオ
            "-ar", str(SAMPLE_RATE),
            "pipe:1",
        ]

        startupinfo = None
        if sys.platform == "win32":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0

        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
            )
            raw_data = process.stdout.read()
            process.wait()
        except Exception:
            return False

        if not raw_data or len(raw_data) < CHANNELS * 4:
            return False

        # numpy配列に変換: (n_samples, 2)
        samples = np.frombuffer(raw_data, dtype=np.float32)
        # チャンネル数で割り切れない端数は切り捨て
        n_samples = len(samples) // CHANNELS
        self._audio_data = samples[:n_samples * CHANNELS].reshape(n_samples, CHANNELS)
        self._duration = n_samples / SAMPLE_RATE
        self._loaded = True
        return True

    def unload(self):
        """音声データを解放"""
        self.stop_scrub()
        self._audio_data = None
        self._loaded = False
        self._duration = 0.0

    def start_scrub(self):
        """スクラブ出力を開始（sounddevice OutputStream起動）"""
        if sd is None or not self._loaded or self._stream is not None:
            return

        with self._lock:
            self._active = True
            self._scrub_speed = 0.0
            # スクラブ（シークバー）中は速度補正を無効化（B1）
            self._drift_correction = False

        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=BLOCK_SIZE,
            callback=self._audio_callback,
        )
        self._stream.start()

    def start_continuous(self, time_sec: float, speed: float):
        """連続再生を開始（逆再生対応: speed < 0 で逆再生）

        Args:
            time_sec: 開始位置（秒）
            speed: 再生速度（正=順再生、負=逆再生）
        """
        if sd is None or not self._loaded:
            return

        self.stop_continuous()

        with self._lock:
            self._current_pos = time_sec * SAMPLE_RATE
            # B1: 目標位置を現在位置から開始し、continuous再生中は速度補正を有効化
            self._target_pos = time_sec * SAMPLE_RATE
            self._scrub_speed = speed
            self._active = True
            self._drift_correction = True
            self._sync_primed = False

        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=BLOCK_SIZE,
            callback=self._audio_callback,
        )
        self._stream.start()

    def stop_continuous(self):
        """連続再生を停止"""
        with self._lock:
            self._active = False
            self._scrub_speed = 0.0

        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def update_continuous_speed(self, speed: float):
        """再生中に速度を変更"""
        with self._lock:
            self._scrub_speed = speed

    def sync_to_timestamp(self, time_sec: float):
        """映像タイムスタンプから音声の目標位置を更新（B1）

        旧実装は100ms以上ずれた瞬間に _current_pos を即時書き換え
        （ハードスナップ）しており、音飛び・巻き戻しが発生していた。
        本修正では目標位置の更新のみを行い、実際の追いつきは
        _audio_callback() 側の微小速度補正（±3%）で滑らかに吸収する。

        例外は2つ:
        - 初回: start_continuous() は映像パイプ（FFmpeg起動に数百ms）より先に
          鳴り始めるため、最初のフレームが届いた時点で固定オフセットを消す。
        - 1秒超のズレ: ±3%では戻せないためスナップで復帰させる（異常系のみ）。
        """
        with self._lock:
            if not self._active:
                return
            target = time_sec * SAMPLE_RATE
            self._target_pos = target
            if not self._drift_correction:
                return
            if not self._sync_primed:
                self._current_pos = target
                self._sync_primed = True
            elif abs(target - self._current_pos) > MAX_DRIFT_SNAP:
                self._current_pos = target

    def stop_scrub(self):
        """スクラブ出力を停止"""
        with self._lock:
            self._active = False
            self._scrub_speed = 0.0

        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def update_scrub(self, time_sec: float, velocity: float):
        """GUI側からスクラブ位置と速度を更新

        Args:
            time_sec: 現在のシーク位置（秒）
            velocity: スクラブ速度（秒/秒）。正=前方、負=後方
        """
        sample_pos = time_sec * SAMPLE_RATE
        with self._lock:
            self._current_pos = sample_pos
            self._scrub_speed = velocity
            # スクラブ中は _current_pos を直接制御するため速度補正を無効化（B1）
            self._drift_correction = False

    def set_volume(self, vol: float):
        """音量設定 (0.0 - 1.0)"""
        with self._lock:
            self._volume = max(0.0, min(vol, 1.0))

    def _audio_callback(self, outdata: np.ndarray, frames: int,
                        time_info, status):
        """sounddeviceコールバック（オーディオスレッドで呼ばれる）

        テープスクラブ: current_posからscrub_speed分のサンプルを読み出す。
        線形補間で滑らかに、速度に応じた自然なピッチ変化。
        """
        with self._lock:
            if not self._active or self._audio_data is None:
                outdata[:] = 0
                return
            speed = self._scrub_speed
            pos = self._current_pos
            volume = self._volume
            # B1: 目標位置と速度補正の有効可否を取得
            target_pos = self._target_pos
            drift_correction = self._drift_correction

        # 速度がほぼ0 → 無音
        if abs(speed) < 0.05:
            outdata[:] = 0
            return

        data = self._audio_data
        n_total = len(data)
        if n_total < 2:
            outdata[:] = 0
            return

        base_speed = speed

        # B1: ドリフト微小速度補正（±3%以内）
        # drift>0（音声が映像より遅れている）→ 速度を上げて追いつく。
        # ハードスナップの巻き戻しを滑らかな速度調整に置き換える。
        if drift_correction and speed > 0:
            drift = target_pos - pos
            adj = drift / DRIFT_WINDOW
            if adj > MAX_DRIFT_ADJ:
                adj = MAX_DRIFT_ADJ
            elif adj < -MAX_DRIFT_ADJ:
                adj = -MAX_DRIFT_ADJ
            speed *= (1.0 + adj)

        # B4: 線形補間をnumpyでベクトル化。
        # 旧実装は frames(512) 回の Python ループで ~11.6ms のコールバック予算を
        # 圧迫し、高負荷時に xrun（無音挿入 = そのぶん音声位置が進まない）を招いて
        # いた。xrun は映像とのズレの累積要因でもあるため合わせて解消する。
        positions = pos + speed * np.arange(frames, dtype=np.float64)
        idx = np.floor(positions).astype(np.int64)
        frac = (positions - idx).astype(np.float32)[:, None]

        interp = (idx >= 0) & (idx < n_total - 1)   # 線形補間できる範囲
        edge = (idx == n_total - 1)                  # 最終サンプル（補間相手なし）

        safe_idx = np.clip(idx, 0, n_total - 2)
        block = data[safe_idx] * (1.0 - frac) + data[safe_idx + 1] * frac
        if edge.any():
            block[edge] = data[n_total - 1]
        block[~(interp | edge)] = 0.0

        pos = pos + speed * frames

        # 速度に応じた音量スケーリング（極端な速度での音割れ防止）
        # ドリフト補正後ではなく基準速度で判定する（補正で音量が揺れないように）
        speed_abs = abs(base_speed)
        if speed_abs > 1.0:
            vol_scale = 1.0 / speed_abs
        else:
            vol_scale = 1.0
        outdata[:] = block * (volume * vol_scale)

        with self._lock:
            self._current_pos = pos
