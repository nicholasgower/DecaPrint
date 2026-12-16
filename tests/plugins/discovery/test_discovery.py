"""Zeroconf/SSDP discovery helpers of the Discovery plugin."""

import socket
import threading
from unittest import mock

import flask
import pytest

import octoprint.plugins.discovery as discovery


def test_settings_defaults(plugin):
    defaults = plugin.get_settings_defaults()

    assert defaults["publicHost"] is None
    assert defaults["model"]["name"] == "OctoPrint"
    assert defaults["upnpUuid"] is None
    assert defaults["zeroConf"] == []


def test_ssdp_timing_defaults(plugin):
    assert plugin.ssdp_max_age >= 1800
    assert plugin._ssdp_notify_timeout >= 180
    assert plugin._ssdp_last_notify is None


def test_restricted_paths(plugin):
    paths = plugin.get_settings_restricted_paths()

    allowed = {entry[0] for entry in paths["user"]}
    never = {entry[0] for entry in paths["never"]}
    assert "publicHost" in allowed
    assert "model" in allowed
    assert "addresses" in never
    assert allowed.isdisjoint(never)


def test_format_zeroconf_service_type(plugin):
    assert plugin._format_zeroconf_service_type("_http._tcp") == "_http._tcp.local."
    assert plugin._format_zeroconf_service_type("_http._tcp.") == "_http._tcp.local."
    assert (
        plugin._format_zeroconf_service_type("_http._tcp.local.") == "_http._tcp.local."
    )


def test_format_zeroconf_name(plugin):
    assert (
        plugin._format_zeroconf_name("OctoPrint", "_http._tcp")
        == "OctoPrint._http._tcp.local."
    )


def test_format_zeroconf_txt(plugin):
    assert plugin._format_zeroconf_txt(None) == {}
    assert plugin._format_zeroconf_txt({"path": "/", "version": "1.0"}) == {
        b"path": b"/",
        b"version": b"1.0",
    }


def test_http_txt_record_defaults(plugin):
    assert plugin._create_http_txt_record_dict() == {"path": "/"}


def test_http_txt_record_honours_path_prefix(plugin):
    plugin._settings.set(["pathPrefix"], "/octoprint")

    assert plugin._create_http_txt_record_dict()["path"] == "/octoprint"


def test_http_txt_record_honours_reverse_proxy_fallback(plugin):
    plugin._settings.global_set(["server", "reverseProxy", "prefixFallback"], "/proxy")

    assert plugin._create_http_txt_record_dict()["path"] == "/proxy"


def test_http_txt_record_includes_credentials(plugin):
    plugin._settings.set(["httpUsername"], "user")
    plugin._settings.set(["httpPassword"], "pass")

    record = plugin._create_http_txt_record_dict()

    assert record["u"] == "user"
    assert record["p"] == "pass"


def test_http_txt_record_requires_both_credentials(plugin):
    plugin._settings.set(["httpUsername"], "user")

    assert "u" not in plugin._create_http_txt_record_dict()


def test_octoprint_txt_record(plugin):
    plugin._settings.set(["model", "name"], "My Printer")
    plugin._settings.set(["model", "vendor"], "Acme")

    record = plugin._create_octoprint_txt_record_dict()

    assert record["version"]
    assert record["uuid"] == plugin.get_uuid()
    assert record["model"] == "My Printer"
    assert record["vendor"] == "Acme"
    assert record["path"] == "/"


def test_get_uuid_generates_and_persists(plugin):
    assert plugin._settings.get(["upnpUuid"]) is None

    uuid = plugin.get_uuid()

    assert uuid
    assert plugin.get_uuid() == uuid
    assert plugin._settings.get(["upnpUuid"]) == uuid


def test_get_uuid_uses_configured_value(plugin):
    plugin._settings.set(["upnpUuid"], "fixed-uuid")

    assert plugin.get_uuid() == "fixed-uuid"


def test_get_instance_name_without_appearance_name(plugin):
    plugin._settings.global_set(["appearance", "name"], "")

    name = plugin.get_instance_name()

    assert name.startswith("OctoPrint instance on ")


def test_get_instance_name_with_appearance_name(plugin):
    plugin._settings.global_set(["appearance", "name"], "My Printer")

    assert plugin.get_instance_name() == 'OctoPrint instance "My Printer"'


def test_get_interface_addresses_uses_configured_addresses(plugin):
    plugin._settings.set(["addresses"], ["192.0.2.1", "192.0.2.2"])

    assert plugin.get_interface_addresses() == ["192.0.2.1", "192.0.2.2"]


def test_get_interface_addresses_passes_ignored_interfaces(plugin, monkeypatch):
    recorder = []

    def fake_interface_addresses(interfaces=None, ignored=None):
        recorder.append((interfaces, ignored))
        return ["127.0.0.1"]

    monkeypatch.setattr(
        "octoprint.plugins.discovery.octoprint.util.interface_addresses",
        fake_interface_addresses,
    )
    plugin._settings.set(["interfaces"], ["eth0"])
    plugin._settings.set(["ignoredInterfaces"], ["docker0"])

    assert plugin.get_interface_addresses() == ["127.0.0.1"]
    assert recorder == [(["eth0"], ["docker0"])]


def test_zeroconf_register(plugin, monkeypatch):
    created = []

    class FakeServiceInfo:
        def __init__(self, type_, name, **kwargs):
            created.append((type_, name, kwargs))

    monkeypatch.setattr(discovery.zeroconf, "ServiceInfo", FakeServiceInfo)
    plugin.host = "0.0.0.0"
    plugin.port = 5000
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    plugin.get_instance_name = lambda: "My OctoPrint"

    plugin.zeroconf_register("_http._tcp", txt_record={"path": "/"}, port=None)

    assert len(created) == 1
    type_, name, kwargs = created[0]
    assert type_ == "_http._tcp.local."
    assert name == "My OctoPrint._http._tcp.local."
    assert kwargs["port"] == 5000
    assert kwargs["properties"] == {b"path": b"/"}
    assert kwargs["addresses"] == [socket.inet_aton("192.0.2.1")]
    plugin._zeroconf.register_service.assert_called_once()
    assert plugin._zeroconf_registrations[("_http._tcp.local.", 5000)]


def test_zeroconf_register_reports_errors(plugin, monkeypatch):
    class BrokenServiceInfo:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("no")

    monkeypatch.setattr(discovery.zeroconf, "ServiceInfo", BrokenServiceInfo)
    plugin.host = "127.0.0.1"
    plugin.port = 5000

    plugin.zeroconf_register("_http._tcp")

    plugin._logger.exception.assert_called()
    assert not plugin._zeroconf_registrations


def test_zeroconf_unregister(plugin):
    key = ("_http._tcp.local.", 5000)
    info = object()
    plugin._zeroconf_registrations[key].append(info)

    plugin.zeroconf_unregister("_http._tcp", port=5000)

    plugin._zeroconf.unregister_service.assert_called_once_with(info)
    assert key not in plugin._zeroconf_registrations


def test_zeroconf_unregister_unknown_is_noop(plugin):
    plugin.zeroconf_unregister("_http._tcp", port=5000)

    plugin._zeroconf.unregister_service.assert_not_called()


def test_zeroconf_browse_non_blocking_requires_callback(plugin):
    with pytest.raises(ValueError):
        plugin.zeroconf_browse("_http._tcp", block=False)


def test_zeroconf_browse_resolves_services(plugin, monkeypatch):
    class FakeInfo:
        name = "OctoPrint._http._tcp.local."
        port = 5000
        addresses = [socket.inet_aton("192.0.2.5")]
        properties = {b"path": b"/"}

    class FakeBrowser:
        def __init__(self, zc, service_type, listener):
            listener.add_service(zc, service_type, FakeInfo.name)

        def cancel(self):
            pass

    fake_zeroconf = mock.MagicMock()
    fake_zeroconf.ServiceBrowser = FakeBrowser
    monkeypatch.setattr(discovery, "zeroconf", fake_zeroconf)
    plugin._zeroconf.get_service_info.return_value = FakeInfo()

    result = plugin.zeroconf_browse("_http._tcp", block=True, browse_timeout=0)

    assert result == [
        {
            "name": "OctoPrint",
            "host": "192.0.2.5",
            "port": 5000,
            "txt_record": {b"path": b"/"},
        }
    ]


def test_zeroconf_browse_non_blocking_callback(plugin, monkeypatch):
    class FakeBrowser:
        def __init__(self, zc, service_type, listener):
            pass

        def cancel(self):
            pass

    fake_zeroconf = mock.MagicMock()
    fake_zeroconf.ServiceBrowser = FakeBrowser
    monkeypatch.setattr(discovery, "zeroconf", fake_zeroconf)
    finished = threading.Event()
    results = []

    def callback(result):
        results.extend(result)
        finished.set()

    assert (
        plugin.zeroconf_browse(
            "_http._tcp", block=False, callback=callback, browse_timeout=0
        )
        == []
    )
    assert finished.wait(2)
    assert results == []


class FakeSocket:
    def __init__(self, *args, **kwargs):
        self.sent = []
        self.closed = False

    def setsockopt(self, *args, **kwargs):
        pass

    def bind(self, address):
        if getattr(self, "fail_bind", False):
            raise OSError("cannot bind")

    def sendto(self, data, address):
        self.sent.append((data, address))

    def recv(self, size):
        raise TimeoutError()

    def close(self):
        self.closed = True


@pytest.fixture
def fake_sockets(monkeypatch):
    created = []

    def factory(*args, **kwargs):
        sock = FakeSocket()
        created.append(sock)
        return sock

    monkeypatch.setattr(discovery.socket, "socket", factory)
    monkeypatch.setattr(discovery.socket, "setdefaulttimeout", lambda timeout: None)
    return created


def test_ssdp_browse_non_blocking_requires_callback(plugin, fake_sockets, monkeypatch):
    class NoThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    # the missing validation means the call starts a browser thread; keep it
    # from running after this test so no real socket is created
    monkeypatch.setattr("threading.Thread", NoThread)

    with pytest.raises(ValueError):
        plugin.ssdp_browse("upnp:rootdevice", block=False)


def test_ssdp_browse_sends_search_and_returns_empty_on_timeout(plugin, fake_sockets):
    plugin.get_interface_addresses = lambda: ["192.0.2.1", "192.0.2.2"]

    result = plugin.ssdp_browse("upnp:rootdevice", block=True, timeout=0.01, retries=2)

    assert result == []
    assert len(fake_sockets) == 4  # two interfaces, two retries
    for sock in fake_sockets:
        assert len(sock.sent) == 2  # M-SEARCH is sent twice per socket
        for data, address in sock.sent:
            assert data.startswith(b"M-SEARCH * HTTP/1.1")
            assert b"ST: upnp:rootdevice" in data
            assert address == (
                discovery.DiscoveryPlugin.ssdp_multicast_addr,
                discovery.DiscoveryPlugin.ssdp_multicast_port,
            )


def test_ssdp_browse_survives_bind_errors(plugin, fake_sockets, monkeypatch):
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]

    def factory(*args, **kwargs):
        sock = FakeSocket()
        sock.fail_bind = True
        fake_sockets.append(sock)
        return sock

    monkeypatch.setattr(discovery.socket, "socket", factory)

    assert (
        plugin.ssdp_browse("upnp:rootdevice", block=True, timeout=0.01, retries=1) == []
    )


def test_ssdp_browse_parses_location(plugin, fake_sockets, monkeypatch):
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    response = (
        b"HTTP/1.1 200 OK\r\n"
        b"Location: http://192.0.2.1:5000/plugin/discovery/discovery.xml\r\n"
        b"ST: upnp:rootdevice\r\n\r\n"
    )

    def factory(*args, **kwargs):
        sock = FakeSocket()
        sock.recv = lambda size: response
        fake_sockets.append(sock)
        return sock

    monkeypatch.setattr(discovery.socket, "socket", factory)

    result = plugin.ssdp_browse("upnp:rootdevice", block=True, timeout=0.01, retries=1)

    assert result == ["http://192.0.2.1:5000/plugin/discovery/discovery.xml"]


def test_ssdp_notify_sends_alive_and_byebye(plugin, fake_sockets, monkeypatch):
    plugin.host = "192.0.2.1"
    plugin.port = 5000
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    monkeypatch.setattr(plugin, "get_uuid", lambda: "uuid-1234")
    plugin._ssdp_monitor_active = True

    plugin._ssdp_notify(alive=True)

    assert len(fake_sockets) == 1
    alive_messages = [data for data, _ in fake_sockets[0].sent]
    # three NOTIFY targets, each sent twice
    assert len(alive_messages) == 6
    assert all(b"NTS: ssdp:alive" in message for message in alive_messages)
    assert all(
        b"Location: http://192.0.2.1:5000/" in message for message in alive_messages
    )
    assert all(b"USN: uuid:uuid-1234" in message for message in alive_messages)

    # A second alive notification is throttled.
    assert plugin._ssdp_notify(alive=True) is None
    assert len(fake_sockets) == 1

    # byebye is always sent, even when the monitor is no longer active.
    plugin._ssdp_monitor_active = False
    plugin._ssdp_last_notify = 0
    plugin._ssdp_notify(alive=False)

    assert len(fake_sockets) == 2
    byebye_messages = [data for data, _ in fake_sockets[1].sent]
    assert len(byebye_messages) == 6
    assert all(b"NTS: ssdp:byebye" in message for message in byebye_messages)


def test_ssdp_notify_sends_all_notify_targets(plugin, fake_sockets, monkeypatch):
    plugin.host = "192.0.2.1"
    plugin.port = 5000
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    monkeypatch.setattr(plugin, "get_uuid", lambda: "uuid-1234")
    plugin._ssdp_monitor_active = True

    plugin._ssdp_notify(alive=True)

    messages = [data for data, _ in fake_sockets[0].sent]
    assert len(messages) == 6
    assert all(b"Cache-Control: max-age=1800\r\n" in message for message in messages)
    assert all(b"Server: " in message for message in messages)

    targets = set()
    for message in messages:
        text = message.decode("utf-8")
        nt = text.split("NT: ", 1)[1].split("\r\n", 1)[0]
        usn = text.split("USN: ", 1)[1].split("\r\n", 1)[0]
        targets.add((nt, usn))

    assert targets == {
        ("upnp:rootdevice", "uuid:uuid-1234::upnp:rootdevice"),
        ("uuid:uuid-1234", "uuid:uuid-1234"),
        (
            "urn:schemas-upnp-org:device:Basic:1",
            "uuid:uuid-1234::urn:schemas-upnp-org:device:Basic:1",
        ),
    }


def test_ssdp_monitor_replies_to_m_search(plugin, monkeypatch):
    plugin.host = "192.0.2.1"
    plugin.port = 5000
    plugin._ssdp_monitor_active = True
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    plugin.get_uuid = lambda: "uuid-1234"
    monkeypatch.setattr(
        discovery.octoprint.util,
        "address_for_client",
        lambda host, port, addresses=None, interfaces=None: "192.0.2.1",
    )

    m_search = (
        b"M-SEARCH * HTTP/1.1\r\n"
        b"HOST: 239.255.255.250:1900\r\n"
        b'MAN: "ssdp:discover"\r\n'
        b"MX: 3\r\n"
        b"ST: ssdp:all\r\n\r\n"
    )
    client = ("192.0.2.50", 50000)
    created = []
    replies = []

    class MonitorSocket(FakeSocket):
        def __init__(self):
            super().__init__()
            self.requests = 0

        def recvfrom(self, size):
            if self.requests == 0:
                self.requests += 1
                return m_search, client
            plugin._ssdp_monitor_active = False
            raise TimeoutError()

        def sendto(self, data, address):
            if address == client:
                replies.append(data)
            else:
                super().sendto(data, address)

    def factory(*args, **kwargs):
        if not created:
            sock = MonitorSocket()
        else:
            sock = FakeSocket()
        created.append(sock)
        return sock

    monkeypatch.setattr(discovery.socket, "socket", factory)
    monkeypatch.setattr(discovery.socket, "setdefaulttimeout", lambda timeout: None)

    plugin._ssdp_monitor(timeout=0.01)

    assert len(replies) == 1
    reply = replies[0].decode("utf-8")
    assert reply.startswith("HTTP/1.1 200 OK\r\n")
    assert "ST: upnp:rootdevice\r\n" in reply
    assert "USN: uuid:uuid-1234::upnp:rootdevice\r\n" in reply
    assert "Location: http://192.0.2.1:5000/plugin/discovery/discovery.xml\r\n" in reply
    assert "Cache-Control: max-age=1800\r\n" in reply
    assert "EXT:\r\n" in reply
    assert f"Server: {plugin.ssdp_server}\r\n" in reply
    assert reply.endswith("\r\n\r\n")
    assert created[0].closed


def test_ssdp_notify_sends_initial_alive_with_short_uptime(
    plugin, fake_sockets, monkeypatch
):
    plugin.host = "192.0.2.1"
    plugin.port = 5000
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    monkeypatch.setattr(plugin, "get_uuid", lambda: "uuid-1234")
    monkeypatch.setattr(discovery.time, "monotonic", lambda: 1.0)
    plugin._ssdp_monitor_active = True

    plugin._ssdp_notify(alive=True)

    assert len(fake_sockets) == 1
    assert len(fake_sockets[0].sent) == 6


def test_ssdp_notify_skips_alive_when_monitor_inactive(plugin, fake_sockets, monkeypatch):
    plugin.host = "192.0.2.1"
    plugin.port = 5000
    plugin.get_interface_addresses = lambda: ["192.0.2.1"]
    monkeypatch.setattr(plugin, "get_uuid", lambda: "uuid-1234")
    plugin._ssdp_monitor_active = False

    plugin._ssdp_notify(alive=True)

    assert fake_sockets == []


def test_ssdp_unregister_without_host_does_not_send(plugin, fake_sockets):
    plugin._ssdp_monitor_active = True

    plugin._ssdp_unregister()

    assert plugin._ssdp_monitor_active is False
    assert fake_sockets == []


def test_on_shutdown_unregisters_everything(plugin):
    plugin._zeroconf_registrations[("_http._tcp.local.", 5000)].append(object())
    plugin._zeroconf_registrations[("_octoprint._tcp.local.", 5000)].append(object())
    plugin.host = None
    plugin.port = None

    plugin.on_shutdown()

    assert plugin._zeroconf.unregister_service.call_count == 2
    assert not plugin._zeroconf_registrations
    assert plugin._ssdp_monitor_active is False


def test_on_startup_registers_zeroconf_and_ssdp(plugin):
    plugin.zeroconf_register = mock.Mock()
    plugin._ssdp_register = mock.Mock()
    plugin._settings.set(
        ["zeroConf"], [{"service": "_custom._tcp", "port": 1234, "name": "Custom"}]
    )

    plugin.on_startup("0.0.0.0", 5000)

    assert plugin.host == "0.0.0.0"
    assert plugin.port == 5000

    # zeroconf registration happens in a background thread so startup is not
    # blocked by a slow network; wait for it before asserting on the calls.
    plugin._zeroconf_register_thread.join(timeout=10)
    assert not plugin._zeroconf_register_thread.is_alive()

    plugin.zeroconf_register.assert_any_call(
        "_http._tcp",
        plugin.get_instance_name(),
        txt_record=plugin._create_http_txt_record_dict(),
    )
    plugin.zeroconf_register.assert_any_call(
        "_octoprint._tcp",
        plugin.get_instance_name(),
        txt_record=plugin._create_octoprint_txt_record_dict(),
    )
    plugin.zeroconf_register.assert_any_call(
        "_custom._tcp", "Custom", port=1234, txt_record=None
    )
    plugin._ssdp_register.assert_called_once()


def test_on_startup_honours_public_host_and_port(plugin):
    plugin.zeroconf_register = mock.Mock()
    plugin._ssdp_register = mock.Mock()
    plugin._settings.set(["publicHost"], "public.example.com")
    plugin._settings.set(["publicPort"], 8080)

    plugin.on_startup("0.0.0.0", 5000)

    assert plugin.host == "public.example.com"
    assert plugin.port == 8080


def test_discovery_xml_route(plugin):
    import os

    plugin._basefolder = os.path.dirname(discovery.__file__)
    blueprint = plugin.get_blueprint()
    app = flask.Flask(__name__)
    app.add_url_rule("/", "index", lambda: "")
    app.register_blueprint(
        blueprint, url_prefix="/plugin/discovery", name_prefix="plugin"
    )

    with app.test_client() as client:
        response = client.get("/plugin/discovery/discovery.xml")

    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/xml"
    body = response.get_data(as_text=True)
    assert plugin.get_instance_name() in body
    assert plugin.get_uuid() in body
