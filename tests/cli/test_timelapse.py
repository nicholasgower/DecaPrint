"""Tests for ``octoprint timelapse``.

Thumbnail rendering is attempted against the configured ffmpeg command, which
is unset here.  The render job catches the resulting failure, so the command
still completes without a real encoder.
"""


def test_timelapse_create_thumbnails_requires_input(invoke):
    result = invoke(["timelapse", "create_thumbnails"])

    assert result.exit_code == -1
    assert (
        "No paths specified and no --missing flag either, nothing to do." in result.output
    )


def test_timelapse_create_thumbnails_processes_path(invoke, tmp_path):
    video = tmp_path / "movie.mp4"
    video.write_bytes(b"this is not actually a movie")

    result = invoke(["timelapse", "create_thumbnails", str(video)])

    assert result.exit_code == 0
    assert "Creating thumbnails for 1 timelapses" in result.output
    assert "Creating thumbnail for" in result.output
    assert "Done!" in result.output


def test_timelapse_create_thumbnails_missing_flag(invoke):
    result = invoke(["timelapse", "create_thumbnails", "--missing"])

    assert result.exit_code == 0
    assert "Creating thumbnails for 0 timelapses" in result.output


def test_timelapse_help_lists_command(invoke):
    result = invoke(["timelapse", "--help"])

    assert result.exit_code == 0
    assert "create_thumbnails" in result.output
