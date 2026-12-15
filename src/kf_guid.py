"""Package GUID handling. A package's GUID sits at a fixed place in the file header (after the
magic, version and the name/export/import counts and offsets), so it is read by parsing the
header - never by searching for bytes. When a package is saved over an existing one the old GUID
is written back and checked, so players who already have the old file stay compatible."""
import struct

MAGIC = (0x9E2A83C1, 0x9E2A83C2)   # 0xC2 is what Killing Floor writes
GUID_AT = 36            # 4 magic + 4 version + 4 flags(pkg) + 6 * 4 (name / export / import count + offset)


def guid_of(data):
    """The 16-byte GUID of a package held in memory, or None when it isn't a UE2 package."""
    if len(data) < GUID_AT + 16 or struct.unpack_from("<I", data, 0)[0] not in MAGIC:
        return None
    return bytes(data[GUID_AT:GUID_AT + 16])


def read_guid(path):
    try:
        with open(path, "rb") as fh:
            return guid_of(fh.read(GUID_AT + 16))
    except OSError:
        return None


def with_guid(data, guid):
    """Bytes of the package with its GUID replaced (unchanged when guid is None)."""
    if not guid:
        return data
    if guid_of(data) is None:
        raise RuntimeError("not a package - can't set its GUID")
    out = bytearray(data)
    out[GUID_AT:GUID_AT + 16] = guid
    return bytes(out)


def restore_file(path, guid, log):
    """Write `guid` into the package at `path` and check it reads back the same."""
    if not guid:
        return
    with open(path, "rb") as fh:
        data = fh.read()
    with open(path, "wb") as fh:
        fh.write(with_guid(data, guid))
    got = read_guid(path)
    if got != guid:
        raise RuntimeError("the GUID of %s did not survive saving" % path)
    log("  GUID kept (%s)" % guid.hex().upper())
