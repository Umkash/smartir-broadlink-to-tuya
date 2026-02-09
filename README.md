# SmartIR Broadlink to Tuya/ZHA IR Code Converter

A Python script that converts [SmartIR](https://github.com/litinoveweedle/SmartIR) climate device code files from **Broadlink Base64** format to **Tuya/ZHA Base64** format, enabling Tuya Zigbee IR blasters (like the TS1201) to work with SmartIR in Home Assistant.

## The Problem

SmartIR provides JSON files containing IR codes for hundreds of AC models, but nearly all of them are encoded in Broadlink's proprietary Base64 format. Tuya Zigbee IR blasters (TS1201-based devices like the Moes UFO-R11, ZS05, ZS06) use a completely different encoding: raw IR timing durations compressed with [FastLZ](https://github.com/ariya/FastLZ) and then Base64-encoded.

This script bridges that gap by converting every IR code in a SmartIR JSON file from one format to the other.

## Hardware Setup

This was built and tested with:
- **AC Unit:** Mitsubishi Electric MSZ-GE22VA (SmartIR device code `1129`)
- **IR Blaster:** Tuya TS1201 Zigbee IR blaster
- **Integration:** ZHA (Zigbee Home Automation) with a [custom quirk for the TS1201](https://github.com/zigpy/zha-device-handlers)
- **SmartIR:** [litinoveweedle/SmartIR](https://github.com/litinoveweedle/SmartIR) fork (supports ZHA as a controller)
- **Home Assistant OS**

## How It Works

The conversion is a three-stage pipeline:

### Stage 1: Broadlink Base64 to Raw Timings
- Base64-decode the Broadlink string to get binary data
- Parse the 4-byte Broadlink header (type, repeats, payload length as LE uint16)
- Extract IR timing values from the payload, where `0x00` signals a 2-byte big-endian value
- Convert each value from Broadlink units (`269/8192`) to raw microsecond durations

### Stage 2: Raw Timings to Packed Bytes
- Filter out values exceeding uint16 range (65535)
- Pack each duration as a uint16 little-endian value

### Stage 3: FastLZ Compression + Base64
- Compress the packed bytes using FastLZ Level 2 (best-match greedy with suffix array)
- Base64-encode the compressed output

The script also updates the JSON metadata:
- `supportedController`: `"Broadlink"` -> `"ZHA"`
- `commandsEncoding`: `"Base64"` -> `"Raw"`

## Usage

```bash
# Convert a SmartIR device code file in-place
python convert_broadlink_to_tuya.py /path/to/1129.json

# If no path is provided, defaults to:
# /config/custom_components/smartir/codes/climate/1129.json
python convert_broadlink_to_tuya.py
```

**Requirements:** Python 3.6+ (standard library only, no external dependencies)

**Important:** Back up your JSON file before running the script, as it overwrites the original.

```bash
cp 1129.json 1129.json.bak
python convert_broadlink_to_tuya.py 1129.json
```

## Home Assistant Configuration

After converting the codes, add SmartIR climate entities to your `configuration.yaml`:

```yaml
climate:
  - platform: smartir
    name: Living Room AC
    unique_id: living_room_ac
    device_code: 1129
    controller_data:
      controller_type: ZHA
      zha_ieee: "XX:XX:XX:XX:XX:XX:XX:XX"  # Your IR blaster's IEEE address
      zha_endpoint_id: 1
      zha_cluster_id: 57348
      zha_cluster_type: in
      zha_command: 2
      zha_command_type: server
```

Find your IR blaster's IEEE address in Home Assistant under **Settings > Devices > [Your IR Blaster] > Zigbee Info**.

## ZHA Quirk

The Tuya TS1201 requires a custom ZHA quirk to work properly. Place the quirk file in your custom quirks directory and enable it in `configuration.yaml`:

```yaml
zha:
  enable_quirks: true
  custom_quirks_path: /config/zha_quirks/
```

## Credits

- Conversion logic based on [pasthev/sensus](https://github.com/pasthev/sensus) (JavaScript IR code converter)
- FastLZ compression based on [mildsunrise's Tuya IR documentation](https://gist.github.com/mildsunrise/1d576669b63a260d2cff35fda63ec0b5)
- SmartIR integration by [litinoveweedle/SmartIR](https://github.com/litinoveweedle/SmartIR)

## License

MIT
