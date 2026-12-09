import os
import sys
import sysconfig

import setuptools  # noqa: F401,E402

#: The platforms this project builds, tests and publishes a native G-code
#: backend for. Everywhere else the pure Python interpreter is used, unless the
#: build is asked for explicitly with OCTOPRINT_BUILD_NATIVE=1.
NATIVE_TARGETS = {
    ("linux", "x86_64"),
    ("linux", "i686"),
    ("linux", "aarch64"),
    ("linux", "armv7l"),
    ("darwin", "x86_64"),
    ("darwin", "arm64"),
    ("win32", "win32"),
    ("win32", "amd64"),
    ("win32", "arm64"),
}


def native_target():
    """The (platform, architecture) pair of the running interpreter."""
    platform_tag = sysconfig.get_platform()
    if platform_tag == "win32":
        # 32-bit Python on 64-bit Windows reports AMD64 through
        # platform.machine(); sysconfig is the reliable source.
        return (sys.platform, "win32")
    return (sys.platform, platform_tag.rsplit("-", 1)[-1])


def native_build_requested():
    """Whether this build should compile the Rust G-code backend."""
    setting = os.environ.get("OCTOPRINT_BUILD_NATIVE", "").strip().lower()
    if setting == "0":
        return False
    if setting == "1":
        return True

    return native_target() in NATIVE_TARGETS


def get_rust_extensions():
    if not native_build_requested():
        return []

    try:
        from setuptools_rust import (  # ty: ignore[unresolved-import]
            Binding,
            RustExtension,
        )
    except ImportError:
        print(
            "setuptools-rust is not installed, building the pure Python wheel",
            file=sys.stderr,
        )
        return []

    return [
        RustExtension(
            "octoprint.util._gcode_core",
            path="rust/crates/gcode-py/Cargo.toml",
            binding=Binding.PyO3,
            py_limited_api=True,
            # Editable ("inplace") installs default to a debug build. That made
            # `pip install -e .` and the benchmark job measure an unoptimized
            # extension; always build release.
            debug=False,
            # A broken Rust toolchain must not make the package uninstallable;
            # the Python interpreter is always there to fall back to.
            optional=True,
        )
    ]


def copy_files_build_py_factory(files, baseclass):
    class copy_files_build_py(baseclass):
        files = {}

        def run(self):
            print("RUNNING copy_files_build_py")
            if not self.dry_run:
                import shutil

                for directory, files in self.files.items():
                    target_dir = os.path.join(self.build_lib, directory)
                    self.mkpath(target_dir)

                    for entry in files:
                        if isinstance(entry, tuple):
                            if len(entry) != 2:
                                continue
                            source, dest = entry[0], os.path.join(target_dir, entry[1])
                        else:
                            source = entry
                            dest = os.path.join(target_dir, source)

                        print("Copying {} to {}".format(source, dest))
                        shutil.copy2(source, dest)

            baseclass.run(self)

    return type(copy_files_build_py)(
        copy_files_build_py.__name__, (copy_files_build_py,), {"files": files}
    )


def get_version_and_cmdclass(pkg_path):
    import os
    from importlib.util import module_from_spec, spec_from_file_location

    spec = spec_from_file_location("version", os.path.join(pkg_path, "_version.py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)

    data = module.get_data()
    return data["version"], module.get_cmdclass(pkg_path)


def get_cmdclass(cmdclass):
    from setuptools.command.build_py import build_py as _build_py

    cmdclass["build_py"] = copy_files_build_py_factory(
        {
            "octoprint/templates/_data": [
                "AUTHORS.md",
                "SUPPORTERS.md",
                "THIRDPARTYLICENSES.md",
            ]
        },
        cmdclass.get("build_py", _build_py),
    )

    return cmdclass


if __name__ == "__main__":
    version, cmdclass = get_version_and_cmdclass(os.path.join("src", "octoprint"))
    rust_extensions = get_rust_extensions()
    options = {}
    if rust_extensions:
        # One wheel per platform for Python 3.11 through 3.15. Without this the
        # wheel is tagged for the interpreter that built it.
        options["bdist_wheel"] = {"py_limited_api": "cp311"}

    setuptools.setup(
        version=version,
        license="AGPL-3.0-or-later",
        cmdclass=get_cmdclass(cmdclass),
        rust_extensions=rust_extensions,
        options=options,
    )
