"""The encoder choice must match the ffmpeg that writes the video.

`_check_gpu_available` once asked the PATH ffmpeg for `h264_nvenc` while
MoviePy encoded with imageio-ffmpeg's own binary, so a machine whose system
ffmpeg was built with NVENC (but had no NVIDIA driver) crashed every render
with `Unrecognized option 'cq'`. It now test-encodes with MoviePy's binary.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import moviepy.config

import sync_video_gen as svg


def test_no_working_nvenc_means_libx264(monkeypatch):
    monkeypatch.setattr(moviepy.config, "FFMPEG_BINARY", "/nonexistent/ffmpeg")
    svg._check_gpu_available.cache_clear()
    try:
        assert svg._check_gpu_available() is False
        assert svg._get_ffmpeg_codec()[0] == "libx264"
    finally:
        svg._check_gpu_available.cache_clear()
