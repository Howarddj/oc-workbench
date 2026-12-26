"""Read and write OpenCore plists, keeping key order and Apple-style layout."""
import base64
import datetime
import plistlib
import re

INT_MIN, INT_MAX = -(1 << 63), (1 << 64) - 1
_BAD_XML = re.compile("[^\t\n\r -\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")

TYPES = ("dict", "array", "string", "integer", "real", "boolean", "data", "date")


def type_of(value):
    if isinstance(value, bool):
        return "boolean"
    for cls, name in ((dict, "dict"), (list, "array"), (str, "string"), (int, "integer"),
                      (float, "real"), ((bytes, bytearray), "data"),
                      (datetime.datetime, "date")):
        if isinstance(value, cls):
            return name
    raise TypeError(f"unsupported plist value: {type(value).__name__}")


def loads(raw):
    root = plistlib.loads(raw)
    if not isinstance(root, dict):
        raise ValueError("This plist's top level is not a dictionary, so it is not an OpenCore config.")
    return root


def check_text(text):
    if _BAD_XML.search(text):
        raise ValueError("Text contains control characters that XML cannot store.")
    return text


def _esc(text):
    return (check_text(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace("\r", "&#13;"))


def _write(value, out, depth):
    pad = "\t" * depth
    kind = type_of(value)
    if kind == "dict":
        if not value:
            out.append(f"{pad}<dict/>")
            return
        out.append(f"{pad}<dict>")
        for key, child in value.items():
            out.append(f"{pad}\t<key>{_esc(key)}</key>")
            _write(child, out, depth + 1)
        out.append(f"{pad}</dict>")
    elif kind == "array":
        if not value:
            out.append(f"{pad}<array/>")
            return
        out.append(f"{pad}<array>")
        for child in value:
            _write(child, out, depth + 1)
        out.append(f"{pad}</array>")
    elif kind == "boolean":
        out.append(f"{pad}<{'true' if value else 'false'}/>")
    elif kind == "string":
        out.append(f"{pad}<string>{_esc(value)}</string>")
    elif kind == "integer":
        if not INT_MIN <= value <= INT_MAX:
            raise ValueError(f"Integer out of range: {value}")
        out.append(f"{pad}<integer>{int(value)}</integer>")
    elif kind == "real":
        out.append(f"{pad}<real>{float(value)!r}</real>")
    elif kind == "data":
        out.append(f"{pad}<data>{base64.b64encode(bytes(value)).decode()}</data>")
    elif kind == "date":
        out.append(f"{pad}<date>{value.strftime('%Y-%m-%dT%H:%M:%SZ')}</date>")


def dumps(root):
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
           '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
           '<plist version="1.0">']
    _write(root, out, 0)
    out.append("</plist>")
    return ("\n".join(out) + "\n").encode("utf-8")
