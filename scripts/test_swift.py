#!/usr/bin/env python3
"""Run Swift integration tests and link the example for every iOS XCFramework slice."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import subprocess


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class IOSSlice:
    sdk_name: str
    sdk: str
    headers: Path
    library_path: Path
    target: str


def run(*args: str, env: dict[str, str] | None = None) -> None:
    print("+ " + " ".join(args), flush=True)
    subprocess.run(args, cwd=ROOT, env=env, check=True)


def run_captured(*args: str) -> tuple[str, subprocess.CompletedProcess[str]]:
    header = "+ " + " ".join(args)
    completed = subprocess.run(
        args,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return header, completed


def link_ios_slice(
    ios_slice: IOSSlice,
    sources: list[str],
    example: Path,
) -> list[tuple[str, subprocess.CompletedProcess[str]]]:
    output = ROOT / ".build/swift-link-checks" / ios_slice.target
    output.mkdir(parents=True, exist_ok=True)
    common = ("-target", ios_slice.target, "-sdk", ios_slice.sdk, "-I", str(ios_slice.headers))
    steps = [
        run_captured(
            "xcrun", "--sdk", ios_slice.sdk_name, "swiftc", *common,
            "-parse-as-library", "-module-name", "Sonalign",
            "-emit-library", "-static", "-emit-module",
            "-emit-module-path", str(output / "Sonalign.swiftmodule"),
            *sources, "-o", str(output / "libSonalign.a"),
        ),
    ]
    if steps[-1][1].returncode != 0:
        return steps
    steps.append(
        run_captured(
            "xcrun", "--sdk", ios_slice.sdk_name, "swiftc", *common,
            "-I", str(output), "-L", str(output), "-lSonalign",
            str(example), str(ios_slice.library_path),
            "-o", str(output / "sonalign-example"),
        )
    )
    return steps


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--xcframework",
        default=os.environ.get("SONALIGN_XCFRAMEWORK_PATH", str(ROOT / ".build/dist/SonalignFFI.xcframework")),
    )
    parser.add_argument(
        "--scratch-path",
        default=os.environ.get("SONALIGN_SWIFT_SCRATCH_PATH", str(ROOT / ".build/swift-pm")),
    )
    args = parser.parse_args()
    framework = Path(args.xcframework).resolve()
    scratch_path = str(Path(args.scratch_path).resolve())
    with (framework / "Info.plist").open("rb") as source:
        metadata = plistlib.load(source)
    env = dict(os.environ, SONALIGN_XCFRAMEWORK_PATH=str(framework))
    run("swift", "test", "--scratch-path", scratch_path, env=env)
    run("swift", "run", "--scratch-path", scratch_path, "sonalign-example", env=env)

    sources = sorted(str(path) for path in (ROOT / "swift/Sources/Sonalign").glob("*.swift"))
    example = ROOT / "swift/Examples/SyntheticAlignment/main.swift"
    sdks: dict[str, str] = {}
    slices: list[IOSSlice] = []
    for library in metadata["AvailableLibraries"]:
        if library["SupportedPlatform"] != "ios":
            continue
        simulator = library.get("SupportedPlatformVariant") == "simulator"
        sdk_name = "iphonesimulator" if simulator else "iphoneos"
        if sdk_name not in sdks:
            sdks[sdk_name] = subprocess.check_output(
                ["xcrun", "--sdk", sdk_name, "--show-sdk-path"], text=True,
            ).strip()
        directory = framework / library["LibraryIdentifier"]
        headers = directory / library["HeadersPath"]
        library_path = directory / library["LibraryPath"]
        for architecture in library["SupportedArchitectures"]:
            target = f"{architecture}-apple-ios15.0" + ("-simulator" if simulator else "")
            slices.append(IOSSlice(sdk_name, sdks[sdk_name], headers, library_path, target))

    if not slices:
        raise SystemExit("XCFramework contained no iOS slices to verify")

    with ThreadPoolExecutor(max_workers=len(slices)) as executor:
        futures = [executor.submit(link_ios_slice, ios_slice, sources, example) for ios_slice in slices]
        for future in futures:
            for header, completed in future.result():
                print(header, flush=True)
                if completed.stdout:
                    print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n", flush=True)
                if completed.returncode != 0:
                    raise subprocess.CalledProcessError(completed.returncode, completed.args)

    print(f"Swift integration tests passed; linked {len(slices)} iOS device/simulator examples.")


if __name__ == "__main__":
    main()
