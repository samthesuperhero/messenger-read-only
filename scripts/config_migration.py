"""Merge missing first-release defaults without discarding explicitly configured values."""

import configparser
import re


def merged(current: bytes, defaults: bytes) -> bytes:
    """Add absent schema-one settings while preserving existing lines, sections and comments.

    :param current: UTF-8 operator settings, possibly empty on initial provisioning.
    :param defaults: Release's validated UTF-8 example settings and comments.
    :returns: Original bytes on unchanged reruns. Otherwise a fully parseable candidate.
    :raises ValueError: On ambiguous section layout. Parser errors propagate for malformed input.
    """
    if not current:
        return defaults
    base = configparser.ConfigParser(interpolation=None)
    desired = configparser.ConfigParser(interpolation=None)
    text = current.decode("utf8")
    base.read_string(text)
    desired.read_string(defaults.decode("utf8"))
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    for section in desired.sections():
        missing = [key for key in desired[section] if not base.has_option(section,key)]
        if not missing:
            continue
        addition = [f"# Added by configuration migration 1.{newline}"]
        addition.extend(f"{key} = {desired[section][key]}{newline}" for key in missing)
        if not base.has_section(section):
            addition.insert(0,f"[{section}]{newline}")
            index = len(lines)
        else:
            headers = [(i,m[1]) for i,line in enumerate(lines) if (m := re.match(r"^\s*\[([^]]+)\]",line))]
            starts = [i for i,name in headers if name == section]
            if len(starts) != 1:
                raise ValueError("ambiguous configuration section")
            index = next((i for i,_ in headers if i > starts[0]),len(lines))
        if index and not lines[index-1].endswith("\n"):
            addition.insert(0,newline)
        lines[index:index] = addition
    candidate = "".join(lines)
    check = configparser.ConfigParser(interpolation=None)
    check.read_string(candidate)
    for section in base.sections():
        for key,value in base.items(section):
            if check.get(section,key) != value:
                raise ValueError("config migration changed an operator value")
    return candidate.encode("utf8")
