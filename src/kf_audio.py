"""
kf_audio.py - makes a .wav smaller: lower sample rate, mono, 8-bit. Standard library only.
"""
import array
import math
import random
import struct


def parse_wav(data):
    """(channels, rate, bits, samples) of a PCM .wav; samples are floats on the 16-bit scale, interleaved. None if unsupported."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    p, fmt, pcm = 12, None, None
    while p + 8 <= len(data):
        cid, size = data[p:p + 4], struct.unpack_from("<I", data, p + 4)[0]
        if cid == b"fmt ":
            tag, ch, rate = struct.unpack_from("<HHI", data, p + 8)
            bits = struct.unpack_from("<H", data, p + 22)[0]
            if tag == 0xFFFE and size >= 26:                          # WAVE_FORMAT_EXTENSIBLE: the real tag is in the sub-format
                tag = struct.unpack_from("<H", data, p + 8 + 24)[0]
            fmt = (tag, ch, rate, bits)
        elif cid == b"data":
            pcm = data[p + 8:p + 8 + size]
        p += 8 + size + (size & 1)
    if not fmt or pcm is None or fmt[0] != 1 or fmt[3] not in (8, 16) or fmt[1] not in (1, 2):
        return None
    _, ch, rate, bits = fmt
    if bits == 16:
        a = array.array("h")
        a.frombytes(pcm[:len(pcm) // 2 * 2])
        if struct.pack("=H", 1) != struct.pack("<H", 1):
            a.byteswap()
        samples = [float(x) for x in a]
    else:
        samples = [(b - 128) * 256.0 for b in pcm]
    n = len(samples) // ch * ch
    return ch, rate, bits, samples[:n]


def _mono(samples):
    return [(samples[i] + samples[i + 1]) / 2.0 for i in range(0, len(samples) - 1, 2)]


def _resample(x, src, dst):
    """Lowers the rate: windowed-sinc low-pass at the new Nyquist, then read at the new positions."""
    if dst >= src or not x:
        return x
    step = src / float(dst)                                          # input samples per output sample
    fc = 0.5 / step                                                  # cut-off, in cycles per input sample
    hw = int(math.ceil(8 * step))                                    # taps on each side
    res = 32                                                         # kernel table steps per sample
    k = [0.0] * (2 * hw * res + 1)
    for i in range(len(k)):
        t = (i - hw * res) / float(res)
        s = 2 * fc if t == 0 else math.sin(2 * math.pi * fc * t) / (math.pi * t)
        k[i] = s * (0.5 + 0.5 * math.cos(math.pi * t / hw))
    n_out = int(len(x) / step)
    out, n = [0.0] * n_out, len(x)
    for o in range(n_out):
        c = o * step
        i0 = int(c) - hw + 1
        lo, hi = max(0, i0), min(n - 1, int(c) + hw)
        acc = norm = 0.0
        for j in range(lo, hi + 1):
            w = k[int(round((j - c + hw) * res))] if 0 <= (j - c + hw) * res <= 2 * hw * res else 0.0
            acc += x[j] * w
            norm += w
        out[o] = acc / norm if norm else 0.0                          # normalised, so the ends do not dip
    return out


def _wav(ch, rate, bits, samples):
    if bits == 8:
        pcm = bytes(samples)
    else:
        a = array.array("h", samples)
        if struct.pack("=H", 1) != struct.pack("<H", 1):
            a.byteswap()
        pcm = a.tobytes()
    blk = ch * bits // 8
    fmt = struct.pack("<HHIIHH", 1, ch, rate, rate * blk, blk, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm + (b"\0" if len(pcm) & 1 else b"")
    return b"RIFF" + struct.pack("<I", len(body)) + body


def compress(data, rate=None, mono=False, bit8=False):
    """(new .wav bytes, (channels, bits, rate)) or (None, why). A rate above the file's own is never used: nothing is raised."""
    w = parse_wav(data)
    if not w:
        return None, "not a 16-bit or 8-bit PCM .wav (mono or stereo)"
    ch, sr, bits, x = w
    tr = min(rate, sr) if rate else sr
    to_mono = mono and ch == 2
    to8 = bit8 and bits == 16
    if tr == sr and not to_mono and not to8:
        return None, "same"
    if to_mono:
        x, ch = _mono(x), 1
    if ch == 2:
        left, right = _resample(x[0::2], sr, tr), _resample(x[1::2], sr, tr)
        x = [v for pair in zip(left, right) for v in pair]
    else:
        x = _resample(x, sr, tr)
    if to8 or bits == 8:
        rnd = random.Random(1)
        out = []
        for v in x:
            d = (rnd.random() - rnd.random()) if to8 else 0.0          # triangular dither, +-1 step of the 8-bit scale
            q = int(round(v / 256.0 + d)) + 128
            out.append(0 if q < 0 else 255 if q > 255 else q)
        return _wav(ch, tr, 8, out), (ch, 8, tr)
    out = [max(-32768, min(32767, int(round(v)))) for v in x]
    return _wav(ch, tr, 16, out), (ch, 16, tr)

