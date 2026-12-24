"""Sign a copy of one release artifact with a locally managed identity."""
import argparse
import hashlib
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path


ENTITLEMENTS = Path(__file__).resolve().parents[1] / "mac-app" / "Resources" / "Cloudfree.entitlements"


def mac_runtime_binaries(app):
    """Sign native extensions, helpers and interpreter before sealing the outer bundle."""
    runtime = app / "Contents" / "Resources" / "Studio" / "runtime"
    if not runtime.is_dir():
        return
    if not runtime.resolve().is_relative_to(app.resolve()):
        raise ValueError("Runtime must be inside the app")
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.suffix not in (".so", ".dylib") and not path.stat().st_mode & 0o111:
            continue
        with path.open("rb") as stream:
            magic = stream.read(4).hex()
        if magic in {"cffaedfe", "feedfacf", "cefaedfe", "feedface", "cafebabe", "cafebabf",
                     "bebafeca", "bfbafeca"}:
            yield path


def commands(system, target, identity):
    path = str(target)
    suffix = target.suffix.lower()
    if not identity or identity.startswith("-"):
        raise ValueError("A signing identity is required")
    if system == "Darwin" and suffix == ".app":
        if not identity.startswith("Developer ID Application: "):
            raise ValueError("Use a Developer ID Application identity")
        sign = ["codesign", "--force", "--options", "runtime", "--timestamp", "--sign", identity]
        steps = [[*sign, str(binary)] for binary in mac_runtime_binaries(target)]
        # The hardened runtime blocks the microphone (dictation) without this entitlement. Only the app needs it.
        return [*steps, [*sign, "--entitlements", str(ENTITLEMENTS), path], ["codesign", "--verify", "--strict", "--deep", path]]
    if system == "Windows" and suffix in (".msi", ".exe"):
        if len(identity) != 40 or not all(c in "0123456789abcdefABCDEF" for c in identity):
            raise ValueError("Expected certificate thumbprint")
        return [["signtool", "sign", "/sha1", identity, "/fd", "SHA256", "/tr",
                 "http://timestamp.digicert.com", "/td", "SHA256", path],
                ["signtool", "verify", "/pa", "/all", path]]
    if system == "Linux" and suffix in (".appimage", ".deb"):
        signature = path + ".asc"
        return [["gpg", "--local-user", identity, "--armor", "--detach-sign", "--output", signature, path],
                ["gpg", "--verify", signature, path]]
    raise ValueError("Unsupported artifact for this system")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("destination", type=Path, help="New directory for the signed copy")
    parser.add_argument("--identity", required=True)
    parser.add_argument("--sign", action="store_true", help="Sign and verify. May contact timestamp services.")
    args = parser.parse_args()
    source = args.artifact.resolve(strict=True)
    dest = args.destination.absolute()
    if dest.exists() or dest.is_symlink() or dest.resolve().is_relative_to(source):
        parser.error("Choose a fresh output directory outside the artifact")
    system = platform.system()
    commands(system, source, args.identity)
    if not args.sign:
        print(f"Dry run for {system}: {source.name}. No signing performed.")
        return
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "signed"
        stage.mkdir()
        target = stage / source.name
        if system == "Darwin":
            subprocess.run(["ditto", str(source), str(target)], check=True)
        else:
            shutil.copy2(source, target)
        for command in commands(system, target, args.identity):
            subprocess.run(command, check=True)
        if system == "Darwin":
            subprocess.run(["ditto", "-c", "-k", "--keepParent", str(target), str(target.with_suffix(".zip"))], check=True)
        for file in stage.iterdir():
            if file.is_file():
                with file.open("rb") as stream:
                    print(hashlib.file_digest(stream, "sha256").hexdigest(), file.name)
        stage.rename(dest)


if __name__ == "__main__":
    main()
