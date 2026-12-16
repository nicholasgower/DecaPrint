"""Tests for G-code script validation and strict rendering."""

import pytest

from octoprint.settings import ScriptRenderError, Settings


@pytest.fixture
def settings(tmp_path):
    basedir = tmp_path / "basedir"
    basedir.mkdir()
    return Settings(basedir=str(basedir))


def test_validate_stored_script_reports_error_and_line(settings):
    settings.saveScript(
        "gcode", "beforePrintStarted", "G28\n{{ plugins.gone.value }}\nM84"
    )

    result = settings.validateScript("gcode", "beforePrintStarted")

    assert result["valid"] is False
    assert result["name"] == "beforePrintStarted"
    assert result["line"] == 2
    assert "gone" in result["error"].lower()


def test_validate_stored_script_reports_syntax_error_and_line(settings):
    settings.saveScript("gcode", "afterPrintDone", "M84\n{% if %}\n")

    result = settings.validateScript("gcode", "afterPrintDone")

    assert result["valid"] is False
    assert result["line"] == 2
    assert result["error"]


def test_validate_unsaved_script_does_not_touch_settings(settings):
    result = settings.validateScript(
        "gcode",
        "beforePrintStarted",
        script="{% if printer_profile.heatedBed %}M140 S0{% endif %}",
    )

    assert result["valid"] is True
    assert result["error"] is None
    assert result["line"] is None
    assert settings.loadScript("gcode", "beforePrintStarted", source=True) is None


def test_validate_accepts_documented_context_and_snippets(settings):
    script = "\n".join(
        [
            "{% snippet 'disable_hotends' %}",
            "{% snippet 'disable_bed' %}",
            "G1 Z{{ last_position.z }} F{{ printer_profile.axes.z.speed }}",
            "{% for tool in range(printer_profile.extruder.count) %}",
            "T{{ tool }}",
            "{% endfor %}",
        ]
    )

    result = settings.validateScript("gcode", "beforePrintStarted", script=script)

    assert result["valid"] is True


def test_validate_accepts_unknown_simple_variable_like_runtime(settings):
    # Jinja's default Undefined renders as an empty string at runtime, so a bare
    # unknown variable must not turn a working script into a rejected one.
    result = settings.validateScript(
        "gcode", "beforePrintStarted", script="M117 {{ some_plugin_variable }}"
    )

    assert result["valid"] is True


def test_validate_accepts_plugin_context_from_the_caller(settings):
    result = settings.validateScript(
        "gcode",
        "beforePrintStarted",
        script="{{ plugins.myplugin.temperature }}",
        context={"plugins": {"myplugin": {"temperature": 42}}},
    )

    assert result["valid"] is True


def test_unset_script_is_valid(settings):
    result = settings.validateScript("gcode", "beforePrintStarted")

    assert result["valid"] is True
    assert result["error"] is None


def test_load_script_strict_raises_and_names_the_line(settings):
    settings.saveScript("gcode", "afterPrintDone", "G28\n{{ missing.value }}")

    with pytest.raises(ScriptRenderError) as exc_info:
        settings.loadScript("gcode", "afterPrintDone", raise_errors=True)

    error = exc_info.value
    assert error.script_type == "gcode"
    assert error.name == "afterPrintDone"
    assert error.line == 2
    assert "afterPrintDone" in str(error)


def test_load_script_without_raise_keeps_legacy_none(settings):
    settings.saveScript("gcode", "afterPrintDone", "G28\n{{ missing.value }}")

    assert settings.loadScript("gcode", "afterPrintDone") is None


def test_load_script_strict_keeps_unset_semantics(settings):
    assert settings.loadScript("gcode", "beforePrintStarted", raise_errors=True) is None


def test_render_script_renders_inline_template_with_context_and_snippets(settings):
    result = settings.renderScript(
        "gcode",
        "afterPrinterConnected",
        "{% snippet 'disable_bed' %}M117 {{ printer_profile.name }} {{ event.connector }}",
        context={
            "printer_profile": {"name": "Test Printer", "heatedBed": True},
            "event": {"connector": "serial"},
        },
        raise_errors=True,
    )

    assert result == "M140 S0\nM117 Test Printer serial"
    assert settings.loadScript("gcode", "afterPrinterConnected", source=True) is None


def test_render_script_strict_reports_error_and_line(settings):
    with pytest.raises(ScriptRenderError) as exc_info:
        settings.renderScript(
            "gcode",
            "afterPrinterConnected",
            "G28\n{{ missing.value }}",
            raise_errors=True,
        )

    error = exc_info.value
    assert error.script_type == "gcode"
    assert error.name == "afterPrinterConnected"
    assert error.line == 2
    assert "afterPrinterConnected" in str(error)


def test_render_script_sandbox_blocks_unsafe_attributes(settings):
    with pytest.raises(ScriptRenderError) as exc_info:
        settings.renderScript(
            "gcode",
            "afterPrinterConnected",
            "{{ ''.__class__.__mro__ }}",
            raise_errors=True,
        )

    assert "unsafe" in exc_info.value.error.lower()


def test_render_script_rejects_non_string(settings):
    assert (
        settings.renderScript("gcode", "afterPrinterConnected", 42, raise_errors=False)
        is None
    )
    with pytest.raises(ScriptRenderError):
        settings.renderScript("gcode", "afterPrinterConnected", 42, raise_errors=True)
