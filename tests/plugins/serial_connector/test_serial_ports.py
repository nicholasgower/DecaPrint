import os
from unittest import mock

import pytest

from octoprint.plugins.serial_connector.ports import (
    SerialPortInfo,
    enumerate_port_infos,
    find_port_info,
    format_stable_id,
    is_serial_link,
    is_stable_id,
    parse_stable_id,
    port_identifier,
    resolve_port,
)


def test_format_stable_id():
    assert format_stable_id(0x1A86, 0x7523) == "usb:1A86:7523"
    assert format_stable_id(0x1A86, 0x7523, "1420") == "usb:1A86:7523:1420"
    assert format_stable_id(0x1A86, 0x7523, "") == "usb:1A86:7523"
    assert format_stable_id(0x1A86, 0x7523, " 1420 ") == "usb:1A86:7523:1420"


@pytest.mark.parametrize(
    "value, expected",
    [
        ("usb:1A86:7523", (0x1A86, 0x7523, None)),
        ("usb:1a86:7523", (0x1A86, 0x7523, None)),
        ("usb:1A86:7523:1420", (0x1A86, 0x7523, "1420")),
        ("usb:1A86:7523:1420:extra", (0x1A86, 0x7523, "1420:extra")),
        ("usb:1A86:7523:", (0x1A86, 0x7523, None)),
    ],
)
def test_parse_stable_id(value, expected):
    assert parse_stable_id(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "/dev/ttyUSB0",
        "COM3",
        "AUTO",
        None,
        "",
        42,
        "usb",
    ],
)
def test_parse_stable_id_not_a_stable_id(value):
    assert parse_stable_id(value) is None
    assert not is_stable_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "usb:",
        "usb:1A86",
        "usb:1A86:",
        "usb:zzzz:7523",
        "usb:1A86:zzzz",
        "usb:10000:7523",
    ],
)
def test_parse_stable_id_malformed(value):
    with pytest.raises(ValueError):
        parse_stable_id(value)


def test_stable_id_roundtrip():
    info = SerialPortInfo(
        port="/dev/ttyUSB0",
        vid=0x1A86,
        pid=0x7523,
        serial_number="1420",
    )
    assert info.stable_id == "usb:1A86:7523:1420"
    assert parse_stable_id(info.stable_id) == (0x1A86, 0x7523, "1420")


def test_stable_id_requires_usb_ids():
    assert SerialPortInfo(port="/dev/ttyS0").stable_id is None
    assert SerialPortInfo(port="/dev/ttyUSB0", vid=0x1A86).stable_id is None


def test_label():
    info = SerialPortInfo(
        port="/dev/ttyUSB0",
        vid=0x1A86,
        pid=0x7523,
        serial_number="1420",
        manufacturer="QinHeng Electronics",
        product="USB Serial",
    )
    assert info.label == "QinHeng Electronics USB Serial (1420) [/dev/ttyUSB0]"


def test_label_falls_back_to_description():
    info = SerialPortInfo(port="/dev/ttyS0", description="ttyS0")
    assert info.label == "ttyS0 [/dev/ttyS0]"


def test_label_falls_back_to_port():
    assert SerialPortInfo(port="VIRTUAL").label == "VIRTUAL"


def test_label_cleans_empty_values():
    info = SerialPortInfo.from_comport(
        mock.MagicMock(
            device="COM3",
            vid=0x2341,
            pid=0x0043,
            serial_number="n/a",
            manufacturer="Arduino",
            product="",
            description="n/a",
            hwid="USB VID:PID=2341:0043",
            location="1-1",
        )
    )
    assert info.serial_number is None
    assert info.product is None
    assert info.description is None
    assert info.label == "Arduino [COM3]"


def test_to_dict():
    info = SerialPortInfo(
        port="/dev/ttyUSB0",
        vid=0x1A86,
        pid=0x7523,
        serial_number="1420",
        manufacturer="QinHeng Electronics",
        product="USB Serial",
    )
    assert info.to_dict() == {
        "port": "/dev/ttyUSB0",
        "id": "usb:1A86:7523:1420",
        "label": "QinHeng Electronics USB Serial (1420) [/dev/ttyUSB0]",
        "vid": "1A86",
        "pid": "7523",
        "serial": "1420",
        "manufacturer": "QinHeng Electronics",
        "product": "USB Serial",
    }


def test_to_dict_without_usb():
    assert SerialPortInfo(port="VIRTUAL").to_dict() == {
        "port": "VIRTUAL",
        "id": None,
        "label": "VIRTUAL",
        "vid": None,
        "pid": None,
        "serial": None,
        "manufacturer": None,
        "product": None,
    }


def test_enumerate_port_infos():
    comports = [
        mock.MagicMock(
            device="/dev/ttyUSB0",
            vid=0x1A86,
            pid=0x7523,
            serial_number="1420",
            manufacturer="QinHeng Electronics",
            product="USB Serial",
            description="USB Serial",
            hwid="USB VID:PID=1A86:7523",
            location="1-1",
        )
    ]
    result = enumerate_port_infos(
        ["/dev/ttyUSB0", "VIRTUAL", "/dev/ttyUSB0"],
        comports=lambda: comports,
    )
    assert [info.port for info in result] == ["/dev/ttyUSB0", "VIRTUAL"]
    assert result[0].stable_id == "usb:1A86:7523:1420"
    assert result[1].stable_id is None


def test_enumerate_port_infos_handles_errors():
    def comports():
        raise OSError("bzzzt")

    result = enumerate_port_infos(["/dev/ttyUSB0"], comports=comports)
    assert result == [SerialPortInfo(port="/dev/ttyUSB0")]


@pytest.mark.parametrize(
    "port, expected",
    [
        ("/dev/ttyUSB7", "/dev/ttyUSB7"),
        ("COM7", "COM7"),
        ("AUTO", "AUTO"),
        (None, None),
        ("", ""),
    ],
)
def test_resolve_port_passthrough(port, expected):
    assert resolve_port(port, []) == expected


def test_resolve_port_by_vid_pid():
    infos = [
        SerialPortInfo(port="/dev/ttyUSB0", vid=0x0403, pid=0x6001),
        SerialPortInfo(port="/dev/ttyUSB1", vid=0x1A86, pid=0x7523),
    ]
    assert resolve_port("usb:1A86:7523", infos) == "/dev/ttyUSB1"
    assert resolve_port("usb:1a86:7523", infos) == "/dev/ttyUSB1"


def test_resolve_port_by_serial():
    infos = [
        SerialPortInfo(port="/dev/ttyUSB0", vid=0x1A86, pid=0x7523, serial_number="1420"),
        SerialPortInfo(port="/dev/ttyUSB1", vid=0x1A86, pid=0x7523, serial_number="1421"),
    ]
    assert resolve_port("usb:1A86:7523:1421", infos) == "/dev/ttyUSB1"
    assert resolve_port("usb:1A86:7523:1420", infos) == "/dev/ttyUSB0"
    # serial numbers are matched case insensitively
    assert (
        resolve_port(
            "usb:1A86:7523:abcd",
            [
                SerialPortInfo(
                    port="/dev/ttyUSB1",
                    vid=0x1A86,
                    pid=0x7523,
                    serial_number="ABCD",
                )
            ],
        )
        == "/dev/ttyUSB1"
    )


def test_resolve_port_ambiguous_deterministic():
    infos = [
        SerialPortInfo(port="/dev/ttyUSB2", vid=0x1A86, pid=0x7523),
        SerialPortInfo(port="/dev/ttyUSB1", vid=0x1A86, pid=0x7523),
    ]
    assert resolve_port("usb:1A86:7523", infos) == "/dev/ttyUSB1"


def test_resolve_port_not_present():
    infos = [SerialPortInfo(port="/dev/ttyUSB0", vid=0x1A86, pid=0x7523)]
    assert resolve_port("usb:0403:6001", infos) is None
    assert resolve_port("usb:1A86:7523:1420", infos) is None


def test_resolve_port_malformed():
    assert resolve_port("usb:zzzz:7523", []) is None


def test_find_port_info():
    infos = [
        SerialPortInfo(port="/dev/ttyUSB0", vid=0x1A86, pid=0x7523, serial_number="1420")
    ]
    assert find_port_info("usb:1A86:7523:1420", infos) == infos[0]
    assert find_port_info("/dev/ttyUSB0", infos) == infos[0]
    assert find_port_info("usb:0403:6001", infos) is None
    assert find_port_info(None, infos) is None


def test_port_identifier():
    infos = [
        SerialPortInfo(
            port="/dev/ttyUSB0",
            vid=0x1A86,
            pid=0x7523,
            serial_number="1420",
        ),
        SerialPortInfo(port="/dev/ttyS0"),
        SerialPortInfo(
            port="/dev/serial/by-id/usb-Prusa_XL-if00",
            vid=0x2C99,
            pid=0x0002,
        ),
    ]
    # stable identifiers are canonicalized and do not need port descriptors
    assert port_identifier("usb:1a86:7523:1420") == "usb:1A86:7523:1420"
    assert port_identifier("usb:1a86:7523") == "usb:1A86:7523"
    # malformed, empty and non-string values are ignored
    assert port_identifier("usb:zzzz:7523") is None
    assert port_identifier("  ") is None
    assert port_identifier(None) is None
    assert port_identifier(42) is None
    # plain device paths need a USB descriptor to report an identifier
    assert port_identifier("/dev/ttyUSB0", infos) == "usb:1A86:7523:1420"
    assert port_identifier("/dev/ttyS0", infos) is None
    assert port_identifier("/dev/ttyUSB0") is None
    # stable symlinks are identifiers themselves unless a descriptor reports one
    assert port_identifier("/dev/serial/by-id/usb-Prusa_XL-if00") == (
        "/dev/serial/by-id/usb-Prusa_XL-if00"
    )
    assert port_identifier("/dev/serial/by-id/usb-Prusa_XL-if00", infos) == (
        "usb:2C99:0002"
    )
    assert port_identifier("/dev/serial/by-id/missing") == ("/dev/serial/by-id/missing")


def test_serial_list_prefers_resolved_stable_id():
    from octoprint.plugins.serial_connector import serial_comm

    def settings_get(path):
        if path == ["plugins", "serial_connector", "additionalPorts"]:
            return []
        if path == ["plugins", "serial_connector", "blocklistedPorts"]:
            return []
        if path == ["printerConnection", "preferred", "connector"]:
            return "serial"
        if path == ["printerConnection", "preferred", "parameters"]:
            return {"port": "usb:1A86:7523"}
        return None

    infos = [SerialPortInfo(port="/dev/ttyUSB1", vid=0x1A86, pid=0x7523)]

    with mock.patch.object(serial_comm, "settings") as settings_getter:
        patched_settings = mock.MagicMock()
        patched_settings.get.side_effect = settings_get
        settings_getter.return_value = patched_settings

        with mock.patch("octoprint.plugin.plugin_manager") as pmgr_getter:
            patched_pmgr = mock.MagicMock()
            patched_pmgr.get_hooks.return_value = {}
            pmgr_getter.return_value = patched_pmgr

            with mock.patch.object(serial_comm, "os") as patched_os:
                scandir_result = []
                for port in ("ttyUSB0", "ttyUSB1"):
                    entry = mock.MagicMock()
                    entry.name = port
                    entry.path = f"/dev/{port}"
                    scandir_result.append(entry)

                patched_os.name = "linux"
                patched_os.scandir.return_value = scandir_result

                with mock.patch.object(
                    serial_comm, "enumerate_port_infos", return_value=infos
                ):
                    assert serial_comm.serialList() == [
                        "/dev/ttyUSB1",
                        "/dev/ttyUSB0",
                    ]


def test_serial_port_descriptors():
    from octoprint.plugins.serial_connector import serial_comm

    infos = [
        SerialPortInfo(
            port="/dev/ttyUSB0",
            vid=0x1A86,
            pid=0x7523,
            serial_number="1420",
            manufacturer="QinHeng Electronics",
            product="USB Serial",
        )
    ]

    with (
        mock.patch.object(serial_comm, "serialList", return_value=["/dev/ttyUSB0"]),
        mock.patch.object(serial_comm, "enumerate_port_infos", return_value=infos),
    ):
        descriptors = serial_comm.serialPortDescriptors()

    assert descriptors == [
        {
            "port": "/dev/ttyUSB0",
            "id": "usb:1A86:7523:1420",
            "label": "QinHeng Electronics USB Serial (1420) [/dev/ttyUSB0]",
            "vid": "1A86",
            "pid": "7523",
            "serial": "1420",
            "manufacturer": "QinHeng Electronics",
            "product": "USB Serial",
        }
    ]


@pytest.mark.parametrize(
    "port, infos, expected",
    [
        ("AUTO", [SerialPortInfo(port="/dev/ttyUSB0")], True),
        ("AUTO", [], False),  # no serial list => no candidates at all
        ("/dev/ttyUSB0", [SerialPortInfo(port="/dev/ttyUSB0")], True),
        ("/dev/ttyUSB1", [SerialPortInfo(port="/dev/ttyUSB0")], False),
        (
            "usb:1A86:7523",
            [SerialPortInfo(port="/dev/ttyUSB0", vid=0x1A86, pid=0x7523)],
            True,
        ),
        (
            "usb:0403:6001",
            [SerialPortInfo(port="/dev/ttyUSB0", vid=0x1A86, pid=0x7523)],
            False,
        ),
    ],
)
def test_connection_preconditions(port, infos, expected):
    """A stable port identifier is only connectable if its device is present."""
    from octoprint.plugins.serial_connector import connector

    ports = [info.port for info in infos]
    with (
        mock.patch.object(connector, "serialList", return_value=ports),
        mock.patch.object(connector, "serialPortInfos", return_value=infos),
    ):
        result = connector.ConnectedSerialPrinter.connection_preconditions_met(
            {"port": port}
        )

    assert result == expected


def test_connection_options_are_additive():
    from octoprint.plugins.serial_connector import connector

    with (
        mock.patch.object(connector, "serialList", return_value=["/dev/ttyUSB0"]),
        mock.patch.object(connector, "baudrateList", return_value=[115200]),
        mock.patch.object(connector, "serialPortDescriptors", return_value=[]),
    ):
        options = connector.ConnectedSerialPrinter.connection_options()

    # existing keys keep their shape for plugins and scripts
    assert options["port"] == ["/dev/ttyUSB0"]
    assert options["baudrate"] == [115200]
    assert "portDescriptors" in options


#
# stable symlinks below /dev/serial (udev by-id and by-path)
#


def _dev_tree(tmp_path):
    dev = tmp_path / "dev"
    (dev / "serial" / "by-id").mkdir(parents=True)
    (dev / "serial" / "by-path").mkdir(parents=True)
    return dev


def _symlink(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform
        pytest.skip(f"cannot create symlinks here: {exc}")


def test_is_serial_link():
    assert is_serial_link("/dev/serial/by-id/usb-Prusa_XL-if00")
    assert is_serial_link("/dev/serial/by-path/pci-0000:00:14.0-usb-0:1:1.0")
    assert not is_serial_link("/dev/ttyACM0")
    assert not is_serial_link("/dev/serial/by-id")
    assert not is_serial_link("/dev/serial/by-id/")
    assert not is_serial_link("/dev/serial/by-id/sub/usb-X")
    assert not is_serial_link("COM3")
    assert not is_serial_link(None)


def test_serial_link_label_is_its_name():
    info = SerialPortInfo(port="/dev/serial/by-id/usb-Prusa_XL_10381-if00")
    assert info.label == "usb-Prusa_XL_10381-if00"
    assert info.to_dict()["label"] == "usb-Prusa_XL_10381-if00"
    # the symlink path is the value clients store, it has no USB descriptor
    assert info.to_dict()["port"] == "/dev/serial/by-id/usb-Prusa_XL_10381-if00"
    assert info.to_dict()["id"] is None


def test_list_stable_port_links_lists_by_id_and_by_path(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    (dev / "ttyACM0").touch()
    (dev / "ttyACM1").touch()

    _symlink(dev / "serial" / "by-id" / "usb-Prusa_XL_1-if00", "../../ttyACM0")
    _symlink(dev / "serial" / "by-id" / "usb-Prusa_MK4_2-if00", "../../ttyACM1")
    _symlink(
        dev / "serial" / "by-path" / "pci-0000:00:14.0-usb-0:1:1.0",
        "../../ttyACM0",
    )

    assert serial_comm.list_stable_port_links(str(dev / "serial")) == [
        str(dev / "serial" / "by-id" / "usb-Prusa_MK4_2-if00"),
        str(dev / "serial" / "by-id" / "usb-Prusa_XL_1-if00"),
        str(dev / "serial" / "by-path" / "pci-0000:00:14.0-usb-0:1:1.0"),
    ]


def test_list_stable_port_links_missing_directory_is_not_an_error(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    assert serial_comm.list_stable_port_links(str(tmp_path / "dev" / "serial")) == []


def test_list_stable_port_links_ignores_files_and_outside_links(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    (tmp_path / "outside").touch()
    (dev / "serial" / "by-id" / "not-a-link").touch()
    _symlink(dev / "serial" / "by-id" / "escape", "../../../outside")

    assert serial_comm.list_stable_port_links(str(dev / "serial")) == []


def test_list_stable_port_links_is_bounded(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    for index in range(serial_comm.MAX_STABLE_PORT_LINKS + 2):
        _symlink(
            dev / "serial" / "by-id" / f"usb-Device_{index}-if00",
            f"../../ttyACM{index}",
        )

    assert (
        len(serial_comm.list_stable_port_links(str(dev / "serial")))
        == serial_comm.MAX_STABLE_PORT_LINKS
    )


def test_posix_serial_ports_include_stable_links(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    (dev / "ttyACM0").touch()
    (dev / "ttyACM1").touch()
    (dev / "ttyS0").touch()
    _symlink(dev / "serial" / "by-id" / "usb-Prusa_XL_1-if00", "../../ttyACM0")
    _symlink(dev / "serial" / "by-id" / "usb-Prusa_MK4_2-if00", "../../ttyACM1")
    _symlink(
        dev / "serial" / "by-path" / "pci-0000:00:14.0-usb-0:1:1.0",
        "../../ttyACM0",
    )

    ports = serial_comm._list_posix_serial_ports(str(dev))

    # the plain device nodes and the stable by-id names are both listed
    assert str(dev / "ttyACM0") in ports
    assert str(dev / "ttyACM1") in ports
    assert str(dev / "ttyS0") in ports
    assert str(dev / "serial" / "by-id" / "usb-Prusa_XL_1-if00") in ports
    assert str(dev / "serial" / "by-id" / "usb-Prusa_MK4_2-if00") in ports
    # a by-path name for a device that already has a by-id name is not repeated
    assert str(dev / "serial" / "by-path" / "pci-0000:00:14.0-usb-0:1:1.0") not in ports


def test_posix_serial_ports_use_by_path_without_a_by_id_name(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    (dev / "ttyS0").touch()
    _symlink(dev / "serial" / "by-path" / "pci-0000:00:16.3", "../../ttyS0")

    ports = serial_comm._list_posix_serial_ports(str(dev))

    assert str(dev / "serial" / "by-path" / "pci-0000:00:16.3") in ports


def test_posix_serial_ports_without_stable_links(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = tmp_path / "dev"
    dev.mkdir()
    (dev / "ttyACM0").touch()
    (dev / "ttyACM1").touch()
    (dev / "null").touch()

    assert set(serial_comm._list_posix_serial_ports(str(dev))) == {
        str(dev / "ttyACM0"),
        str(dev / "ttyACM1"),
    }


class _FakeEntry:
    def __init__(self, path, name, is_symlink):
        self.path = path
        self.name = name
        self._is_symlink = is_symlink

    def is_symlink(self):
        if isinstance(self._is_symlink, Exception):
            raise self._is_symlink
        return self._is_symlink


class _FakeScandir:
    """Stand-in for the ``os.scandir`` context manager that counts its reads."""

    def __init__(self, entries):
        self._entries = iter(entries)
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def __iter__(self):
        return self

    def __next__(self):
        entry = next(self._entries)
        self.reads += 1
        return entry


def test_list_stable_port_links_stops_reading_at_the_bound(tmp_path, monkeypatch):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    directory = str(dev / "serial" / "by-id")
    bound = serial_comm.MAX_STABLE_PORT_LINKS
    entries = [
        _FakeEntry(
            str(dev / "serial" / "by-id" / f"usb-Device_{index:03d}"),
            f"usb-Device_{index:03d}",
            True,
        )
        for index in range(bound + 10)
    ]
    scandir = _FakeScandir(entries)

    def fake_scandir(path):
        if os.fspath(path) != directory:
            raise FileNotFoundError(path)
        return scandir

    monkeypatch.setattr(serial_comm.os, "scandir", fake_scandir)

    links = serial_comm.list_stable_port_links(str(dev / "serial"))

    # the directory is never read past the bound, not only not listed past it
    assert scandir.reads == bound
    assert len(links) == bound
    # an entry beyond the bound was never even pulled from the directory
    assert entries[bound].path not in links


def test_is_inside(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = tmp_path / "dev"
    assert serial_comm._is_inside(os.path.join(str(dev), "ttyACM0"), str(dev))
    assert not serial_comm._is_inside(str(tmp_path / "elsewhere"), str(dev))
    # mixed absolute and relative input cannot be compared
    assert not serial_comm._is_inside(str(dev / "ttyACM0"), "dev")


def test_list_stable_port_links_scan_error_is_logged(tmp_path, monkeypatch):
    from octoprint.plugins.serial_connector import serial_comm

    def failing_scandir(path):
        raise PermissionError("bzzzt")

    monkeypatch.setattr(serial_comm.os, "scandir", failing_scandir)

    assert serial_comm.list_stable_port_links(str(tmp_path / "dev" / "serial")) == []


def test_list_stable_port_links_skips_unreadable_entries(tmp_path, monkeypatch):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    directory = str(dev / "serial" / "by-id")
    readable = str(dev / "serial" / "by-id" / "usb-Prusa_XL_1-if00")
    entries = {
        directory: [
            _FakeEntry(str(dev / "serial" / "by-id" / "broken"), "broken", OSError()),
            _FakeEntry(readable, "usb-Prusa_XL_1-if00", True),
        ]
    }

    def fake_scandir(path):
        try:
            return _FakeScandir(entries[os.fspath(path)])
        except KeyError:
            raise FileNotFoundError(path) from None

    monkeypatch.setattr(serial_comm.os, "scandir", fake_scandir)

    assert serial_comm.list_stable_port_links(str(dev / "serial")) == [readable]


def test_with_stable_port_links_keeps_an_already_listed_link(tmp_path):
    from octoprint.plugins.serial_connector import serial_comm

    dev = _dev_tree(tmp_path)
    (dev / "ttyACM0").touch()
    link = dev / "serial" / "by-id" / "usb-Prusa_XL_1-if00"
    _symlink(link, "../../ttyACM0")

    candidates = [str(link)]
    assert serial_comm._with_stable_port_links(candidates, str(dev)) == candidates


def test_posix_serial_ports_survive_a_scan_error(tmp_path, monkeypatch):
    from octoprint.plugins.serial_connector import serial_comm

    def failing_scandir(path):
        raise OSError("bzzzt")

    monkeypatch.setattr(serial_comm.os, "scandir", failing_scandir)

    assert serial_comm._list_posix_serial_ports(str(tmp_path)) == []


def test_posix_serial_ports_survive_a_link_scan_error(tmp_path, monkeypatch):
    from octoprint.plugins.serial_connector import serial_comm

    dev = tmp_path / "dev"
    dev.mkdir()
    (dev / "ttyACM0").touch()

    def failing_links(*args, **kwargs):
        raise RuntimeError("bzzzt")

    monkeypatch.setattr(serial_comm, "_with_stable_port_links", failing_links)

    assert serial_comm._list_posix_serial_ports(str(dev)) == [str(dev / "ttyACM0")]
