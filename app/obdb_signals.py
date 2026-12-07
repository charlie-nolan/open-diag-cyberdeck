"""
OBDb signal formats (github.com/OBDb signalsets, v3) decoded in Python, stdlib only. Code only: the signal
definitions themselves are CC-BY-SA data, kept in kb/obdb/obdb.db and the telem_* tables built from it.

A signal's "fmt": bix (bit offset into the reply after the service byte and DID echo, default 0), len (bits),
sign (two's complement), mul / div / add (value = raw * mul / div + add), min / max (the stated range),
nullmin / nullmax (raw values at or beyond these mean "no value"), unit, map (enumerated values).
"""
import json

UNITS = {"celsius": "°C", "fahrenheit": "°F", "kilopascal": "kPa", "psi": "psi", "bar": "bar", "volts": "V",
         "millivolts": "mV", "amps": "A", "milliamps": "mA", "percent": "%", "rpm": "rpm", "degrees": "°",
         "kilometers": "km", "miles": "mi", "meters": "m", "millimeters": "mm", "kilometersPerHour": "km/h",
         "milesPerHour": "mph", "milliseconds": "ms", "seconds": "s", "minutes": "min", "hours": "h",
         "newtonMeters": "N·m", "gramsPerSecond": "g/s", "liters": "L", "litersPerHour": "L/h", "watts": "W",
         "kilowatts": "kW", "kilowattHours": "kWh", "ohms": "Ω", "hertz": "Hz", "scalar": "", "unknown": "",
         "normal": "", "count": "", "offon": "", "noyes": "", "yesno": "", "onoff": ""}
KNOWN_FMT = {"bix", "len", "sign", "mul", "div", "add", "min", "max", "nullmin", "nullmax", "unit", "map"}


def unit(u):
    return UNITS.get(u, u or "")


def decodable(fmt):
    """True when every key of the format is one this decoder follows (anything else: never shown)."""
    return isinstance(fmt, dict) and "len" in fmt and set(fmt) <= KNOWN_FMT


def raw_bits(payload, bix, n):
    """n bits starting at bit bix (bit 0 = most significant bit of the first byte), as an unsigned int."""
    total = len(payload) * 8
    if n <= 0 or bix < 0 or bix + n > total:
        return None
    x = int.from_bytes(payload, "big")
    return (x >> (total - bix - n)) & ((1 << n) - 1)


def decode(fmt, payload):
    """(value, text) for one signal from the reply data after the DID echo; (None, '') when the reply is too
    short, the raw value is a stated 'no value', or the format has keys this decoder doesn't follow."""
    if not decodable(fmt):
        return None, ""
    n = int(fmt["len"])
    r = raw_bits(bytes(payload), int(fmt.get("bix", 0)), n)
    if r is None:
        return None, ""
    if "nullmin" in fmt and r <= fmt["nullmin"] or "nullmax" in fmt and r >= fmt["nullmax"]:
        return None, ""
    if "map" in fmt:
        m = fmt["map"]
        hit = m.get(str(r)) if isinstance(m, dict) else None
        if isinstance(hit, dict):
            hit = hit.get("description") or hit.get("value")
        return (r, str(hit)) if hit is not None else (None, "")
    if fmt.get("sign") and r >> (n - 1) & 1:
        r -= 1 << n
    v = r * fmt.get("mul", 1) / fmt.get("div", 1) + fmt.get("add", 0)
    v = round(v, 4)
    return v, f"{v:g}"


def in_range(fmt, value):
    """A decoded value inside the signal's own stated range (OBDb: min defaults to 0). OBDb's own tools clamp a value
    outside it to the edge; the deck shows nothing instead, since it can't tell a real edge value from a wrong one."""
    if value is None:
        return False
    lo, hi = fmt.get("min", 0), fmt.get("max")
    return value >= lo - 1e-9 and (hi is None or value <= hi + 1e-9)


def clamp(fmt, value):
    """OBDb's reading of a value (clamped into min..max), for checking against its test cases only."""
    lo, hi = fmt.get("min", 0), fmt.get("max")
    value = max(value, lo)
    return min(value, hi) if hi is not None else value


def address(hdr, rax, mode, did):
    """The request as stored in telem_source_map.address: 'hdr|rax|service+DID'."""
    return f"{hdr}|{rax or ''}|{mode}{did}"


def parse_address(a):
    hdr, rax, cmd = a.split("|")
    return hdr, rax, cmd


def reply_header(hdr, rax):
    """The reply id: OBDb's rax, else the ISO 15765 rule (11-bit request id + 8)."""
    if rax:
        return rax
    if len(hdr) == 3:
        return f"{int(hdr, 16) + 8:03X}"
    return ""


def frames_payload(resp, hdr_len):
    """ISO-TP data from a test-case response string (frames back to back, each 'header + PCI + data')."""
    try:
        return _frames(resp, hdr_len)
    except ValueError:
        return None


def _frames(resp, hdr_len):
    s = "".join(resp.split()).upper()
    out, i, want = b"", 0, None
    while i + hdr_len + 2 <= len(s):
        i += hdr_len
        pci = int(s[i:i + 2], 16)
        kind = pci >> 4
        if kind == 0:
            n = pci & 0x0F
            return bytes.fromhex(s[i + 2:i + 2 + n * 2])
        if kind == 1:
            want = (pci & 0x0F) << 8 | int(s[i + 2:i + 4], 16)
            out += bytes.fromhex(s[i + 4:i + 16])
            i += 16
        elif kind == 2:
            out += bytes.fromhex(s[i + 2:i + 16])
            i += 16
        else:
            return None
    return out[:want] if want else (out or None)


def load_fmt(text):
    try:
        return json.loads(text[5:]) if text and text.startswith("obdb:") else None
    except ValueError:
        return None
