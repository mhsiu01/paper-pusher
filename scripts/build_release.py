"""Build an archive for the current OS and CPU. Run in a clean release environment."""
import hashlib
import importlib.metadata
import platform
import shutil
import subprocess
import sys
import tempfile
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paperpusher.config import VERSION


def main():
    system = {"Darwin": "macos", "Linux": "linux"}[platform.system()]
    cpu = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64"}[platform.machine()]
    name = f"paper-pusher-{VERSION}-{system}-{cpu}"
    dist = ROOT / "dist"
    # Use an isolated output directory for each build, including incremental builds.
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as temporary:
        work = Path(temporary)
        subprocess.run([sys.executable, "-m", "PyInstaller", "--onedir", "--noupx",
                        "--name", "paper-pusher", "--distpath", str(work / "dist"),
                        "--workpath", str(work / "work"), "--specpath", str(work),
                        *[arg for asset in ("index.html", "style.css", "core.js", "figures.js", "plot.js")
                          for arg in ("--add-data", f"{ROOT / 'web' / asset}:web")],
                        "--collect-all", "pymupdf",
                        str(ROOT / "paper_pusher.py")], check=True, cwd=ROOT)
        bundle = work / "dist" / "paper-pusher"
        shutil.copy(ROOT / "LICENSE", bundle)
        shutil.copy(ROOT / "README.md", bundle)
        notices = bundle / "licenses"
        notices.mkdir()
        for name_in_lock in (ROOT / "requirements-release.txt").read_text().splitlines():
            if not name_in_lock or name_in_lock.startswith("#"):
                continue
            package = name_in_lock.split("==")[0]
            if package == "macholib" and system != "macos":
                continue
            wheel = importlib.metadata.distribution(package)
            folder = notices / f"{package}-{wheel.version}"
            folder.mkdir()
            (folder / "METADATA").write_text(wheel.read_text("METADATA"))
            for entry in wheel.files or []:
                if any(word in entry.name.lower() for word in ("license", "copying", "notice", "copyright")):
                    source = Path(wheel.locate_file(entry))
                    if source.is_file():
                        shutil.copyfile(source, folder / str(entry).replace("/", "_"))
        import sysconfig
        python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
        if not python_license.exists():
            python_license = Path("/usr/share/doc/libpython3.12-stdlib/copyright")
        shutil.copyfile(python_license, notices / "Python.txt")
        if system == "linux":
            # Ubuntu may supply shared libraries in addition to the Python wheels.
            for lib in (bundle / "_internal").glob("*.so*"):
                system_lib = Path("/usr/lib") / sysconfig.get_config_var("MULTIARCH") / lib.name
                if not system_lib.is_file():
                    continue
                owner = subprocess.run(["dpkg-query", "-S", str(system_lib.resolve())],
                                       capture_output=True, text=True)
                if owner.returncode == 0:
                    package = owner.stdout.split(":")[0]
                    copyright_file = Path("/usr/share/doc") / package / "copyright"
                    if copyright_file.is_file():
                        shutil.copyfile(copyright_file, notices / f"{package}.copyright")
        archive = dist / (name + ".tar.gz")
        staged = work / archive.name
        with tarfile.open(staged, "w:gz", compresslevel=6) as tar:
            tar.add(bundle, arcname=name)
        staged.replace(archive)
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        (dist / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n")
        print(archive)


if __name__ == "__main__":
    main()
