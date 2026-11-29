from ssshots.core.capabilities import probe
from ssshots.core.tools import find_tool


def test_ffmpeg_found():
    assert find_tool("ffmpeg") is not None


def test_probe_selects_an_encoder():
    caps = probe()
    assert caps.video_encoder in {"h264_nvenc", "libx264"}
    assert caps.hdr_tonemap_ok
