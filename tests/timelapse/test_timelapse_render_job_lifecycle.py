__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import octoprint.timelapse as tl
from octoprint.timelapse import TimelapseRenderJob


class FakeCaller:
    """Stand-in for CommandlineCaller that records the command and fakes output."""

    def __init__(self):
        self.commands = []
        self.returncodes = []
        self.error = None
        self.write_files = True
        self.instances.append(self)

    instances = []

    def call(self, command, delimiter=b"\r", buffer_size=512):
        self.commands.append(command)
        if self.error is not None:
            raise self.error
        returncode = self.returncodes.pop(0) if self.returncodes else 0
        if self.write_files:
            output = command.rsplit('"', 2)[1]
            Path(output).write_bytes(b"rendered")
        return returncode, ["stdout"], ["stderr"]


class Recorder:
    def __init__(self):
        self.calls = []

    def start(self, movie):
        self.calls.append(("start", movie))

    def success(self, movie):
        self.calls.append(("success", movie))

    def fail(self, movie, **kwargs):
        self.calls.append(("fail", movie, kwargs))

    def always(self, movie):
        self.calls.append(("always", movie))

    def names(self):
        return [call[0] for call in self.calls]


@pytest.fixture
def render(tmp_path, settings_manager, monkeypatch):
    capture = tmp_path / "capture"
    capture.mkdir()
    movies = tmp_path / "movies"
    movies.mkdir()
    (capture / "job-0.jpg").write_bytes(b"frame")

    FakeCaller.instances = []

    def factory():
        return FakeCaller()

    monkeypatch.setattr(tl, "settings", lambda: settings_manager)
    monkeypatch.setattr(tl, "CommandlineCaller", factory)

    settings_manager.set(["webcam", "ffmpeg"], "C:/tools/ffmpeg")
    settings_manager.set(["webcam", "watermark"], False)

    recorder = Recorder()
    job = TimelapseRenderJob(
        str(capture),
        str(movies),
        "job",
        videocodec="libx264",
        on_start=recorder.start,
        on_success=recorder.success,
        on_fail=recorder.fail,
        on_always=recorder.always,
    )
    return SimpleNamespace(
        job=job,
        caller=FakeCaller,
        recorder=recorder,
        capture=capture,
        movies=movies,
        settings=settings_manager,
    )


def test_successful_render_moves_the_temporary_file_into_place(render):
    render.job._render()

    assert render.recorder.names() == ["start", "success", "always"]
    assert (render.movies / "job.mp4").read_bytes() == b"rendered"
    assert not (render.movies / ".job.mp4").exists()

    caller = render.caller.instances[0]
    command = caller.commands[0]
    assert command.startswith("C:/tools/ffmpeg ")
    assert '-framerate 25 -i "' in command
    assert f'"{render.capture}{os.sep}job-%d.jpg"' in command
    assert "-vcodec libx264" in command
    assert "-f mp4" in command
    assert f'"{render.movies}{os.sep}.job.mp4"' in command


def test_mpeg2video_uses_the_vob_container_and_mpg_extension(render):
    job = TimelapseRenderJob(
        str(render.capture), str(render.movies), "job", videocodec="mpeg2video"
    )

    job._render()

    command = render.caller.instances[0].commands[0]
    assert "-vcodec mpeg2video" in command
    assert "-f vob" in command
    assert (render.movies / "job.mpg").exists()
    assert not (render.movies / "job.mp4").exists()


def all_commands(render):
    return [command for caller in render.caller.instances for command in caller.commands]


def test_successful_render_generates_a_thumbnail(render):
    render.job._render()

    commands = all_commands(render)
    assert len(commands) == 2
    assert "-sseof -1" in commands[1]
    assert f'"{render.movies}{os.sep}job.mp4.thumb.jpg"' in commands[1]


def test_failed_render_reports_the_return_code(render, monkeypatch):
    def factory():
        caller = FakeCaller()
        caller.returncodes = [1]
        return caller

    monkeypatch.setattr(tl, "CommandlineCaller", factory)

    render.job._render()

    assert render.recorder.names() == ["start", "fail", "always"]
    name, movie, kwargs = render.recorder.calls[1]
    assert kwargs["reason"] == "returncode"
    assert kwargs["returncode"] == 1
    assert kwargs["stdout"] == ["stdout"]
    assert kwargs["stderr"] == ["stderr"]
    assert not (render.movies / "job.mp4").exists()
    # the provisional file must be cleaned up after a failure
    assert not (render.movies / ".job.mp4").exists()


def test_render_exception_reports_an_unknown_error(render, monkeypatch):
    def factory():
        caller = FakeCaller()
        caller.error = RuntimeError("ffmpeg vanished")
        return caller

    monkeypatch.setattr(tl, "CommandlineCaller", factory)

    render.job._render()

    assert render.recorder.names() == ["start", "fail", "always"]
    assert render.recorder.calls[1][2]["reason"] == "unknown"


def test_render_without_frames_fails_before_calling_ffmpeg(render):
    (render.capture / "job-0.jpg").unlink()

    render.job._render()

    assert render.recorder.names() == ["fail"]
    assert render.recorder.calls[0][2]["reason"] == "no_frames"
    assert render.caller.instances == []


def test_render_without_ffmpeg_is_a_no_op(render):
    render.settings.set(["webcam", "ffmpeg"], None)

    render.job._render()

    assert render.recorder.calls == []
    assert render.caller.instances == []


def test_prefix_percent_is_escaped_for_ffmpeg_only(tmp_path, render):
    (render.capture / "job%20name-0.jpg").write_bytes(b"frame")
    job = TimelapseRenderJob(
        str(render.capture), str(render.movies), "job%20name", videocodec="libx264"
    )

    job._render()

    command = render.caller.instances[0].commands[0]
    assert "job%%20name-%d.jpg" in command
    assert (render.movies / "job%20name.mp4").exists()


def test_postfix_is_used_for_the_output_name_only(render):
    (render.capture / "job-fail-0.jpg").write_bytes(b"frame")
    job = TimelapseRenderJob(
        str(render.capture),
        str(render.movies),
        "job",
        postfix="-fail",
        videocodec="libx264",
    )

    job._render()

    command = all_commands(render)[0]
    # The default capture format has no {postfix} placeholder, so the frames
    # keep their normal names and only the movie gets the postfix.
    assert "job-%d.jpg" in command
    assert "job-fail-%d.jpg" not in command
    assert (render.movies / "job-fail.mp4").exists()


def test_watermark_is_added_to_the_filter_chain(render):
    job = TimelapseRenderJob(
        str(render.capture),
        str(render.movies),
        "job",
        videocodec="libx264",
        watermark=True,
    )

    job._render()

    command = render.caller.instances[0].commands[0]
    assert "watermark.png" in command
    assert "overlay=10:main_h-overlay_h-10" in command
    if sys.platform == "win32":
        assert "\\\\:" in command


def test_thumbnail_failure_is_logged_but_does_not_fail_the_render(
    render, monkeypatch, caplog
):
    returncodes = [0, 1]

    def factory():
        caller = FakeCaller()
        caller.returncodes = returncodes
        return caller

    monkeypatch.setattr(tl, "CommandlineCaller", factory)

    render.job._render()

    assert render.recorder.names() == ["start", "success", "always"]
    assert "Failed to generate optional thumbnail" in caplog.text


def test_thumbnail_exception_returns_false(render, monkeypatch):
    def failing_settings():
        raise RuntimeError("no settings")

    monkeypatch.setattr(tl, "settings", failing_settings)

    assert (
        TimelapseRenderJob._try_generate_thumbnail(
            "ffmpeg", str(render.movies / "job.mp4")
        )
        is False
    )


def test_render_job_time_accounting(render):
    job = TimelapseRenderJob("/capture", "/movies", "job")

    assert job._parsed_duration == 0
    job._process_ffmpeg_output("  Duration: 00:01:30.00, start: 0.000000")
    job._process_ffmpeg_output("time=00:00:45.00 bitrate=2000.0kbits/s")

    assert job._parsed_duration == 90


def test_progress_callback_errors_do_not_stop_the_other_callbacks(render):
    received = []

    class Broken:
        def sendRenderProgress(self, progress):
            raise RuntimeError("broken progress callback")

    good = SimpleNamespace(sendRenderProgress=received.append)
    tl.register_callback(Broken())
    tl.register_callback(good)
    try:
        render.job._process_ffmpeg_output("  Duration: 00:00:10.00, start: 0")
        render.job._process_ffmpeg_output("time=00:00:05.00 bitrate=1kbits/s")
    finally:
        for callback in list(tl._update_callbacks):
            tl.unregister_callback(callback)

    assert received == [50.0]


def test_process_enqueues_the_job(render):
    before = tl._rendering_queue.qsize()

    render.job.process()

    assert tl._rendering_queue.qsize() == before + 1
    assert tl._rendering_queue.get_nowait() is render.job
    tl._rendering_queue.task_done()


def test_rendering_can_be_disabled_and_enabled():
    original = tl._rendering_queue_processing_enabled.is_set()
    try:
        tl.disable_rendering()
        assert tl._rendering_queue_processing_enabled.is_set() is False

        tl.enable_rendering()
        assert tl._rendering_queue_processing_enabled.is_set() is True
    finally:
        if original:
            tl.enable_rendering()
        else:
            tl.disable_rendering()
