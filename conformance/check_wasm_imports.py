#!/usr/bin/env python3
"""Verify a compiled WebAssembly binary is valid and declares zero imports."""
import argparse
import gzip
import os
import struct
import sys


def read_uleb128(data: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ValueError(f"truncated ULEB128 at offset {pos}")
        b = data[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return val, pos
        shift += 7
        if shift > 63:
            raise ValueError(f"ULEB128 overflow at offset {pos}")


def read_name(data: bytes, pos: int, end: int) -> tuple[str, int]:
    n, pos = read_uleb128(data, pos)
    if pos + n > end:
        raise ValueError(f"truncated WASM name at offset {pos} (len={n}, end={end})")
    raw = data[pos : pos + n]
    return raw.decode("utf-8"), pos + n


def parse_imports(payload: bytes) -> list[tuple[str, str, int]]:
    end = len(payload)
    count, pos = read_uleb128(payload, 0)
    imports = []
    for _ in range(count):
        module, pos = read_name(payload, pos, end)
        field, pos = read_name(payload, pos, end)
        if pos >= end:
            raise ValueError(f"truncated import descriptor for {module}.{field}")
        kind = payload[pos]
        pos += 1
        if kind == 0x00:  # func
            _, pos = read_uleb128(payload, pos)
        elif kind == 0x01:  # table
            if pos >= end:
                raise ValueError("truncated table import")
            pos += 1
            flags, pos = read_uleb128(payload, pos)
            _, pos = read_uleb128(payload, pos)
            if flags & 0x01:
                _, pos = read_uleb128(payload, pos)
        elif kind == 0x02:  # mem
            flags, pos = read_uleb128(payload, pos)
            _, pos = read_uleb128(payload, pos)
            if flags & 0x01:
                _, pos = read_uleb128(payload, pos)
        elif kind == 0x03:  # global
            if pos + 2 > end:
                raise ValueError("truncated global import")
            pos += 2
        elif kind == 0x04:  # tag (exception handling)
            if pos >= end:
                raise ValueError("truncated tag import")
            pos += 1
            _, pos = read_uleb128(payload, pos)
        else:
            raise ValueError(f"unknown import kind 0x{kind:02x} for {module}.{field}")
        imports.append((module, field, kind))
    if pos != end:
        raise ValueError(f"trailing bytes in import section ({end - pos} bytes)")
    return imports


def inspect_wasm(path: str) -> tuple[int, int, list[tuple[str, str, int]]]:
    data = open(path, "rb").read()
    if len(data) < 8:
        raise ValueError(f"WASM file too small: {len(data)} bytes")
    if data[:4] != b"\x00asm":
        raise ValueError(f"bad WASM magic: {data[:4]!r}")
    (version,) = struct.unpack_from("<I", data, 4)
    if version != 1:
        raise ValueError(f"unsupported WASM version: {version}")

    pos = 8
    seen_import = False
    imports: list[tuple[str, str, int]] = []
    sections = 0
    while pos < len(data):
        sec_id = data[pos]
        pos += 1
        sec_size, pos = read_uleb128(data, pos)
        sec_end = pos + sec_size
        if sec_end > len(data):
            raise ValueError(f"section {sec_id} truncated (need {sec_end}, have {len(data)})")
        if sec_id == 2:
            if seen_import:
                raise ValueError("duplicate WASM import section")
            seen_import = True
            imports = parse_imports(data[pos:sec_end])
        sections += 1
        pos = sec_end

    if sections == 0:
        raise ValueError("WASM module contains zero sections")
    gz_size = len(gzip.compress(data, compresslevel=9))
    return len(data), gz_size, imports


def main() -> None:
    ap = argparse.ArgumentParser(description="Verify a WASM binary has zero imports.")
    ap.add_argument("wasm_path", help="Path to .wasm binary")
    args = ap.parse_args()

    if not os.path.isfile(args.wasm_path):
        print(f"ERROR: WASM file not found: {args.wasm_path}", file=sys.stderr)
        sys.exit(2)

    try:
        raw_size, gz_size, imports = inspect_wasm(args.wasm_path)
    except Exception as exc:
        print(f"ERROR: invalid WASM {args.wasm_path}: {exc}", file=sys.stderr)
        sys.exit(1)

    print(
        f"WASM {args.wasm_path}: {raw_size} B ({raw_size / 1024.0:.1f} KiB) raw, "
        f"{gz_size} B ({gz_size / 1024.0:.1f} KiB) gzip -9, imports={len(imports)}"
    )
    if imports:
        for mod, field, kind in imports:
            print(f"  IMPORT: {mod}.{field} (kind={kind})", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
