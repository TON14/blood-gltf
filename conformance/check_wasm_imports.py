#!/usr/bin/env python3
"""Verify a compiled WebAssembly binary is valid, declares zero imports, and exports expected functions."""
import argparse
import gzip
import os
import struct
import sys

MAX_VALID_SECTION_ID = 13


def read_uleb128(data: bytes, pos: int, end: int | None = None) -> tuple[int, int]:
    limit = len(data) if end is None else end
    val = 0
    shift = 0
    while True:
        if pos >= limit:
            raise ValueError(f"truncated ULEB128 at offset {pos}")
        b = data[pos]
        pos += 1
        if shift == 63 and b > 0x01:
            raise ValueError(f"ULEB128 64-bit overflow at offset {pos - 1}")
        val |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return val, pos
        shift += 7
        if shift > 63:
            raise ValueError(f"ULEB128 overflow at offset {pos}")


def read_name(data: bytes, pos: int, end: int) -> tuple[str, int]:
    n, pos = read_uleb128(data, pos, end)
    if pos + n > end:
        raise ValueError(f"truncated WASM name at offset {pos} (len={n}, end={end})")
    raw = data[pos : pos + n]
    return raw.decode("utf-8"), pos + n


def parse_imports(payload: bytes) -> list[tuple[str, str, int]]:
    end = len(payload)
    count, pos = read_uleb128(payload, 0, end)
    imports = []
    for _ in range(count):
        module, pos = read_name(payload, pos, end)
        field, pos = read_name(payload, pos, end)
        if pos >= end:
            raise ValueError(f"truncated import descriptor for {module}.{field}")
        kind = payload[pos]
        pos += 1
        if kind == 0x00:  # func
            _, pos = read_uleb128(payload, pos, end)
        elif kind == 0x01:  # table
            if pos >= end:
                raise ValueError("truncated table import")
            pos += 1
            flags, pos = read_uleb128(payload, pos, end)
            _, pos = read_uleb128(payload, pos, end)
            if flags & 0x01:
                _, pos = read_uleb128(payload, pos, end)
        elif kind == 0x02:  # mem
            flags, pos = read_uleb128(payload, pos, end)
            _, pos = read_uleb128(payload, pos, end)
            if flags & 0x01:
                _, pos = read_uleb128(payload, pos, end)
        elif kind == 0x03:  # global
            if pos + 2 > end:
                raise ValueError("truncated global import")
            pos += 2
        elif kind == 0x04:  # tag (exception handling)
            if pos >= end:
                raise ValueError("truncated tag import")
            pos += 1
            _, pos = read_uleb128(payload, pos, end)
        else:
            raise ValueError(f"unknown import kind 0x{kind:02x} for {module}.{field}")
        imports.append((module, field, kind))
    if pos != end:
        raise ValueError(f"trailing bytes in import section ({end - pos} bytes)")
    return imports


def parse_exports(payload: bytes) -> list[tuple[str, int, int]]:
    end = len(payload)
    count, pos = read_uleb128(payload, 0, end)
    exports = []
    for _ in range(count):
        name, pos = read_name(payload, pos, end)
        if pos >= end:
            raise ValueError(f"truncated export descriptor for {name}")
        kind = payload[pos]
        pos += 1
        if kind not in (0x00, 0x01, 0x02, 0x03, 0x04):
            raise ValueError(f"unknown export kind 0x{kind:02x} for {name}")
        idx, pos = read_uleb128(payload, pos, end)
        exports.append((name, kind, idx))
    if pos != end:
        raise ValueError(f"trailing bytes in export section ({end - pos} bytes)")
    return exports


def parse_code_count(payload: bytes) -> int:
    count, pos = read_uleb128(payload, 0, len(payload))
    if pos >= len(payload) and count > 0:
        raise ValueError("truncated code section")
    return count


def inspect_wasm(path: str) -> tuple[int, int, list[tuple[str, str, int]], list[tuple[str, int, int]], int]:
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 8:
        raise ValueError(f"WASM file too small: {len(data)} bytes")
    if data[:4] != b"\x00asm":
        raise ValueError(f"bad WASM magic: {data[:4]!r}")
    (version,) = struct.unpack_from("<I", data, 4)
    if version != 1:
        raise ValueError(f"unsupported WASM version: {version}")

    pos = 8
    seen_import = False
    seen_export = False
    seen_code = False
    imports: list[tuple[str, str, int]] = []
    exports: list[tuple[str, int, int]] = []
    code_count = 0
    sections = 0
    while pos < len(data):
        sec_id = data[pos]
        pos += 1
        if sec_id > MAX_VALID_SECTION_ID:
            raise ValueError(f"invalid WASM section id {sec_id}")
        sec_size, pos = read_uleb128(data, pos)
        sec_end = pos + sec_size
        if sec_end > len(data):
            raise ValueError(f"section {sec_id} truncated (need {sec_end}, have {len(data)})")
        payload = data[pos:sec_end]
        if sec_id == 2:
            if seen_import:
                raise ValueError("duplicate WASM import section")
            seen_import = True
            imports = parse_imports(payload)
        elif sec_id == 7:
            if seen_export:
                raise ValueError("duplicate WASM export section")
            seen_export = True
            exports = parse_exports(payload)
        elif sec_id == 10:
            if seen_code:
                raise ValueError("duplicate WASM code section")
            seen_code = True
            code_count = parse_code_count(payload)
        sections += 1
        pos = sec_end

    if sections == 0:
        raise ValueError("WASM module contains zero sections")
    gz_size = len(gzip.compress(data, compresslevel=9))
    return len(data), gz_size, imports, exports, code_count


def main() -> None:
    ap = argparse.ArgumentParser(description="Verify a WASM binary has zero imports and required exports.")
    ap.add_argument("wasm_path", help="Path to .wasm binary")
    ap.add_argument("--require-export", action="append", default=[], help="Required exported function name (repeatable)")
    args = ap.parse_args()

    if not os.path.isfile(args.wasm_path):
        print(f"ERROR: WASM file not found: {args.wasm_path}", file=sys.stderr)
        sys.exit(2)

    try:
        raw_size, gz_size, imports, exports, code_count = inspect_wasm(args.wasm_path)
    except Exception as exc:
        print(f"ERROR: invalid WASM {args.wasm_path}: {exc}", file=sys.stderr)
        sys.exit(1)

    exported_funcs = {name for name, kind, _idx in exports if kind == 0x00}
    print(
        f"WASM {args.wasm_path}: {raw_size} B ({raw_size / 1024.0:.1f} KiB) raw, "
        f"{gz_size} B ({gz_size / 1024.0:.1f} KiB) gzip -9, imports={len(imports)}, "
        f"exports={len(exported_funcs)}, code_bodies={code_count}"
    )
    ok = True
    if imports:
        ok = False
        for mod, field, kind in imports:
            print(f"  IMPORT: {mod}.{field} (kind={kind})", file=sys.stderr)
    if args.require_export:
        if code_count == 0:
            ok = False
            print("  ERROR: WASM module has 0 function bodies in code section", file=sys.stderr)
        for req in args.require_export:
            if req not in exported_funcs:
                ok = False
                print(f"  ERROR: required function export missing: {req}", file=sys.stderr)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
