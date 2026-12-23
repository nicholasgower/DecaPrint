import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile

import setuptools  # noqa: F401,E402

#: The platforms the Blood compiler can build the native G-code backend for.
#: Everywhere else the pure Python interpreter is used, unless the build is asked
#: for explicitly with OCTOPRINT_BUILD_NATIVE=1.
NATIVE_TARGETS = {
    ("linux", "x86_64"),
    ("linux", "aarch64"),
    ("win32", "amd64"),
}

NATIVE_LIBRARY = "gcode_blood" + {"win32": ".dll", "darwin": ".dylib"}.get(
    sys.platform, ".so"
)


def native_target():
    """The (platform, architecture) pair of the running interpreter."""
    platform_tag = sysconfig.get_platform()
    if platform_tag == "win32":
        # 32-bit Python on 64-bit Windows reports AMD64 through
        # platform.machine(); sysconfig is the reliable source.
        return (sys.platform, "win32")
    return (sys.platform, platform_tag.rsplit("-", 1)[-1])


def native_build_requested():
    """Whether this build should compile the Blood G-code backend."""
    setting = os.environ.get("OCTOPRINT_BUILD_NATIVE", "").strip().lower()
    if setting == "0":
        return False
    if setting == "1":
        return True

    return native_target() in NATIVE_TARGETS


def build_native_library(target_dir):
    """Compile ``blood/`` into ``target_dir`` and return whether that worked.

    A missing or broken Blood toolchain must not make the package uninstallable,
    because the Python interpreter is always there to fall back to. Only an
    explicit OCTOPRINT_BUILD_NATIVE=1 turns it into an error.
    """
    if not native_build_requested():
        return False

    root = os.path.dirname(os.path.abspath(__file__))
    with tempfile.TemporaryDirectory() as directory:
        library = os.path.join(directory, NATIVE_LIBRARY)
        try:
            subprocess.run(
                ["blood", "build", "gcode_ffi", "--emit", "cdylib", "-o", library],
                cwd=os.path.join(root, "blood"),
                # The default targets CPUs with AVX2, which some hosts lack.
                env={**os.environ, "BLOOD_CPU": "generic"},
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            if os.environ.get("OCTOPRINT_BUILD_NATIVE", "").strip() == "1":
                raise
            print(
                f"not building the native G-code backend: {exc}",
                file=sys.stderr,
            )
            return False
        os.makedirs(target_dir, exist_ok=True)
        shutil.copy2(library, os.path.join(target_dir, NATIVE_LIBRARY))
    return True


def native_build_py_factory(baseclass):
    class native_build_py(baseclass):
        native_library_built = False

        def run(self):
            baseclass.run(self)
            # An editable install loads the package from the source tree.
            root = "src" if getattr(self, "editable_mode", False) else self.build_lib
            self.native_library_built = build_native_library(
                os.path.join(root, "octoprint", "util")
            )

    return native_build_py


def native_bdist_wheel_factory(baseclass):
    """Tag the wheel for its platform when it contains the native library.

    The library is loaded with ctypes and does not depend on the Python version,
    so one ``py3-none-<platform>`` wheel serves all of them.
    """

    class native_bdist_wheel(baseclass):
        def run(self):
            self.run_command("build")
            if self.get_finalized_command("build_py").native_library_built:
                self.root_is_pure = False
                self.distribution.has_ext_modules = lambda: True
            baseclass.run(self)

        def get_tag(self):
            tag = baseclass.get_tag(self)
            return tag if self.root_is_pure else ("py3", "none", tag[2])

    return native_bdist_wheel


def copy_files_build_py_factory(files, baseclass):
    class copy_files_build_py(baseclass):
        files = {}

        def run(self):
            print("RUNNING copy_files_build_py")
            if not self.dry_run:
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

    cmdclass["build_py"] = native_build_py_factory(cmdclass["build_py"])

    from setuptools.command.bdist_wheel import bdist_wheel as _bdist_wheel

    cmdclass["bdist_wheel"] = native_bdist_wheel_factory(
        cmdclass.get("bdist_wheel", _bdist_wheel)
    )

    return cmdclass


if __name__ == "__main__":
    version, cmdclass = get_version_and_cmdclass(os.path.join("src", "octoprint"))

    setuptools.setup(
        version=version,
        license="AGPL-3.0-or-later",
        cmdclass=get_cmdclass(cmdclass),
    )
