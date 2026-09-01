"""QMediaPlayer ベースの音声再生ブリッジ

映像は従来の FFmpeg パイプで描画し、音声だけ QMediaPlayer で再生する。
Audio ON/OFF 切替に対応。
"""

from PySide6.QtCore import QUrl, QTimer
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput


class AudioBridge:
    """音声再生専用ラッパー（映像出力なし）"""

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

    def load(self, filepath: str):
        """音声ソースをロード"""
        self._filepath = filepath
        self._player.setSource(QUrl.fromLocalFile(filepath))

    def load_if_needed(self, filepath: str):
        """同じファイルなら再ロードしない"""
        if filepath != self._filepath:
            self.load(filepath)

    def _is_loaded(self) -> bool:
        """媒体の読み込み完了状態を返す"""
        return self._player.mediaStatus() == QMediaPlayer.MediaStatus.LoadedMedia

    def play(self, start_sec: float):
        """指定位置から再生開始（未ロード時は LoadedMedia 待ち）"""
        self.seek_and_play(start_sec)

    def seek_and_play(self, time_sec: float):
        """指定位置にシークし、かつ再生状態を確立する（NEW）

        - メディアが読み込まれている状態（LoadedMedia / BufferedMedia / EndOfMedia
          のいずれか、= NoMedia 以外）: setPosition + 非再生なら play() を即実行
          （再生中は BufferedMedia、末尾到達後は EndOfMedia のままで LoadedMedia
          に戻らないため、LoadedMedia のみ判定だと seek が実行されない）
        - NoMedia / LoadingMedia: 保留し _on_media_status() で実行
        """
        status = self._player.mediaStatus()
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
            QMediaPlayer.MediaStatus.EndOfMedia,
        ):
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

    def pause(self):
        """一時停止"""
        self._player.pause()

    def resume(self):
        """再生再開"""
        self._player.play()

    def stop(self):
        """停止"""
        self._pending_start = None  # NEW: 保留中の開始を破棄（停止後に再生が始まるのを防止）
        self._player.stop()

    def seek(self, time_sec: float):
        """指定位置にシーク"""
        self._player.setPosition(int(time_sec * 1000))

    def set_ab(self, a: float, b: float):
        """A-Bループ区間を設定"""
        self._a_ms = int(a * 1000)
        self._b_ms = int(b * 1000)
        self._looping = True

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

    def _reset_loop_guard(self):
        """ループガードをリセット"""
        self._loop_guard = False

    def set_volume(self, vol: float):
        """音量設定 (0.0 - 1.0)"""
        self._audio_output.setVolume(vol)

    def set_playback_rate(self, rate: float):
        """再生速度を設定 (QMediaPlayerネイティブ対応)"""
        self._player.setPlaybackRate(rate)
