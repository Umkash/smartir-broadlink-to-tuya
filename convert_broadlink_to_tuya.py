#!/usr/bin/env python3
"""
Convert SmartIR climate codes from Broadlink Base64 format to Tuya Base64 format.

Reads the SmartIR JSON file, converts all IR code strings from Broadlink encoding
to Tuya encoding (raw timings compressed with FastLZ level 2), and writes the
result back to the same file.

Based on the conversion logic from:
  - pasthev/sensus (JavaScript)
  - pasthev/irtuya (Python)
  - mildsunrise's Tuya compression documentation

No external libraries required beyond the Python standard library.
"""

import io
import base64
import json
import sys
from bisect import bisect
from struct import pack
from math import ceil

# Broadlink timing unit: 269/8192 seconds per tick
BRDLNK_UNIT = 269 / 8192

INPUT_FILE = "/config/custom_components/smartir/codes/climate/1129.json"


# ---------------------------------------------------------------------------
# Step 1: Broadlink Base64 -> Raw timing durations (microseconds)
# ---------------------------------------------------------------------------

def get_raw_from_broadlink(hex_string):
    """
    Decode a Broadlink hex string into a list of raw timing durations.

    Broadlink format (hex string of the base64-decoded bytes):
      - Bytes 0-1 (hex chars 0-3): type and repeat
      - Bytes 2-3 (hex chars 4-7): payload length as little-endian uint16
      - Bytes 4..4+length (hex chars 8..): timing values

    Each timing byte is divided by BRDLNK_UNIT to get microseconds.
    A 0x00 byte means the next two bytes form a big-endian uint16 value.
    """
    durations = []
    unit = BRDLNK_UNIT

    # Read payload length (little-endian uint16 at bytes 2-3)
    length = int(hex_string[6:8] + hex_string[4:6], 16)

    i = 8  # Start after the 4-byte header
    # Clamp end to actual hex string length (some codes have trailing data
    # or the length header may exceed the available bytes)
    end = min(length * 2 + 8, len(hex_string))

    while i < end:
        hex_val = hex_string[i:i + 2]
        if len(hex_val) < 2:
            break
        if hex_val == "00":
            # Next two bytes are big-endian uint16
            if i + 6 > len(hex_string):
                break
            hex_val = hex_string[i + 2:i + 4] + hex_string[i + 4:i + 6]
            i += 4
        durations.append(ceil(int(hex_val, 16) / unit))
        i += 2

    return durations


# ---------------------------------------------------------------------------
# Step 2: Raw timing durations -> Tuya Base64
# ---------------------------------------------------------------------------

def encode_raw_to_tuya(raw_signal_durations, compression_level=2):
    """
    Encode a list of raw IR timing durations into a Tuya IR code string.

    Steps:
      1. Pack durations as uint16 little-endian bytes
      2. Compress with FastLZ
      3. Base64 encode
    """
    # Filter out any values that exceed uint16 range
    filtered = [d for d in raw_signal_durations if d < 65535]

    # Pack as uint16 little-endian
    payload_bytes = b''.join(pack('<H', duration) for duration in filtered)

    # Compress with FastLZ
    output_io = io.BytesIO()
    _compress_fastlz(output_io, payload_bytes, compression_level)
    compressed = output_io.getvalue()

    # Base64 encode
    return base64.b64encode(compressed).decode('ascii')


# ---------------------------------------------------------------------------
# FastLZ Compression (Level 0, 1, 2, 3)
# ---------------------------------------------------------------------------

def _emit_literal_blocks(output_io, data_bytes):
    """Emit data as a series of literal blocks (max 32 bytes each)."""
    for i in range(0, len(data_bytes), 32):
        _emit_literal_block(output_io, data_bytes[i:i + 32])


def _emit_literal_block(output_io, data_block):
    """
    Emit a single literal block.

    Format: [length_byte] [data...]
    where length_byte = len(data) - 1, and the top 3 bits are 000.
    """
    block_length = len(data_block) - 1
    assert 0 <= block_length < (1 << 5), f"Literal block too long: {block_length + 1}"
    output_io.write(bytes([block_length]))
    output_io.write(data_block)


def _emit_distance_block(output_io, block_length, distance_val):
    """
    Emit a length-distance (match) block.

    FastLZ Level 1 encoding:
      - distance is decremented by 1 (stored as distance-1)
      - block_length is decremented by 2 (stored as length-2)
      - If length-2 < 7: short match (2 bytes)
        [LLL DDDDD] [DDDDDDDD]
        where LLL = length-2, D = distance-1 (13 bits)
      - If length-2 >= 7: long match (3 bytes)
        [111 DDDDD] [LLLLLLLL] [DDDDDDDD]
        where L = length-2-7, D = distance-1 (13 bits)
    """
    distance_val -= 1
    assert 0 <= distance_val < (1 << 13), f"Distance out of range: {distance_val + 1}"
    block_length -= 2
    assert block_length > 0, f"Match length too short: {block_length + 2}"

    block_bytes = bytearray()

    if block_length >= 7:
        assert block_length - 7 < (1 << 8), f"Match length overflow: {block_length + 2}"
        block_bytes.append(block_length - 7)
        block_length = 7

    block_bytes.insert(0, (block_length << 5) | (distance_val >> 8))
    block_bytes.append(distance_val & 0xFF)
    output_io.write(block_bytes)


def _compress_fastlz(output_io, data_bytes, level=2):
    """
    FastLZ compression.

    Levels:
      0 - No compression (literal blocks only, ~3% overhead)
      1 - Use first match found (fast, linear)
      2 - Use best match found (better ratio, uses suffix array)
      3 - Optimal compression via shortest-path (slow, cubic)
    """
    if len(data_bytes) == 0:
        return

    if level == 0:
        return _emit_literal_blocks(output_io, data_bytes)

    window_size = 2 ** 13  # 8192 bytes
    max_length = 255 + 9   # 264 bytes maximum match

    distance_candidates_func = lambda pos: range(1, min(pos, window_size) + 1)

    def find_length_for_distance(start_pos, current_pos):
        """Find how many bytes match starting from start_pos vs current_pos."""
        length_val = 0
        limit_length = min(max_length, len(data_bytes) - current_pos)
        while (length_val < limit_length and
               data_bytes[current_pos + length_val] == data_bytes[start_pos + length_val]):
            length_val += 1
        return length_val

    find_length_candidates_func = lambda pos: (
        (find_length_for_distance(pos - distance, pos), distance)
        for distance in distance_candidates_func(pos)
    )

    find_length_cheap_func = lambda pos: next(
        (candidate for candidate in find_length_candidates_func(pos) if candidate[0] >= 3),
        None
    )

    find_length_max_func = lambda pos: max(
        find_length_candidates_func(pos),
        key=lambda candidate: (candidate[0], -candidate[1]),
        default=None
    )

    # Level 2+: Use a suffix array for efficient match finding
    if level >= 2:
        suffixes_list = []
        next_pos_ref = [0]  # Use list for nonlocal mutation compatibility
        key_func = lambda n: data_bytes[n:]
        find_index_func = lambda n: bisect(suffixes_list, key_func(n), key=key_func)

        def distance_candidates_func(pos):
            while next_pos_ref[0] <= pos:
                np = next_pos_ref[0]
                if len(suffixes_list) == window_size:
                    suffixes_list.pop(find_index_func(np - window_size))
                idx = find_index_func(np)
                suffixes_list.insert(idx, np)
                next_pos_ref[0] += 1
            # Check neighbors in sorted suffix array
            indices = (idx + i for i in (+1, -1))
            return (pos - suffixes_list[i] for i in indices if 0 <= i < len(suffixes_list))

    # Levels 1 and 2: greedy matching
    if level <= 2:
        find_length_function = {1: find_length_cheap_func, 2: find_length_max_func}[level]
        block_start_pos = current_pos = 0

        while current_pos < len(data_bytes):
            candidate = find_length_function(current_pos)
            if candidate and candidate[0] >= 3:
                # Emit any pending literal data
                _emit_literal_blocks(output_io, data_bytes[block_start_pos:current_pos])
                # Emit the match
                _emit_distance_block(output_io, candidate[0], candidate[1])
                current_pos += candidate[0]
                block_start_pos = current_pos
            else:
                current_pos += 1

        # Emit remaining literal data
        _emit_literal_blocks(output_io, data_bytes[block_start_pos:current_pos])
        return

    # Level 3: optimal compression via shortest-path DAG
    predecessors_list = [(0, None, None)] + [None] * len(data_bytes)

    def put_edge(cost_val, length_val, distance_val, current_pos):
        npos = current_pos + length_val
        cost_val += predecessors_list[current_pos][0]
        current_predecessor = predecessors_list[npos]
        if not current_predecessor or cost_val < current_predecessor[0]:
            predecessors_list[npos] = cost_val, length_val, distance_val

    for current_pos in range(len(data_bytes)):
        candidate = find_length_max_func(current_pos)
        if candidate:
            for length_val in range(3, candidate[0] + 1):
                put_edge(2 if length_val < 9 else 3, length_val, candidate[1], current_pos)
        for length_val in range(1, min(32, len(data_bytes) - current_pos) + 1):
            put_edge(1 + length_val, length_val, 0, current_pos)

    # Reconstruct path and emit blocks
    blocks_list = []
    current_pos = len(data_bytes)
    while current_pos > 0:
        _, length_val, distance_val = predecessors_list[current_pos]
        current_pos -= length_val
        blocks_list.append((current_pos, length_val, distance_val))

    for block_pos, block_length, distance_val in reversed(blocks_list):
        if not distance_val:
            _emit_literal_block(output_io, data_bytes[block_pos:block_pos + block_length])
        else:
            _emit_distance_block(output_io, block_length, distance_val)


# ---------------------------------------------------------------------------
# Convert a single Broadlink Base64 IR code to Tuya Base64
# ---------------------------------------------------------------------------

def convert_broadlink_to_tuya(broadlink_b64):
    """
    Convert a Broadlink Base64 IR code string to Tuya Base64 format.

    Steps:
      1. Base64 decode -> hex string
      2. Parse Broadlink format -> raw timing durations
      3. Pack + FastLZ compress + Base64 encode -> Tuya format
    """
    if not broadlink_b64 or not isinstance(broadlink_b64, str):
        return broadlink_b64

    try:
        raw_bytes = base64.b64decode(broadlink_b64)
        hex_string = raw_bytes.hex()
        raw_durations = get_raw_from_broadlink(hex_string)
        tuya_b64 = encode_raw_to_tuya(raw_durations, compression_level=2)
        return tuya_b64
    except Exception as e:
        print(f"  WARNING: Failed to convert code: {e}", file=sys.stderr)
        return broadlink_b64


# ---------------------------------------------------------------------------
# Recursively process all IR codes in the JSON structure
# ---------------------------------------------------------------------------

def process_value(value):
    """
    Recursively walk the JSON value. If it's a string, treat it as a
    Broadlink Base64 IR code and convert it. If it's a dict, recurse
    into its values. If it's a list, recurse into its elements.
    """
    if isinstance(value, str) and value:
        return convert_broadlink_to_tuya(value)
    elif isinstance(value, dict):
        return {k: process_value(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [process_value(item) for item in value]
    else:
        return value


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    input_file = INPUT_FILE

    # Allow overriding the file path via command-line argument
    if len(sys.argv) > 1:
        input_file = sys.argv[1]

    print(f"Reading {input_file} ...")

    with open(input_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # Convert the "off" code
    if 'off' in data:
        print("Converting 'off' code ...")
        data['off'] = process_value(data['off'])

    # Convert all codes in the "commands" structure
    if 'commands' in data:
        print("Converting 'commands' codes ...")
        data['commands'] = process_value(data['commands'])

    # Update controller and encoding metadata
    data['supportedController'] = 'ZHA'
    data['commandsEncoding'] = 'Raw'

    # Write the converted file
    print(f"Writing {input_file} ...")

    with open(input_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write('\n')

    print("Done.")


if __name__ == '__main__':
    main()
