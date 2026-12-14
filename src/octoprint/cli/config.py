__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2015 The OctoPrint Project - Released under terms of the AGPLv3 License"


import copy
import json
import logging
import os
import pprint

import click

from octoprint.cli import get_ctx_obj_option, standard_options
from octoprint.settings.secrets import (
    SecretError,
    SecretsResolver,
    implicit_references_enabled,
    redacted,
)
from octoprint.util import yaml

click.disable_unicode_literals_warning = True


def _to_settings_path(path):
    if not isinstance(path, (list, tuple)):
        path = list(filter(lambda x: x, (x.strip() for x in path.split("."))))
    return path


def _raw_config_value(settings, path):
    """Reads a value from the stored configuration without resolving secrets.

    ``Settings.get`` resolves secret references, so reading a list through it and
    writing the list back would replace every reference with its plaintext value.
    The raw map keeps the configuration as stored.
    """
    try:
        return copy.deepcopy(settings._map.get_by_path(path))
    except KeyError:
        return None


def _set_helper(settings, path, value, data_type=None):
    path = _to_settings_path(path)

    method = settings.set
    if data_type is not None:
        name = None
        if data_type is bool:
            name = "setBoolean"
        elif data_type is float:
            name = "setFloat"
        elif data_type is int:
            name = "setInt"

        if name is not None:
            method = getattr(settings, name)

    method(path, value, force=True)
    settings.save()


# ~~ "octoprint config" commands


def init_ctx(ctx, init_plugins=False):
    from . import init_pluginsystem_for_cli, init_settings_for_cli

    logging.basicConfig(
        level=(
            logging.DEBUG if get_ctx_obj_option(ctx, "verbosity", 0) > 0 else logging.WARN
        )
    )

    init_settings_for_cli(ctx)

    if init_plugins:
        init_pluginsystem_for_cli(ctx)


@click.group()
@standard_options()
@click.pass_context
def cli(ctx):
    """Basic config manipulation."""


@cli.command(name="set")
@standard_options()
@click.argument("path", type=click.STRING)
@click.argument("value", type=click.STRING)
@click.option("--bool", "as_bool", is_flag=True, help="Interpret value as bool")
@click.option("--float", "as_float", is_flag=True, help="Interpret value as float")
@click.option("--int", "as_int", is_flag=True, help="Interpret value as int")
@click.option("--json", "as_json", is_flag=True, help="Parse value from json")
@click.pass_context
def set_command(ctx, path, value, as_bool, as_float, as_int, as_json):
    """Sets a config path to the provided value."""

    path = _to_settings_path(path)

    init_ctx(ctx, init_plugins=(len(path) == 0 or path[0] == "plugins"))

    if as_json:
        try:
            value = json.loads(value)
        except Exception as e:
            click.echo(str(e), err=True)
            ctx.exit(-1)

    data_type = None
    if as_bool:
        data_type = bool
    elif as_float:
        data_type = float
    elif as_int:
        data_type = int

    _set_helper(ctx.obj.settings, path, value, data_type=data_type)


@cli.command(name="remove")
@standard_options()
@click.argument("path", type=click.STRING)
@click.pass_context
def remove_command(ctx, path):
    """Removes a config path."""

    path = _to_settings_path(path)

    init_ctx(ctx, init_plugins=(len(path) == 0 or path[0] == "plugins"))

    _set_helper(ctx.obj.settings, path, None)


@cli.command(name="append_value")
@standard_options()
@click.argument("path", type=click.STRING)
@click.argument("value", type=click.STRING)
@click.option("--json", "as_json", is_flag=True)
@click.pass_context
def append_value_command(ctx, path, value, as_json=False):
    """Appends value to list behind config path."""

    path = _to_settings_path(path)

    init_ctx(ctx, init_plugins=(len(path) == 0 or path[0] == "plugins"))

    if as_json:
        try:
            value = json.loads(value)
        except Exception as e:
            click.echo(str(e), err=True)
            ctx.exit(-1)

    current = _raw_config_value(ctx.obj.settings, path)
    if current is None:
        current = []
    if not isinstance(current, list):
        click.echo("Cannot append to non-list value at given path", err=True)
        ctx.exit(-1)

    current.append(value)
    _set_helper(ctx.obj.settings, path, current)


@cli.command(name="insert_value")
@standard_options()
@click.argument("path", type=click.STRING)
@click.argument("index", type=click.INT)
@click.argument("value", type=click.STRING)
@click.option("--json", "as_json", is_flag=True)
@click.pass_context
def insert_value_command(ctx, path, index, value, as_json=False):
    """Inserts value at index of list behind config key."""

    path = _to_settings_path(path)

    init_ctx(ctx, init_plugins=(len(path) == 0 or path[0] == "plugins"))

    if as_json:
        try:
            value = json.loads(value)
        except Exception as e:
            click.echo(str(e), err=True)
            ctx.exit(-1)

    current = _raw_config_value(ctx.obj.settings, path)
    if current is None:
        current = []
    if not isinstance(current, list):
        click.echo("Cannot insert into non-list value at given path", err=True)
        ctx.exit(-1)

    current.insert(index, value)
    _set_helper(ctx.obj.settings, path, current)


@cli.command(name="remove_value")
@standard_options()
@click.argument("path", type=click.STRING)
@click.argument("value", type=click.STRING)
@click.option("--json", "as_json", is_flag=True)
@click.pass_context
def remove_value_command(ctx, path, value, as_json=False):
    """Removes value from list at config path."""
    init_ctx(ctx)

    path = _to_settings_path(path)

    init_ctx(ctx, init_plugins=(len(path) == 0 or path[0] == "plugins"))

    if as_json:
        try:
            value = json.loads(value)
        except Exception as e:
            click.echo(str(e), err=True)
            ctx.exit(-1)

    current = _raw_config_value(ctx.obj.settings, path)
    if current is None:
        current = []
    if not isinstance(current, list):
        click.echo("Cannot remove value from non-list value at given path", err=True)
        ctx.exit(-1)

    if value not in current:
        click.echo("Value is not contained in list at given path")
        ctx.exit()

    current.remove(value)
    _set_helper(ctx.obj.settings, path, current)


@cli.command(name="get")
@standard_options()
@click.argument("path", type=click.STRING)
@click.option("--json", "as_json", is_flag=True, help="Output value formatted as JSON")
@click.option("--yaml", "as_yaml", is_flag=True, help="Output value formatted as YAML")
@click.option(
    "--raw", "as_raw", is_flag=True, help="Output value as raw string representation"
)
@click.pass_context
def get_command(ctx, path, as_json=False, as_yaml=False, as_raw=False):
    """Retrieves value from config path.

    A value that resolves from a secret reference is printed as the redaction
    placeholder, never as the secret itself. Use `octoprint config secrets` to check
    whether references resolve.
    """

    path = _to_settings_path(path)

    init_ctx(ctx, init_plugins=(len(path) == 0 or path[0] == "plugins"))

    with redacted():
        value = ctx.obj.settings.get(path, merged=True)

    if as_json:
        output = json.dumps(value)
    elif as_yaml:
        output = yaml.dump(value, pretty=True)
    elif as_raw:
        output = value
    else:
        output = pprint.pformat(value)

    click.echo(output)


@cli.command(name="effective")
@standard_options()
@click.option("--json", "as_json", is_flag=True, help="Output value formatted as JSON")
@click.option("--yaml", "as_yaml", is_flag=True, help="Output value formatted as YAML")
@click.option(
    "--raw", "as_raw", is_flag=True, help="Output value as raw string representation"
)
@click.pass_context
def effective_command(ctx, as_json=False, as_yaml=False, as_raw=False):
    """
    Retrieves the full effective core config.

    WARNING: The output does not include plugin default settings! That would
    require initializing the full plugin sub system with all necessary dependencies
    to run a server (as third party plugins might depend on anything). If you need
    the effective config of a running OctoPrint server, use the settings API instead,
    e.g.

      octoprint client -a <apikey> get /api/settings
    """
    init_ctx(ctx, init_plugins=True)

    # ``effective`` is the raw layered map: references are shown as written and a
    # resolved value is never part of it, so no redaction is needed here.
    value = ctx.obj.settings.effective

    if as_json:
        output = json.dumps(value)
    elif as_yaml:
        output = yaml.dump(value, pretty=True)
    elif as_raw:
        output = value
    else:
        output = pprint.pformat(value)

    click.echo(output)


def _configfile_for_cli(ctx):
    """The configuration file the CLI would load, without initializing settings."""
    from octoprint.settings import _default_basedir

    configfile = get_ctx_obj_option(ctx, "configfile", None)
    if configfile is not None:
        return configfile

    basedir = get_ctx_obj_option(ctx, "basedir", None)
    if basedir is None:
        basedir = _default_basedir("OctoPrint")
    return os.path.join(basedir, "config.yaml")


def _config_layers_for_cli(ctx, configfile):
    """The configuration files to scan for references: config.yaml and overlays."""
    import fnmatch

    from yaml import YAMLError

    from octoprint.util import is_hidden_path

    paths = []
    if os.path.isfile(configfile):
        paths.append(configfile)

    for overlay in get_ctx_obj_option(ctx, "overlays", None) or []:
        if os.path.isfile(overlay):
            paths.append(overlay)
        elif os.path.isdir(overlay):
            for entry in sorted(os.scandir(overlay), key=lambda e: e.name):
                if is_hidden_path(entry.path) or not fnmatch.fnmatch(
                    entry.name, "*.yaml"
                ):
                    continue
                paths.append(entry.path)

    layers = []
    for path in paths:
        try:
            data = yaml.load_from_file(path=path)
        except YAMLError as exc:
            # the parser message quotes the file content, which may be a secret a
            # user wrote inline, so only the position is reported
            mark = getattr(exc, "problem_mark", None)
            where = f" at line {mark.line + 1}" if mark is not None else ""
            click.echo(f"Could not read {path}: it is not valid YAML{where}", err=True)
            continue
        except OSError as exc:
            click.echo(f"Could not read {path}: {exc.strerror}", err=True)
            continue
        if isinstance(data, dict):
            layers.append((path, data))
    return layers


@cli.command(name="secrets")
@standard_options()
@click.argument("path", type=click.STRING, required=False)
@click.pass_context
def secrets_command(ctx, path=None):
    """Reports secret references and whether they resolve, without printing a value.

    Scans config.yaml and any configured overlay for ${secret:NAME} references,
    plus ${NAME} when secrets.implicitReferences is enabled. A PATH argument limits
    the report to that settings subtree. The command exits with a non-zero status
    when a reference cannot be resolved.
    """
    configfile = _configfile_for_cli(ctx)
    resolver = SecretsResolver(configfile)

    wanted = _to_settings_path(path) if path else None
    layers = _config_layers_for_cli(ctx, configfile)

    if not layers:
        click.echo(f"No configuration found at {configfile}")
        return

    for _layer_path, layer in layers:
        implicit = implicit_references_enabled(layer)
        if implicit is not None:
            resolver.implicit_references = implicit
            break

    found = 0
    unresolved = 0
    for _layer_path, layer in layers:
        for reference_path, reference in resolver.iter_references(layer):
            if wanted and reference_path[: len(wanted)] != wanted:
                continue

            found += 1
            key = ".".join(reference_path) or "(root)"
            try:
                _, source = resolver.lookup(reference, key)
            except SecretError as exc:
                unresolved += 1
                click.echo(f"{key}: UNRESOLVED ({exc})")
            else:
                click.echo(f"{key}: {reference.text} resolves from {source}")

    if not found:
        click.echo(f"No secret references found in {configfile}")
        return

    if unresolved:
        click.echo(
            f"{unresolved} of {found} secret references could not be resolved",
            err=True,
        )
        ctx.exit(-1)
